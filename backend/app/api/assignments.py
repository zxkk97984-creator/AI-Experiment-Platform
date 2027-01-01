from contextlib import closing
from typing import Literal

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import and_, case, delete, false as sa_false, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.courses import can_access_course_content, require_course
from app.config import Settings, get_settings
from app.dependencies import get_current_user, get_db, require_roles, PaginationParams, pagination
from app.errors import api_error
from app.models import (
    Assignment,
    Course,
    CourseOffering,
    JudgeQuestion,
    JudgeGradingVersion,
    QuestionRubric,
    Submission,
    User,
)
from app.schemas.assignment_progress import (
    AssignmentProgressGroupRead, AssignmentProgressRead, TeacherAssignmentProgressRead,
)
from app.schemas.assignment_publish import (
    AssignmentPatchRequest,
    AssignmentPublishCompatRequest,
    AssignmentPublishConfirmRequest,
    AssignmentPublishPreflightRead,
    AssignmentPublishRead,
    AssignmentRevisionRead,
)
from app.schemas import (
    AssignmentCreate,
    CourseStudentImportResult,
    CourseStudentImportRow,
    AssignmentRead,
    JudgeQuestionCreate,
    JudgeQuestionRead,
    JudgeQuestionUpdate,
    PaginatedResponse,
)
from app.services.time_utils import as_utc, utc_now
from app.services import assignment_progress_service as assignment_progress
from app.services import assignment_publish_service as assignment_publish
from app.services.audience_service import (
    assignment_visible_condition, import_audience_students, parse_student_csv,
    populate_audience_cache, require_effective_audience, save_audience,
    require_student_assignment_access,
)

from app.services.offering_service import teacher_task_condition

router = APIRouter(prefix="/assignments", tags=["assignments"])


def require_assignment(assignment_id: int, db: Session) -> Assignment:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise api_error(404, "ASSIGNMENT_NOT_FOUND", "作业不存在")
    return assignment


def _submission_counts(db: Session, assignments: list[Assignment], student_id: int) -> dict[int, tuple[int, int]]:
    """批量计算学生已交题数与总题数，重复提交同一题只计一次。

    语义与 dashboard 待办判定互补：「至少一题无该学生提交记录」即待办，
    因此「全部题目都有提交记录」才算已交；
    零题作业没有任何可提交的题目，永远视为未提交（未完成）。
    """
    if not assignments:
        return {}
    assignment_ids = [a.id for a in assignments]
    rows = db.execute(
        select(JudgeQuestion.assignment_id, JudgeQuestion.id)
        .where(JudgeQuestion.assignment_id.in_(assignment_ids))
    ).all()
    qids_by_assignment: dict[int, list[int]] = {}
    for aid, qid in rows:
        qids_by_assignment.setdefault(aid, []).append(qid)
    submitted_qids: set[int] = set()
    all_qids = [qid for _, qid in rows]
    if all_qids:
        submitted_qids = set(
            db.scalars(
                select(Submission.question_id).where(
                    Submission.student_id == student_id,
                    Submission.question_id.in_(all_qids),
                )
            ).all()
        )
    return {
        aid: (sum(qid in submitted_qids for qid in qids), len(qids))
        for aid, qids in qids_by_assignment.items()
    }


def ensure_assignment_manager(assignment: Assignment, user: User, db: Session):
    from app.services.offering_service import task_content_manager
    task_content_manager(db, assignment, user)


_AUDIENCE_ERROR_FIELDS = {
    "INVALID_AUDIENCE_MODE": "audience_mode",
    "AUDIENCE_STUDENT_CONFLICT": "excluded_student_ids",
    "INVALID_AUDIENCE_CLASSES": "audience_class_ids",
    "CLASS_NOT_IN_COURSE": "audience_class_ids",
    "AUDIENCE_CLASS_REQUIRED": "audience_class_ids",
    "AUDIENCE_WHITELIST_REQUIRED": "whitelist_student_ids",
    "INVALID_AUDIENCE_STUDENTS": "audience",
    "AUDIENCE_SCOPE_INVALID": "audience",
    "AUDIENCE_EMPTY": "audience",
    "ASSIGNMENT_AUDIENCE_MODE_LOCKED": "audience_mode",
    "ASSIGNMENT_AUDIENCE_STUDENT_SUBMITTED": "audience",
}


