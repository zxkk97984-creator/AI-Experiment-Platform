"""Administrator teaching allocation and teacher-owned class delivery."""
from copy import deepcopy
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.dependencies import get_current_user, get_db, require_roles, PaginationParams, pagination
from app.errors import api_error
from app.models import (AcademicTerm, Assignment, Chapter, Course, CourseTeachingClass, Exam,
    ExperimentModule, ExperimentRecord, Lesson, NotebookTemplate, TeachingClass, TeachingClassStudent, User)
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from app.roles import ACCOUNT_MANAGER_ROLES
from app.schemas.gradebook import GradebookBinding
from app.services import offering_service as scope
from app.services.account_service import audit
from app.services.teaching_query_policy import lock_current_actor

router = APIRouter(tags=['offerings'])


@router.get('/courses/{course_id}/teaching-templates')
def teaching_templates(course_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    from app.models import LabAssessment, NotebookTemplateVersion
    course = db.get(Course, course_id)
    if not course or not scope.can_read_course_content(db, course, user):
        raise api_error(403, 'FORBIDDEN', '无权读取该课程模板')
    tasks = []
    for kind, model in [('assignment', Assignment), ('exam', Exam)]:
        tasks.extend({'id': r.id, 'kind': kind, 'title': r.title} for r in db.scalars(select(model).where(model.course_id == course_id, model.offering_id.is_(None))))
    entries = [('lesson', r, r.title) for r in db.scalars(select(Lesson).join(Chapter).where(Chapter.course_id == course_id, Lesson.template_id.is_not(None)))]
    modules = select(ExperimentModule).where(ExperimentModule.template_id.is_not(None))
    if user.role != 'admin':
        shared_modules = select(OfferingExperiment.entry_id).join(CourseOffering).where(
            CourseOffering.course_id == course_id, OfferingExperiment.entry_kind == 'module',
            OfferingExperiment.status == 'published')
        modules = modules.where(or_(ExperimentModule.owner_id == user.id, ExperimentModule.id.in_(shared_modules)))
    entries.extend(('module', r, r.name) for r in db.scalars(modules))
    experiments = []
    for kind, r, title in entries:
        template = db.get(NotebookTemplate, r.template_id)
        version = db.get(NotebookTemplateVersion, template.current_version_id) if template and template.current_version_id else None
        assessments = db.scalars(select(LabAssessment).where(LabAssessment.entry_key == f'{kind}:{r.id}', LabAssessment.status == 'published')).all()
        experiments.append({'kind': kind, 'id': r.id, 'due_at': r.due_at, 'title': title, 'status': r.status,
            'template_version_id': version.id if version else None, 'cells': version.cells if version else [],
            'environment_version_id': version.environment_version_id if version else None,
            'assessments': [{'id': a.id, 'version': a.version} for a in assessments]})
    return {'tasks': tasks, 'experiments': experiments}


class OfferingCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    course_id: int = Field(gt=0)
    academic_term_id: int = Field(gt=0)
    teaching_class_id: int | None = Field(default=None, gt=0)
    teacher_id: int = Field(gt=0)
    status: Literal['active', 'pending_assignment'] = 'active'


class OfferingUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    code: str | None = Field(default=None, min_length=1, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    teacher_id: int | None = Field(default=None, gt=0)
    status: Literal['active', 'archived', 'pending_assignment'] | None = None
    reason: str = Field(min_length=1, max_length=500)


class Members(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    student_ids: list[int] = Field(default_factory=list, max_length=5000)
    preview_id: str | None = Field(default=None, min_length=1, max_length=36)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode='after')
    def valid_selection(self):
        if bool(self.student_ids) == bool(self.preview_id) or any(i <= 0 for i in self.student_ids):
            raise ValueError('请选择学生ID列表或确认一个名单预览，不能同时指定')
        return self


class RosterSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    administrative_class_ids: list[int] = Field(default_factory=list, max_length=5000)
    student_ids: list[int] = Field(default_factory=list, max_length=5000)

    @model_validator(mode='after')
    def valid_selection(self):
        ids = self.administrative_class_ids + self.student_ids
        if not ids or any(i <= 0 for i in ids):
            raise ValueError('请选择行政班或学生')
        return self


class Transfer(BaseModel):
    destination_offering_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator('reason')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('必须填写原因')
        return value.strip()


class RecordTransfer(Reason):
    source_offering_id: int = Field(gt=0)


class Owner(BaseModel):
    teacher_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)


class TaskCopy(BaseModel):
    kind: Literal['assignment', 'exam']
    source_id: int = Field(gt=0)


class ExperimentRelease(BaseModel):
    entry_kind: Literal['lesson', 'module']
    entry_id: int = Field(gt=0)
    assessment_id: int | None = Field(default=None, gt=0)
    opens_at: datetime | None = None
    deadline: datetime | None = None
    status: Literal['draft', 'published'] = 'published'
    # 班级级发布实验时默认计入课程总评（分类：labs）。
    gradebook_binding: GradebookBinding | None = None

    @field_validator('opens_at', 'deadline')
    @classmethod
    def utc_time(cls, value):
        if value is not None:
            if value.tzinfo is None:
                raise ValueError('时间必须包含时区')
            return value.astimezone(timezone.utc)
        return value


def _prefetched(db, model, ident, cache):
    return cache.get(ident) if cache is not None else db.get(model, ident)


def offering_read(db, row, *, courses=None, terms=None, classes=None, teachers=None,
                  course_owners=None, for_user=None):
    course = _prefetched(db, Course, row.course_id, courses)
    term = _prefetched(db, AcademicTerm, row.academic_term_id, terms)
    klass = _prefetched(db, TeachingClass, row.teaching_class_id, classes) if row.teaching_class_id else None
    teacher = _prefetched(db, User, row.teacher_id, teachers) if row.teacher_id else None
    owner = (_prefetched(db, User, course.teacher_id, course_owners)
             if course and course.teacher_id else None)
    read_only = scope.offering_read_only(row, term, klass)
    can_write = bool(
        for_user is not None and not read_only
        and (for_user.role == 'admin' or (for_user.role == 'teacher' and row.teacher_id == for_user.id))
    )
    return {**{key: getattr(row, key) for key in ('id', 'course_id', 'academic_term_id', 'teaching_class_id', 'teacher_id', 'status', 'leaderboard_named', 'code', 'name')},
            'course_title': course.title, 'term_name': term.name, 'class_name': row.name or (klass.name if klass else '课程教学班'),
            'teacher_name': teacher.real_name if teacher else None,
            'read_only': read_only, 'can_write': can_write,
            'term_status': term.status,
            # 同名课程/班级辨识与权限上下文（追加字段）
            'course_code': course.code if course else None,
            'course_owner_id': course.teacher_id if course else None,
            'course_owner_name': owner.real_name if owner else None,
            'offering_code': row.code,
            'class_code': klass.code if klass else row.code,
            'teaching_class_code': klass.code if klass else None}


def _teacher(db, ident):
    teacher = db.scalar(select(User).where(User.id == ident).with_for_update(read=True)
                        .execution_options(populate_existing=True))
    if not teacher or teacher.role != 'teacher' or teacher.status != 'active':
        raise api_error(422, 'INVALID_TEACHER', '授课教师不存在或不可用')
    return teacher


def _current(db, model, ident):
    return db.scalar(select(model).where(model.id == ident).with_for_update()
                     .execution_options(populate_existing=True))


def _offering_scope_query(db, user):
    query = select(CourseOffering)
    if user.role == 'teacher':
        query = query.where(CourseOffering.id.in_(scope.teacher_offering_ids(db, user.id)))
    elif user.role == 'student':
        query = query.where(CourseOffering.id.in_(scope.student_offering_ids(db, user.id)))
    return query


def _offering_filters(query, course_id, status, q):
    if course_id:
        query = query.where(CourseOffering.course_id == course_id)
    if status:
        query = query.where(CourseOffering.status == status)
    if q:
        like = f'%{q.strip()}%'
        query = query.where(or_(CourseOffering.code.ilike(like), CourseOffering.name.ilike(like)))
    return query


@router.get('/offerings')
def list_offerings(course_id: int | None = None, status: str | None = None, q: str | None = None,
                   pagination: PaginationParams = Depends(pagination),
                   db=Depends(get_db), user=Depends(get_current_user)):
    page, page_size = pagination.page, pagination.page_size
    query = _offering_filters(_offering_scope_query(db, user), course_id, status, q)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(CourseOffering.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    if not rows:
        return {'items': [], 'page': page, 'page_size': page_size, 'total': total}
    course_ids = {row.course_id for row in rows}
    term_ids = {row.academic_term_id for row in rows}
    class_ids = {row.teaching_class_id for row in rows if row.teaching_class_id}
    teacher_ids = {row.teacher_id for row in rows if row.teacher_id}
    courses = {r.id: r for r in db.scalars(select(Course).where(Course.id.in_(course_ids)))}
    terms = {r.id: r for r in db.scalars(select(AcademicTerm).where(AcademicTerm.id.in_(term_ids)))}
    classes = ({r.id: r for r in db.scalars(select(TeachingClass).where(TeachingClass.id.in_(class_ids)))}
               if class_ids else {})
    teachers = ({r.id: r for r in db.scalars(select(User).where(User.id.in_(teacher_ids)))}
                if teacher_ids else {})
    owner_ids = {r.teacher_id for r in courses.values() if r.teacher_id}
    course_owners = ({r.id: r for r in db.scalars(select(User).where(User.id.in_(owner_ids)))}
                     if owner_ids else {})
    counts = dict(db.execute(
        select(OfferingEnrollment.offering_id, func.count())
        .where(OfferingEnrollment.offering_id.in_([row.id for row in rows]),
               OfferingEnrollment.status == 'active')
        .group_by(OfferingEnrollment.offering_id)
    ).all())
    items = []
    for row in rows:
        item = offering_read(
            db, row, courses=courses, terms=terms, classes=classes, teachers=teachers,
            course_owners=course_owners, for_user=user,
        )
        item['student_count'] = counts.get(row.id, 0)
        items.append(item)
    return {'items': items, 'page': page, 'page_size': page_size, 'total': total}


@router.get('/offerings/options')
def offering_options(course_id: int | None = None, status: str | None = None, q: str | None = None,
                     db=Depends(get_db), user=Depends(get_current_user)):
    """Selector feed with disambiguation context (course code/owner, term, class code, headcount, write permission)."""
    rows = db.scalars(_offering_filters(_offering_scope_query(db, user), course_id, status, q)
                      .order_by(CourseOffering.id.desc())).all()
    if not rows:
        return {'items': []}
    course_ids = {row.course_id for row in rows}
    term_ids = {row.academic_term_id for row in rows}
    class_ids = {row.teaching_class_id for row in rows if row.teaching_class_id}
    courses = {r.id: r for r in db.scalars(select(Course).where(Course.id.in_(course_ids)))}
    terms = {r.id: r for r in db.scalars(select(AcademicTerm).where(AcademicTerm.id.in_(term_ids)))}
    classes = ({r.id: r for r in db.scalars(select(TeachingClass).where(TeachingClass.id.in_(class_ids)))}
               if class_ids else {})
    teacher_ids = {row.teacher_id for row in rows if row.teacher_id}
    teachers = ({r.id: r for r in db.scalars(select(User).where(User.id.in_(teacher_ids)))}
                if teacher_ids else {})
    owner_ids = {c.teacher_id for c in courses.values() if c.teacher_id}
    course_owners = ({r.id: r for r in db.scalars(select(User).where(User.id.in_(owner_ids)))}
                     if owner_ids else {})
    counts = dict(db.execute(
        select(OfferingEnrollment.offering_id, func.count())
        .where(OfferingEnrollment.offering_id.in_([row.id for row in rows]),
               OfferingEnrollment.status == 'active')
        .group_by(OfferingEnrollment.offering_id)
    ).all())
    items = []
    for row in rows:
        course, term = courses.get(row.course_id), terms.get(row.academic_term_id)
        klass = classes.get(row.teaching_class_id) if row.teaching_class_id else None
        owner = course_owners.get(course.teacher_id) if course and course.teacher_id else None
        teacher = teachers.get(row.teacher_id) if row.teacher_id else None
        read_only = scope.offering_read_only(row, term, klass)
        can_write = bool(
            not read_only
            and (user.role == 'admin' or (user.role == 'teacher' and row.teacher_id == user.id))
        )
        items.append({'id': row.id, 'code': row.code, 'name': row.name, 'course_id': row.course_id,
                      'course_title': course.title if course else '',
                      'course_code': course.code if course else None,
                      'course_owner_id': course.teacher_id if course else None,
                      'course_owner_name': owner.real_name if owner else None,
                      'teacher_name': teacher.real_name if teacher else None,
                      'academic_term_id': row.academic_term_id, 'term_name': term.name if term else '',
                      'term_status': term.status if term else None,
                      'teaching_class_id': row.teaching_class_id,
                      'class_name': row.name or (klass.name if klass else '课程教学班'),
                      'offering_code': row.code,
                      'class_code': klass.code if klass else row.code,
                      'teaching_class_code': klass.code if klass else None,
                      'student_count': counts.get(row.id, 0),
                      'status': row.status, 'read_only': read_only, 'can_write': can_write})
    return {'items': items}


@router.post('/offerings', status_code=201)
def create_offering(payload: OfferingCreate, db=Depends(get_db),
                    user=Depends(require_roles('admin', 'teacher'))):
    user = lock_current_actor(db, user)
    if user.role == 'teacher':
        # Teachers may only open an offering for themselves: delegating another
        # teacher (or an unassigned class) stays administrator-only.
        if payload.teacher_id != user.id:
            raise api_error(403, 'FORBIDDEN', '教师只能为自己创建教学班，不能指定其他教师')
        if payload.status != 'active':
            raise api_error(403, 'FORBIDDEN', '教师只能创建进行中的教学班，待分配班级请由管理员创建')
    term = _current(db, AcademicTerm, payload.academic_term_id)
    if not term:
        raise api_error(422, 'OFFERING_CONTEXT_INVALID', '课程或学期无效')
    if term.status == 'closed':
        raise api_error(409, 'OFFERING_READ_ONLY', '学期已关闭')
    if payload.teaching_class_id is not None:
        raise api_error(422, 'LEGACY_CLASS_BINDING_FORBIDDEN', '新建教学班不再支持绑定旧教学班')
    course = _current(db, Course, payload.course_id)
    if not course:
        raise api_error(422, 'OFFERING_CONTEXT_INVALID', '课程或学期无效')
    if user.role == 'teacher' and course.teacher_id != user.id:
        raise api_error(403, 'FORBIDDEN', '只能为本人负责的课程创建教学班')
    _teacher(db, payload.teacher_id)
    from app.services.gradebook_service import course_template
    import copy
    # F06：开班时冻结课程当前默认成绩模板快照，后续修改课程模板不回溯已开班。
    row = CourseOffering(
        **payload.model_dump(),
        initial_gradebook_config=copy.deepcopy(course_template(course)),
    )
    db.add(row)
    try:
        db.flush()
        audit(db, user.id, 'offering.create', 'course_offering', row.id, changes=payload.model_dump())
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'OFFERING_CONFLICT', '授课实例或学生成绩归属发生冲突')
    return offering_read(db, row, for_user=user)


@router.get('/offerings/{offering_id}')
def get_offering(offering_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    return offering_read(db, scope.require_offering(db, offering_id, user), for_user=user)


@router.patch('/offerings/{offering_id}')
def update_offering(offering_id: int, payload: OfferingUpdate, db=Depends(get_db), user=Depends(require_roles('admin'))):
    user = lock_current_actor(db, user)
    row = _current(db, CourseOffering, offering_id)
    if not row:
        raise api_error(404, 'OFFERING_NOT_FOUND', '授课实例不存在')
    term, klass, _course = scope.lock_offering_context(db, row, share=False)
    if not term or term.status == 'closed':
        raise api_error(409, 'OFFERING_READ_ONLY', '学期已关闭，教学班当前只读')
    if row.teaching_class_id and (not klass or klass.status != 'active'
                                  or klass.academic_term_id != row.academic_term_id):
        raise api_error(409, 'OFFERING_READ_ONLY', '关联旧教学班已归档或不属于该学期，当前只读')
    if row.status == 'archived' and payload.status != 'active':
        raise api_error(409, 'OFFERING_READ_ONLY', '授课实例已归档，当前只读')
    if row.status == 'active' and payload.status and payload.status != 'active':
        # Re-run the shared write gate with term/class already locked: a closed
        # term or archived class makes the delivery read-only.
        scope.require_offering(db, offering_id, user, write=True)
        scope.require_no_started_exams(db, offering_id=offering_id)
        from app.services.gradebook_service import require_no_unpublished_gradebooks

        require_no_unpublished_gradebooks(db, offering_id=offering_id)
    if payload.teacher_id:
        _teacher(db, payload.teacher_id)
        row.teacher_id = payload.teacher_id
    if payload.status:
        if payload.status == 'active':
            if not row.teacher_id:
                raise api_error(422, 'TEACHER_REQUIRED', '激活前需指定教师')
            _teacher(db, row.teacher_id)
            if not term or term.status == 'closed':
                raise api_error(409, 'OFFERING_READ_ONLY', '学期已关闭，不能激活')
            if row.teaching_class_id and (not klass or klass.status != 'active'
                                          or klass.academic_term_id != row.academic_term_id):
                raise api_error(409, 'OFFERING_READ_ONLY', '教学班已归档或不属于该学期，不能激活')
            row.status = 'active'
            # Restore the independently maintained roster, not the legacy class membership.
            for member in db.scalars(select(OfferingEnrollment).where(
                    OfferingEnrollment.offering_id == row.id, OfferingEnrollment.status == 'active').order_by(OfferingEnrollment.student_id)):
                scope.enroll_student(db, row, member.student_id, origin='manual')
        else:
            row.status = payload.status
            for member in db.scalars(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == row.id)
                                     .order_by(OfferingEnrollment.student_id)):
                member.active_scope_key = None
    for field in ('code', 'name'):
        value = getattr(payload, field)
        if value is not None:
            setattr(row, field, value)
    try:
        from app.services.roster_service import sync_course_enrollment_projection
        # autoflush=False: reconcile against this transaction's new status and roster.
        db.flush()
        sync_course_enrollment_projection(db, row.course_id)
        audit(db, user.id, 'offering.update', 'course_offering', row.id, reason=payload.reason, changes=payload.model_dump(exclude_unset=True))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'OFFERING_CONFLICT', '教学班编码或学生归属发生冲突，请重新核对')
    return offering_read(db, row, for_user=user)


