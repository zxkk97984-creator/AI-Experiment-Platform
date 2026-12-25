"""Common authorization predicates for content and immutable teaching context."""
from sqlalchemy import exists, or_, select

from app.errors import api_error
from app.models import AcademicTerm, Course, CourseEnrollment, TeachingClass, User
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.time_utils import utc_now, as_utc


def offering_read_only(offering, term, klass=None):
    """Single read-only contract for offerings, terms and (optional) classes."""
    if offering is None or offering.status != 'active':
        return True
    if term is None or term.status == 'closed':
        return True
    if klass is not None and (klass.status == 'archived'
                              or klass.academic_term_id != offering.academic_term_id):
        return True
    return False


def lock_offering_context(db, offering, *, share):
    """Lock term -> class -> course after the actor/offering rows.

    ``share`` is used by student writes so concurrent submissions in one class
    do not serialize on the administrative context rows.
    """
    term = db.scalar(select(AcademicTerm).where(AcademicTerm.id == offering.academic_term_id)
                     .with_for_update(read=share).execution_options(populate_existing=True))
    klass = None
    if offering.teaching_class_id:
        klass = db.scalar(select(TeachingClass).where(TeachingClass.id == offering.teaching_class_id)
                          .with_for_update(read=share).execution_options(populate_existing=True))
    course = db.scalar(select(Course).where(Course.id == offering.course_id)
                       .with_for_update(read=share).execution_options(populate_existing=True))
    return term, klass, course


def lock_offerings_sorted(db, ids, user, *, write=True):
    """Lock multiple offerings in ascending ID order to avoid ABBA deadlocks."""
    locked = {}
    for ident in sorted({int(item) for item in ids if item is not None}):
        locked[ident] = require_offering(db, ident, user, write=write)
    return locked


def teacher_offering_ids(db, user_id, course_id=None):
    query = select(CourseOffering.id).where(CourseOffering.teacher_id == user_id,
                                           CourseOffering.status.in_(['active', 'archived']))
    if course_id is not None:
        query = query.where(CourseOffering.course_id == course_id)
    return list(db.scalars(query))


def course_offering_summaries(db, course_ids, user, *, student_current_only=True):
    """Return only the course teaching instances the caller may navigate to."""
    course_ids = sorted({int(ident) for ident in course_ids if ident is not None})
    if not course_ids:
        return {}
    query = (select(CourseOffering, AcademicTerm, TeachingClass)
             .join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
             .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
             .where(CourseOffering.course_id.in_(course_ids)))
    if user.role == 'student':
        query = query.join(OfferingEnrollment, OfferingEnrollment.offering_id == CourseOffering.id).where(
            OfferingEnrollment.student_id == user.id,
            OfferingEnrollment.status == 'active',
            CourseOffering.status == 'active')
        if student_current_only:
            query = query.where(AcademicTerm.status != 'closed')
    elif user.role == 'teacher':
        query = (query.join(Course, Course.id == CourseOffering.course_id)
                 .where(or_(CourseOffering.teacher_id == user.id, Course.teacher_id == user.id),
                        CourseOffering.status.in_(['active', 'archived'])))
    elif user.role != 'admin':
        return {}
    rows = db.execute(query.order_by(CourseOffering.id)).all()
    if user.role == 'student':
        rows = list({row[0].id: row for row in rows}.values())
    teacher_ids = {row[0].teacher_id for row in rows if row[0].teacher_id}
    teachers = ({teacher.id: teacher.real_name for teacher in db.scalars(
        select(User).where(User.id.in_(teacher_ids)))} if teacher_ids else {})
    result = {ident: [] for ident in course_ids}
    for offering, term, legacy_class in rows:
        class_name = offering.name or (legacy_class.name if legacy_class else '课程教学班')
        result[offering.course_id].append({
            'id': offering.id,
            'course_id': offering.course_id,
            'code': offering.code,
            'name': class_name,
            'class_name': class_name,
            'academic_term_id': offering.academic_term_id,
            'term_name': term.name,
            'term_status': term.status,
            'teacher_id': offering.teacher_id,
            'teacher_name': teachers.get(offering.teacher_id),
            'status': offering.status,
            'read_only': offering_read_only(offering, term, legacy_class),
        })
    return result