def _audience_error_with_field(exc: HTTPException) -> HTTPException:
    """在既有受众错误 detail 上附加可定位字段，保留 status/code/message/fields。"""
    if not isinstance(exc.detail, dict) or exc.detail.get("field_errors"):
        return exc
    code = str(exc.detail.get("code") or "AUDIENCE_INVALID")
    field = _AUDIENCE_ERROR_FIELDS.get(code, "audience")
    detail = dict(exc.detail)
    detail["field_errors"] = [{
        "path": field, "code": code, "message": str(exc.detail.get("message") or "发布范围无效"),
    }]
    return HTTPException(status_code=exc.status_code, detail=detail, headers=exc.headers)


def _assignment_has_submissions(db: Session, assignment_id: int) -> bool:
    """仅用于鉴权后的写入守卫。历史提交未归班也应保护评分事实；
    只检查本作业是否有关联，不加载提交内容。使用当前读避免沿用鉴权时的旧快照。
    """
    submissions = Submission.__table__
    questions = JudgeQuestion.__table__
    return db.scalar(
        select(1)
        .select_from(questions.join(submissions, submissions.c.question_id == questions.c.id))
        .where(questions.c.assignment_id == assignment_id)
        .limit(1).with_for_update(read=True)
    ) is not None


def ensure_scoring_editable(db: Session, assignment: Assignment) -> None:
    """评分输入与规则（题目结构/分值/测试/环境/Rubric/AI 配置）不可变守卫：

    - published 状态禁止修改；
    - 即使取消发布，只要存在任何学生提交，仍禁止修改；
    - 标题、描述、截止时间等非评分元数据不受此守卫限制。
    """
    if assignment.status == "published":
        raise api_error(
            409,
            "ASSIGNMENT_NOT_EDITABLE",
            "已发布作业的评分配置不可修改，请先取消发布",
        )
    if _assignment_has_submissions(db, assignment.id):
        raise api_error(
            409,
            "ASSIGNMENT_HAS_SUBMISSIONS",
            "该作业已有学生提交，评分输入与规则不可修改",
        )


def _assignment_with_summary(db: Session, assignment: Assignment) -> AssignmentRead:
    """读响应附加学生可见环境摘要（Phase 5）——不含 digest/tag/构建日志。"""
    data = AssignmentRead.model_validate(assignment)
    if assignment.environment_version_id is not None:
        from app.services.environment_service import (
            public_environment_summary,
            resolve_effective_policy,
        )
        data.environment_summary = public_environment_summary(
            db, assignment.environment_version_id,
            resolve_effective_policy(assignment, assignment),
        )
    return data