@router.post('/courses/{course_id}/content-owner')
def set_content_owner(course_id: int, payload: Owner, db=Depends(get_db), user=Depends(require_roles('admin'))):
    actor = lock_current_actor(db, user)
    if not actor or actor.role != 'admin' or actor.status != 'active':
        raise api_error(403, 'FORBIDDEN', '管理员权限已变化，请重新登录')
    course = db.scalar(select(Course).where(Course.id == course_id).with_for_update().execution_options(populate_existing=True))
    if not course:
        raise api_error(404, 'COURSE_NOT_FOUND', '课程不存在')
    _teacher(db, payload.teacher_id)
    course.teacher_id = payload.teacher_id
    audit(db, user.id, 'course.owner.transfer', 'course', course_id, reason=payload.reason, changes={'teacher_id': payload.teacher_id})
    db.commit()
    return {'teacher_id': course.teacher_id}


@router.get('/offerings/{offering_id}/students')
def students(offering_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    scope.require_offering(db, offering_id, user)
    query = select(User, OfferingEnrollment.status).join(OfferingEnrollment, OfferingEnrollment.student_id == User.id).where(OfferingEnrollment.offering_id == offering_id)
    if user.role == 'student':
        query = query.where(User.id == user.id)
    rows = db.execute(query.order_by(User.student_no, User.id)).all()
    return {'items': [{'id': s.id, 'student_no': s.student_no, 'real_name': s.real_name, 'status': state} for s, state in rows]}


@router.post('/offerings/{offering_id}/students/preview')
def preview_students(offering_id: int, payload: RosterSelection, db=Depends(get_db),
                     user=Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    from app.services.offering_roster_service import create_preview
    row = scope.require_offering(db, offering_id, user, write=True)
    result = create_preview(db, offering=row, actor=user,
                            class_ids=payload.administrative_class_ids, student_ids=payload.student_ids)
    db.commit()
    return result


@router.post('/offerings/{offering_id}/students')
def add_students(offering_id: int, payload: Members, db=Depends(get_db),
                 user=Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    from app.services.offering_roster_service import confirm_preview, selection
    row = scope.require_offering(db, offering_id, user, write=True)
    if payload.preview_id:
        result = confirm_preview(db, offering=row, actor=user, preview_id=payload.preview_id, reason=payload.reason)
    else:
        checked = selection(db, row, [], payload.student_ids)
        if checked['conflicts']:
            raise api_error(409, 'STUDENT_OFFERING_CONFLICT', '名单存在冲突，请办理课程转班')
        for ident in checked['student_ids']:
            scope.enroll_student(db, row, ident, origin='manual')
        audit(db, user.id, 'offering.students.add', 'course_offering', row.id, reason=payload.reason,
              changes={'student_ids': checked['student_ids']})
        result = {'already_applied': False}
    db.commit()
    return {**students(offering_id, db, user), **result}


@router.delete('/offerings/{offering_id}/students/{student_id}')
def remove_student(offering_id: int, student_id: int, payload: Reason,
                   db=Depends(get_db), user=Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    from app.services.roster_service import sync_course_enrollment_projection
    row = scope.require_offering(db, offering_id, user, write=True)
    scope.require_no_started_student_exams(db, offering_id, student_id)
    member = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering_id,
        OfferingEnrollment.student_id == student_id, OfferingEnrollment.status == 'active')
        .with_for_update().execution_options(populate_existing=True))
    if not member:
        raise api_error(404, 'MEMBER_NOT_FOUND', '学生不在该课程教学班中')
    member.status, member.active_scope_key = 'removed', None
    db.flush()
    sync_course_enrollment_projection(db, row.course_id)
    audit(db, user.id, 'offering.student.remove', 'course_offering', row.id,
          reason=payload.reason, changes={'student_id': student_id})
    db.commit()
    return {'ok': True}


@router.post('/offerings/{offering_id}/students/{student_id}/transfer')
def transfer(offering_id: int, student_id: int, payload: Transfer, db=Depends(get_db),
             user=Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    if offering_id == payload.destination_offering_id:
        raise api_error(422, 'TRANSFER_CONTEXT_MISMATCH', '不能转入原授课实例')
    locked = scope.lock_offerings_sorted(
        db, [offering_id, payload.destination_offering_id], user, write=True)
    source = locked[offering_id]
    target = locked[payload.destination_offering_id]
    if (source.course_id, source.academic_term_id) != (target.course_id, target.academic_term_id):
        raise api_error(422, 'TRANSFER_CONTEXT_MISMATCH', '转班须在同课程同学期内')
    member = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == source.id, OfferingEnrollment.student_id == student_id, OfferingEnrollment.status == 'active')
                       .with_for_update().execution_options(populate_existing=True))
    if not member:
        raise api_error(404, 'MEMBER_NOT_FOUND', '学生不在原班名单中')
    scope.require_no_started_student_exams(db, source.id, student_id)
    member.status, member.active_scope_key = 'transferred', None
    db.flush()
    scope.enroll_student(db, target, student_id, origin="manual")
    audit(db, user.id, 'offering.student.transfer', 'user', student_id, reason=payload.reason, changes={'from': source.id, 'to': target.id})
    db.commit()
    return {'ok': True}


@router.post('/offerings/{offering_id}/tasks/copy', status_code=201)
def copy_task(offering_id: int, payload: TaskCopy, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    offering = scope.require_offering(db, offering_id, user, write=True)
    model = Assignment if payload.kind == 'assignment' else Exam
    original = db.scalar(select(model).where(model.id == payload.source_id)
                         .with_for_update().execution_options(populate_existing=True))
    if not original or original.course_id != offering.course_id or original.offering_id is not None:
        raise api_error(422, 'TASK_TEMPLATE_INVALID', '请选择同课程的共享任务模板')
    # Retake integrity flags are generated by the database, never copied as input.
    values = {c.name: deepcopy(getattr(original, c.name)) for c in model.__table__.columns
              if c.computed is None and c.name not in {'id', 'created_at', 'updated_at'}}
    values.update(offering_id=offering.id, source_task_id=original.id, created_by_id=user.id, status='draft', audience_mode='all_enrolled')
    for key in ('published_at', 'review_released_at', 'review_released_by_id'):
        if key in values:
            values[key] = None
    copied = model(**values)
    db.add(copied)
    db.flush()
    from app.services import grading_version_service as versions
    question_model = versions.question_model_for(payload.kind)
    task_column = question_model.assignment_id if payload.kind == 'assignment' else question_model.exam_id
    original_questions = db.scalars(select(question_model).where(task_column == original.id)
        .order_by(question_model.id).with_for_update().execution_options(populate_existing=True)).all()
    for original_question in original_questions:
        qvalues = {c.name: deepcopy(getattr(original_question, c.name)) for c in question_model.__table__.columns if c.name not in {'id', 'created_at', 'updated_at'}}
        qvalues['assignment_id' if payload.kind == 'assignment' else 'exam_id'] = copied.id
        qvalues['current_grading_version_id'] = None
        copied_question = question_model(**qvalues)
        db.add(copied_question)
        db.flush()
        if payload.kind == 'assignment' or original_question.question_type == 'code':
            versions.clone_current_version_for_question(
                db, question_kind=payload.kind, original_question=original_question,
                copied_question=copied_question, actor_id=user.id,
            )
    audit(db, user.id, 'offering.task.copy', payload.kind, copied.id, changes={'source_id': original.id, 'offering_id': offering.id})
    db.commit()
    return {'id': copied.id, 'kind': payload.kind, 'offering_id': offering.id}


@router.get('/offerings/{offering_id}/experiments')
def experiments(offering_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    scope.require_offering(db, offering_id, user)
    query = select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id)
    if user.role == 'student':
        query = query.where(OfferingExperiment.status == 'published')
    return {'items': [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in db.scalars(query)]}


@router.post('/offerings/{offering_id}/experiments')
def release_experiment(offering_id: int, payload: ExperimentRelease, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    from app.models import LabAssessment
    offering = scope.require_offering(db, offering_id, user, write=True)
    entry = _current(db, Lesson if payload.entry_kind == 'lesson' else ExperimentModule, payload.entry_id)
    if not entry or not entry.template_id:
        raise api_error(422, 'EXPERIMENT_TEMPLATE_REQUIRED', '实验入口未关联模板')
    if entry.status != 'published':
        raise api_error(422, 'EXPERIMENT_ENTRY_UNPUBLISHED', '课程负责人需先发布实验内容')
    if payload.entry_kind == 'lesson' and entry.content_type != 'notebook':
        raise api_error(422, 'EXPERIMENT_ENTRY_INVALID', '仅 Notebook 课时可作为本班在线实验发布')
    if payload.entry_kind == 'lesson':
        chapter = _current(db, Chapter, entry.chapter_id)
        if not chapter or chapter.course_id != offering.course_id:
            raise api_error(422, 'EXPERIMENT_SCOPE_MISMATCH', '课时不属于本课程')
    if payload.entry_kind == 'module' and user.role != 'admin' and entry.owner_id != user.id:
        shared = db.scalar(select(OfferingExperiment.id).join(CourseOffering).where(
            CourseOffering.course_id == offering.course_id, OfferingExperiment.entry_kind == 'module',
            OfferingExperiment.entry_id == entry.id, OfferingExperiment.status == 'published')
            .order_by(OfferingExperiment.id).limit(1).with_for_update())
        if not shared:
            raise api_error(403, 'FORBIDDEN', '请由模块负责人或管理员先将实验模板纳入本课程')
    template = _current(db, NotebookTemplate, entry.template_id)
    if not template or not template.current_version_id:
        raise api_error(422, 'TEMPLATE_UNPUBLISHED', 'Notebook模板尚未发布')
    from app.services.time_utils import as_utc
    effective_deadline = payload.deadline or entry.due_at
    if effective_deadline and payload.opens_at and as_utc(effective_deadline) <= as_utc(payload.opens_at):
        raise api_error(422, 'INVALID_WINDOW', '截止时间需晚于开放时间')
    if payload.assessment_id:
        assessment = _current(db, LabAssessment, payload.assessment_id)
        if not assessment or assessment.entry_key != f'{payload.entry_kind}:{entry.id}' or assessment.status != 'published' or assessment.template_version_id != template.current_version_id:
            raise api_error(422, 'ASSESSMENT_VERSION_MISMATCH', '需选择同入口同模板的已发布评测版本')
    row = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id,
        OfferingExperiment.entry_kind == payload.entry_kind, OfferingExperiment.entry_id == payload.entry_id)
        .with_for_update().execution_options(populate_existing=True))
    if row and db.scalar(select(ExperimentRecord.id).where(ExperimentRecord.offering_id == offering_id,
        (ExperimentRecord.lesson_id == payload.entry_id) if payload.entry_kind == 'lesson' else (ExperimentRecord.module_id == payload.entry_id))
        .limit(1).with_for_update()):
        if row.template_version_id != template.current_version_id or row.assessment_id != payload.assessment_id:
            raise api_error(409, 'EXPERIMENT_VERSION_LOCKED', '已有学生记录，变更评分版本请使用显式重评流程')
    values = payload.model_dump(exclude={'gradebook_binding'})
    if not row:
        row = OfferingExperiment(offering_id=offering_id, template_version_id=template.current_version_id, **values)
        db.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
        row.template_version_id = template.current_version_id
    db.flush()
    audit(db, user.id, 'offering.experiment.release', 'course_offering', offering_id, changes=payload.model_dump(mode='json'))
    # 班级级发布实验默认计入课程总评；同一实验重复发布不会产生第二个分项。
    binding = payload.gradebook_binding
    if payload.status == 'published':
        from app.services import gradebook_service as grades
        grades.sync_binding(db, offering_id, user.id, 'experiment', row.id,
                            entry.title if payload.entry_kind == 'lesson' else entry.name, binding, 'labs')
    db.commit()
    return {'id': row.id, 'offering_id': row.offering_id, 'assessment_id': row.assessment_id, 'status': row.status}


@router.post('/offerings/{offering_id}/legacy-records/{record_id}/assign')
def assign_legacy(offering_id: int, record_id: int, payload: Reason, db=Depends(get_db), user=Depends(require_roles('admin'))):
    from app.models import LabRun
    offering = scope.require_offering(db, offering_id, user, write=True)
    record = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record_id).with_for_update().execution_options(populate_existing=True))
    if not record or record.offering_id is not None:
        raise api_error(409, 'LEGACY_RECORD_REQUIRED', '只能确认未归属的历史记录')
    if db.scalar(select(LabRun.id).where(LabRun.record_id == record_id,
            LabRun.status.in_(['queued', 'running', 'recovering'])).limit(1)):
        raise api_error(409, 'HISTORY_SCOPE_BUSY', '历史实验正在评分或运行，完成后再确认归属')
    if record.lesson_id and db.get(Lesson, record.lesson_id).chapter.course_id != offering.course_id:
        raise api_error(422, 'RECORD_SCOPE_MISMATCH', '历史记录不属于本课程')
    kind, entry_id = ('lesson', record.lesson_id) if record.lesson_id else ('module', record.module_id)
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id,
        OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id)
        .with_for_update().execution_options(populate_existing=True))
    if delivery and delivery.pending_assessment_id:
        raise api_error(409, 'HISTORY_SCOPE_BUSY', '本班实验正在整批重评，完成后再确认历史归属')
    if record.module_id and not db.scalar(select(OfferingExperiment.id).where(
            OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == 'module',
            OfferingExperiment.entry_id == record.module_id)):
        raise api_error(422, 'RECORD_SCOPE_MISMATCH', '请先确认该实验属于本授课实例')
    if not db.scalar(select(OfferingEnrollment.id).where(OfferingEnrollment.offering_id == offering_id, OfferingEnrollment.student_id == record.student_id)):
        raise api_error(422, 'STUDENT_NOT_IN_OFFERING', '需先确认学生的班级归属')
    record.offering_id, record.scope_key = offering_id, f'offering:{offering_id}'
    audit(db, user.id, 'record.scope.assign', 'experiment_record', record_id, reason=payload.reason, changes={'offering_id': offering_id})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'HISTORY_SCOPE_CONFLICT', '本班已存在该学生的实验记录，历史记录保留原归属')
    return {'ok': True}