def student_offering_ids(db, user_id, course_id=None, *, current_only=False):
    query = select(CourseOffering.id).join(OfferingEnrollment).join(Course, Course.id == CourseOffering.course_id).where(
        Course.status == "published",
        OfferingEnrollment.student_id == user_id, OfferingEnrollment.status == 'active',
        CourseOffering.status == 'active')
    if current_only:
        query = query.join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id).where(
            AcademicTerm.status != 'closed'
        )
    if course_id is not None:
        query = query.where(CourseOffering.course_id == course_id)
    return list(db.scalars(query))


def content_course_ids(db, user):
    if user.role == 'admin':
        return list(db.scalars(select(Course.id)))
    offerings = teacher_offering_ids(db, user.id) if user.role == 'teacher' else student_offering_ids(db, user.id)
    ids = set(db.scalars(select(CourseOffering.course_id).where(CourseOffering.id.in_(offerings))))
    if user.role == 'teacher':
        ids.update(db.scalars(select(Course.id).where(Course.teacher_id == user.id)))
    return list(ids)


def can_edit_course_content(db, course, user):
    return user.role == 'admin' or (user.role == 'teacher' and course.teacher_id == user.id)


def can_read_course_content(db, course, user):
    if user.role == 'admin' or can_edit_course_content(db, course, user):
        return True
    if user.role == 'teacher':
        return bool(teacher_offering_ids(db, user.id, course.id))
    return (user.role == 'student' and course.status == 'published'
            and bool(student_offering_ids(db, user.id, course.id)))


def require_offering(db, ident, user, write=False):
    if write:
        from app.services.teaching_query_policy import lock_current_actor
        user = lock_current_actor(db, user)
        # 学生之间只读校验用共享锁：多个学生可同时提交，管理员/教师的
        # 课程、学期变更仍会被阻塞。X 锁会让他们在同一门课上串行。
        share = user.role == 'student'
        offering = db.scalar(select(CourseOffering).where(CourseOffering.id == ident)
                             .with_for_update(read=share).execution_options(populate_existing=True))
    else:
        offering = db.get(CourseOffering, ident)
    if not offering:
        raise api_error(404, 'OFFERING_NOT_FOUND', '授课实例不存在')
    term = klass = course = None
    if write:
        # FOR UPDATE/FOR SHARE is an InnoDB current read, even when authentication
        # or a previous page preview has already established a RR snapshot.
        term, klass, course = lock_offering_context(db, offering, share=share)
    allowed = user.role == 'admin'
    if user.role == 'teacher':
        allowed = offering.teacher_id == user.id and offering.status in ('active', 'archived')
    elif user.role == 'student':
        if course is None:
            course = db.get(Course, offering.course_id)
        query = select(OfferingEnrollment).where(OfferingEnrollment.offering_id == ident, OfferingEnrollment.student_id == user.id)
        membership = db.scalar(query.with_for_update(read=True).execution_options(populate_existing=True) if write else query)
        allowed = bool(
            membership
            and membership.status == 'active'
            and offering.status in ('active', 'archived')
            and course
            and course.status == 'published'
        )
    if not allowed:
        raise api_error(403, 'FORBIDDEN', '无权访问该班级的教学数据')
    if write and offering_read_only(offering, term, klass):
        if term is not None and term.status == 'closed':
            raise api_error(409, 'OFFERING_READ_ONLY', '所属学期已关闭，当前教学班只读')
        if offering.status == 'pending_assignment':
            raise api_error(409, 'OFFERING_READ_ONLY', '教学班尚待确认激活，当前不可修改名单或任务')
        raise api_error(409, 'OFFERING_READ_ONLY', '授课实例、班级或学期已归档，当前只读')
    return offering


