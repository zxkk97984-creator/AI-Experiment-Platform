from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import defer

from app.api.courses import ensure_course_manager, lock_course_for_write
from app.dependencies import get_current_user, get_db, require_roles
from app.errors import api_error
from app.models import AcademicTerm, Course, Exam, TeachingClass
from app.models.gradebook import GradebookSnapshot
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.schemas.gradebook import GradebookBinding, AdjustmentUpdate, ConfigUpdate, CourseTemplateUpdate, EntriesUpdate, RevisionAction
from app.services import gradebook_service as grades
from app.services.account_service import audit
from app.services.offering_service import require_offering
from app.services.time_utils import utc_now

router = APIRouter(prefix='/gradebooks', tags=['gradebooks'])


def template_payload(course):
    return {'course_id': course.id, 'customized': course.default_gradebook_config is not None,
            'categories': grades.course_template(course)}


@router.get('/courses/{course_id}/default-config')
def read_course_template(course_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    from app.api.courses import require_course
    course = require_course(course_id, db)
    ensure_course_manager(course, user)
    return template_payload(course)


@router.put('/courses/{course_id}/default-config')
def save_course_template(course_id: int, payload: CourseTemplateUpdate, db=Depends(get_db),
                         user=Depends(require_roles('teacher', 'admin'))):
    # 课程模板只影响之后新开的班：已开班成绩册在首次建册时已复制，不在本请求里回溯。
    course = lock_course_for_write(course_id, db, user)
    ensure_course_manager(course, user)
    course.default_gradebook_config = [
        {'key': item.key, 'title': item.title, 'weight': str(item.weight), 'weight_mode': item.weight_mode}
        for item in payload.categories]
    audit(db, user.id, 'gradebook.course_template', 'course', course.id,
          changes={'categories': [item.key for item in payload.categories]})
    db.commit()
    return template_payload(course)


@router.get('/offerings')
def list_offerings(db=Depends(get_db), user=Depends(get_current_user)):
    query = select(CourseOffering).order_by(CourseOffering.id.desc())
    if user.role == 'teacher': query = query.where(CourseOffering.teacher_id == user.id, CourseOffering.status.in_(['active', 'archived']))
    elif user.role == 'student': query = query.join(OfferingEnrollment).where(OfferingEnrollment.student_id == user.id).distinct()
    rows = db.scalars(query).all()
    if not rows:
        return {'items': []}
    course_ids = {row.course_id for row in rows}
    term_ids = {row.academic_term_id for row in rows}
    class_ids = {row.teaching_class_id for row in rows if row.teaching_class_id}
    courses = {row.id: row for row in db.scalars(select(Course).where(Course.id.in_(course_ids)))}
    terms = {row.id: row for row in db.scalars(select(AcademicTerm).where(AcademicTerm.id.in_(term_ids)))}
    classes = ({row.id: row for row in db.scalars(select(TeachingClass).where(TeachingClass.id.in_(class_ids)))}
               if class_ids else {})

    def offering_priority(row):
        term = terms.get(row.academic_term_id)
        klass = classes.get(row.teaching_class_id) if row.teaching_class_id else None
        read_only = grades.offering_read_only(row, term, klass)
        if row.status == 'active' and not read_only:
            return 0
        if row.status == 'active':
            return 1
        if not read_only:
            return 2
        return 3

    # 默认首选在授可写教学班，避免高 id 的只读/已归档班排在前面。
    rows = sorted(rows, key=lambda row: (offering_priority(row), -row.id))
    items = []
    for row in rows:
        course, term = courses.get(row.course_id), terms.get(row.academic_term_id)
        klass = classes.get(row.teaching_class_id) if row.teaching_class_id else None
        items.append({'id': row.id, 'course_id': row.course_id, 'course_title': course.title if course else '',
                      'class_name': row.name or (klass.name if klass else '课程教学班'),
                      'term_name': term.name if term else '', 'status': row.status,
                      'read_only': grades.offering_read_only(row, term, klass)})
    return {'items': items}


@router.get('/offerings/{offering_id}')
def read(offering_id: int, include_draft: bool = False,
         blocker_offset: int = Query(0, ge=0), blocker_limit: int = Query(100, ge=1, le=500),
         db=Depends(get_db), user=Depends(get_current_user)):
    result = grades.read_book(db, offering_id, user, include_draft=include_draft)
    if result.get('draft') is not None:
        grades.paginate_draft_blockers(result['draft'], blocker_offset, blocker_limit)
    return result


@router.put('/offerings/{offering_id}/config')
def configure(offering_id: int, payload: ConfigUpdate, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    grades.save_config(db, offering_id, user, payload)
    db.commit()
    return grades.read_book(db, offering_id, user, include_draft=True)


@router.post('/offerings/{offering_id}/config/preflight')
def preflight_config(offering_id: int, payload: ConfigUpdate, db=Depends(get_db),
                     user=Depends(require_roles('teacher', 'admin'))):
    return grades.preflight_config(db, offering_id, user, payload)


@router.post('/offerings/{offering_id}/config/restore-default/preflight')
def preflight_restore_default(offering_id: int, payload: RevisionAction, db=Depends(get_db),
                              user=Depends(require_roles('teacher', 'admin'))):
    return grades.preflight_restore_default(db, offering_id, user, payload)


@router.post('/offerings/{offering_id}/config/restore-default')
def restore_default(offering_id: int, payload: RevisionAction, db=Depends(get_db),
                    user=Depends(require_roles('teacher', 'admin'))):
    grades.restore_course_default(db, offering_id, user, payload)
    db.commit()
    return grades.read_book(db, offering_id, user, include_draft=True)


@router.put('/offerings/{offering_id}/binding/{kind}/{ident}')
def change_binding(offering_id: int, kind: Literal['assignment', 'exam', 'experiment'], ident: int,
                   payload: GradebookBinding, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    require_offering(db, offering_id, user, write=True)
    task = grades.source_target(db, kind, ident, offering_id, lock=True)
    if kind == 'experiment':
        entry = db.get(grades.Lesson if task.entry_kind == 'lesson' else grades.ExperimentModule, task.entry_id)
        title = entry.title if task.entry_kind == 'lesson' else entry.name
    else:
        title = task.title
    grades.sync_binding(db, offering_id, user.id, kind, ident, title, payload, None)
    db.commit()
    return {'ok': True}


@router.post('/offerings/{offering_id}/binding/{kind}/{ident}/preflight')
def preflight_binding(offering_id: int, kind: Literal['assignment', 'exam', 'experiment'], ident: int,
                      payload: GradebookBinding, db=Depends(get_db),
                      user=Depends(require_roles('teacher', 'admin'))):
    return grades.preflight_binding(db, offering_id, user, kind, ident, payload)


@router.get('/offerings/{offering_id}/binding-options')
def binding_options(offering_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    # 发布表单只需要分类，不必触发整册草稿计算（含名单与来源预载）。
    require_offering(db, offering_id, user)
    book = grades.book_for(db, offering_id)
    config = grades.config_read(db, book) if book else grades.book_config_for(db, offering_id)
    bindings = []
    if book:
        column, category, lab = grades.GradebookColumn, grades.GradebookCategory, grades.OfferingExperiment
        # Include disabled bindings; only experiments have a lesson/module key.
        linked = (select(column.source_kind, column.source_id, column.inactive, category.key,
                         lab.entry_kind, lab.entry_id)
                  .select_from(column)
                  .join(category, category.id == column.category_id)
                  .outerjoin(lab, (column.source_kind == 'experiment') & (column.source_id == lab.id)
                             & (lab.offering_id == offering_id))
                  .where(column.gradebook_id == book.id, column.source_id.is_not(None)))
        for kind, ident, inactive, key, entry_kind, entry_id in db.execute(linked):
            bindings.append({'kind': kind, 'id': ident, 'enabled': not inactive,
                             'entry': f'{entry_kind}:{entry_id}' if entry_kind else None,
                             'category_key': key})
    sources = grades.source_options(db, offering_id)
    exams = [s for s in sources if s['kind'] == 'exam' and any(
        b['kind'] == 'exam' and b['id'] == s['id'] and b['enabled'] for b in bindings)]
    if exams:
        # Draft retakes reserve an original too. Do not expose other drafts' details.
        reserved = set(db.scalars(select(Exam.makeup_for_id).where(
            Exam.offering_id == offering_id, Exam.makeup_for_id.is_not(None))))
        for original in exams:
            original['has_makeup'] = original['id'] in reserved
    return {'exams': exams, 'bindings': bindings, 'book_revision': book.revision if book else 0,
            'categories': [{'key': row['key'], 'title': row['title'], 'weight_mode': row['weight_mode']}
                           for row in config]}


@router.patch('/offerings/{offering_id}/entries')
def entries(offering_id: int, payload: EntriesUpdate, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    grades.update_entries(db, offering_id, user, payload)
    db.commit()
    return grades.read_book(db, offering_id, user, include_draft=True)


@router.post('/offerings/{offering_id}/adjustment')
def adjustment(offering_id: int, payload: AdjustmentUpdate, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    grades.adjust(db, offering_id, user, payload)
    db.commit()
    return grades.read_book(db, offering_id, user, include_draft=True)


@router.post('/offerings/{offering_id}/publish', status_code=201)
def publish(offering_id: int, payload: RevisionAction, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    snapshot = grades.publish(db, offering_id, user, payload)
    db.commit()
    return grades.snapshot_read(db, snapshot, user)


@router.post('/offerings/{offering_id}/archive', status_code=201)
def archive(offering_id: int, payload: RevisionAction, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    snapshot = grades.archive(db, offering_id, user, payload)
    db.commit()
    return grades.snapshot_read(db, snapshot, user)


def require_snapshot(db, snapshot_id):
    snapshot = db.get(GradebookSnapshot, snapshot_id)
    if not snapshot: raise api_error(404, 'GRADEBOOK_SNAPSHOT_NOT_FOUND', '成绩版本不存在')
    return snapshot


@router.get('/offerings/{offering_id}/snapshots')
def snapshots(offering_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    book = grades.book_for(db, offering_id)
    if user.role != 'student' or not book: require_offering(db, offering_id, user)
    if not book:
        return {'items': []}
    query = select(GradebookSnapshot).where(GradebookSnapshot.gradebook_id == book.id)
    if user.role in ('teacher', 'admin'):
        query = query.options(defer(GradebookSnapshot.payload))
        rows = db.scalars(query.order_by(GradebookSnapshot.revision.desc())).all()
    else:
        student_clause = grades.snapshot_contains_student_clause(db, user.id)
        if student_clause is not None:
            query = query.options(defer(GradebookSnapshot.payload)).where(student_clause)
            rows = db.scalars(query.order_by(GradebookSnapshot.revision.desc())).all()
        else:
            rows = [
                r for r in db.scalars(query.order_by(GradebookSnapshot.revision.desc())).all()
                if any(x['student_id'] == user.id for x in r.payload['rows'])
            ]
    items = []
    for row in rows:
        item = {'id': row.id, 'revision': row.revision, 'kind': row.kind,
                'created_at': row.created_at, 'reason': row.reason}
        if user.role in ('teacher', 'admin') and row.kind == 'archive':
            item['source_snapshot_id'] = row.source_snapshot_id
        items.append(item)
    return {'items': items}


@router.get('/snapshots/{snapshot_id}')
def snapshot(snapshot_id: str, db=Depends(get_db), user=Depends(get_current_user)):
    return grades.snapshot_read(db, require_snapshot(db, snapshot_id), user)


@router.get('/snapshots/{snapshot_id}/export')
def export(snapshot_id: str, format: Literal['xlsx', 'csv'] = 'xlsx', db=Depends(get_db), user=Depends(get_current_user)):
    frozen = require_snapshot(db, snapshot_id)
    result = grades.export_snapshot(db, frozen, user, format)
    db.commit()
    generated_at = utc_now().isoformat()
    media = 'text/csv; charset=utf-8' if format == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    headers = {
        'Content-Disposition': f'attachment; filename="course-grades-v{frozen.revision}-{frozen.id}.{format}"',
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
        'X-Gradebook-Version': str(frozen.revision),
        'X-Gradebook-Snapshot-Id': frozen.id,
        'X-Gradebook-Generated-At': generated_at,
        'X-Gradebook-Kind': frozen.kind,
        'X-Gradebook-Payload-Hash': frozen.payload_hash,
        # 通用别名便于下载客户端/网关直接读取，不改变上面的主契约。
        'X-Snapshot-Id': frozen.id,
        'X-Snapshot-Revision': str(frozen.revision),
        'X-Generated-At': generated_at,
        'ETag': f'"{frozen.payload_hash}"',
        'Access-Control-Expose-Headers': ('Content-Disposition, X-Gradebook-Version, X-Gradebook-Snapshot-Id, '
                                          'X-Gradebook-Generated-At, X-Gradebook-Kind, X-Gradebook-Payload-Hash, '
                                          'X-Snapshot-Id, X-Snapshot-Revision, X-Generated-At, ETag'),
    }
    return Response(result, media_type=media, headers=headers)