@router.get('/offerings/{offering_id}/legacy-review')
def legacy_review(offering_id: int, paging: PaginationParams = Depends(pagination), db=Depends(get_db), user=Depends(require_roles('admin'))):
    """Historical facts remain unassigned until an administrator confirms them."""
    from app.models import ExamSubmission, JudgeQuestion, Submission
    offering = scope.require_offering(db, offering_id, user)
    lesson_ids = select(Lesson.id).join(Chapter).where(Chapter.course_id == offering.course_id)
    module_ids = select(OfferingExperiment.entry_id).where(OfferingExperiment.offering_id == offering_id,
        OfferingExperiment.entry_kind == 'module')
    previous = select(CourseOffering.id).where(CourseOffering.course_id == offering.course_id,
        CourseOffering.academic_term_id == offering.academic_term_id, CourseOffering.id != offering_id)
    active_members = select(OfferingEnrollment.student_id).where(OfferingEnrollment.offering_id == offering_id,
        OfferingEnrollment.status == 'active')
    records = select(ExperimentRecord.id).where(or_(ExperimentRecord.offering_id.is_(None),
        (ExperimentRecord.offering_id.in_(previous) & ExperimentRecord.student_id.in_(active_members))),
        or_(ExperimentRecord.lesson_id.in_(lesson_ids), ExperimentRecord.module_id.in_(module_ids)))
    count = db.scalar(select(func.count()).select_from(records.subquery())) or 0
    # Keep historical membership for confirmation. Only the transfer-candidate
    # filter above requires an active enrollment, as on the original write path.
    roster = select(OfferingEnrollment.student_id).where(OfferingEnrollment.offering_id == offering_id).subquery()
    offset = (paging.page - 1) * paging.page_size
    rows = db.execute(records.add_columns(
        func.coalesce(Lesson.title, ExperimentModule.name).label("title"),
        ExperimentRecord.student_id, User.student_no, User.username, User.real_name,
        ExperimentRecord.status, ExperimentRecord.template_version_id, ExperimentRecord.offering_id,
        roster.c.student_id.is_not(None).label("can_confirm"),
    ).select_from(ExperimentRecord)
        .join(User, User.id == ExperimentRecord.student_id)
        .outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id)
        .outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id)
        .outerjoin(roster, roster.c.student_id == ExperimentRecord.student_id)
        .order_by(ExperimentRecord.id).offset(offset).limit(paging.page_size))
    result = [{'id': row.id, 'title': row.title, 'student_id': row.student_id,
               'student_no': row.student_no or row.username, 'student_name': row.real_name,
               'status': row.status, 'template_version_id': row.template_version_id,
               'source_offering_id': row.offering_id, 'can_confirm': row.can_confirm} for row in rows]

    tasks, task_totals = [], {}
    for kind, model in [('assignment', Assignment), ('exam', Exam)]:
        participant_query = (select(Submission.student_id).join(JudgeQuestion).where(JudgeQuestion.assignment_id == model.id)
            if kind == 'assignment' else select(ExamSubmission.student_id).where(ExamSubmission.exam_id == model.id))
        task_query = select(model.id, model.title).where(model.course_id == offering.course_id,
            model.offering_id.is_(None), exists(participant_query))
        task_totals[kind] = db.scalar(select(func.count()).select_from(task_query.subquery())) or 0
        # Page first, then count each participant once across questions and retries.
        page = task_query.order_by(model.id).offset(offset).limit(paging.page_size).subquery()
        student_id = Submission.student_id if kind == 'assignment' else ExamSubmission.student_id
        stats = select(page.c.id, page.c.title, func.count(func.distinct(student_id)),
                       func.count(func.distinct(roster.c.student_id))).select_from(page)
        if kind == 'assignment':
            stats = (stats.join(JudgeQuestion, JudgeQuestion.assignment_id == page.c.id)
                     .join(Submission, Submission.question_id == JudgeQuestion.id))
        else:
            stats = stats.join(ExamSubmission, ExamSubmission.exam_id == page.c.id)
        stats = (stats.outerjoin(roster, roster.c.student_id == student_id)
                 .group_by(page.c.id, page.c.title).order_by(page.c.id))
        for ident, title, participants, matched in db.execute(stats):
            tasks.append({'id': ident, 'kind': kind, 'title': title, 'participants': participants,
                          'unmatched': participants - matched, 'can_confirm': participants == matched})
    return {'items': result, 'total': count, 'page': paging.page, 'page_size': paging.page_size,
            'tasks': tasks, 'task_totals': task_totals}