def require_no_started_exams(db, *, term_id=None, class_id=None, offering_id=None):
    """Check closure using a current read of started submissions only.

    Joining ``course_offerings`` with ``FOR UPDATE`` would lock rows in a
    different order from the teaching write path (offering -> term). The
    close/archive operations are low-frequency, so they lock every started
    submission in ID order and then map exam -> offering with ordinary reads.
    """
    from app.models import Exam, ExamSubmission

    if sum(value is not None for value in (term_id, class_id, offering_id)) != 1:
        raise ValueError('Exactly one teaching context is required')
    pending = db.execute(select(ExamSubmission.id, ExamSubmission.exam_id)
                         .where(ExamSubmission.status == 'started')
                         .order_by(ExamSubmission.id)
                         .with_for_update()).all()
    if not pending:
        return
    exam_ids = {exam_id for _, exam_id in pending}
    contexts = db.execute(select(Exam.id, CourseOffering.academic_term_id,
                                 CourseOffering.teaching_class_id,
                                 CourseOffering.id.label('exam_offering_id'))
                          .select_from(Exam)
                          .join(CourseOffering, CourseOffering.id == Exam.offering_id)
                          .where(Exam.id.in_(exam_ids))).all()
    if term_id is not None:
        blocked = any(row.academic_term_id == term_id for row in contexts)
    elif class_id is not None:
        blocked = any(row.teaching_class_id == class_id for row in contexts)
    else:
        blocked = any(row.exam_offering_id == offering_id for row in contexts)
    if blocked:
        raise api_error(409, 'EXAMS_IN_PROGRESS', '仍有考试未收卷，请先完成收卷后再关闭或归档')


def require_student_task_write(db, task, student, *, share_task=False):
    """Refresh teaching authority before the task row on student writes.

    An unlimited submission inserts its own row and only reads the assignment.
    Its shared current read still excludes edits to publication and scope.
    Exams and read-modify-write operations keep the exclusive guard by default.
    """
    from app.services.teaching_query_policy import lock_current_actor

    student = lock_current_actor(db, student)
    if student.role != 'student':
        raise api_error(403, 'FORBIDDEN', '仅学生可以提交教学任务')
    model = type(task)
    scope = db.execute(select(model.offering_id).where(model.id == task.id)).one_or_none()
    if scope is None:
        raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
    offering_id = scope.offering_id
    if offering_id is None:
        raise api_error(403, 'TASK_SCOPE_REQUIRED', '历史任务尚未确认授课归属')
    require_offering(db, offering_id, student, write=True)
    current = db.scalar(select(model).where(model.id == task.id).with_for_update(read=share_task)
                        .execution_options(populate_existing=True))
    if not current:
        raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
    if current.offering_id != offering_id:
        raise api_error(409, 'TASK_SCOPE_CHANGED', '教学任务归属已变化，请刷新后重试')
    if current.status != 'published':
        raise api_error(403, f'{model.__name__.upper()}_NOT_AVAILABLE', '教学任务未发布')
    return current


def record_teaching_access(db, record, user, write=False):
    if write:
        from app.models import ExperimentRecord
        from app.services.teaching_query_policy import lock_current_actor
        user = lock_current_actor(db, user)
        # Context can be explicitly reassigned by an administrator. Refresh
        # the record under the same policy lock before checking that context.
        offering_id = db.scalar(select(ExperimentRecord.offering_id).where(ExperimentRecord.id == record.id))
        exists_query = select(ExperimentRecord.id).where(ExperimentRecord.id == record.id)
        if db.scalar(exists_query) is None:
            raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
        if offering_id is not None:
            require_offering(db, offering_id, user, write=True)
        current = db.scalar(select(ExperimentRecord).where(ExperimentRecord.id == record.id)
                            .with_for_update().execution_options(populate_existing=True))
        if not current:
            raise api_error(404, 'RECORD_NOT_FOUND', '实验记录不存在')
        if current.offering_id != offering_id:
            raise api_error(409, 'RECORD_SCOPE_CHANGED', '实验记录归属已变化，请刷新后重试')
        record = current
    if record.offering_id:
        require_offering(db, record.offering_id, user, write=write)
        if user.role == 'student' and record.student_id != user.id:
            raise api_error(403, 'FORBIDDEN', '只能访问自己的记录')
    elif user.role != 'admin' and not (user.role == 'student' and record.student_id == user.id and not write):
        raise api_error(403, 'LEGACY_SCOPE_UNASSIGNED', '历史记录尚未由管理员确认班级归属')
    return record