@router.get("", response_model=PaginatedResponse)
def list_assignments(
    course_id: int | None = None,
    academic_term_id: int | None = None,
    q: str | None = Query(default=None, max_length=120),
    status_filter: Literal["draft", "published"] | None = Query(default=None, alias="status"),
    deadline: Literal["open", "ended"] | None = Query(default=None),
    offering_id: int | None = Query(default=None, gt=0),
    sort: Literal["updated", "title", "due"] | None = Query(default=None),
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    query = select(Assignment)
    count_query = select(func.count()).select_from(Assignment)
    keyword = (q or "").strip()
    joins_course = current_user.role in ("student", "teacher") or bool(keyword)
    if joins_course:
        query = query.join(Course, Assignment.course_id == Course.id)
        count_query = count_query.join(Course, Assignment.course_id == Course.id)
    if course_id:
        query = query.where(Assignment.course_id == course_id)
        count_query = count_query.where(Assignment.course_id == course_id)
    if offering_id is not None:
        query = query.where(Assignment.offering_id == offering_id)
        count_query = count_query.where(Assignment.offering_id == offering_id)
    if academic_term_id is not None:
        term_offering_ids = select(CourseOffering.id).where(
            CourseOffering.academic_term_id == academic_term_id
        )
        query = query.where(Assignment.offering_id.in_(term_offering_ids))
        count_query = count_query.where(Assignment.offering_id.in_(term_offering_ids))
    if status_filter is not None:
        query = query.where(Assignment.status == status_filter)
        count_query = count_query.where(Assignment.status == status_filter)
    if deadline is not None:
        now = utc_now()
        if deadline == "ended":
            condition = and_(Assignment.due_at.is_not(None), Assignment.due_at <= now)
        else:
            condition = or_(Assignment.due_at.is_(None), Assignment.due_at > now)
        query = query.where(condition)
        count_query = count_query.where(condition)
    if keyword:
        # 教师搜索按“作业标题或课程名”包含关键字，转义 LIKE 通配符。
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        condition = or_(
            Assignment.title.ilike(pattern, escape="\\"),
            Course.title.ilike(pattern, escape="\\"),
        )
        query = query.where(condition)
        count_query = count_query.where(condition)
    if current_user.role == "student":
        # 学生只看到 published course + 自己属于发布范围的作业
        query = (
            query.where(Assignment.status == "published")
            .where(Course.status == "published")
            .where(assignment_visible_condition(current_user.id))
        )
        count_query = (
            count_query.where(Assignment.status == "published")
            .where(Course.status == "published")
            .where(assignment_visible_condition(current_user.id))
        )
    elif current_user.role == "teacher":
        query = query.where(or_(teacher_task_condition(Assignment, current_user.id), and_(Assignment.offering_id.is_(None), Course.teacher_id == current_user.id)))
        count_query = count_query.where(or_(teacher_task_condition(Assignment, current_user.id), and_(Assignment.offering_id.is_(None), Course.teacher_id == current_user.id)))
    elif current_user.role != "admin":
        # Any unsupported role: empty
        query = query.where(Assignment.id == -1)
        count_query = count_query.where(Assignment.id == -1)
    total = db.scalar(count_query) or 0
    if sort == "title":
        order = (Assignment.title.asc(), Assignment.id.asc())
    elif sort == "due":
        order = (case((Assignment.due_at.is_(None), 1), else_=0),
                 Assignment.due_at.asc(), Assignment.id.asc())
    elif sort == "updated":
        order = (Assignment.updated_at.desc(), Assignment.id.desc())
    else:
        order = (Assignment.id,)
    assignments = db.scalars(query.order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()
    populate_audience_cache(db, task_type="assignment", tasks=list(assignments))
    # 仅学生视角计算提交状态，供任务中心区分已交/待办（教师/管理员保持默认 False）
    counts = _submission_counts(db, assignments, current_user.id) if current_user.role == "student" else {}
    progress_map = (
        assignment_progress.build_progress_batch(db, assignments)
        if current_user.role in ("teacher", "admin") and assignments else {}
    )
    items = []
    for item in assignments:
        data = AssignmentRead.model_validate(item).model_dump()
        if current_user.role == "student":
            # 零题作业永远未提交（无题可答），进入任务中心「未完成」逻辑
            submitted, questions = counts.get(item.id, (0, 0))
            data.update(question_count=questions, submitted_count=submitted,
                        is_submitted=questions > 0 and submitted == questions)
        elif current_user.role in ("teacher", "admin"):
            data["progress"] = progress_map.get(item.id)
        items.append(data)
    return PaginatedResponse(items=items, page=page, page_size=page_size, total=total)


@router.post("", response_model=AssignmentRead, status_code=status.HTTP_201_CREATED)
def create_assignment(
    payload: AssignmentCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    course = require_course(payload.course_id, db)
    if payload.offering_id:
        from app.services.offering_service import require_offering
        offering = require_offering(db, payload.offering_id, current_user, write=True)
        if offering.course_id != course.id:
            raise api_error(422, 'TASK_SCOPE_MISMATCH', '任务课程须与授课实例一致')
    elif current_user.role == 'teacher' and course.teacher_id != current_user.id:
        raise api_error(403, 'FORBIDDEN', '共享模板由课程负责人维护；班级任务请选择授课实例')
    data = payload.model_dump()
    audience_mode = data.pop("audience_mode")
    audience_class_ids = data.pop("audience_class_ids")
    whitelist_student_ids = data.pop("whitelist_student_ids")
    excluded_student_ids = data.pop("excluded_student_ids")
    # Phase 4：教师显式选择的环境必须 available；省略时服务层解析 basic 当前可用版本
    from app.services.environment_service import (
        resolve_basic_available_version,
        validate_environment_selection,
    )

    validate_environment_selection(db, data["environment_version_id"], settings=settings)
    if data["environment_version_id"] is None:
        basic = resolve_basic_available_version(db, settings=settings)
        data["environment_version_id"] = basic.id if basic else None
    assignment = Assignment(**data, created_by_id=current_user.id)
    db.add(assignment)
    db.flush()
    try:
        save_audience(
            db, task_type="assignment", task_id=assignment.id, course=course,
            audience_mode=audience_mode, audience_class_ids=audience_class_ids,
            whitelist_student_ids=whitelist_student_ids, excluded_student_ids=excluded_student_ids,
            actor_id=current_user.id,
        )
    except HTTPException as exc:
        raise _audience_error_with_field(exc) from exc
    db.commit()
    db.refresh(assignment)
    return assignment


@router.get("/{assignment_id}", response_model=AssignmentRead)
def get_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assignment = require_assignment(assignment_id, db)
    course = db.get(Course, assignment.course_id)
    if current_user.role == "student":
        require_student_assignment_access(db, assignment, current_user)
    elif not course or not can_access_course_content(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该作业")
    return _assignment_with_summary(db, assignment)


@router.get("/{assignment_id}/my-progress", response_model=AssignmentProgressRead)
def my_progress(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    assignment = require_assignment(assignment_id, db)
    require_student_assignment_access(db, assignment, current_user)
    progress = (select(
        Submission.question_id,
        func.max(Submission.id).label("latest_submission_id"),
        func.max(case((Submission.status.in_(("accepted", "graded")), 1), else_=0)).label("completed"),
        func.max(case((or_(
            Submission.status == "accepted",
            and_(Submission.status == "graded", Submission.score.is_not(None), Submission.score > 0),
        ), 1), else_=0)).label("passed"),
        func.sum(case((func.coalesce(Submission.grading_status, "") != "system_error", 1), else_=0)
                 ).label("attempts_used"),
    ).join(JudgeQuestion, Submission.question_id == JudgeQuestion.id)
        .where(JudgeQuestion.assignment_id == assignment_id, Submission.student_id == current_user.id)
        .group_by(Submission.question_id).subquery())
    rows = db.execute(select(JudgeQuestion.id, progress.c.latest_submission_id,
                             Submission.status, progress.c.completed, progress.c.passed,
                             progress.c.attempts_used, JudgeQuestion.max_attempts)
                      .outerjoin(progress, progress.c.question_id == JudgeQuestion.id)
                      .outerjoin(Submission, Submission.id == progress.c.latest_submission_id)
                      .where(JudgeQuestion.assignment_id == assignment_id).order_by(JudgeQuestion.id))
    now = utc_now()
    deadline_closed = assignment.due_at is not None and as_utc(assignment.due_at) <= now
    items = []
    for qid, sid, state, completed, passed, attempts_used, max_attempts in rows:
        attempts = int(attempts_used or 0)
        can_submit = (
            assignment.status == "published" and not deadline_closed
            and (max_attempts is None or attempts < int(max_attempts))
        )
        items.append({
            "question_id": qid, "latest_submission_id": sid, "status": state,
            "completed": bool(completed), "passed": bool(passed),
            "attempts_used": attempts, "max_attempts": max_attempts,
            "can_submit": bool(can_submit),
        })
    return {"items": items}


@router.get("/{assignment_id}/progress", response_model=TeacherAssignmentProgressRead)
def get_assignment_progress(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """教师端只读进度汇总（实时名单口径；不恢复截止时名单）。"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    return assignment_progress.build_progress_batch(
        db, [assignment], now=utc_now(),
    )[assignment.id]


@router.get("/{assignment_id}/progress/students", response_model=AssignmentProgressGroupRead)
def list_assignment_progress_students(
    assignment_id: int,
    group: Literal["all", "not_started", "partial", "completed", "abnormal"] = "all",
    q: str | None = Query(default=None, max_length=120),
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """名单下钻：未交/部分/已交/判题异常，含缺题与最后提交时间，分页。"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    return assignment_progress.assignment_progress_detail(
        db, assignment, group=group, query=q,
        page=pagination.page, page_size=pagination.page_size, now=utc_now(),
    )


@router.get("/{assignment_id}/publish/preflight", response_model=AssignmentPublishPreflightRead)
def assignment_publish_preflight(
    assignment_id: int,
    gradebook_enabled: bool = True,
    gradebook_category_key: str | None = Query(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]{1,64}$",
    ),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    """发布前只读预检：权威截止时间、范围人数、环境、逐题规则、计分去向、修订摘要。"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    return assignment_publish.build_publish_preflight(
        db, assignment, settings=settings,
        binding_enabled=gradebook_enabled, binding_category_key=gradebook_category_key,
    )


@router.post("/{assignment_id}/publish/confirm", response_model=AssignmentPublishRead)
def confirm_assignment_publish(
    assignment_id: int,
    payload: AssignmentPublishConfirmRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    """确认式发布：锁内重验修订与全部门禁，同一事务写发布状态与成绩册绑定。"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    result = assignment_publish.confirm_publish(
        db, assignment, actor=current_user,
        expected_revision=payload.expected_revision,
        expected_digest=payload.expected_digest,
        gradebook_binding=payload.gradebook_binding,
        settings=settings,
    )
    assignment = result["assignment"]
    data = _assignment_with_summary(db, assignment).model_dump()
    data.update(
        revision=result["revision"], digest=result["digest"],
        already_published=result["already_published"],
        gradebook_destination=result["gradebook_destination"],
    )
    return AssignmentPublishRead.model_validate(data)


@router.patch("/{assignment_id}", response_model=AssignmentRevisionRead)
def update_assignment(
    assignment_id: int,
    payload: AssignmentPatchRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    updates = payload.model_dump(exclude_unset=True)
    expected_revision = updates.pop("expected_revision", None)
    expected_digest = updates.pop("expected_digest", None)
    if expected_revision is not None or expected_digest is not None:
        # 锁内按当前读核对页面拿到的修订；旧页面携带旧修订时拒绝静默覆盖。
        current_revision, current_digest = assignment_publish.compute_assignment_revision(
            db, assignment, lock=True,
        )
        stale_revision = expected_revision is not None and expected_revision != current_revision
        stale_digest = expected_digest is not None and expected_digest != current_digest
        if stale_revision or stale_digest:
            raise api_error(
                409, "ASSIGNMENT_REVISION_CONFLICT",
                "作业已被其他页面修改，请刷新并核对后再保存",
                fields={
                    "reason": "STALE_REVISION",
                    "expected_revision": expected_revision,
                    "expected_digest": expected_digest,
                    "revision": current_revision,
                    "digest": current_digest,
                    "current_revision": current_revision,
                    "current_digest": current_digest,
                },
            )
    audience_updates = {key: updates.pop(key) for key in (
        "audience_mode", "audience_class_ids", "whitelist_student_ids", "excluded_student_ids",
    ) if key in updates}
    # Phase 4 门禁：已发布作业的环境字段不可直接改，必须先回到 draft（发布后绑定不可变）
    from app.services.environment_service import ENV_FIELDS, validate_environment_selection

    env_changes = [k for k in ENV_FIELDS if k in updates]
    if env_changes:
        # 环境设置属于评分输入：发布后或已有提交后不可修改
        ensure_scoring_editable(db, assignment)
    if updates.get("environment_version_id") is not None:
        validate_environment_selection(db, updates["environment_version_id"], settings=settings)
    for key, value in updates.items():
        setattr(assignment, key, value)
    if audience_updates:
        course = assignment.course or db.get(Course, assignment.course_id)
        previous_mode = assignment.audience_mode
        has_submissions = db.scalar(
            select(Submission.id)
            .join(JudgeQuestion, Submission.question_id == JudgeQuestion.id)
            .where(JudgeQuestion.assignment_id == assignment.id)
            .limit(1)
        ) is not None
        if assignment.status == "published" and has_submissions:
            if audience_updates.get("audience_mode", previous_mode) != previous_mode:
                raise api_error(
                    409, "ASSIGNMENT_AUDIENCE_MODE_LOCKED", "已有学生提交，不能切换发布基础范围",
                    field_errors=[{"path": "audience_mode", "code": "ASSIGNMENT_AUDIENCE_MODE_LOCKED",
                                   "message": "已有学生提交，不能切换发布基础范围"}],
                )
            from app.services.audience_service import effective_student_ids
            current_ids = effective_student_ids(
                db, task_type="assignment", task_id=assignment.id,
                course=course,
            )
        current = {
            "audience_mode": previous_mode,
            "audience_class_ids": assignment.audience_class_ids,
            "whitelist_student_ids": assignment.whitelist_student_ids,
            "excluded_student_ids": assignment.excluded_student_ids,
        }
        current.update(audience_updates)
        try:
            save_audience(
                db, task_type="assignment", task_id=assignment.id,
                course=course,
                actor_id=current_user.id, **current,
            )
        except HTTPException as exc:
            raise _audience_error_with_field(exc) from exc
        if assignment.status == "published" and has_submissions:
            started_ids = set(db.scalars(
                select(Submission.student_id)
                .join(JudgeQuestion, Submission.question_id == JudgeQuestion.id)
                .where(JudgeQuestion.assignment_id == assignment.id)
            ).all())
            from app.services.audience_service import effective_student_ids as _effective_ids
            new_ids = _effective_ids(
                db, task_type="assignment", task_id=assignment.id,
                course=course,
            )
            if (current_ids - new_ids) & started_ids:
                raise api_error(
                    409, "ASSIGNMENT_AUDIENCE_STUDENT_SUBMITTED", "不能移除已经提交作业的学生",
                    field_errors=[{"path": "audience", "code": "ASSIGNMENT_AUDIENCE_STUDENT_SUBMITTED",
                                   "message": "不能移除已经提交作业的学生"}],
                )
        if assignment.status == "published":
            # 已交学生的冲突仍优先返回 409；随后按首次发布规则校验本次完整范围。
            try:
                require_effective_audience(db, task_type="assignment", task_id=assignment.id, course=course)
            except HTTPException as exc:
                raise _audience_error_with_field(exc) from exc
    db.commit()
    db.refresh(assignment)
    revision, digest = assignment_publish.compute_assignment_revision(db, assignment)
    data = _assignment_with_summary(db, assignment).model_dump()
    data.update(revision=revision, digest=digest)
    return AssignmentRevisionRead.model_validate(data)


@router.post("/{assignment_id}/audience/import", response_model=CourseStudentImportResult)
def import_assignment_audience(
    assignment_id: int,
    kind: str = "include",
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """CSV 导入作业范围白名单（include）或排除名单（exclude）。"""
    if kind not in ("include", "exclude"):
        raise api_error(422, "INVALID_AUDIENCE_KIND", "kind 必须为 include 或 exclude")
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    from app.services.audience_service import read_bounded_audience_csv

    content = read_bounded_audience_csv(file)
    rows, error = parse_student_csv(content)
    if error:
        raise api_error(422, "CSV_INVALID", error)
    result = import_audience_students(db, task_type="assignment", task_id=assignment.id, kind=kind, rows=rows)
    return CourseStudentImportResult(
        created=result["created"], updated=result["updated"], skipped=result["skipped"],
        errors=[CourseStudentImportRow(**row) for row in result["errors"]],
    )


@router.post("/{assignment_id}/publish", response_model=AssignmentPublishRead)
def publish_assignment(
    assignment_id: int,
    payload: AssignmentPublishCompatRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    if payload is not None and (
        payload.expected_revision is not None or payload.expected_digest is not None
    ):
        current_revision, current_digest = assignment_publish.compute_assignment_revision(
            db, assignment, lock=True,
        )
        stale_revision = (payload.expected_revision is not None
                          and payload.expected_revision != current_revision)
        stale_digest = (payload.expected_digest is not None
                        and payload.expected_digest != current_digest)
        if stale_revision or stale_digest:
            raise api_error(
                409, "ASSIGNMENT_PUBLISH_STALE", "作业草稿已变化，请重新预检后再发布",
                fields={
                    "reason": "STALE_REVISION",
                    "expected_revision": payload.expected_revision,
                    "expected_digest": payload.expected_digest,
                    "revision": current_revision, "digest": current_digest,
                    "current_revision": current_revision, "current_digest": current_digest,
                },
            )

    # Phase 4 环境门禁：默认环境与题目覆盖环境必须 available、内存不得低于环境最低值
    from app.services.environment_service import validate_publish_gate

    all_questions = db.scalars(
        select(JudgeQuestion).where(JudgeQuestion.assignment_id == assignment_id)
    ).all()
    validate_publish_gate(db, assignment, all_questions)

    # 发布要求至少包含一道题（零题作业不得进入 published，也不会被视作已提交）
    if not all_questions:
        raise api_error(
            422,
            "ASSIGNMENT_HAS_NO_QUESTIONS",
            "作业必须至少包含一道题才能发布",
        )
    require_effective_audience(
        db, task_type="assignment", task_id=assignment.id,
        course=assignment.course if assignment.course else db.get(Course, assignment.course_id),
    )

    # published_at 只记录首次发布。撤回后可增删题目，重新发布也须验证当前题集。
    if assignment.status != "published":
        from app.services.grading_version_service import require_task_grading_versions_for_publish

        require_task_grading_versions_for_publish(db, question_kind="assignment", questions=all_questions)

    # AI 评分门禁：非 legacy 题目需要锁定 Rubric
    questions = [q for q in all_questions if q.grading_mode != "legacy"]

    if questions:
        if not settings.ai_ready:
            raise api_error(503, "AI_NOT_READY", "发布含 AI 评分的题目需要配置 DAI_AI_API_KEY")
        from app.services.ai_accounting_service import bind_accounting_engine
        from app.services.ai_client import DeepSeekClient, AIServiceError
        from app.services.op_metrics import ai_metrics_sink
        from app.services.rubric_service import ensure_locked_rubrics_for_publish
        bind_accounting_engine(db.get_bind())
        try:
            with closing(DeepSeekClient(settings, metrics_sink=ai_metrics_sink())) as client:
                ensure_locked_rubrics_for_publish(db, client, questions)
        except AIServiceError as exc:
            raise api_error(503, "AI_RUBRIC_UNAVAILABLE", f"Rubric 生成失败: {exc}")

    already_published = assignment.status == "published"
    assignment.status = "published"
    if assignment.published_at is None:
        assignment.published_at = utc_now()
    # 发布任务默认计入课程总评：只有带 offering_id 的班级任务才建分项，课程模板不建。
    binding = payload.gradebook_binding if payload else None
    if assignment.offering_id:
        from app.services import gradebook_service as grades
        grades.sync_binding(db, assignment.offering_id, current_user.id, 'assignment',
                            assignment.id, assignment.title, binding, 'regular')
    db.commit()
    db.refresh(assignment)
    revision, digest = assignment_publish.compute_assignment_revision(db, assignment)
    enabled = True if binding is None else bool(binding.enabled)
    destination, _ = assignment_publish.preview_gradebook_destination(
        db, assignment, enabled=enabled,
        category_key=(binding.category_key if binding is not None else None),
    )
    data = _assignment_with_summary(db, assignment).model_dump()
    data.update(
        revision=revision, digest=digest, already_published=already_published,
        gradebook_destination=destination,
    )
    return AssignmentPublishRead.model_validate(data)


def _cleanup_judge_questions_for_delete(db: Session, question_ids: list[int]) -> None:
    if not question_ids:
        return
    from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun
    from app.models.practice import PracticeProblem

    active_setup = db.scalar(
        select(AiGradingSetupJob.id).where(
            AiGradingSetupJob.question_kind == "assignment",
            AiGradingSetupJob.question_id.in_(question_ids),
            AiGradingSetupJob.stage.in_(("queued", "generating_rubric", "generating_test_groups")),
        ).limit(1)
    )
    if active_setup is not None:
        raise api_error(409, "AI_SETUP_IN_PROGRESS", "存在正在进行的 AI 配置任务，请等待完成后再删除")
    active_trial = db.scalar(
        select(RubricTrialRun.id).where(
            RubricTrialRun.question_kind == "assignment",
            RubricTrialRun.question_id.in_(question_ids),
            RubricTrialRun.status.in_(("queued", "running")),
        ).limit(1)
    )
    if active_trial is not None:
        raise api_error(409, "AI_TRIAL_IN_PROGRESS", "存在正在进行的试判任务，请等待完成后再删除")

    rubric_ids = db.scalars(
        select(QuestionRubric.id).where(QuestionRubric.judge_question_id.in_(question_ids))
    ).all()
    job_ids = db.scalars(
        select(AiGradingSetupJob.id).where(
            or_(
                and_(
                    AiGradingSetupJob.question_kind == "assignment",
                    AiGradingSetupJob.question_id.in_(question_ids),
                ),
                AiGradingSetupJob.draft_rubric_id.in_(rubric_ids) if rubric_ids else sa_false(),
            )
        )
    ).all()
    trial_conds = [
        and_(
            RubricTrialRun.question_kind == "assignment",
            RubricTrialRun.question_id.in_(question_ids),
        )
    ]
    if job_ids:
        trial_conds.append(RubricTrialRun.job_id.in_(job_ids))
    if rubric_ids:
        trial_conds.append(RubricTrialRun.draft_rubric_id.in_(rubric_ids))
    db.execute(delete(RubricTrialRun).where(or_(*trial_conds)))
    if job_ids:
        db.execute(delete(AiGradingSetupJob).where(AiGradingSetupJob.id.in_(job_ids)))
    db.execute(
        update(PracticeProblem)
        .where(PracticeProblem.source_judge_question_id.in_(question_ids))
        .values(source_judge_question_id=None)
    )
    db.execute(delete(JudgeGradingVersion).where(JudgeGradingVersion.judge_question_id.in_(question_ids)))
    db.execute(delete(QuestionRubric).where(QuestionRubric.judge_question_id.in_(question_ids)))


@router.delete("/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """仅删除无提交、无派生副本的草稿，绝不级联删除提交或成绩。"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    if assignment.status != "draft":
        raise api_error(409, "ASSIGNMENT_NOT_DRAFT", "仅草稿作业可删除")
    if _assignment_has_submissions(db, assignment_id):
        raise api_error(409, "ASSIGNMENT_HAS_SUBMISSIONS", "该作业已有学生提交记录，不可删除")
    if assignment.offering_id is not None:
        from app.services.gradebook_service import bound_column

        # Disabled columns still own the source and its manual entries.
        if bound_column(db, assignment.offering_id, 'assignment', assignment_id, current=True):
            raise api_error(409, "ASSIGNMENT_IN_USE",
                            "成绩簿仍引用该作业，请先从成绩簿配置中移除对应分项。已停用的分项需先重新启用。")
    # 教学班副本可能属于其他教师，和历史提交一样只检查是否存在。
    if db.scalar(
        select(1).where(Assignment.__table__.c.source_task_id == assignment_id)
        .limit(1).with_for_update(read=True)
    ) is not None:
        raise api_error(409, "ASSIGNMENT_IN_USE", "该作业仍被引用，无法删除")

    question_ids = db.scalars(
        select(JudgeQuestion.id).where(JudgeQuestion.assignment_id == assignment_id).with_for_update()
    ).all()
    if question_ids:
        _cleanup_judge_questions_for_delete(db, list(question_ids))
        db.execute(delete(JudgeQuestion).where(JudgeQuestion.id.in_(question_ids)))
    db.delete(assignment)
    db.commit()
    return None


@router.post("/{assignment_id}/unpublish", response_model=AssignmentRead)
def unpublish_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """取消发布：published → draft，学生端立即不可见；不解除已锁定 Rubric，再发布走现有门禁"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    if assignment.status != "published":
        raise api_error(409, "ASSIGNMENT_NOT_PUBLISHED", "仅已发布的作业可取消发布")
    assignment.status = "draft"
    db.commit()
    db.refresh(assignment)
    return assignment


@router.get("/{assignment_id}/questions", response_model=PaginatedResponse)
def list_questions(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assignment = require_assignment(assignment_id, db)
    course = db.get(Course, assignment.course_id)
    if current_user.role == 'student':
        require_student_assignment_access(db, assignment, current_user)
    elif not course or not can_access_course_content(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看题目")
    from app.services.environment_service import public_environment_summaries, resolve_effective_policy

    questions = db.scalars(select(JudgeQuestion).where(
        JudgeQuestion.assignment_id == assignment_id).order_by(JudgeQuestion.id)).all()
    summaries = public_environment_summaries(db, [
        (question.environment_version_id or assignment.environment_version_id,
         resolve_effective_policy(assignment, question))
        for question in questions
    ])
    items = []
    for question, summary in zip(questions, summaries, strict=True):
        data = JudgeQuestionRead.model_validate(question)
        data.environment_summary = summary
        items.append(data)
    return PaginatedResponse(items=items, page=1, page_size=len(items) or 20, total=len(items))


@router.post("/{assignment_id}/questions", response_model=JudgeQuestionRead, status_code=status.HTTP_201_CREATED)
def create_question(
    assignment_id: int,
    payload: JudgeQuestionCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    ensure_scoring_editable(db, assignment)
    data = payload.model_dump(exclude_unset=True)
    # JSON null 与未提供字段语义一致：新建编程题默认进入 active。
    if data.get("grading_mode") is None:
        data["grading_mode"] = "active"
    # Phase 4：环境字段显式传参——未提供时显式置 None 表示继承作业默认
    # （模型层惰性默认仅服务旧 ORM 创建路径，教师 API 路径显式接管）
    data.setdefault("environment_version_id", None)
    from app.services.environment_service import validate_environment_selection

    validate_environment_selection(db, data.get("environment_version_id"), settings=settings)
    question = JudgeQuestion(assignment_id=assignment_id, **data)
    db.add(question)
    db.commit()
    db.refresh(question)
    return question


@router.patch("/{assignment_id}/questions/{question_id}", response_model=JudgeQuestionRead)
def update_question(
    assignment_id: int,
    question_id: int,
    payload: JudgeQuestionUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    """更新作业编程题——要求教师所有权且评分配置处于可编辑状态"""
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    ensure_scoring_editable(db, assignment)
    question = db.get(JudgeQuestion, question_id)
    if not question or question.assignment_id != assignment_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在或不属于该作业")
    updates = payload.model_dump(exclude_unset=True)
    if "hidden_tests" in updates and updates["hidden_tests"] is None:
        updates["hidden_tests"] = ""
    # Phase 4：题目覆盖环境必须 available；None 表示继承作业默认
    from app.services.environment_service import validate_environment_selection

    if updates.get("environment_version_id") is not None:
        validate_environment_selection(db, updates["environment_version_id"], settings=settings)
    for key, value in updates.items():
        setattr(question, key, value)
    db.commit()
    db.refresh(question)
    return question


@router.delete("/{assignment_id}/questions/{question_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_question(
    assignment_id: int,
    question_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除作业编程题（TASK-017）。

    仅无任何提交的 draft 作业允许删除（已发布/有提交 → 409，复用评分可编辑守卫）；
    同一事务清理题目从属 Rubric 数据，不级联删除提交/成绩（守卫保证本路径无提交记录）。
    """
    assignment = require_assignment(assignment_id, db)
    ensure_assignment_manager(assignment, current_user, db)
    ensure_scoring_editable(db, assignment)
    question = db.get(JudgeQuestion, question_id)
    if not question or question.assignment_id != assignment_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在或不属于该作业")
    _cleanup_judge_questions_for_delete(db, [question_id])
    db.delete(question)
    db.commit()
    return None