@router.post('/offerings/{offering_id}/legacy-tasks/{kind}/{task_id}/assign')
def assign_legacy_task(offering_id: int, kind: Literal['assignment', 'exam'], task_id: int,
                       payload: Reason, db=Depends(get_db), user=Depends(require_roles('admin'))):
    from app.models import ExamSubmission, JudgeQuestion, Submission
    offering = scope.require_offering(db, offering_id, user, write=True)
    model = Assignment if kind == 'assignment' else Exam
    task = db.scalar(select(model).where(model.id == task_id).with_for_update().execution_options(populate_existing=True))
    if not task or task.offering_id is not None or task.course_id != offering.course_id:
        raise api_error(409, 'LEGACY_TASK_REQUIRED', '只能确认同课程未归属的历史任务')
    participant_query = (select(Submission.student_id).join(JudgeQuestion).where(JudgeQuestion.assignment_id == task.id)
        if kind == 'assignment' else select(ExamSubmission.student_id).where(ExamSubmission.exam_id == task.id))
    participants = set(db.scalars(participant_query))
    members = set(db.scalars(select(OfferingEnrollment.student_id).where(OfferingEnrollment.offering_id == offering_id)))
    if not participants or not participants <= members:
        raise api_error(409, 'HISTORY_SCOPE_AMBIGUOUS', '历史参与者未全部归属本班；请保留原记录并逐人核对，不能将跨班任务整体转入')
    task.offering_id = offering_id
    audit(db, user.id, 'task.scope.assign', kind, task_id, reason=payload.reason,
          changes={'offering_id': offering_id, 'participants': len(participants)})
    db.commit()
    return {'ok': True}