def scoped_student_ids(db, user):
    if user.role == 'admin':
        return select(User.id).where(User.role == 'student')
    ids = teacher_offering_ids(db, user.id) if user.role == 'teacher' else []
    return select(OfferingEnrollment.student_id).where(OfferingEnrollment.offering_id.in_(ids),
                                                       OfferingEnrollment.status == 'active')


def teacher_course_condition(user_id):
    return Course.id.in_(select(CourseOffering.course_id).where(CourseOffering.teacher_id == user_id,
                                                               CourseOffering.status.in_(['active', 'archived'])))


def teacher_record_condition(user_id):
    from app.models import ExperimentRecord
    return ExperimentRecord.offering_id.in_(select(CourseOffering.id).where(
        CourseOffering.teacher_id == user_id, CourseOffering.status.in_(['active', 'archived'])))


def teacher_task_condition(model, user_id):
    return model.offering_id.in_(select(CourseOffering.id).where(
        CourseOffering.teacher_id == user_id, CourseOffering.status.in_(['active', 'archived'])))


def require_task_manager(db, task, user, write=False):
    if write:
        from app.services.teaching_query_policy import lock_current_actor
        user = lock_current_actor(db, user)
        if user.role not in ("teacher", "admin"):
            raise api_error(403, "FORBIDDEN", "仅授课教师或管理员可管理教学任务")
        model = type(task)
        offering_id = db.scalar(select(model.offering_id).where(model.id == task.id))
        course_id = db.scalar(select(model.course_id).where(model.id == task.id))
        if course_id is None:
            raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
        if offering_id is not None:
            offering = require_offering(db, offering_id, user, write=True)
            task = db.scalar(select(model).where(model.id == task.id).with_for_update()
                             .execution_options(populate_existing=True))
            if not task:
                raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
            if task.offering_id != offering_id:
                raise api_error(409, 'TASK_SCOPE_CHANGED', '教学任务归属已变化，请刷新后重试')
            return offering
        course = db.scalar(select(Course).where(Course.id == course_id).with_for_update()
                           .execution_options(populate_existing=True))
        task = db.scalar(select(model).where(model.id == task.id).with_for_update()
                         .execution_options(populate_existing=True))
        if not task:
            raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
        if task.offering_id is not None:
            raise api_error(409, 'TASK_SCOPE_CHANGED', '教学任务归属已变化，请刷新后重试')
        if user.role == 'admin' or (course and user.role == 'teacher' and course.teacher_id == user.id):
            return None
        raise api_error(403, 'TASK_SCOPE_REQUIRED', '教学任务需绑定管理员分配的授课实例')
    if user.role not in ("teacher", "admin"):
        raise api_error(403, "FORBIDDEN", "仅授课教师或管理员可管理教学任务")
    if task.offering_id:
        return require_offering(db, task.offering_id, user, write=False)
    course = db.get(Course, task.course_id)
    if user.role == 'admin' or (user.role == 'teacher' and course and course.teacher_id == user.id):
        return None
    raise api_error(403, 'TASK_SCOPE_REQUIRED', '教学任务需绑定管理员分配的授课实例')


def offering_student_predicate(offering_id, student_id):
    return exists(select(OfferingEnrollment.id).where(OfferingEnrollment.offering_id == offering_id,
        OfferingEnrollment.student_id == student_id, OfferingEnrollment.status == 'active'))


