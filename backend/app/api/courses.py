from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.dependencies import PaginationParams, get_current_user, get_db, pagination, require_roles
from app.errors import api_error
from app.services.course_access_service import active_course_roster_predicate, student_visible_course_predicate
from app.services.course_cover_service import cover_media_url
from app.models import (
    AcademicTerm, Chapter, Course, CourseEnrollment, CourseTeachingClass,
    CourseWhitelistStudent, Lesson, NotebookTemplate,
    TeachingClassStudent, User,
)
from app.schemas import (
    ChapterCreate,
    ChapterRead,
    ChapterUpdate,
    CourseCreate,
    CourseListRead,
    CourseListSummary,
    CourseRead,
    CourseStudentCreate,
    CourseStudentImportResult,
    CourseStudentRead,
    CourseUpdate,
    CourseWhitelistCreate,
    CourseWhitelistEntryRead,
    CourseWhitelistListRead,
    EnrollmentRead,
    LessonCreate,
    LessonRead,
    LessonUpdate,
    PaginatedResponse,
    TeachingClassSummary,
)
from app.services.offering_service import course_offering_summaries
from app.schemas.course_context import CourseContextRead, CourseListContextRead
from app.services.storage_object_binding_service import retire_bound_object
from app.storage import StorageArea, StorageService

from app.models.teaching import CourseOffering, OfferingEnrollment

router = APIRouter(tags=["courses"])


def require_course(course_id: int, db: Session) -> Course:
    course = db.get(Course, course_id)
    if not course:
        raise api_error(404, "COURSE_NOT_FOUND", "课程不存在")
    return course


def require_chapter(chapter_id: int, db: Session) -> Chapter:
    chapter = db.get(Chapter, chapter_id)
    if not chapter:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    return chapter


def lock_course_for_write(course_id: int, db: Session, user: User) -> Course:
    """Refresh actor authority, then lock the course row before mutating it."""
    from app.services.teaching_query_policy import lock_current_actor

    lock_current_actor(db, user)
    course = db.scalar(select(Course).where(Course.id == course_id)
                       .with_for_update().execution_options(populate_existing=True))
    if not course:
        raise api_error(404, "COURSE_NOT_FOUND", "课程不存在")
    return course


def ensure_course_manager(course: Course, user: User):
    if user.role == "admin":
        return
    if user.role == "teacher" and course.teacher_id == user.id:
        return
    raise api_error(403, "FORBIDDEN", "没有权限管理该课程")


def is_student_whitelisted(course_id: int, student_id: int, db: Session) -> bool:
    """学生是否在课程白名单中"""
    return bool(
        db.scalar(
            select(CourseWhitelistStudent.id).where(
                CourseWhitelistStudent.course_id == course_id,
                CourseWhitelistStudent.student_id == student_id,
            )
        )
    )


def can_view_course(course: Course, user: User, db: Session) -> bool:
    from app.services.offering_service import can_read_course_content
    return can_read_course_content(db, course, user)


def can_access_course_content(course: Course, user: User, db: Session) -> bool:
    return can_view_course(course, user, db)


def _class_summaries(course: Course, class_counts: dict[int, int] | None = None) -> list[TeachingClassSummary]:
    class_counts = class_counts or {}
    return [TeachingClassSummary(
        id=link.teaching_class.id,
        academic_term_id=link.teaching_class.academic_term_id,
        code=link.teaching_class.code,
        name=link.teaching_class.name,
        status=link.teaching_class.status,
        student_count=class_counts.get(link.teaching_class.id, 0),
    ) for link in course.teaching_class_links]


def serialize_course(course: Course, is_enrolled: bool = False, can_enroll: bool = False,
                     enrollment_origin: str | None = None, counts: dict | None = None,
                     class_counts: dict[int, int] | None = None,
                     course_offerings: list[dict] | None = None,
                     settings: Settings | None = None) -> CourseRead:
    """构造带学生选课状态的 CourseRead 响应"""
    data = CourseRead.model_validate(course).model_dump()
    data["is_enrolled"] = is_enrolled
    data["can_enroll"] = can_enroll
    data["enrollment_origin"] = enrollment_origin
    data["teaching_classes"] = _class_summaries(course, class_counts)
    data["course_offerings"] = course_offerings or []
    data["cover_url"] = cover_media_url(course, settings or get_settings())
    if counts:
        data.update(counts)
    return CourseRead.model_validate(data)


def _course_lesson_counts(db: Session, course_ids: list[int], user: User) -> dict[int, int]:
    """Match the chapter directory: unpublished lessons count only for staff."""
    query = (
        select(Chapter.course_id, func.count(Lesson.id))
        .join(Lesson, Lesson.chapter_id == Chapter.id)
        .where(Chapter.course_id.in_(course_ids))
        .group_by(Chapter.course_id)
    )
    if user.role == "student":
        query = query.where(Lesson.status == "published")
    return dict(db.execute(query).all())