@router.post('/offerings/{offering_id}/records/{record_id}/transfer')
def transfer_record_grade(offering_id: int, record_id: int, payload: RecordTransfer,
                          db=Depends(get_db), user=Depends(require_roles('admin'))):
    from app.models import LabRecord, LabRun
    locked = scope.lock_offerings_sorted(
        db, [offering_id, payload.source_offering_id], user, write=True)
    target = locked[offering_id]
    source = locked[payload.source_offering_id]
    if target.id == source.id or (target.course_id, target.academic_term_id) != (source.course_id, source.academic_term_id):
        raise api_error(422, 'TRANSFER_CONTEXT_MISMATCH', '成绩转入须在同课程同学期不同班级内')
    record = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record_id).with_for_update().execution_options(populate_existing=True))
    if not record or record.offering_id != source.id:
        raise api_error(409, 'HISTORY_SCOPE_CHANGED', '历史成绩归属已改变，请刷新核对')
    if not db.scalar(select(OfferingEnrollment.id).where(OfferingEnrollment.offering_id == target.id,
            OfferingEnrollment.student_id == record.student_id, OfferingEnrollment.status == 'active')):
        raise api_error(422, 'STUDENT_NOT_IN_OFFERING', '学生需先办理转班')
    kind, entry_id = ('lesson', record.lesson_id) if record.lesson_id else ('module', record.module_id)
    deliveries = list(db.scalars(select(OfferingExperiment).where(OfferingExperiment.offering_id.in_([source.id, target.id]),
        OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id)
        .order_by(OfferingExperiment.id).with_for_update().execution_options(populate_existing=True)))
    delivery = next((row for row in deliveries if row.offering_id == target.id), None)
    if any(row.pending_assessment_id for row in deliveries) or db.scalar(select(LabRun.id).where(
            LabRun.record_id == record.id, LabRun.status.in_(['queued', 'running', 'recovering'])).limit(1)):
        raise api_error(409, 'GRADE_TRANSFER_BUSY', '实验正在运行或整批重评，请完成核对后再转入成绩')
    binding = db.scalar(select(LabRecord).where(LabRecord.record_id == record.id).with_for_update())
    if (not delivery or delivery.status != 'published' or delivery.pending_assessment_id
            or delivery.template_version_id != record.template_version_id
            or delivery.assessment_id != (binding.assessment_id if binding else None)):
        raise api_error(409, 'GRADE_VERSION_MISMATCH', '两班模板或评分版本不一致，请人工核对成绩；原成绩保持原归属')
    record.offering_id, record.scope_key = target.id, f'offering:{target.id}'
    audit(db, user.id, 'record.grade.transfer', 'experiment_record', record.id, reason=payload.reason,
        changes={'from': source.id, 'to': target.id})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'HISTORY_SCOPE_CONFLICT', '目标班级已有本实验记录，不能覆盖')
    return {'ok': True}