def enroll_student(db, offering, student_id, origin="class"):
    # A shared current read is compatible with student activity and protects
    # the eligibility check against concurrent role/status changes. Reading
    # columns also avoids reusing a previously cached User from the preview.
    identity = db.execute(select(User.role, User.status).where(User.id == student_id)
                          .with_for_update(read=True)).one_or_none()
    if identity != ('student', 'active'):
        raise api_error(422, 'INVALID_STUDENT', '学生不存在或不可用')
    from app.services.teaching_query_policy import roster_projection_write
    with roster_projection_write(db):
        projection = db.scalar(select(CourseEnrollment).where(CourseEnrollment.course_id == offering.course_id,
            CourseEnrollment.student_id == student_id).with_for_update().execution_options(populate_existing=True))
        existing = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering.id,
            OfferingEnrollment.student_id == student_id).with_for_update().execution_options(populate_existing=True))
        if origin == 'class' and ((existing and existing.origin == 'manual' and existing.status != 'active') or (projection and projection.origin == 'manual' and projection.status == 'dropped')):
            return existing
        key = f'{offering.course_id}:{offering.academic_term_id}:{student_id}'
        other = db.scalar(select(OfferingEnrollment).where(OfferingEnrollment.active_scope_key == key)
                          .with_for_update().execution_options(populate_existing=True))
        if other and other.offering_id != offering.id:
            raise api_error(409, 'STUDENT_OFFERING_CONFLICT', '该学生在同一课程学期已有成绩归属班，请先办理转班')
        row = existing
        if not row:
            row = OfferingEnrollment(offering_id=offering.id, student_id=student_id)
            db.add(row)
        row.status, row.active_scope_key = 'active', key
        if origin == 'manual' or not row.origin:
            row.origin = origin
        if not projection:
            db.add(CourseEnrollment(course_id=offering.course_id, student_id=student_id, status='enrolled', origin=origin))
        else:
            projection.status = 'enrolled'
            if origin == 'manual':
                projection.origin = 'manual'
        return row


def resolve_student_offering(db, course_id, user, offering_id=None, *, write=True):
    all_ids = student_offering_ids(db, user.id, course_id)
    if offering_id is not None:
        if offering_id not in all_ids:
            raise api_error(403, 'FORBIDDEN', '未加入该授课班级')
        return require_offering(db, offering_id, user, write=write)
    # F07：未显式指定教学班时优先在未关闭学期的当前教学班中解析，避免跨学期重修报 OFFERING_REQUIRED。
    current_ids = student_offering_ids(db, user.id, course_id, current_only=True)
    candidates = current_ids or all_ids
    if len(candidates) != 1:
        raise api_error(409, 'OFFERING_REQUIRED', '请选择已获授权的授课实例')
    return require_offering(db, candidates[0], user, write=write)


def submission_deadline(db, record, delivery):
    from app.models import Lesson, ExperimentModule
    if delivery and delivery.deadline:
        return as_utc(delivery.deadline), 'offering'
    entry = db.get(Lesson, record.lesson_id) if record.lesson_id else db.get(ExperimentModule, record.module_id)
    return (as_utc(entry.due_at), 'shared') if entry and entry.due_at else (None, None)


def check_submission_deadline(db, record, delivery):
    deadline, _ = submission_deadline(db, record, delivery)
    if deadline and utc_now() >= deadline:
        raise api_error(403, 'LAB_DEADLINE_PASSED', '实验提交已截止')


def experiment_window_info(delivery=None, *, opens_at=None, deadline=None, now=None):
    """Unified open-window calculation shared between catalog list and entry guards."""
    current = as_utc(now) if now is not None else utc_now()
    raw_open = opens_at if opens_at is not None else (delivery.opens_at if delivery else None)
    raw_deadline = deadline if deadline is not None else (delivery.deadline if delivery else None)
    open_utc = as_utc(raw_open) if raw_open else None
    deadline_utc = as_utc(raw_deadline) if raw_deadline else None
    if open_utc and current < open_utc:
        window_status = 'not_open'
    elif deadline_utc and current >= deadline_utc:
        window_status = 'ended'
    else:
        window_status = 'open'
    return {
        'opens_at': open_utc,
        'deadline': deadline_utc,
        'window_status': window_status,
        'is_open': window_status == 'open',
    }