@router.get("/courses", response_model=CourseListContextRead)
def list_courses(
    pagination: PaginationParams = Depends(pagination),
    q: str | None = None,
    status_filter: str | None = None,
    academic_term_id: int | None = None,
    sort_by: str = "updated",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    page_size = max(1, min(page_size, 100))
    query = select(Course).options(
        selectinload(Course.academic_term),
        selectinload(Course.teaching_class_links).selectinload(CourseTeachingClass.teaching_class),
    )
    count_query = select(func.count()).select_from(Course)
    access_filters = []
    if current_user.role == "student":
        access_filters.append(student_visible_course_predicate(current_user.id))
    elif current_user.role == "teacher":
        access_filters.append(or_(Course.teacher_id == current_user.id, Course.id.in_(select(CourseOffering.course_id).where(CourseOffering.teacher_id == current_user.id, CourseOffering.status.in_(["active", "archived"])))))
    elif current_user.role not in ("admin",):
        access_filters.append(Course.id == -1)
    query = query.where(*access_filters)
    count_query = count_query.where(*access_filters)
    if q:
        like = f"%{q}%"
        query = query.where(or_(Course.title.ilike(like), Course.code.ilike(like), Course.description.ilike(like)))
        count_query = count_query.where(or_(Course.title.ilike(like), Course.code.ilike(like), Course.description.ilike(like)))
    if status_filter:
        query = query.where(Course.status == status_filter)
        count_query = count_query.where(Course.status == status_filter)
    if academic_term_id is not None:
        query = query.where(Course.academic_term_id == academic_term_id)
        count_query = count_query.where(Course.academic_term_id == academic_term_id)
    total = db.scalar(count_query) or 0
    order = Course.title.asc() if sort_by == "title" else Course.updated_at.desc()
    courses = db.scalars(query.order_by(order, Course.id).offset((page - 1) * page_size).limit(page_size)).all()
    course_ids = [course.id for course in courses]
    offering_map = course_offering_summaries(db, course_ids, current_user)
    chapter_counts, lesson_counts, student_counts = {}, {}, {}
    if course_ids:
        chapter_counts = dict(db.execute(select(Chapter.course_id, func.count(Chapter.id)).where(Chapter.course_id.in_(course_ids)).group_by(Chapter.course_id)).all())
        lesson_counts = _course_lesson_counts(db, course_ids, current_user)
        student_counts = dict(db.execute(
            select(CourseOffering.course_id, func.count(func.distinct(OfferingEnrollment.student_id)))
            .join(OfferingEnrollment, OfferingEnrollment.offering_id == CourseOffering.id)
            .where(CourseOffering.course_id.in_(course_ids), active_course_roster_predicate(current_user))
            .group_by(CourseOffering.course_id)).all())
    class_ids = [link.teaching_class_id for course in courses for link in course.teaching_class_links]
    class_counts = dict(db.execute(select(TeachingClassStudent.teaching_class_id, func.count(func.distinct(TeachingClassStudent.student_id))).where(
        TeachingClassStudent.teaching_class_id.in_(class_ids), TeachingClassStudent.status == "active"
    ).group_by(TeachingClassStudent.teaching_class_id)).all()) if class_ids else {}
    teacher_ids = {course.teacher_id for course in courses if course.teacher_id}
    teacher_names = (
        dict(db.execute(select(User.id, User.real_name).where(User.id.in_(teacher_ids))).all())
        if teacher_ids else {}
    )
    source_items = [
        (course, is_enrolled, can_enroll, origin, serialize_course(course, is_enrolled, can_enroll, origin, {
            "chapter_count": chapter_counts.get(course.id, 0),
            "lesson_count": lesson_counts.get(course.id, 0),
            "student_count": student_counts.get(course.id, 0),
        }, class_counts, offering_map.get(course.id, []), settings=settings))
        for course, is_enrolled, can_enroll, origin in _course_student_flags(courses, current_user, db)
    ]
    items = []
    for course, _is_enrolled, _can_enroll, _origin, base in source_items:
        term = course.academic_term
        read_only = bool(term is not None and term.status == "closed")
        can_manage = bool(
            current_user.role == "admin"
            or (current_user.role == "teacher" and course.teacher_id == current_user.id)
        )
        data = base.model_dump()
        data.update(
            teacher_name=teacher_names.get(course.teacher_id),
            term_name=term.name if term is not None else None,
            term_status=term.status if term is not None else None,
            can_manage=can_manage,
            can_write=can_manage and not read_only,
            read_only=read_only,
        )
        items.append(CourseContextRead.model_validate(data))
    status_rows = db.execute(select(Course.status, func.count(Course.id)).where(*access_filters).group_by(Course.status)).all()
    by_status = dict(status_rows)
    return CourseListContextRead(items=items, page=page, page_size=page_size, total=total, summary=CourseListSummary(
        total=sum(by_status.values()), published=by_status.get("published", 0),
        draft=by_status.get("draft", 0), archived=by_status.get("archived", 0),
    ))


def _course_student_flags(courses, current_user: User, db: Session):
    """Return navigation state; authorization remains with OfferingEnrollment."""
    if current_user.role != "student" or not courses:
        return [(course, False, False, None) for course in courses]
    active = set(db.scalars(select(CourseOffering.course_id).join(OfferingEnrollment).where(
        OfferingEnrollment.student_id == current_user.id,
        OfferingEnrollment.status == 'active',
        CourseOffering.status == 'active',
        CourseOffering.course_id.in_([course.id for course in courses]))))
    return [(course, course.id in active, False, 'offering' if course.id in active else None)
            for course in courses]


def _set_course_classes(db: Session, course: Course, class_ids: list[int]) -> None:
    existing_ids = {link.teaching_class_id for link in course.teaching_class_links}
    if existing_ids != set(class_ids):
        raise api_error(409, 'LEGACY_CLASS_READ_ONLY', '课程不再绑定旧学期班级，请在授课安排中维护独立教学名单')


def _ensure_course_term_writable(course: Course) -> None:
    return None


def _ensure_course_publishable(db: Session, course: Course) -> None:
    """课程从草稿发布前，必须具备完整的课程基本信息与可用的 Notebook 实验内容。"""
    missing = []
    if not (course.title or "").strip():
        missing.append("课程名称")
    if not (course.description or "").strip():
        missing.append("课程简介")
    if not db.scalar(select(CourseOffering.id).where(CourseOffering.course_id == course.id, CourseOffering.status == "active")):
        missing.append("管理员确认的授课安排")
    if not (course.cover or "").strip():
        missing.append("课程封面")
    if course.start_time is None:
        missing.append("开课时间")
    if not (course.visibility or "").strip():
        missing.append("课程可见范围")
    if course.default_score is None:
        missing.append("默认评分")
    if missing:
        raise api_error(422, "COURSE_INCOMPLETE", f"发布前请完善：{'、'.join(missing)}")

    # Notebook 课时必须有绑定且已发布版本的模板，否则学生打开即 404
    unconfigured = [
        lesson.title
        for chapter in course.chapters
        for lesson in chapter.lessons
        if lesson.content_type == "notebook"
        and (
            lesson.template_id is None
            or (template := db.get(NotebookTemplate, lesson.template_id)) is None
            or not template.current_version_id
        )
    ]
    if unconfigured:
        preview = "、".join(unconfigured[:5]) + ("等" if len(unconfigured) > 5 else "")
        raise api_error(
            422,
            "NOTEBOOK_TEMPLATE_REQUIRED",
            f"以下课时尚未完成 Notebook 配置：{preview}。请进入课时编辑页完成模板配置并发布版本",
        )


@router.post("/courses", response_model=CourseContextRead, status_code=status.HTTP_201_CREATED)
def create_course(
    payload: CourseCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    if payload.academic_term_id:
        term = db.scalar(select(AcademicTerm).where(AcademicTerm.id == payload.academic_term_id)
                         .with_for_update(read=True).execution_options(populate_existing=True))
        if not term:
            raise api_error(422, "ACADEMIC_TERM_NOT_FOUND", "学期不存在")
        if term.status == "closed":
            raise api_error(409, "ACADEMIC_TERM_CLOSED", "已关闭学期不能新建或调整课程")
    course = Course(
        title=payload.title,
        code=payload.code,
        description=payload.description,
        status=payload.status,
        cover=payload.cover,
        start_time=payload.start_time,
        visibility=payload.visibility,
        default_score=payload.default_score,
        academic_term_id=payload.academic_term_id,
        teacher_id=current_user.id if current_user.role == "teacher" else None,
    )
    db.add(course)
    db.flush()
    if payload.teaching_class_ids and current_user.role != "admin":
        raise api_error(403, "ADMIN_TEACHING_ALLOCATION_REQUIRED", "教学班授权由管理员分配")
    _set_course_classes(db, course, payload.teaching_class_ids)
    db.commit()
    db.refresh(course)
    return _course_detail(course.id, db, current_user, settings)


@router.get("/courses/{course_id}", response_model=CourseContextRead)
def get_course(course_id: int, db: Session = Depends(get_db),
               settings: Settings = Depends(get_settings),
               current_user: User = Depends(get_current_user)):
    return _course_detail(course_id, db, current_user, settings)


def _course_detail(course_id: int, db: Session, current_user: User, settings: Settings) -> CourseContextRead:
    course = require_course(course_id, db)
    if not can_view_course(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该课程")
    offerings = course_offering_summaries(
        db, [course.id], current_user, student_current_only=False).get(course.id, [])
    is_enrolled = current_user.role == 'student' and bool(offerings)
    can_enroll = False
    origin = 'offering' if is_enrolled else None
    counts = {
        "chapter_count": db.scalar(select(func.count()).select_from(Chapter).where(Chapter.course_id == course.id)) or 0,
        "lesson_count": _course_lesson_counts(db, [course.id], current_user).get(course.id, 0),
        "student_count": db.scalar(
            select(func.count(func.distinct(OfferingEnrollment.student_id)))
            .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
            .where(CourseOffering.course_id == course.id, active_course_roster_predicate(current_user))) or 0,
    }
    base = serialize_course(course, is_enrolled, can_enroll, origin, counts,
                            course_offerings=offerings, settings=settings)
    term = course.academic_term
    read_only = bool(term is not None and term.status == "closed")
    can_manage = bool(
        current_user.role == "admin"
        or (current_user.role == "teacher" and course.teacher_id == current_user.id)
    )
    owner = db.get(User, course.teacher_id) if course.teacher_id else None
    data = base.model_dump()
    data.update(
        teacher_name=(owner.real_name or owner.username) if owner is not None else None,
        term_name=term.name if term is not None else None,
        term_status=term.status if term is not None else None,
        can_manage=can_manage,
        can_write=can_manage and not read_only,
        read_only=read_only,
    )
    return CourseContextRead.model_validate(data)


def _ensure_no_active_exams_for_course(db: Session, course_id: int) -> None:
    """F02：课程下任一教学班存在进行中考试时，禁止下架、退草稿或归档课程。"""
    from app.models import Exam, ExamSubmission
    from app.services.teaching_query_policy import course_exam_guard_read

    with course_exam_guard_read(db):
        active_id = db.scalar(
            select(ExamSubmission.id)
            .join(Exam, Exam.id == ExamSubmission.exam_id)
            .where(
                Exam.course_id == course_id,
                ExamSubmission.status == "started",
            )
            .limit(1)
            # 已持有课程写锁。使用当前读，避免把认证时的旧快照当作最新开卷/交卷状态。
            .with_for_update(read=True)
        )
    if active_id is not None:
        raise api_error(
            409,
            "COURSE_HAS_ACTIVE_EXAMS",
            "该课程下仍有学生正在考试，请等待全部收卷后再调整课程状态或归档",
        )


@router.patch("/courses/{course_id}", response_model=CourseContextRead)
def update_course(
    course_id: int,
    payload: CourseUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    course = lock_course_for_write(course_id, db, current_user)
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    updates = payload.model_dump(exclude_unset=True)
    publishing = updates.get("status") == "published" and course.status != "published"
    leaving_published = (
        course.status == "published"
        and "status" in updates
        and updates["status"] != "published"
    )
    if leaving_published:
        _ensure_no_active_exams_for_course(db, course.id)
    class_ids = updates.pop("teaching_class_ids", None)
    old_cover_key = course.cover
    old_cover_object_id = course.cover_object_id
    cover_binding_changed = "cover" in updates and updates["cover"] != course.cover
    if cover_binding_changed:
        # Direct legacy cover edits must detach a Phase 2B object.  The
        # physical object is retired only after this business-row commit.
        course.cover_object_id = None
    if "academic_term_id" in updates and updates["academic_term_id"] is not None:
        term = db.get(AcademicTerm, updates["academic_term_id"])
        if not term:
            raise api_error(422, "ACADEMIC_TERM_NOT_FOUND", "学期不存在")
        if term.status == "closed":
            raise api_error(409, "ACADEMIC_TERM_CLOSED", "已关闭学期不能新建或调整课程")
    for key, value in updates.items():
        setattr(course, key, value)
    if class_ids is not None and current_user.role != "admin" and set(class_ids) != {link.teaching_class_id for link in course.teaching_class_links}:
        raise api_error(403, "ADMIN_TEACHING_ALLOCATION_REQUIRED", "教学班授权由管理员分配")
    if class_ids is not None and current_user.role == "admin":
        _set_course_classes(db, course, class_ids)
    elif "academic_term_id" in updates and course.teaching_class_links:
        if any(link.teaching_class.academic_term_id != course.academic_term_id for link in course.teaching_class_links):
            raise api_error(422, "TEACHING_CLASS_TERM_MISMATCH", "更换学期时必须同时重新选择教学班")
    if publishing:
        _ensure_course_publishable(db, course)
    db.commit()
    db.refresh(course)
    if cover_binding_changed and old_cover_object_id is not None:
        retire_bound_object(
            db,
            StorageService.from_settings(settings),
            object_id=old_cover_object_id,
            area=StorageArea.COVERS,
            legacy_key=old_cover_key,
            logger_name="course_cover",
        )
    return _course_detail(course.id, db, current_user, settings)


@router.delete("/courses/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_course(course_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    course = lock_course_for_write(course_id, db, current_user)
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    _ensure_no_active_exams_for_course(db, course.id)
    course.status = "archived"
    db.commit()
    return None


@router.post("/courses/{course_id}/enroll", response_model=EnrollmentRead, status_code=status.HTTP_201_CREATED)
def enroll_course(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    course = db.scalar(select(Course).where(Course.id == course_id)
                       .with_for_update(read=True).execution_options(populate_existing=True))
    if not course:
        raise api_error(404, "COURSE_NOT_FOUND", "课程不存在")
    _ensure_course_term_writable(course)
    if course.status != "published":
        raise api_error(400, "COURSE_NOT_PUBLISHED", "课程尚未发布")
    from app.services.offering_service import student_offering_ids
    from app.services.roster_service import sync_course_enrollment_projection
    if not student_offering_ids(db, current_user.id, course_id, current_only=True):
        if student_offering_ids(db, current_user.id, course_id, current_only=False):
            raise api_error(409, "OFFERING_READ_ONLY", "所属学期已关闭，当前教学班只读")
        raise api_error(403, "OFFERING_REQUIRED", "课程名单由管理员授课安排授权，请联系管理员")
    # Compatibility projection only. OfferingEnrollment remains the sole authority.
    sync_course_enrollment_projection(db, course_id, only_student_id=current_user.id)
    db.commit()
    enrollment = db.scalar(select(CourseEnrollment).where(
        CourseEnrollment.course_id == course_id, CourseEnrollment.student_id == current_user.id))
    if enrollment is None:
        raise api_error(409, "OFFERING_READ_ONLY", "当前没有可写入的在读教学班选课记录")
    db.refresh(enrollment)
    return enrollment


@router.delete("/courses/{course_id}/enroll", status_code=status.HTTP_204_NO_CONTENT)
def drop_course(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    course = db.scalar(select(Course).where(Course.id == course_id)
                       .with_for_update(read=True).execution_options(populate_existing=True))
    if not course:
        raise api_error(404, "COURSE_NOT_FOUND", "课程不存在")
    _ensure_course_term_writable(course)
    enrollment = db.scalar(
        select(CourseEnrollment).where(
            CourseEnrollment.course_id == course_id,
            CourseEnrollment.student_id == current_user.id,
        )
    )
    from app.services.offering_service import student_offering_ids
    if student_offering_ids(db, current_user.id, course_id):
        raise api_error(409, "OFFERING_ROSTER_REQUIRED", "课程教学班成员由管理员名单管理，不能自行退选")
    if enrollment:
        enrollment.status = "dropped"
        db.commit()
    return None


@router.get("/courses/{course_id}/students", response_model=PaginatedResponse)
def list_course_students(course_id: int,
                         pagination: PaginationParams = Depends(pagination),
                         db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Compatibility read view built from offering membership, never course projection."""
    page, page_size = pagination.page, pagination.page_size
    from app.services.offering_service import teacher_offering_ids
    require_course(course_id, db)
    if current_user.role not in ('admin', 'teacher'):
        raise api_error(403, "FORBIDDEN", "没有权限查看课程教学班名单")
    query = (select(User, OfferingEnrollment.origin, CourseOffering)
             .join(OfferingEnrollment, OfferingEnrollment.student_id == User.id)
             .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
             .where(CourseOffering.course_id == course_id, OfferingEnrollment.status == 'active'))
    if current_user.role == 'teacher':
        ids = teacher_offering_ids(db, current_user.id, course_id)
        if not ids:
            raise api_error(403, "FORBIDDEN", "没有权限查看该课程教学班名单")
        query = query.where(CourseOffering.id.in_(ids))
    rows = db.execute(query.order_by(User.student_no, User.id, CourseOffering.id)).all()
    students = {}
    for student, origin, offering in rows:
        item = students.setdefault(student.id, {
            'id': student.id, 'username': student.username, 'student_no': student.student_no,
            'real_name': student.real_name, 'status': student.status,
            'enrollment_origin': origin or 'offering', 'teaching_classes': [],
            'course_offerings': [],
        })
        item['course_offerings'].append({'id': offering.id, 'course_id': offering.course_id,
            'name': offering.name or '课程教学班', 'code': offering.code, 'status': offering.status})
    ordered = sorted(students.values(), key=lambda row: (row['student_no'] or '', row['id']))
    total = len(ordered)
    items = ordered[(page - 1) * page_size:page * page_size]
    return PaginatedResponse(items=items, page=page, page_size=page_size, total=total)


def _course_roster_moved():
    return api_error(409, 'COURSE_ROSTER_MOVED',
                     '课程名单已改为按课程教学班管理，请前往授课安排使用固定名单预览和确认')


@router.post("/courses/{course_id}/students/import", response_model=CourseStudentImportResult)
async def import_course_students(
    course_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retired course-level write endpoint; retained to return a clear migration error."""
    require_course(course_id, db)
    raise _course_roster_moved()


@router.post("/courses/{course_id}/students", response_model=CourseStudentRead, status_code=status.HTTP_201_CREATED)
def add_course_student(course_id: int, payload: CourseStudentCreate,
                       db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_course(course_id, db)
    raise _course_roster_moved()


@router.delete("/courses/{course_id}/students/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_course_student(course_id: int, student_id: int,
                          db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_course(course_id, db)
    raise _course_roster_moved()


@router.get("/courses/{course_id}/chapters", response_model=PaginatedResponse)
def list_chapters(
    course_id: int,
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    course = require_course(course_id, db)
    if not can_access_course_content(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该课程章节")
    query = (
        select(Chapter)
        .where(Chapter.course_id == course_id)
        .options(selectinload(Chapter.lessons))
        .order_by(Chapter.order_index, Chapter.id)
    )
    total = db.scalar(select(func.count()).select_from(Chapter).where(Chapter.course_id == course_id)) or 0
    chapters = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    items = [ChapterRead.model_validate(chapter) for chapter in chapters]
    if current_user.role == "student":
        for item in items:
            item.lessons = [lesson for lesson in item.lessons if lesson.status == "published"]
    return PaginatedResponse(items=items, page=page, page_size=page_size, total=total)


@router.post("/courses/{course_id}/chapters", response_model=ChapterRead, status_code=status.HTTP_201_CREATED)
def create_chapter(
    course_id: int,
    payload: ChapterCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course = lock_course_for_write(course_id, db, current_user)
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    chapter = Chapter(course_id=course_id, title=payload.title, order_index=payload.order_index)
    db.add(chapter)
    db.commit()
    db.refresh(chapter)
    return chapter


@router.post("/chapters/{chapter_id}/lessons", response_model=LessonRead, status_code=status.HTTP_201_CREATED)
def create_lesson(
    chapter_id: int,
    payload: LessonCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    chapter_course_id = db.scalar(select(Chapter.course_id).where(Chapter.id == chapter_id))
    if chapter_course_id is None:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    course = lock_course_for_write(chapter_course_id, db, current_user)
    chapter = db.scalar(
        select(Chapter).where(Chapter.id == chapter_id, Chapter.course_id == course.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not chapter:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    if payload.content_type == "notebook" and payload.status == "published":
        # 模板绑定依赖已存在的课时，直接以发布态创建必然产生学生不可用的实验入口
        raise api_error(
            422,
            "NOTEBOOK_TEMPLATE_REQUIRED",
            "Notebook 课时请先以草稿创建，完成模板配置后再发布",
        )
    lesson = Lesson(chapter_id=chapter_id, **payload.model_dump())
    db.add(lesson)
    db.commit()
    db.refresh(lesson)
    return lesson


@router.get("/lessons/{lesson_id}", response_model=LessonRead)
def get_lesson_detail(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按课时 ID 独立读取详情（F03：支持超过 20 章后的课时直达加载）。"""
    lesson = db.get(Lesson, lesson_id)
    if not lesson:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    course = lesson.chapter.course if lesson.chapter else None
    if not course or not can_access_course_content(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该课时")
    if current_user.role == "student" and lesson.status != "published":
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    return lesson


@router.patch("/lessons/{lesson_id}", response_model=LessonRead)
def update_lesson(
    lesson_id: int,
    payload: LessonUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    """更新课时：支持标题/内容/发布状态，传 chapter_id 可移动到其他章节。

    视频语义：
    - 非空 video_url：切换为 external，清空上传元数据，提交成功后删除旧本地文件；
    - video_url=None 且当前来源为 upload：不得隐式删除本地文件（必须走专用 DELETE 接口）；
    - content_type 从 video 改为其他类型：清空全部视频字段并清理本地文件。
    """
    lesson_course_id = db.scalar(
        select(Chapter.course_id).join(Lesson, Lesson.chapter_id == Chapter.id).where(Lesson.id == lesson_id)
    )
    if lesson_course_id is None:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    course = lock_course_for_write(lesson_course_id, db, current_user)
    lesson = db.scalar(select(Lesson).where(Lesson.id == lesson_id).with_for_update()
                       .execution_options(populate_existing=True))
    if not lesson or not lesson.chapter or lesson.chapter.course_id != course.id:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    data = payload.model_dump(exclude_unset=True)
    if data.get("chapter_id") is not None and data["chapter_id"] != lesson.chapter_id:
        target = db.get(Chapter, data["chapter_id"])
        if not target or target.course_id != lesson.chapter.course_id:
            raise api_error(400, "INVALID_CHAPTER", "目标章节不存在或不属于同一课程")

    old_key = lesson.video_storage_key
    old_object_id = lesson.video_object_id
    leaves_video = lesson.content_type == "video" and data.get("content_type", "video") != "video"
    if leaves_video:
        data["video_url"] = None
    clear_files = leaves_video or (bool(data.get("video_url")) and lesson.video_source == "upload")
    if clear_files:
        lesson.video_source = "external"
        lesson.video_storage_key = None
        lesson.video_filename = None
        lesson.video_content_type = None
        lesson.video_size = None
        lesson.video_object_id = None

    # Notebook 课时进入学生可见态前，必须已绑定且模板已有发布版本
    effective_content_type = data.get("content_type", lesson.content_type)
    effective_status = data.get("status", lesson.status)
    becomes_visible_notebook = (
        lesson.status != "published"
        and effective_status == "published"
        or (
            lesson.content_type != "notebook"
            and data.get("content_type") == "notebook"
            and effective_status == "published"
        )
    )
    if effective_content_type == "notebook" and becomes_visible_notebook:
        template = db.get(NotebookTemplate, lesson.template_id) if lesson.template_id else None
        if template is None:
            raise api_error(
                422,
                "NOTEBOOK_TEMPLATE_REQUIRED",
                "该课时为 Notebook 实验课，发布前请先进入课时编辑页完成模板配置",
            )
        if not template.current_version_id:
            raise api_error(
                422,
                "NOTEBOOK_TEMPLATE_REQUIRED",
                "该课时的 Notebook 模板尚未发布任何版本，请先在 Studio 中发布",
            )

    for key, value in data.items():
        setattr(lesson, key, value)
    db.commit()
    db.refresh(lesson)
    if clear_files:
        retire_bound_object(
            db,
            StorageService.from_settings(settings),
            object_id=old_object_id,
            area=StorageArea.VIDEOS,
            legacy_key=old_key,
            logger_name="lesson_video",
        )
    return lesson


@router.delete("/lessons/{lesson_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lesson(
    lesson_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    lesson_course_id = db.scalar(
        select(Chapter.course_id).join(Lesson, Lesson.chapter_id == Chapter.id).where(Lesson.id == lesson_id)
    )
    if lesson_course_id is None:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    course = lock_course_for_write(lesson_course_id, db, current_user)
    lesson = db.scalar(select(Lesson).where(Lesson.id == lesson_id).with_for_update()
                       .execution_options(populate_existing=True))
    if not lesson or not lesson.chapter or lesson.chapter.course_id != course.id:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    _prepare_lesson_deletion(db, [lesson.id])
    # 删除前保存对象绑定，数据库提交成功后清理本地文件
    old_key = lesson.video_storage_key
    old_object_id = lesson.video_object_id
    db.delete(lesson)
    db.commit()
    retire_bound_object(
        db,
        StorageService.from_settings(settings),
        object_id=old_object_id,
        area=StorageArea.VIDEOS,
        legacy_key=old_key,
        logger_name="lesson_video",
    )


def _prepare_lesson_deletion(db, lesson_ids):
    """Keep versioned assessments, but remove private progress with its lesson."""
    from sqlalchemy import delete
    from app.models import LabAssessment
    from app.models.lab import LabWizardDraft
    from app.services.lab_assessment_service import entry_key

    if not lesson_ids:
        return
    _ensure_lessons_unused(db, lesson_ids)
    keys = [entry_key("lesson", ident) for ident in lesson_ids]
    # SQLite acquires its write lock only at the first DML. Check for a
    # concurrent assessment *after* that point; rejection rolls this back.
    db.execute(delete(LabWizardDraft).where(LabWizardDraft.entry_key.in_(keys)))
    # A version can already have validation work before the first class delivery.
    if db.scalar(select(LabAssessment.id).where(
        LabAssessment.entry_key.in_(keys)).limit(1).with_for_update()) is not None:
        raise api_error(409, "LESSON_HAS_HISTORY", "课时已有实验评测配置，请改为草稿以保留评测历史")


def _ensure_lessons_unused(db, lesson_ids):
    """Check shared content references without disclosing another class's records.

    Core table probes intentionally bypass per-teacher ORM visibility: deleting
    shared content must also protect records belonging to other instructors.
    """
    if not lesson_ids:
        return
    from app.models import ExperimentRecord, LessonProgress
    from app.models.teaching import OfferingExperiment
    for model in (ExperimentRecord, LessonProgress):
        table = model.__table__
        if db.scalar(select(table.c.id).where(table.c.lesson_id.in_(lesson_ids)).limit(1)):
            raise api_error(409, "LESSON_HAS_HISTORY", "课时已有学习或提交记录，请改为草稿以保留历史")
    delivery = OfferingExperiment.__table__
    if db.scalar(select(delivery.c.id).where(delivery.c.entry_kind == "lesson", delivery.c.entry_id.in_(lesson_ids)).limit(1)):
        raise api_error(409, "LESSON_IN_USE", "课时已关联授课班级，请改为草稿以保留教学记录")


@router.patch("/chapters/{chapter_id}", response_model=ChapterRead)
def update_chapter(
    chapter_id: int,
    payload: ChapterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """编辑章节：标题 / 排序位置（移动章节）"""
    chapter_course_id = db.scalar(select(Chapter.course_id).where(Chapter.id == chapter_id))
    if chapter_course_id is None:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    course = lock_course_for_write(chapter_course_id, db, current_user)
    chapter = db.scalar(
        select(Chapter).where(Chapter.id == chapter_id, Chapter.course_id == course.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not chapter:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(chapter, key, value)
    db.commit()
    db.refresh(chapter)
    return chapter


@router.delete("/chapters/{chapter_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_chapter(
    chapter_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    """删除章节：级联删除章节内全部课时，并清理章节内所有本地视频文件"""
    chapter_course_id = db.scalar(select(Chapter.course_id).where(Chapter.id == chapter_id))
    if chapter_course_id is None:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    course = lock_course_for_write(chapter_course_id, db, current_user)
    chapter = db.scalar(
        select(Chapter).where(Chapter.id == chapter_id, Chapter.course_id == course.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not chapter:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    lesson_ids = list(db.scalars(select(Lesson.id).where(Lesson.chapter_id == chapter.id).with_for_update()))
    _prepare_lesson_deletion(db, lesson_ids)
    # 删除前收集章节内全部视频对象绑定，级联删除成功后逐个清理文件
    old_objects = [
        (lesson.video_object_id, lesson.video_storage_key)
        for lesson in chapter.lessons
        if lesson.video_object_id is not None or lesson.video_storage_key
    ]
    db.delete(chapter)
    db.commit()
    storage = StorageService.from_settings(settings)
    for object_id, key in old_objects:
        retire_bound_object(
            db,
            storage,
            object_id=object_id,
            area=StorageArea.VIDEOS,
            legacy_key=key,
            logger_name="lesson_video",
        )


# ── 课程白名单 ────────────────────────────────────────────────


def _course_teacher_student_ids(db, course_id, current_user, *, write=False):
    """Course content ownership never grants access to another instructor's roster."""
    from app.models.teaching import CourseOffering, OfferingEnrollment
    query = select(OfferingEnrollment.student_id).join(CourseOffering,
        CourseOffering.id == OfferingEnrollment.offering_id).where(
        CourseOffering.course_id == course_id, CourseOffering.teacher_id == current_user.id,
        CourseOffering.status.in_(["active"] if write else ["active", "archived"]),
        OfferingEnrollment.status == "active")
    if write:
        query = query.join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        query = query.where(AcademicTerm.status != "closed")
    return query


def _ensure_whitelist_student_scope(db, course_id, student_id, current_user):
    if current_user.role == "teacher" and not db.scalar(select(User.id).where(
        User.id == student_id, User.id.in_(_course_teacher_student_ids(db, course_id, current_user, write=True)))):
        raise api_error(403, "STUDENT_SCOPE_FORBIDDEN", "只能管理本课程本人授课班级的学生")


@router.get("/courses/{course_id}/whitelist", response_model=CourseWhitelistListRead)
def list_whitelist(
    course_id: int,
    pagination: PaginationParams = Depends(pagination),
    q: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    course = require_course(course_id, db)
    ensure_course_manager(course, current_user)
    filters = [CourseWhitelistStudent.course_id == course_id]
    if current_user.role == "teacher":
        filters.append(CourseWhitelistStudent.student_id.in_(_course_teacher_student_ids(db, course_id, current_user)))
    if q:
        like = f"%{q}%"
        filters.append(or_(User.username.ilike(like), User.real_name.ilike(like)))
    query = (
        select(CourseWhitelistStudent)
        .join(User, CourseWhitelistStudent.student_id == User.id)
        .where(*filters)
        .options(selectinload(CourseWhitelistStudent.student))
    )
    count_query = (
        select(func.count())
        .select_from(CourseWhitelistStudent)
        .join(User, CourseWhitelistStudent.student_id == User.id)
        .where(*filters)
    )
    total = db.scalar(count_query) or 0
    entries = db.scalars(
        query.order_by(CourseWhitelistStudent.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return CourseWhitelistListRead(
        items=[CourseWhitelistEntryRead.model_validate(entry) for entry in entries],
        page=page, page_size=page_size, total=total,
    )


@router.post("/courses/{course_id}/whitelist", response_model=CourseWhitelistEntryRead, status_code=status.HTTP_201_CREATED)
def add_whitelist_student(
    course_id: int,
    payload: CourseWhitelistCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course = lock_course_for_write(course_id, db, current_user)
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    _ensure_whitelist_student_scope(db, course_id, payload.student_id, current_user)
    student = db.get(User, payload.student_id)
    if not student:
        raise api_error(404, "USER_NOT_FOUND", "用户不存在")
    if student.role != "student":
        raise api_error(400, "INVALID_STUDENT_ROLE", "只有学生可以加入白名单")
    if student.status != "active":
        raise api_error(400, "STUDENT_NOT_ACTIVE", "该学生状态不可用")
    if is_student_whitelisted(course_id, payload.student_id, db):
        raise api_error(409, "WHITELIST_ENTRY_EXISTS", "该学生已在白名单中")
    entry = CourseWhitelistStudent(course_id=course_id, student_id=payload.student_id)
    db.add(entry)
    try:
        db.commit()
    except IntegrityError:
        # 并发重复插入：唯一约束兜底，回滚后返回同一 409 而非 500
        db.rollback()
        raise api_error(409, "WHITELIST_ENTRY_EXISTS", "该学生已在白名单中")
    db.refresh(entry)
    return entry


@router.delete("/courses/{course_id}/whitelist/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_whitelist_student(
    course_id: int,
    student_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    course = lock_course_for_write(course_id, db, current_user)
    ensure_course_manager(course, current_user)
    _ensure_course_term_writable(course)
    _ensure_whitelist_student_scope(db, course_id, student_id, current_user)
    entry = db.scalar(
        select(CourseWhitelistStudent).where(
            CourseWhitelistStudent.course_id == course_id,
            CourseWhitelistStudent.student_id == student_id,
        )
    )
    if not entry:
        raise api_error(404, "WHITELIST_ENTRY_NOT_FOUND", "该学生不在白名单中")
    # 不删除也不修改 CourseEnrollment；若课程为 whitelist，学生立即失去可见性与内容权限
    db.delete(entry)
    db.commit()
    return None