@router.get('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment')
def offering_assessment(offering_id: int, kind: Literal['lesson', 'module'], entry_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin'))):
    from app.models import LabAssessment
    from app.services.lab_assessment_service import assessment_read
    scope.require_offering(db, offering_id, user)
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id))
    if not delivery:
        raise api_error(409, 'EXPERIMENT_RELEASE_REQUIRED', '请先选择共享评测版本并发布本班实验')
    key = f'offering:{offering_id}:{kind}:{entry_id}'
    rows = list(db.scalars(select(LabAssessment).where(LabAssessment.entry_key == key).order_by(LabAssessment.version.desc())))
    draft = next((r for r in rows if r.status == 'draft'), None)
    published = next((r for r in rows if r.status == 'published'), None) or (db.get(LabAssessment, delivery.assessment_id) if delivery.assessment_id else None)
    result = {
        'draft': assessment_read(draft, teacher=True), 'published': assessment_read(published, teacher=True),
        'assessment_id': delivery.assessment_id, 'pending_assessment_id': delivery.pending_assessment_id,
    }
    if result['published'] and published.owner_id != user.id:
        result['published']['validation_run_id'] = None
    return result


from app.config import get_settings
from app.schemas.lab import LabAssessmentConfig


@router.post('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment/check-script')
def upload_offering_check_script(offering_id: int, kind: Literal['lesson', 'module'], entry_id: int,
        file: UploadFile = File(), db=Depends(get_db), user=Depends(require_roles('teacher', 'admin')),
        settings=Depends(get_settings)):
    from app.services.lab_check_script import MAX_CHECK_SCRIPT_BYTES, validate_check_script
    if not settings.lab_enabled:
        raise api_error(503, 'LAB_DISABLED', '实验训练与自动评测尚未启用')
    content = file.file.read(MAX_CHECK_SCRIPT_BYTES + 1)
    # Check current authorization after the bounded read, before returning text.
    # This class route grants no right to mutate the shared content owner's rule.
    scope.require_offering(db, offering_id, user, write=True)
    delivery = db.scalar(select(OfferingExperiment).where(
        OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind,
        OfferingExperiment.entry_id == entry_id).with_for_update().execution_options(populate_existing=True))
    if not delivery or delivery.status != 'published':
        raise api_error(409, 'EXPERIMENT_RELEASE_REQUIRED', '请先选择共享评测版本并发布本班实验')
    return {'script': validate_check_script(file.filename, content)}