def require_delivery(db, offering_id, kind, ident, user, write=True, lock=False):
    from app.models.teaching import OfferingExperiment
    offering = require_offering(db, offering_id, user, write=write)
    query = select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id,
        OfferingExperiment.entry_kind == kind, OfferingExperiment.entry_id == ident)
    if lock or write:
        # 学生提交共享同一行的只读校验锁，避免同班学生互相串行；
        # 教师/管理员的发布与切换仍取排他锁。
        query = query.with_for_update(read=user.role == 'student').execution_options(populate_existing=True)
    row = db.scalar(query)
    if not row or row.status != 'published':
        raise api_error(403, 'EXPERIMENT_NOT_RELEASED', '该实验尚未向本班发布')
    window = experiment_window_info(row, now=utc_now())
    if write and not window['is_open']:
        fields = {
            'window_status': window['window_status'],
            'opens_at': window['opens_at'].isoformat() if window['opens_at'] else None,
            'deadline': window['deadline'].isoformat() if window['deadline'] else None,
        }
        message = '实验尚未到达开放时间' if window['window_status'] == 'not_open' else '实验已过开放截止时间'
        raise api_error(409, 'EXPERIMENT_OUTSIDE_WINDOW', message, fields=fields)
    return offering, row


def task_content_manager(db, task, user, *, write: bool | None = None):
    writing = (db.info.get("teaching_request_method") not in ("GET", "HEAD")) if write is None else write
    if writing:
        from app.services.teaching_query_policy import lock_current_actor
        user = lock_current_actor(db, user)
        if user.role not in ("teacher", "admin"):
            raise api_error(403, "FORBIDDEN", "仅授课教师或管理员可管理教学任务")
        model = type(task)
        offering_id = db.scalar(select(model.offering_id).where(model.id == task.id))
        course_id = db.scalar(select(model.course_id).where(model.id == task.id))
        if course_id is None:
            raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
        if offering_id is not None:
            require_offering(db, offering_id, user, write=True)
            task = db.scalar(select(model).where(model.id == task.id).with_for_update()
                             .execution_options(populate_existing=True))
            if not task:
                raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
            if task.offering_id != offering_id:
                raise api_error(409, 'TASK_SCOPE_CHANGED', '教学任务归属已变化，请刷新后重试')
            return
        course = db.scalar(select(Course).where(Course.id == course_id).with_for_update()
                           .execution_options(populate_existing=True))
        task = db.scalar(select(model).where(model.id == task.id).with_for_update()
                         .execution_options(populate_existing=True))
        if not task:
            raise api_error(404, 'TASK_NOT_FOUND', '教学任务不存在或无权访问')
        if task.offering_id is not None:
            raise api_error(409, 'TASK_SCOPE_CHANGED', '教学任务归属已变化，请刷新后重试')
        if not course or not can_edit_course_content(db, course, user):
            raise api_error(403, 'FORBIDDEN', '无权修改共享任务模板')
        return
    if user.role not in ("teacher", "admin"):
        raise api_error(403, "FORBIDDEN", "仅授课教师或管理员可管理教学任务")
    if task.offering_id:
        require_offering(db, task.offering_id, user, write=False)
    else:
        course = db.get(Course, task.course_id)
        if not course or not can_edit_course_content(db, course, user):
            raise api_error(403, 'FORBIDDEN', '无权修改共享任务模板')


def require_submission_context(db, task, user, write=False):
    if task.offering_id is None and user.role != 'admin':
        raise api_error(403, 'TASK_SCOPE_REQUIRED', '历史任务尚未确认授课归属')
    return require_task_manager(db, task, user, write=write)


def require_no_started_student_exams(db, offering_id, student_id):
    from app.models import Exam, ExamSubmission
    pending = db.scalar(select(ExamSubmission.id).join(Exam).where(
        Exam.offering_id == offering_id, ExamSubmission.student_id == student_id,
        ExamSubmission.status == 'started').limit(1).with_for_update())
    if pending is not None:
        raise api_error(409, 'EXAMS_IN_PROGRESS', '学生在原课程教学班仍有考试未收卷，请先完成收卷')