def _lock_assessment_edit(db, offering_id, user):
    # SQLite ignores FOR UPDATE. Reserve the writer before reading a draft or
    # its class bindings, not after the publishing checks. A zero-row update
    # starts the write transaction without touching any row or timestamp.
    if db.get_bind().dialect.name == 'sqlite':
        from sqlalchemy import false, update
        db.execute(update(OfferingExperiment).where(false())
                   .values(updated_at=OfferingExperiment.updated_at)
                   .execution_options(synchronize_session=False))
    scope.require_offering(db, offering_id, user, write=True)


@router.put('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment')
def save_offering_assessment(offering_id: int, kind: Literal['lesson', 'module'], entry_id: int, payload: LabAssessmentConfig, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin')), settings=Depends(get_settings)):
    from app.models import LabAssessment, LabArtifact, LabDatasetVersion
    from app.services import lab_assessment_service as authoring
    _lock_assessment_edit(db, offering_id, user)
    current = offering_assessment(offering_id, kind, entry_id, db, user)
    key = f'offering:{offering_id}:{kind}:{entry_id}'
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id).with_for_update().execution_options(populate_existing=True))
    draft = db.scalar(select(LabAssessment).where(LabAssessment.entry_key == key, LabAssessment.status == 'draft').with_for_update().execution_options(populate_existing=True))
    original = db.get(LabAssessment, delivery.assessment_id) if delivery.assessment_id else None
    config = authoring.bind_benchmark_config(payload.model_dump(), settings)
    for name, model in [('dataset_id', LabDatasetVersion), ('reference_artifact_id', LabArtifact)]:
        ident = config.get(name)
        if ident:
            resource = db.get(model, ident)
            if not resource or (user.role != 'admin' and resource.owner_id != user.id and (not original or original.config.get(name) != ident)):
                raise api_error(403, 'LAB_RESOURCE_FORBIDDEN', '不能引用未获授权的实验资源')
    if not draft:
        version = (db.scalar(select(func.max(LabAssessment.version)).where(LabAssessment.entry_key == key)) or 0) + 1
        draft = LabAssessment(entry_key=key, owner_id=user.id, version=version, status='draft', template_version_id=delivery.template_version_id)
        db.add(draft)
    new_hash = authoring.digest({'config': config, 'template_version_id': draft.template_version_id})
    if draft.config_hash != new_hash:
        draft.validated_hash, draft.validation_run_id = None, None
    draft.config, draft.config_hash = config, new_hash
    if original and original.config_hash == new_hash and original.validated_hash == original.config_hash:
        draft.validated_hash = new_hash
    db.flush()
    authoring.validate_configuration(db, draft, settings)
    audit(db, user.id, 'offering.assessment.save', 'lab_assessment', draft.id, changes={'offering_id': offering_id, 'version': draft.version})
    db.commit()
    return authoring.assessment_read(draft, teacher=True)


@router.post('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment/baseline', status_code=202)
def offering_baseline(offering_id: int, kind: Literal['lesson', 'module'], entry_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin')), settings=Depends(get_settings)):
    from app.models import LabAssessment
    from app.services import lab_assessment_service as authoring
    def load_draft():
        scope.require_offering(db, offering_id, user, write=True)
        delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id).with_for_update().execution_options(populate_existing=True))
        if not delivery:
            raise api_error(404, 'EXPERIMENT_RELEASE_REQUIRED', '实验尚未向本班发布')
        draft = db.scalar(select(LabAssessment).where(LabAssessment.entry_key == f'offering:{offering_id}:{kind}:{entry_id}', LabAssessment.status == 'draft').with_for_update())
        if not draft:
            raise api_error(404, 'LAB_DRAFT_REQUIRED', '请先保存本班评分配置')
        return draft

    return authoring.request_baseline(db, load_draft, user, settings)


@router.post('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment/publish')
def publish_offering_assessment(offering_id: int, kind: Literal['lesson', 'module'], entry_id: int, db=Depends(get_db), user=Depends(require_roles('teacher', 'admin')), settings=Depends(get_settings)):
    from app.models import ExperimentSubmission, LabAssessment, LabSubmission
    from app.services import lab_assessment_service as authoring
    from app.services.lab_grading import current_class_bindings, lock_class_record_versions
    _lock_assessment_edit(db, offering_id, user)
    versions = lock_class_record_versions(db, offering_id, kind, entry_id)
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id).with_for_update().execution_options(populate_existing=True))
    if not delivery:
        raise api_error(404, 'EXPERIMENT_RELEASE_REQUIRED', '实验尚未向本班发布')
    draft = db.scalar(select(LabAssessment).where(LabAssessment.entry_key == f'offering:{offering_id}:{kind}:{entry_id}', LabAssessment.status == 'draft').with_for_update())
    if not draft:
        raise api_error(404, 'LAB_DRAFT_REQUIRED', '请先保存本班评分配置')
    authoring.validate_configuration(db, draft, settings, publishing=True)
    bindings = current_class_bindings(db, versions)
    if (draft.template_version_id != delivery.template_version_id
            or any(versions[b.record_id] != draft.template_version_id for b in bindings)):
        raise api_error(422, 'LAB_TEMPLATE_INCOMPATIBLE', '历史提交必须使用相同模板版本')
    # Opening a notebook creates a LabRecord but does not create a formal submission.
    # An empty regrade batch cannot be started; only real grading history requires one.
    has_history = bool(bindings) and db.scalar(select(ExperimentSubmission.id)
        .join(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .where(ExperimentSubmission.record_id.in_([b.record_id for b in bindings]))
        .limit(1).with_for_update()) is not None
    draft.status, draft.published_at = 'published', datetime.now(timezone.utc)
    if has_history:
        delivery.pending_assessment_id = draft.id
    else:
        for binding in bindings:
            binding.assessment_id = draft.id
        delivery.assessment_id, delivery.pending_assessment_id = draft.id, None
    audit(db, user.id, 'offering.assessment.publish', 'lab_assessment', draft.id, changes={'offering_id': offering_id})
    db.commit()
    return authoring.assessment_read(draft, teacher=True)


from app.schemas.lab import LabRegradeRequest


@router.post('/offerings/{offering_id}/experiments/{kind}/{entry_id}/assessment/regrade', status_code=202)
def regrade_offering(
    offering_id: int, kind: Literal['lesson', 'module'], entry_id: int, payload: LabRegradeRequest,
    db=Depends(get_db), user=Depends(require_roles('teacher', 'admin')),
    expected_assessment_id: PositiveInt | None = None,
):
    from app.models import LabAssessment, LabRecord, LabSubmission, LabRegradeBatch, ExperimentSubmission
    from app.services import lab_submission_service as submissions
    from app.services.lab_grading import lock_lab_records
    _lock_assessment_edit(db, offering_id, user)
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id, OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == entry_id))
    if expected_assessment_id is not None and (
        delivery is None or delivery.pending_assessment_id != expected_assessment_id
    ):
        raise api_error(409, 'LAB_TARGET_CHANGED', '目标评分版本已变化，请刷新后重试')
    target = db.get(LabAssessment, delivery.pending_assessment_id) if delivery and delivery.pending_assessment_id else None
    if not target or target.status != 'published':
        raise api_error(409, 'LAB_TARGET_REQUIRED', '请先发布新的本班评分版本')
    records = list(db.scalars(select(ExperimentRecord).join(LabRecord, LabRecord.record_id == ExperimentRecord.id).where(ExperimentRecord.offering_id == offering_id,
        (ExperimentRecord.lesson_id == entry_id) if kind == 'lesson' else (ExperimentRecord.module_id == entry_id)).order_by(ExperimentRecord.id)))
    # Global order: ExperimentRecord -> delivery -> LabRecord -> submissions.
    for record_id in sorted({r.id for r in records}):
        db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record_id)
                  .with_for_update().execution_options(populate_existing=True))
    delivery = db.scalar(select(OfferingExperiment).where(OfferingExperiment.id == delivery.id).with_for_update().execution_options(populate_existing=True))
    if delivery is None or delivery.pending_assessment_id != target.id:
        raise api_error(409, 'LAB_TARGET_CHANGED', '目标评分版本已变化，请刷新后重试')
    if any(r.template_version_id != target.template_version_id for r in records):
        raise api_error(422, 'LAB_TEMPLATE_INCOMPATIBLE', '历史提交必须使用相同模板版本')
    lock_lab_records(db, [r.id for r in records])
    attempts = list(db.scalars(select(ExperimentSubmission).join(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id).where(ExperimentSubmission.record_id.in_([r.id for r in records])).order_by(ExperimentSubmission.id).with_for_update()))
    if not attempts or set(payload.submission_ids) != {s.id for s in attempts}:
        raise api_error(422, 'LAB_FULL_HISTORY_REQUIRED', '必须包含本班该实验的全部正式提交')
    batch = LabRegradeBatch(offering_id=offering_id, assessment_id=target.id, owner_id=user.id,
                            reason=payload.reason, submission_ids=sorted(payload.submission_ids))
    db.add(batch)
    db.flush()
    # The offering write lock serializes admissions, but authentication may
    # already have established an old InnoDB snapshot. Check earlier batches
    # with a current read after reserving this ID, not a lock on an empty
    # range before insertion. A conflict rolls back the reservation, too.
    active = db.scalar(select(LabRegradeBatch.id).where(
        LabRegradeBatch.offering_id == offering_id, LabRegradeBatch.id < batch.id,
        LabRegradeBatch.status == 'running').limit(1).with_for_update())
    if active is not None:
        raise api_error(409, 'LAB_REGRADE_RUNNING', '本班已有重评正在执行')
    for attempt in attempts:
        submissions.enqueue_regrade(db, attempt, user, reason=payload.reason, assessment=target, batch_id=batch.id)
    audit(db, user.id, 'offering.assessment.regrade', 'course_offering', offering_id, reason=payload.reason, changes={'batch_id': batch.id, 'assessment_id': target.id})
    db.commit()
    return {'id': batch.id, 'status': batch.status, 'submission_ids': batch.submission_ids}
