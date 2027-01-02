from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import ast
import keyword
import math
from pathlib import Path
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.api.courses import can_access_course_content, ensure_course_manager, require_course
from app.config import Settings, get_settings
from app.dependencies import get_current_user, get_db, get_redis_client, require_roles, PaginationParams, pagination
from app.errors import api_error
from app.models import (
    AcademicTerm, CodeGrade, Course, Exam, ExamAnswer, ExamGrade, ExamQuestion, ExamSubmission,
    CourseOffering,
    ManualScoreAudit, QuestionRubric, TeachingClass, User,
)
from app.schemas import CourseStudentImportResult, CourseStudentImportRow, ExamAnswerBatchRequest, ExamAnswerScoreUpdate, ExamCreate, ExamGradeRead, ExamQuestionCreate, ExamQuestionRead, ExamQuestionTeacherRead, ExamQuestionUpdate, ExamRead, ExamRetryRequest, ExamSampleRunRequest, ExamSessionRead, ExamSubmitPayload, ExamSubmitRequest, ExamSubmissionRead, ExamTakeoverRequest, ExamTimeExtensionRequest, PaginatedResponse, SampleRunResponse
from app.schemas.gradebook import ExamUpdateWithGradebook
from app.schemas.exam_timing import ExamTimingPrecheckRequest
from app.services.exam_service import build_proctor_overview, build_student_exam_session, build_student_exam_summary, create_question, delete_question, exam_max_score, extend_exam_submission, force_submit_exam_submission, get_my_grade, get_question, hash_client_identity, list_questions, record_exam_events, release_exam_review, require_exam_editable, retry_exam_submission as retry_exam_submission_service, save_answer, start_exam as svc_start_exam, student_exam_status, submit_exam as svc_submit_exam, takeover_exam_session, update_question, validate_publish
from app.services.exam_statistics_query import (
    eligible_exam_roster, exam_score_percentage, expected_exam_roster, frozen_exam_totals,
)
from app.services.exam_roster_service import (
    ENTERED_STATUSES, ENTRY_STATUSES, SUBMITTED_STATUSES, build_status_groups,
    derived_exam_status_expression, exam_roster_summaries, exam_roster_summary,
    normalize_status_filter, roster_payload,
)
from app.services.exam_timing_service import build_exam_timing_precheck
from app.services.statistics_service import GRADE_METRIC_KEYS, exam_score_aggregates, score_metrics
from app.services.time_utils import as_utc, utc_now
from app.services.audience_service import (
    effective_student_ids, exam_visible_condition, import_audience_students,
    parse_student_csv, populate_audience_cache, require_effective_audience,
    save_audience, student_in_exam_audience,
)
from app.worker.judge_worker import _run_docker_pytest, _status_from_pytest

from app.services.offering_service import (
    offering_read_only, require_student_task_write, task_content_manager, teacher_task_condition,
)


def _exam_read_only(db: Session, exam: Exam) -> bool:
    if not exam.offering_id:
        return False
    row = db.execute(
        select(CourseOffering, AcademicTerm, TeachingClass)
        .outerjoin(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .where(CourseOffering.id == exam.offering_id)
    ).first()
    if row is None:
        return True
    return bool(offering_read_only(*row))

def ensure_exam_manager(exam, user, db=None):
    from sqlalchemy.orm import object_session
    task_content_manager(db or object_session(exam), exam, user)

router = APIRouter(prefix="/exams", tags=["exams"])


def _client_fingerprint(request: Request, settings: Settings) -> tuple[str | None, str | None]:
    """监考事件的客户端标识一律以 HMAC 摘要落库，绝不保存 IP/UA 明文。"""
    from app.api.auth import _client_ip
    ip = _client_ip(request, settings)
    user_agent = request.headers.get("User-Agent")
    return hash_client_identity(settings, ip), hash_client_identity(settings, user_agent)


def _require_write_generation(payload: dict) -> int:
    """写入代次是必填参数：缺失即拒绝，绝不放行"漏带字段"的旧设备。"""
    value = payload.get("expected_write_generation")
    if value is None:
        raise api_error(
            422, "WRITE_GENERATION_REQUIRED",
            "缺少 expected_write_generation，请刷新页面后重试",
            fields={"expected_write_generation": ["该字段必填"]},
        )
    try:
        generation = int(value)
    except (TypeError, ValueError):
        raise api_error(422, "WRITE_GENERATION_REQUIRED", "expected_write_generation 必须是整数")
    if generation < 1:
        raise api_error(422, "WRITE_GENERATION_REQUIRED", "expected_write_generation 必须大于 0")
    return generation


def verify_student_reauth(request: Request, actor: User, password: str, redis,
                          settings: Settings, db: Session) -> None:
    """换机接管的二次验密：复用账号操作复核的 `reauth:{username}` 限流与计次/清零语义。

    先例 backend/app/api/account_management.py 的 verify_reauth（管理员与教师共用）；
    二者共用同一限流键，因此换机尝试与账号操作复核共享失败计次，不会成为绕过限流的旁路。
    """
    from app.api.auth import _client_ip
    from app.dependencies import get_current_payload
    from app.services import account_service as accounts
    from app.services.auth_service import (check_login_rate_limits, record_login_failure,
                                           reset_login_failures)
    from app.services.teaching_query_policy import lock_current_actor

    actor = lock_current_actor(db, actor)
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise api_error(401, "INVALID_TOKEN", "缺少有效访问令牌")

    def current_token():
        payload = get_current_payload(token, settings, redis)
        if payload["sub"] != str(actor.id) or payload.get("sv") != actor.session_version:
            raise api_error(401, "SESSION_REVOKED", "会话已失效，请重新登录")

    current_token()
    key = "reauth:" + actor.username
    ip = _client_ip(request, settings)
    check_login_rate_limits(redis, settings, key, ip)
    try:
        accounts.verify_current(actor, password)
    except Exception:
        record_login_failure(redis, settings, key, ip)
        raise
    # 密码校验期间会话可能被登出/过期：校验成功后再次确认令牌有效，绝不把凭据交给失效会话。
    current_token()
    reset_login_failures(redis, key)


def _nulls_last_order(column, *, descending: bool = False):
    """Return a portable NULLS LAST ordering for MySQL and SQLite.

    SQLAlchemy's ``nullslast()`` emits ``NULLS LAST``.  PostgreSQL accepts
    that syntax, but MySQL does not, so use a boolean CASE key first and then
    the requested direction for the actual value.
    """

    value_order = column.desc() if descending else column.asc()
    return (
        case((column.is_(None), 1), else_=0).asc(),
        value_order,
    )


def _grade_sort_expressions() -> dict[str, tuple]:
    """Build the grade list ordering map without dialect-specific SQL."""

    score_desc = (*_nulls_last_order(ExamSubmission.score, descending=True), User.id.asc())
    score_asc = (*_nulls_last_order(ExamSubmission.score), User.id.asc())
    submitted_time = (*_nulls_last_order(ExamSubmission.submitted_at, descending=True), User.id.asc())
    name = (*_nulls_last_order(User.real_name), User.id.asc())
    return {
        "score_desc": score_desc,
        "score-desc": score_desc,
        "score_asc": score_asc,
        "score-asc": score_asc,
        "time": submitted_time,
        "name": name,
    }


def require_exam(exam_id: int, db: Session) -> Exam:
    exam = db.get(Exam, exam_id)
    if not exam:
        raise api_error(404, "EXAM_NOT_FOUND", "考试不存在")
    return exam


def _enforce_timing_precheck(
    *, timing_mode: str | None, duration_minutes: int | None,
    start_at: datetime | None, end_at: datetime | None,
    strict_timing: bool, acknowledge_short_window: bool,
) -> dict:
    """短窗口预检与显式确认。

    默认（``strict_timing=False``）不拦截任何既有创建/发布流程，只返回预检结果
    供调用方使用；新前端传 ``strict_timing=true`` 时，窗口无效返回
    ``EXAM_TIMING_INVALID``，短窗口未显式确认返回
    ``EXAM_SHORT_WINDOW_UNCONFIRMED``；带 ``acknowledge_short_window=true``
    即可有意保留短窗口。
    """
    precheck = build_exam_timing_precheck(
        timing_mode=timing_mode or "unified",
        duration_minutes=duration_minutes or 60,
        start_at=start_at,
        end_at=end_at,
    )
    if not strict_timing:
        return precheck
    if not precheck["valid"]:
        messages = [item["message"] for item in precheck["errors"]]
        fields = {}
        for item in precheck["errors"]:
            for name in item.get("fields", []):
                fields[name] = [item["message"]]
        raise api_error(
            422, "EXAM_TIMING_INVALID", "；".join(messages) or "考试时间窗口无效", fields=fields,
        )
    if precheck["short_window"] and not acknowledge_short_window:
        message = precheck["warnings"][0]["message"]
        raise api_error(
            422, "EXAM_SHORT_WINDOW_UNCONFIRMED",
            message + " 请调整考试时长或延长窗口，或显式确认保留短窗口。",
            fields={"acknowledge_short_window": [message]},
        )
    return precheck


def _student_exam_allowed(exam: Exam, student: User, db: Session) -> bool:
    """任务白名单学生可以不选课；其他学生仍需课程访问权限。"""
    if student_in_exam_audience(db, exam, student.id):
        return True
    return bool(exam.course and can_access_course_content(exam.course, student, db))


def _with_submission_aliases(session: dict) -> dict:
    """兼容旧客户端的顶层提交字段，并以规范化后的嵌套值为唯一来源。"""
    submission = session.get("submission") or {}
    session.update({
        "id": submission.get("id"),
        "status": submission.get("status"),
        "expires_at": submission.get("expires_at"),
        "score": submission.get("score"),
    })
    return session


def _exam_device_cookie_name(exam_id: int) -> str:
    return f"dai_exam_device_{exam_id}"


def _set_exam_device_cookie(response: Response, exam_id: int, token: str,
                            settings: Settings) -> None:
    response.set_cookie(
        key=_exam_device_cookie_name(exam_id), value=token,
        path=f"/api/v1/exams/{exam_id}", httponly=True,
        secure=settings.environment == "production", samesite="strict",
    )


def _delete_exam_device_cookie(response: Response, exam_id: int,
                               settings: Settings) -> None:
    response.delete_cookie(
        key=_exam_device_cookie_name(exam_id), path=f"/api/v1/exams/{exam_id}",
        httponly=True, secure=settings.environment == "production", samesite="strict",
    )


def _with_exam_device_access(payload: dict, *, exam_id: int, request: Request,
                             db: Session, token_override: str | None = None) -> dict:
    submission_payload = payload.get("submission")
    if not submission_payload or submission_payload.get("status") != "started":
        payload["can_write"] = False
        payload["takeover_required"] = False
        return payload
    submission = db.get(ExamSubmission, submission_payload.get("id"))
    token = token_override or request.cookies.get(_exam_device_cookie_name(exam_id))
    can_write = False
    if submission is not None and submission.active_device_token_hash and token:
        import hashlib
        import secrets
        actual = hashlib.sha256(token.encode("utf-8")).hexdigest()
        can_write = secrets.compare_digest(submission.active_device_token_hash, actual)
    payload["can_write"] = can_write
    payload["takeover_required"] = not can_write
    return payload


def _submitted_ids(db: Session, exams: list[Exam], student_id: int) -> set[int]:
    """批量计算学生已提交的考试 id 集合，避免逐考试 N+1 查询。

    语义与 dashboard 待办判定一致：存在 submitted/grading/graded 任一状态的
    提交记录即视为已考。
    """
    if not exams:
        return set()
    exam_ids = [e.id for e in exams]
    return set(
        db.scalars(
            select(ExamSubmission.exam_id).where(
                ExamSubmission.exam_id.in_(exam_ids),
                ExamSubmission.student_id == student_id,
                ExamSubmission.status.in_(("submitted", "grading", "graded", "review_required")),
            )
        ).all()
    )


@router.get("", response_model=PaginatedResponse)
def list_exams(
    q: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    phase: str | None = None,
    exam_kind: str | None = None,
    course_id: int | None = None,
    academic_term_id: int | None = None,
    offering_id: int | None = None,
    sort: str = "updated_desc",
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    server_now = utc_now()
    query = (
        select(Exam)
        .join(Course, Exam.course_id == Course.id)
        .outerjoin(CourseOffering, Exam.offering_id == CourseOffering.id)
        .outerjoin(AcademicTerm, CourseOffering.academic_term_id == AcademicTerm.id)
        .outerjoin(TeachingClass, CourseOffering.teaching_class_id == TeachingClass.id)
    )
    if current_user.role == "student":
        query = (
            query.where(Exam.status == "published")
            .where(Course.status == "published")
            .where(exam_visible_condition(current_user.id))
        )
    elif current_user.role == "teacher":
        query = query.where(or_(teacher_task_condition(Exam, current_user.id), and_(Exam.offering_id.is_(None), Course.teacher_id == current_user.id)))
    elif current_user.role != "admin":
        # Any unsupported role: empty
        query = query.where(Exam.id == -1)
    if q and q.strip():
        like = f"%{q.strip()}%"
        if current_user.role == "student":
            query = query.where(or_(Exam.title.ilike(like), Course.title.ilike(like)))
        else:
            query = query.where(or_(
                Exam.title.ilike(like),
                Course.title.ilike(like),
                CourseOffering.code.ilike(like),
                CourseOffering.name.ilike(like),
                AcademicTerm.name.ilike(like),
            ))
    if course_id is not None:
        query = query.where(Exam.course_id == course_id)
    if offering_id is not None:
        query = query.where(Exam.offering_id == offering_id)
    if academic_term_id is not None:
        query = query.where(Exam.offering_id.in_(
            select(CourseOffering.id).where(CourseOffering.academic_term_id == academic_term_id)
        ))
    if exam_kind is not None and str(exam_kind).strip():
        normalized_kind = str(exam_kind).strip().lower()
        if normalized_kind not in ("quiz", "midterm", "final", "other"):
            raise api_error(422, "INVALID_EXAM_KIND_FILTER", "考试类型筛选值无效")
        query = query.where(Exam.exam_kind == normalized_kind)
    if status_filter:
        normalized_status = status_filter.strip().lower()
        if normalized_status == "draft":
            query = query.where(Exam.status == "draft")
        elif normalized_status == "ended":
            query = query.where(
                Exam.status == "published",
                Exam.end_at.is_not(None),
                Exam.end_at <= server_now,
            )
        elif normalized_status == "published":
            query = query.where(
                Exam.status == "published",
                or_(Exam.end_at.is_(None), Exam.end_at > server_now),
            )
        else:
            raise api_error(422, "INVALID_EXAM_STATUS_FILTER", "考试状态筛选值无效")
    if phase is not None and str(phase).strip():
        normalized_phase = str(phase).strip().lower()
        if normalized_phase not in ("active", "upcoming"):
            raise api_error(422, "INVALID_EXAM_PHASE_FILTER", "考试阶段筛选值无效")
        # 仅细分已发布且未结束的考试：upcoming=尚未开考，active=已开考（含未设开考时间）。
        query = query.where(
            Exam.status == "published",
            or_(Exam.end_at.is_(None), Exam.end_at > server_now),
        )
        if normalized_phase == "upcoming":
            query = query.where(Exam.start_at.is_not(None), Exam.start_at > server_now)
        else:
            query = query.where(or_(Exam.start_at.is_(None), Exam.start_at <= server_now))
    sort_expressions = {
        "updated": (Exam.updated_at.desc(), Exam.id.desc()),
        "updated_desc": (Exam.updated_at.desc(), Exam.id.desc()),
        "updated_asc": (Exam.updated_at.asc(), Exam.id.asc()),
        "title": (Exam.title.asc(), Exam.id.asc()),
        "title_asc": (Exam.title.asc(), Exam.id.asc()),
        "title_desc": (Exam.title.desc(), Exam.id.desc()),
        "id": (Exam.id.asc(),),
    }
    if sort not in sort_expressions:
        raise api_error(422, "INVALID_EXAM_SORT", "考试排序值无效")
    # TASK-022：窗口函数一次取回总数，避免额外的 count 查询；
    # joinedload 预取 course，避免逐项惰性加载
    rows = db.execute(
        query.options(joinedload(Exam.course))
        .add_columns(
            CourseOffering.code.label("_offering_code"),
            CourseOffering.name.label("_offering_name"),
            TeachingClass.name.label("_teaching_class_name"),
            AcademicTerm.name.label("_term_name"),
            func.count().over().label("_total"),
        )
        .order_by(*sort_expressions[sort])
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = rows[0]._total if rows else 0
    if page > 1 and not rows:
        # 越界空页没有窗口计数；沿用原查询的角色范围与筛选条件，避免误报总数为零。
        total = db.scalar(query.with_only_columns(func.count(Exam.id))) or 0
    exams = [row.Exam for row in rows]
    offering_meta = {
        row.Exam.id: {
            "offering_code": row._offering_code,
            "offering_name": row._offering_name,
            "class_name": row._offering_name or row._teaching_class_name,
            "term_name": row._term_name,
        }
        for row in rows
    }
    populate_audience_cache(db, task_type="exam", tasks=exams)
    student_submissions = {}
    if current_user.role == "student" and exams:
        rows = db.scalars(select(ExamSubmission).where(
            ExamSubmission.student_id == current_user.id,
            ExamSubmission.exam_id.in_([exam.id for exam in exams]),
        )).all()
        student_submissions = {submission.exam_id: submission for submission in rows}
    # TASK-022：一次批量聚合题数/参与人数/应参加人数/最高分，避免逐考试 N+1。
    # 目标：列表 SQL 数不随 N 线性增长（每页 ≤5 次）。
    # 学生视图只需最高分（其余统计仅教师/管理员列表展示），按角色裁剪聚合。
    exam_ids = [exam.id for exam in exams]
    agg_maps = {}
    if exam_ids:
        question_rows = db.execute(
            select(
                ExamQuestion.exam_id,
                func.count(),
                func.coalesce(func.sum(ExamQuestion.points), 0.0),
            )
            .where(ExamQuestion.exam_id.in_(exam_ids))
            .group_by(ExamQuestion.exam_id)
        ).all()
        agg_maps["question"] = {row[0]: row[1] for row in question_rows}
        agg_maps["max_score"] = {row[0]: float(row[2]) for row in question_rows}
    snapshots: dict[int, dict] = {}
    if exam_ids and current_user.role != "student":
        # 统一名单/状态快照：一次批量 SQL 覆盖本页全部考试，固定同一 server_now。
        snapshots = exam_roster_summaries(db, exam_ids, now=server_now)

    items = []
    for exam in exams:
        if current_user.role == "student":
            data = build_student_exam_summary(
                exam, student_submissions.get(exam.id), db, server_now,
                max_scores=agg_maps.get("max_score", {}),
            )
        else:
            data = ExamRead.model_validate(exam).model_dump()
            meta = offering_meta.get(exam.id, {})
            data.update({
                "course_title": exam.course.title if exam.course else "",
                "course_code": exam.course.code if exam.course else None,
                "offering_code": meta.get("offering_code"),
                "offering_name": meta.get("offering_name"),
                "class_name": meta.get("class_name"),
                "term_name": meta.get("term_name"),
                "question_count": agg_maps.get("question", {}).get(exam.id, 0),
                "created_at": exam.created_at,
                "updated_at": exam.updated_at,
                "max_score": agg_maps.get("max_score", {}).get(exam.id, 0.0),
                "server_now": server_now,
            })
            snapshot = snapshots.get(exam.id)
            if snapshot is not None:
                data.update(roster_payload(snapshot))
            else:
                # 理论不可达：本页考试必在批量快照中；保守返回零值而非崩溃。
                data.update({
                    "eligible_count": 0, "expected_count": 0, "total_people_count": 0,
                    "out_of_roster_count": 0, "not_entered_count": 0, "scheduled_count": 0,
                    "ready_count": 0, "in_progress_count": 0, "submitted_total": 0,
                    "submitted_breakdown": {key: 0 for key in ("submitted", "grading", "review_required", "graded")},
                    "missed_count": 0, "graded_count": 0, "participant_count": 0,
                    "submitted_count": 0, "status_counts": {}, "out_of_roster_status_counts": {},
                    "groups": [], "as_of": server_now,
                })
        items.append(data)
    return PaginatedResponse(items=items, page=page, page_size=page_size, total=total)


@router.post("", response_model=ExamRead, status_code=status.HTTP_201_CREATED)
def create_exam(
    payload: ExamCreate,
    strict_timing: bool = Query(default=False),
    acknowledge_short_window: bool = Query(default=False),
    db: Session = Depends(get_db),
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
    # 短窗口预检：默认不拦截既有创建（旧客户端兼容）；strict_timing=true 时
    # 校验窗口并要求对短窗口显式确认。
    _enforce_timing_precheck(
        timing_mode=payload.timing_mode, duration_minutes=payload.duration_minutes,
        start_at=payload.start_at, end_at=payload.end_at,
        strict_timing=strict_timing, acknowledge_short_window=acknowledge_short_window,
    )
    # 创建考试时强制 draft，发布需通过 update 接口触发 validate_publish()
    exam_data = payload.model_dump()
    exam_data["status"] = "draft"
    audience_mode = exam_data.pop("audience_mode")
    audience_class_ids = exam_data.pop("audience_class_ids")
    whitelist_student_ids = exam_data.pop("whitelist_student_ids")
    excluded_student_ids = exam_data.pop("excluded_student_ids")
    if exam_data.get("show_answers_after_review"):
        exam_data["show_questions_after_review"] = True
    if exam_data.get("show_score_after_grading"):
        exam_data["score_published_at"] = utc_now()
    exam = Exam(**exam_data, created_by_id=current_user.id)
    db.add(exam)
    db.flush()
    save_audience(
        db, task_type="exam", task_id=exam.id, course=course,
        audience_mode=audience_mode, audience_class_ids=audience_class_ids,
        whitelist_student_ids=whitelist_student_ids, excluded_student_ids=excluded_student_ids,
        actor_id=current_user.id,
    )
    db.commit()
    db.refresh(exam)
    return exam


@router.post("/timing-precheck")
def timing_precheck(
    payload: ExamTimingPrecheckRequest,
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """短窗口预检（只读）：返回时间字段语义、最早入场者可用时长与修正建议。"""
    return build_exam_timing_precheck(
        timing_mode=payload.timing_mode, duration_minutes=payload.duration_minutes,
        start_at=payload.start_at, end_at=payload.end_at,
    )


@router.get("/{exam_id}/timing-precheck")
def exam_timing_precheck(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    return build_exam_timing_precheck(
        timing_mode=exam.timing_mode or "unified", duration_minutes=exam.duration_minutes,
        start_at=exam.start_at, end_at=exam.end_at,
    )


@router.get("/{exam_id}", response_model=ExamRead)
def get_exam(exam_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    exam = require_exam(exam_id, db)
    if not can_access_course_content(exam.course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该考试")
    if current_user.role == "student" and exam.status != "published":
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布")
    if current_user.role == "student":
        if not _student_exam_allowed(exam, current_user, db):
            raise api_error(403, "FORBIDDEN", "没有权限查看该考试")
        if not student_in_exam_audience(db, exam, current_user.id):
            raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")
        submission = db.scalar(select(ExamSubmission).where(
            ExamSubmission.exam_id == exam.id,
            ExamSubmission.student_id == current_user.id,
        ))
        return build_student_exam_summary(exam, submission, db)
    data = ExamRead.model_validate(exam).model_dump()
    data["max_score"] = exam_max_score(exam.id, db)
    return data


@router.patch("/{exam_id}", response_model=ExamRead)
def update_exam(
    exam_id: int,
    payload: ExamUpdateWithGradebook,
    strict_timing: bool = Query(default=False),
    acknowledge_short_window: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    db.refresh(exam, with_for_update=True)
    previous_status = exam.status
    previous_score_visible = bool(exam.show_score_after_grading)
    previous_end_at = exam.end_at
    changes = payload.model_dump(exclude_unset=True)
    changes.pop("gradebook_binding", None)
    if any(k in changes and changes[k] != getattr(exam, k) for k in ('makeup_for_id', 'makeup_rule')):
        if previous_status != 'draft' or exam.review_released_at:
            raise api_error(409, 'MAKEUP_LOCKED', '发布后不能修改补考关联与规则')
        from app.services import gradebook_service as grades
        parent_id = changes.get('makeup_for_id', exam.makeup_for_id)
        rule = changes.get('makeup_rule', exam.makeup_rule)
        if bool(parent_id) != bool(rule):
            raise api_error(422, 'MAKEUP_RULE', '请选择正考和补考规则')
        if parent_id:
            grades.validate_makeup(db, exam, parent_id)
    audience_updates = {key: changes.pop(key) for key in (
        "audience_mode", "audience_class_ids", "whitelist_student_ids", "excluded_student_ids",
    ) if key in changes}
    has_attempts = db.scalar(select(ExamSubmission.id).where(ExamSubmission.exam_id == exam_id).limit(1)) is not None
    if exam.review_released_at and (
        changes.get('status', exam.status) != exam.status or
        any(k in changes and as_utc(changes[k]) != as_utc(getattr(exam, k)) for k in ('start_at', 'end_at'))
    ):
        raise api_error(409, "REVIEW_RELEASED", "已发布讲评，不能重新开放试卷，请另建补考")
    previous_mode = exam.audience_mode
    if has_attempts:
        duration_changed = "duration_minutes" in changes and changes["duration_minutes"] != exam.duration_minutes
        start_changed = "start_at" in changes and as_utc(changes["start_at"]) != as_utc(exam.start_at)
        if duration_changed or start_changed:
            raise api_error(409, "EXAM_ALREADY_STARTED", "已有学生开始考试，不能修改开始时间或考试时长")
        if changes.get("status") == "draft":
            raise api_error(409, "EXAM_ALREADY_STARTED", "已有学生开始考试，不能取消发布")
        if "end_at" in changes:
            if changes["end_at"] is None or (exam.end_at is not None and as_utc(changes["end_at"]) < as_utc(exam.end_at)):
                raise api_error(409, "EXAM_ALREADY_STARTED", "已有学生开始考试，最晚进入时间只能延后")
    if changes.get("show_answers_after_review"):
        changes["show_questions_after_review"] = True
    if previous_status == "published":
        # 发布后锁定时间模式 / 乱序 / 时长：已下发的会话不能被中途改写；
        # 需要延时走带审计与事件留痕的 submissions/{id}/extend 入口。
        locked = [
            key for key in ("timing_mode", "shuffle_questions", "shuffle_options", "duration_minutes")
            if key in changes and changes[key] != getattr(exam, key)
        ]
        if locked:
            raise api_error(
                422, "EXAM_SETTING_LOCKED",
                "考试已发布，时间模式、乱序开关与考试时长不能修改；如需延长作答时间请使用延时入口",
                fields={key: ["发布后锁定"] for key in locked},
            )
    timing_touched = any(
        key in changes for key in ("timing_mode", "duration_minutes", "start_at", "end_at")
    ) or changes.get("status") == "published"
    if strict_timing and timing_touched:
        _enforce_timing_precheck(
            timing_mode=changes.get("timing_mode", exam.timing_mode),
            duration_minutes=changes.get("duration_minutes", exam.duration_minutes),
            start_at=changes["start_at"] if "start_at" in changes else exam.start_at,
            end_at=changes["end_at"] if "end_at" in changes else exam.end_at,
            strict_timing=strict_timing, acknowledge_short_window=acknowledge_short_window,
        )
    for key, value in changes.items():
        setattr(exam, key, value)
    if (
        exam.timing_mode == "unified"
        and "end_at" in changes
        and exam.end_at is not None
        and (previous_end_at is None or as_utc(exam.end_at) > as_utc(previous_end_at))
    ):
        from datetime import timedelta as _timedelta

        new_end_at = as_utc(exam.end_at)
        started_subs = db.scalars(
            select(ExamSubmission)
            .where(ExamSubmission.exam_id == exam_id, ExamSubmission.status == "started")
            .order_by(ExamSubmission.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        for sub in started_subs:
            if sub.started_at is None:
                continue
            candidate = min(
                as_utc(sub.started_at) + _timedelta(minutes=exam.duration_minutes),
                new_end_at,
            )
            if sub.expires_at is None or candidate > as_utc(sub.expires_at):
                sub.expires_at = candidate
    if exam.show_score_after_grading and not previous_score_visible:
        exam.score_published_at = utc_now()
    if audience_updates:
        # 已发布且有学生开始后：禁止切换基础模式，且不能移除已开始的学生
        if previous_status == "published" and has_attempts:
            if audience_updates.get("audience_mode", previous_mode) != previous_mode:
                raise api_error(409, "EXAM_AUDIENCE_MODE_LOCKED", "已有学生开始考试，不能切换考生基础范围")
            current_ids = set()
            from app.services.audience_service import effective_student_ids
            current_ids = effective_student_ids(db, task_type="exam", task_id=exam_id, course=exam.course)
        current = {
            "audience_mode": previous_mode,
            "audience_class_ids": exam.audience_class_ids,
            "whitelist_student_ids": exam.whitelist_student_ids,
            "excluded_student_ids": exam.excluded_student_ids,
        }
        current.update(audience_updates)
        save_audience(
            db, task_type="exam", task_id=exam_id, course=exam.course,
            actor_id=current_user.id, **current,
        )
        if previous_status == "published" and has_attempts:
            started_ids = set(db.scalars(
                select(ExamSubmission.student_id).where(ExamSubmission.exam_id == exam_id)
            ).all())
            new_ids = set()
            from app.services.audience_service import effective_student_ids as _effective_ids
            new_ids = _effective_ids(db, task_type="exam", task_id=exam_id, course=exam.course)
            removed_started = (current_ids - new_ids) & started_ids
            if removed_started:
                raise api_error(409, "EXAM_AUDIENCE_STUDENT_STARTED", "不能移除已经开始考试的学生")
    # 发布时强制校验
    if exam.status == "published":
        if exam.makeup_for_id:
            from app.services import gradebook_service as grades
            grades.validate_makeup(db, exam, exam.makeup_for_id)
        # 已发布题目不可修改。旧卷调整公开策略或延时不能被新建试题的精度限制拦截。
        validate_publish(exam, db, allow_legacy_points=previous_status == "published")
        require_effective_audience(db, task_type="exam", task_id=exam.id, course=exam.course)
        if previous_status != "published":
            from app.services.grading_version_service import require_task_grading_versions_for_publish
            require_task_grading_versions_for_publish(db, question_kind="exam", questions=exam.questions)
        # AI 评分门禁只在草稿首次发布时执行；之后调整公开策略或延后
        # 最晚进入时间不应因为运行期配置变化而被无关门禁阻塞。
        code_questions = db.scalars(
            select(ExamQuestion).where(
                ExamQuestion.exam_id == exam_id,
                ExamQuestion.question_type == "code",
                ExamQuestion.grading_mode != "legacy",
            ).order_by(ExamQuestion.order_index)
        ).all()
        if code_questions and previous_status != "published":
            if not settings.ai_ready:
                raise api_error(503, "AI_NOT_READY", "发布含 AI 评分的考试需要配置 DAI_AI_API_KEY")
            missing = []
            for position, question in enumerate(code_questions, start=1):
                locked = db.scalar(select(QuestionRubric.id).where(
                    QuestionRubric.exam_question_id == question.id,
                    QuestionRubric.status == "locked",
                ).limit(1))
                if locked is None:
                    missing.append(str(position))
            if missing:
                raise api_error(422, "AI_RUBRIC_REQUIRED", "以下编程题尚未锁定 Rubric：第 " + "、".join(missing) + " 题")
        # 首次发布时按 exam_kind 自动归入成绩册分类；重复发布不会产生第二个分项。
        if exam.offering_id and not exam.makeup_for_id and (
                previous_status != 'published' or (payload.gradebook_binding and 'status' in changes)):
            from app.services import gradebook_service as grades

            binding = payload.gradebook_binding
            grades.sync_binding(db, exam.offering_id, current_user.id, 'exam', exam.id,
                                exam.title, binding, grades.EXAM_CATEGORY_BY_KIND.get(exam.exam_kind))
    db.commit()
    db.refresh(exam)
    return exam


@router.post("/{exam_id}/audience/import", response_model=CourseStudentImportResult)
def import_exam_audience(
    exam_id: int,
    kind: str = "include",
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """CSV 导入考试范围白名单（include）或排除名单（exclude）。"""
    if kind not in ("include", "exclude"):
        raise api_error(422, "INVALID_AUDIENCE_KIND", "kind 必须为 include 或 exclude")
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    from app.services.audience_service import read_bounded_audience_csv

    content = read_bounded_audience_csv(file)
    rows, error = parse_student_csv(content)
    if error:
        raise api_error(422, "CSV_INVALID", error)
    result = import_audience_students(db, task_type="exam", task_id=exam.id, kind=kind, rows=rows)
    return CourseStudentImportResult(
        created=result["created"], updated=result["updated"], skipped=result["skipped"],
        errors=[CourseStudentImportRow(**row) for row in result["errors"]],
    )


@router.get("/{exam_id}/session", response_model=ExamSessionRead)
def get_exam_session(
    exam_id: int,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("student")),
):
    exam = require_exam(exam_id, db)
    if exam.status != "published" or not _student_exam_allowed(exam, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    if not student_in_exam_audience(db, exam, current_user.id):
        raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")
    payload = _with_submission_aliases(
        build_student_exam_session(exam, current_user, db, settings=settings)
    )
    return _with_exam_device_access(payload, exam_id=exam_id, request=request, db=db)


@router.post(
    "/{exam_id}/questions/{question_id}/sample-run",
    response_model=SampleRunResponse,
)
def run_exam_public_cases(
    exam_id: int,
    question_id: int,
    payload: ExamSampleRunRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("student")),
):
    """运行考试编程题的公开样例，不读取隐藏测试、不产生正式评分。"""
    exam = require_exam(exam_id, db)
    exam = require_student_task_write(db, exam, current_user)
    if exam.status != "published" or not _student_exam_allowed(exam, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    if not student_in_exam_audience(db, exam, current_user.id):
        raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")

    submission = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam_id,
        ExamSubmission.student_id == current_user.id,
    ).with_for_update().execution_options(populate_existing=True))
    now = utc_now()
    if not submission or submission.status != "started":
        raise api_error(403, "EXAM_NOT_STARTED", "考试未开始或已结束")
    from app.services.exam_service import require_exam_device_write
    require_exam_device_write(
        db, submission, expected_write_generation=payload.expected_write_generation,
        device_token=request.cookies.get(_exam_device_cookie_name(exam_id)),
        source="sample_run",
    )
    if submission.expires_at and as_utc(submission.expires_at) <= now:
        raise api_error(403, "EXAM_EXPIRED", "考试已过期")

    question = db.get(ExamQuestion, question_id)
    if not question or question.exam_id != exam_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
    if question.question_type != "code":
        raise api_error(422, "QUESTION_TYPE_INVALID", "仅编程题支持运行自测")

    public_cases = question.public_cases or []
    if not public_cases:
        return SampleRunResponse(output="", status="no_public_cases", execution_time_ms=0)
    function_name = str((question.teacher_constraints or {}).get("require_function") or "")
    if not function_name:
        try:
            tree = ast.parse(question.starter_code or "")
            function_name = next(
                node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
        except (SyntaxError, StopIteration):
            function_name = ""
    if not function_name.isidentifier() or keyword.iskeyword(function_name):
        raise api_error(422, "PUBLIC_CASES_INVALID", "题目未配置有效的公开样例入口函数")

    from app.services.public_case_assertions import render_public_case_suite

    test_lines = [f"from user_code import {function_name}", ""]
    test_lines.extend(render_public_case_suite(function_name, public_cases).splitlines())

    timeout_seconds = max(
        min(math.ceil((question.time_limit_ms or 10_000) / 1000), settings.judge_timeout_seconds),
        1,
    )
    memory_mb = question.memory_limit_mb or settings.judge_memory_limit_mb
    # Sample execution has no database completion write. Release teaching locks
    # before the potentially slow Docker call using these frozen scalar inputs.
    db.commit()
    from app.worker.judge_worker import _make_work_dir, _settings_path_or_none

    work_root = _settings_path_or_none(settings.judge_work_dir)
    host_root = _settings_path_or_none(settings.judge_host_work_dir)
    cleanup = None
    try:
        if work_root is not None:
            workdir, cleanup = _make_work_dir(work_root, "dai-exam-sample-")
            host_workdir = (
                host_root / workdir.relative_to(work_root)
                if host_root is not None
                else workdir
            )
        else:
            temp_dir = tempfile.TemporaryDirectory(prefix="dai-exam-sample-")
            workdir = Path(temp_dir.name)
            host_workdir = workdir
            cleanup = temp_dir.cleanup
        (workdir / "user_code.py").write_text(payload.code, encoding="utf-8")
        (workdir / "test_public_cases.py").write_text("\n".join(test_lines) + "\n", encoding="utf-8")
        try:
            stdout, stderr, returncode, elapsed_ms = _run_docker_pytest(
                workdir,
                settings,
                timeout_seconds,
                memory_mb,
                test_filename="test_public_cases.py",
                host_workdir=host_workdir,
            )
        except FileNotFoundError:
            raise api_error(503, "JUDGE_UNAVAILABLE", "判题服务不可用（Docker 未就绪）")
    finally:
        if cleanup:
            cleanup()

    run_status, _score = _status_from_pytest(returncode, stdout, stderr)
    output = f"{stdout}\n{stderr}"[:20_000]
    return SampleRunResponse(output=output, status=run_status, execution_time_ms=elapsed_ms)


@router.post("/{exam_id}/start", response_model=ExamSessionRead, status_code=status.HTTP_201_CREATED)
def start_exam(
    exam_id: int,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("student")),
):
    exam = require_exam(exam_id, db)
    course = db.get(Course, exam.course_id)
    if not course or not _student_exam_allowed(exam, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限参加该考试")
    if exam.status != "published":
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布")
    if not student_in_exam_audience(db, exam, current_user.id):
        raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")

    existing = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam_id,
        ExamSubmission.student_id == current_user.id,
    ))
    # 只有首次开始受全局进入窗口限制。开始请求若因断网重试，已有进行中记录
    # 仍可幂等恢复，不能因为此时已过最晚进入时间而丢失会话。
    from app.services.time_utils import as_utc, utc_now
    now = utc_now()
    if existing is None:
        if exam.start_at is not None and as_utc(exam.start_at) > now:
            raise api_error(403, "EXAM_NOT_STARTED", "考试尚未开始")
        if exam.end_at is not None and as_utc(exam.end_at) <= now:
            raise api_error(403, "EXAM_EXPIRED", "考试已结束")

    started, issued_token = svc_start_exam(
        exam, current_user, db, settings=settings, return_device_token=True,
    )
    if issued_token:
        _set_exam_device_cookie(response, exam_id, issued_token, settings)
    result = _with_submission_aliases(
        build_student_exam_session(exam, current_user, db, settings=settings)
    )
    return _with_exam_device_access(result, exam_id=exam_id, request=request, db=db,
                                    token_override=issued_token)


@router.post("/{exam_id}/takeover", status_code=status.HTTP_200_OK)
def takeover_exam(
    exam_id: int,
    payload: ExamTakeoverRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis=Depends(get_redis_client),
    current_user: User = Depends(require_roles("student")),
):
    """学生二次验密后换机接管：旧设备立即失去答题写入权限，剩余时间不重置。"""
    exam = require_exam(exam_id, db)
    if exam.status != "published" or not can_access_course_content(exam.course, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    if not _student_exam_allowed(exam, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限参加该考试")
    if not student_in_exam_audience(db, exam, current_user.id):
        raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")
    verify_student_reauth(request, current_user, payload.current_password, redis, settings, db)
    exam = require_student_task_write(db, exam, current_user)
    ip_hash, ua_hash = _client_fingerprint(request, settings)
    result = takeover_exam_session(
        db, exam, current_user,
        expected_write_generation=payload.expected_write_generation,
        device_id=payload.device_id, ip_hash=ip_hash, ua_hash=ua_hash,
        settings=settings,
    )
    token = result.get("submission", {}).pop("device_token", None)
    if not token:
        raise api_error(500, "DEVICE_CREDENTIAL_MISSING", "换机凭证未能生成，请重试")
    _set_exam_device_cookie(response, exam_id, token, settings)
    result["can_write"] = True
    result["takeover_required"] = False
    return result


@router.post("/{exam_id}/submit", response_model=ExamSessionRead, status_code=status.HTTP_201_CREATED)
def submit_exam(
    exam_id: int,
    payload: ExamSubmitPayload,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("student")),
):
    # A received submission remains an idempotent read even after the offering
    # is archived or its audience changes. First prove ownership of a terminal
    # attempt; only then opt into the narrow historical task projection.
    completed = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam_id,
        ExamSubmission.student_id == current_user.id,
        ExamSubmission.status.in_(("submitted", "grading", "graded", "review_required")),
    ))
    if completed is not None:
        historical_exam = db.scalar(select(Exam).where(Exam.id == exam_id)
                                    .execution_options(teaching_history=True))
        if historical_exam is not None:
            _delete_exam_device_cookie(response, exam_id, settings)
            result = _with_submission_aliases(
                build_student_exam_session(historical_exam, current_user, db, settings=settings))
            return _with_exam_device_access(result, exam_id=exam_id, request=request, db=db)
    exam = require_exam(exam_id, db)
    course = db.get(Course, exam.course_id)
    if not course or not _student_exam_allowed(exam, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限提交该考试")
    if exam.status != "published":
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布")
    if not student_in_exam_audience(db, exam, current_user.id):
        raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")
    # 必须有提交记录（至少 started），已 grading/graded/submitted 由 service 层幂等处理
    sub = db.scalar(
        select(ExamSubmission).where(
            ExamSubmission.exam_id == exam_id,
            ExamSubmission.student_id == current_user.id,
        )
    )
    if not sub:
        raise api_error(403, "EXAM_NOT_STARTED", "请先开始考试")
    # 幂等：重复提交返回当前状态，不报错（review_required 不自动重试）
    if sub.status in ("submitted", "grading", "graded", "review_required"):
        _delete_exam_device_cookie(response, exam_id, settings)
        result = _with_submission_aliases(
            build_student_exam_session(exam, current_user, db, settings=settings)
        )
        return _with_exam_device_access(result, exam_id=exam_id, request=request, db=db)
    ip_hash, ua_hash = _client_fingerprint(request, settings)
    svc_submit_exam(exam, current_user, db,
                    expected_write_generation=payload.expected_write_generation,
                    device_token=request.cookies.get(_exam_device_cookie_name(exam_id)),
                    ip_hash=ip_hash, ua_hash=ua_hash, settings=settings)
    _delete_exam_device_cookie(response, exam_id, settings)
    result = _with_submission_aliases(
        build_student_exam_session(exam, current_user, db, settings=settings)
    )
    return _with_exam_device_access(result, exam_id=exam_id, request=request, db=db)


@router.post("/{exam_id}/submissions/{submission_id}/retry", response_model=ExamSubmissionRead)
def retry_exam_submission(
    exam_id: int,
    submission_id: int,
    payload: ExamRetryRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """显式重试 review_required 的考试提交（教师/管理员受控入口）"""
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    sub = db.get(ExamSubmission, submission_id)
    if not sub or sub.exam_id != exam_id:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    return retry_exam_submission_service(
        submission_id, payload.answer_ids, current_user, db, settings=settings,
    )


@router.post("/{exam_id}/review-release", response_model=ExamRead)
def publish_exam_review(
    exam_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    return release_exam_review(exam, current_user, db, settings=settings)


@router.patch("/{exam_id}/submissions/{submission_id}/extend", response_model=ExamSubmissionRead)
def extend_submission_time(
    exam_id: int,
    submission_id: int,
    payload: ExamTimeExtensionRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    submission = db.get(ExamSubmission, submission_id)
    if not submission or submission.exam_id != exam_id:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    return extend_exam_submission(submission, payload.minutes, current_user, db, settings=settings)


@router.get("/{exam_id}/proctor")
def exam_proctor(
    exam_id: int,
    limit: int = Query(default=200, ge=1, le=500),
    student_id: int | None = Query(default=None, gt=0),
    q: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """只读监考视图：切屏次数、累计离开时长、换机次数、最后保存时间与事件时间线。

    只记录、只展示：不自动交卷、不自动扣分、不产生任何写操作。
    ``students`` 返回完整名单与统一状态（不分页），``limit`` 仅限制 events。
    """
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    return build_proctor_overview(
        exam, db, limit=limit, student_id=student_id, q=q, status=status,
    )


@router.get("/{exam_id}/assurance")
def exam_assurance(
    exam_id: int,
    event_limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """考试保障视图（06.2）：人数状态、保存异常/恢复明细与受控回执。"""
    from app.services.exam_assurance_service import exam_assurance_detail

    return exam_assurance_detail(
        db, actor=current_user, exam_id=exam_id, event_limit=event_limit,
    )


@router.post("/{exam_id}/submissions/{submission_id}/force-submit", response_model=ExamSubmissionRead)
def force_submit_submission(
    exam_id: int,
    submission_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, current_user)
    submission = db.get(ExamSubmission, submission_id)
    if not submission or submission.exam_id != exam_id:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    return force_submit_exam_submission(submission, current_user, db, settings=settings)


@router.get("/{exam_id}/makeup-candidates")
def makeup_candidates(exam_id: int, db: Session = Depends(get_db),
                      actor: User = Depends(require_roles("teacher", "admin"))):
    exam = require_exam(exam_id, db)
    ensure_exam_manager(exam, actor)
    if exam.status != "published" or exam.makeup_for_id or not exam.offering_id:
        raise api_error(422, "MAKEUP_INVALID", "请选择已发布的班级正考")
    eligible = effective_student_ids(db, task_type="exam", task_id=exam_id, course=exam.course)
    # Only suggest failures confirmed by the grade report. Today's questions
    # cannot establish the maximum for a missing or incomplete frozen paper.
    if not eligible:
        return {"student_ids": []}
    totals = frozen_exam_totals(db, exam_ids=[exam_id])
    rows = db.execute(
        select(ExamSubmission.student_id, ExamSubmission.status, exam_score_percentage(totals).label("percentage"))
        .outerjoin(totals, totals.c.submission_id == ExamSubmission.id)
        .where(ExamSubmission.exam_id == exam_id, ExamSubmission.student_id.in_(eligible))
    )
    submissions = {row.student_id: row for row in rows}
    ended = exam.end_at and as_utc(exam.end_at) <= utc_now()
    selected = []
    for sid in sorted(eligible):
        sub = submissions.get(sid)
        if not sub:
            if ended:
                selected.append(sid)
        elif sub.status == "graded" and sub.percentage is not None and 0 <= sub.percentage < 60:
            selected.append(sid)
    return {"student_ids": selected}


@router.get("/{exam_id}/grades")
def exam_grades(
    exam_id: int,
    q: str | None = None,
    student_id: int | None = Query(default=None, gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
    score_filter: str = Query(default="all", alias="score"),
    sort: str = "score_desc",
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    server_now = utc_now()
    exam = require_exam(exam_id, db)
    if current_user.role == "teacher":
        ensure_exam_manager(exam, current_user)
    read_only = _exam_read_only(db, exam)
    normalized_status = normalize_status_filter(status_filter, error_code="INVALID_GRADE_STATUS_FILTER")
    submission_join = and_(
        ExamSubmission.exam_id == exam_id,
        ExamSubmission.student_id == User.id,
    )

    roster = expected_exam_roster([exam_id])
    eligible = eligible_exam_roster([exam_id])
    student_scope = User.id.in_(select(roster.c.student_id))
    in_roster_expr = User.id.in_(select(eligible.c.student_id))
    derived_status = derived_exam_status_expression(server_now)

    frozen_totals = frozen_exam_totals(db, exam_ids=[exam_id])
    percentage = exam_score_percentage(frozen_totals)
    filters = []
    if student_id is not None:
        filters.append(User.id == student_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        filters.append(or_(
            User.real_name.ilike(like),
            User.student_no.ilike(like),
            User.username.ilike(like),
        ))
    if score_filter not in {"all", "excellent", "good", "pass", "fail"}:
        raise api_error(422, "INVALID_GRADE_SCORE_FILTER", "成绩分数段筛选值无效")
    if score_filter != "all":
        score_ranges = {
            "excellent": (90, None),
            "good": (80, 90),
            "pass": (60, 80),
            "fail": (0, 60),
        }
        low, high = score_ranges[score_filter]
        score_filter_clause = [ExamSubmission.status == "graded", percentage.is_not(None), percentage >= low]
        if high is not None:
            score_filter_clause.append(percentage < high)
        filters.extend(score_filter_clause)
    if normalized_status == "eligible":
        filters.append(in_roster_expr)
    elif normalized_status == "out_of_roster":
        filters.append(~in_roster_expr)
    elif normalized_status == "not_entered":
        filters.append(derived_status.in_(ENTRY_STATUSES))
    elif normalized_status == "submitted_total":
        filters.append(derived_status.in_(SUBMITTED_STATUSES))
    elif normalized_status == "entered":
        filters.append(derived_status.in_(ENTERED_STATUSES))
    elif normalized_status is not None:
        filters.append(derived_status == normalized_status)

    sort_expressions = _grade_sort_expressions()
    if sort not in sort_expressions:
        raise api_error(422, "INVALID_GRADE_SORT", "成绩排序值无效")

    # Join the one requested exam explicitly.  Besides making the status
    # predicates correct, this prevents another exam row from multiplying the
    # grade rows when the database contains multiple exams.
    base_query = (
        select(
            User, ExamSubmission,
            in_roster_expr.label("in_roster"),
            derived_status.label("derived_status"),
            frozen_totals.c.max_score.label("frozen_max_score"),
            percentage.label("score_percentage"),
        )
        .select_from(User)
        .join(Exam, Exam.id == exam_id)
        .outerjoin(ExamSubmission, submission_join)
        .outerjoin(frozen_totals, frozen_totals.c.submission_id == ExamSubmission.id)
        .where(student_scope)
    )
    filtered_query = base_query.where(*filters)
    total = db.scalar(
        select(func.count()).select_from(filtered_query.order_by(None).subquery())
    ) or 0
    page, page_size = pagination.page, pagination.page_size
    rows = db.execute(
        filtered_query
        .order_by(*sort_expressions[sort])
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    def _grade_item(student: User, submission: ExamSubmission | None,
                    in_roster: bool, derived: str,
                    frozen_max_score: float | None,
                    score_percentage: float | None) -> dict:
        score = submission.score if submission else None
        frozen_total = (
            float(frozen_max_score)
            if submission is not None and frozen_max_score is not None and float(frozen_max_score) > 0
            else None
        )
        is_graded = submission is not None and submission.status == "graded"
        pct = (
            round(float(score_percentage), 2)
            if is_graded and score is not None and frozen_total is not None and score_percentage is not None
            else None
        )
        return {
            "id": submission.id if submission else f"absent-{student.id}",
            "exam_id": exam.id,
            "student_id": student.id,
            "student_name": student.real_name,
            "student_number": student.student_no or student.username,
            "submission_id": submission.id if submission else None,
            "status": derived,
            "in_roster": bool(in_roster),
            "out_of_roster": not bool(in_roster),
            "submission_status": submission.status if submission else None,
            "score": score,
            "max_score": frozen_total,
            "frozen_total_score": frozen_total,
            "points_snapshot_complete": (frozen_total is not None) if submission is not None else None,
            "percentage": pct,
            "started_at": submission.started_at if submission else None,
            "expires_at": submission.expires_at if submission else None,
            "last_saved_at": submission.last_saved_at if submission else None,
            "submission_reason": submission.submission_reason if submission else None,
            "submitted_at": submission.submitted_at if submission else None,
            "graded_at": submission.graded_at if submission else None,
            "review_reason": submission.review_reason if submission else None,
        }

    # 统一快照 + 成绩聚合：名单/状态与列表、监考、统计完全同一口径。
    snapshot = exam_roster_summary(db, exam_id, now=server_now)
    aggregate = exam_score_aggregates(db, [exam_id]).get(exam_id, {})
    metrics = score_metrics(snapshot, aggregate)
    summary = roster_payload(snapshot)
    summary.update({key: metrics[key] for key in GRADE_METRIC_KEYS})
    distribution_ranges = (
        ("90–100", "distribution_90"),
        ("80–89", "distribution_80"),
        ("70–79", "distribution_70"),
        ("60–69", "distribution_60"),
        ("0–59", "distribution_0"),
    )
    distribution = [
        {"label": label, "count": int(aggregate.get(key, 0) or 0)}
        for label, key in distribution_ranges
    ]
    if metrics["unclassified_count"]:
        distribution.append({"label": "满分未知", "count": metrics["unclassified_count"]})
    items = [
        _grade_item(student, submission, in_roster, row_status, frozen_max_score, score_percentage)
        for student, submission, in_roster, row_status, frozen_max_score, score_percentage in rows
    ]

    question_count = db.scalar(
        select(func.count()).select_from(ExamQuestion).where(ExamQuestion.exam_id == exam_id)
    ) or 0
    total_score = db.scalar(
        select(func.sum(ExamQuestion.points)).where(ExamQuestion.exam_id == exam_id)
    ) or 0
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "read_only": read_only,
        "exam": {
            "id": exam.id,
            "title": exam.title,
            "status": exam.status,
            "course_id": exam.course_id,
            "course_title": exam.course.title if exam.course else "",
            "duration_minutes": exam.duration_minutes,
            "question_count": question_count,
            "total_score": float(total_score),
            "start_at": exam.start_at,
            "end_at": exam.end_at,
            "show_score_after_grading": exam.show_score_after_grading,
            "show_questions_after_review": exam.show_questions_after_review,
            "show_answers_after_review": exam.show_answers_after_review,
            "review_released_at": exam.review_released_at,
            "read_only": read_only,
            "server_now": server_now,
        },
        "summary": summary,
        "groups": summary["groups"],
        "as_of": server_now,
        "server_now": server_now,
        "status_filter": normalized_status,
        "distribution": distribution,
    }


def _question_teacher_payload(question: ExamQuestion, has_locked_rubric: bool) -> dict:
    """成绩详情中的教师题目视图——包含正确答案等解析字段。"""
    return {
        "id": question.id,
        "exam_id": question.exam_id,
        "question_type": question.question_type,
        "prompt": question.prompt,
        "options": question.options,
        "points": float(question.points),
        "order_index": question.order_index,
        "starter_code": question.starter_code,
        "public_cases": question.public_cases,
        "grading_mode": question.grading_mode,
        "correct_answer": question.correct_answer,
        "hidden_tests": question.hidden_tests,
        "time_limit_ms": question.time_limit_ms,
        "memory_limit_mb": question.memory_limit_mb,
        "teacher_constraints": question.teacher_constraints,
        "reference_solution": question.reference_solution,
        "test_groups": question.test_groups,
        "score_cap_rules": question.score_cap_rules,
        "has_locked_rubric": has_locked_rubric,
    }


def _exam_grade_detail_payload(exam: Exam, submission: ExamSubmission, db: Session) -> dict:
    """构建成绩详情页数据：试卷题目 + 逐题作答 + 成绩分析。"""
    questions = db.scalars(
        select(ExamQuestion)
        .where(ExamQuestion.exam_id == exam.id)
        .order_by(ExamQuestion.order_index, ExamQuestion.id)
    ).all()
    answers = db.scalars(
        select(ExamAnswer)
        .join(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)
        .where(ExamAnswer.submission_id == submission.id)
        .order_by(ExamQuestion.order_index, ExamQuestion.id)
    ).all()

    locked_ids: set[int] = set()
    if questions:
        locked_ids = set(db.scalars(
            select(QuestionRubric.exam_question_id).where(
                QuestionRubric.exam_question_id.in_([q.id for q in questions]),
                QuestionRubric.status == "locked",
            )
        ).all())

    question_map = {q.id: q for q in questions}
    answer_by_question = {a.question_id: a for a in answers}

    # 编程题关联的 AI 评分记录（exam_answer_id 唯一）——供详情页展示确定性/AI 评分状态
    code_grade_by_answer: dict[int, CodeGrade] = {}
    if answers:
        code_grades = db.scalars(
            select(CodeGrade).where(CodeGrade.exam_answer_id.in_([a.id for a in answers]))
        ).all()
        code_grade_by_answer = {cg.exam_answer_id: cg for cg in code_grades}

    from app.services.grading_version_service import frozen_points_for_question

    objective_score = 0.0
    objective_total = 0.0
    code_score = 0.0
    code_total = 0.0
    correct_count = 0
    points_snapshot_complete = True
    teacher_questions = []
    for question in questions:
        frozen_points = frozen_points_for_question(submission, question.id)
        question_payload = _question_teacher_payload(question, question.id in locked_ids)
        question_payload["points"] = frozen_points
        question_payload["points_snapshot_missing"] = frozen_points is None
        teacher_questions.append(question_payload)
        if frozen_points is None:
            points_snapshot_complete = False
            continue
        answer = answer_by_question.get(question.id)
        if question.question_type == "code":
            code_total += frozen_points
            if answer is not None:
                code_score += float(answer.score or 0)
        else:
            objective_total += frozen_points
            if answer is not None:
                objective_score += float(answer.score or 0)
        if answer is not None and answer.score is not None and float(answer.score) >= frozen_points:
            correct_count += 1

    elapsed_minutes = None
    if submission.started_at and submission.submitted_at:
        try:
            elapsed_minutes = max(1, round((submission.submitted_at - submission.started_at).total_seconds() / 60))
        except TypeError:
            elapsed_minutes = None

    read_only = _exam_read_only(db, exam)
    return {
        "read_only": read_only,
        "exam": {
            "id": exam.id,
            "title": exam.title,
            "course_title": exam.course.title if exam.course else "",
            "duration_minutes": exam.duration_minutes,
            "read_only": read_only,
        },
        "student": {
            "id": submission.student.id,
            "name": submission.student.real_name,
            "number": submission.student.username,
        },
        "submission": {
            "id": submission.id,
            "status": submission.status,
            "score": submission.score,
            "started_at": submission.started_at,
            "expires_at": submission.expires_at,
            "last_saved_at": submission.last_saved_at,
            "submission_reason": submission.submission_reason,
            "submitted_at": submission.submitted_at,
            "graded_at": submission.graded_at,
            "elapsed_minutes": elapsed_minutes,
            "review_reason": submission.review_reason,
            "points_snapshot_complete": points_snapshot_complete,
        },
        "analysis": {
            "objective_score": round(objective_score, 2),
            "objective_total": round(objective_total, 2),
            "code_score": round(code_score, 2),
            "code_total": round(code_total, 2),
            "question_count": len(questions) or len(answers),
            "correct_count": correct_count,
        },
        "questions": teacher_questions,
        "answers": [
            _answer_payload(answer, question_map, code_grade_by_answer.get(answer.id), submission)
            for answer in answers
        ],
    }


def _tests_counts_from_details(details: dict | None) -> tuple[int | None, int | None]:
    from app.services.grading_evidence import tests_from_groups
    return tests_from_groups(details)


def _ai_grading_payload(code_grade: CodeGrade | None) -> dict | None:
    """答案关联的 AI 评分上下文：确定性得分、AI 状态、失败原因。"""
    if code_grade is None:
        return None
    tests_passed, tests_total = _tests_counts_from_details(code_grade.deterministic_details)
    return {
        "id": code_grade.id,
        "mode": code_grade.mode,
        "status": code_grade.status,
        "functional_score": code_grade.functional_score,
        "robustness_score": code_grade.robustness_score,
        "algorithm_score": code_grade.algorithm_score,
        "quality_score": code_grade.quality_score,
        "final_score_100": code_grade.final_score_100,
        "scaled_score": code_grade.scaled_score,
        "tests_passed": tests_passed,
        "tests_total": tests_total,
        "needs_teacher_review": bool(code_grade.needs_teacher_review),
        "review_reason": code_grade.review_reason,
        "last_error": code_grade.last_error,
        "attempt_count": code_grade.attempt_count,
    }


def _answer_payload(answer: ExamAnswer, question_map: dict[int, ExamQuestion], code_grade: CodeGrade | None = None,
                    submission: ExamSubmission | None = None) -> dict:
    question = question_map.get(answer.question_id) or answer.question
    from app.services.grading_version_service import frozen_points_for_question

    points = frozen_points_for_question(submission, answer.question_id) if submission else None
    return {
        "id": answer.id,
        "question_id": answer.question_id,
        "order_index": question.order_index,
        "question_type": question.question_type,
        "prompt": question.prompt,
        "points": points,
        "score": float(answer.score) if answer.score is not None else None,
        "result_revision": answer.result_revision or 0,
        "points_snapshot_missing": points is None,
        "grading_status": answer.grading_status,
        "selected_options": answer.selected_options,
        "code_answer": answer.code_answer,
        "text_answers": answer.text_answers,
        "tests_passed": answer.tests_passed,
        "tests_total": answer.tests_total,
        "manual_score_reason": answer.manual_score_reason,
        "manual_score_at": answer.manual_score_at,
        "system_error": answer.system_error,
        "ai_grading": _ai_grading_payload(code_grade),
    }


def _require_grade_detail_access(exam: Exam, current_user: User) -> None:
    if current_user.role == "teacher":
        ensure_exam_manager(exam, current_user)


def _round_manual_score(value: float) -> float:
    """手动改分保留两位小数，避免把 17.93 这类 AI 评分吞成 17.9。"""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@router.get("/{exam_id}/grades/{submission_id}")
def exam_grade_detail(
    exam_id: int,
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    exam = require_exam(exam_id, db)
    _require_grade_detail_access(exam, current_user)
    submission = db.get(ExamSubmission, submission_id)
    if not submission or submission.exam_id != exam_id:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    return _exam_grade_detail_payload(exam, submission, db)


def _set_manual_answer_score(exam: Exam, submission: ExamSubmission, answer: ExamAnswer,
                             question: ExamQuestion, score: float, reason: str,
                             expected_result_revision: int, actor: User, db: Session) -> dict:
    """写入逐题手动得分并重算父级总分。"""
    from app.services.grading_version_service import frozen_points_for_question

    max_points = frozen_points_for_question(submission, question.id)
    if max_points is None:
        raise api_error(409, "FROZEN_POINTS_MISSING", "该考试提交缺少可信分值快照，不能按当前题目配置修改正式成绩")
    if not math.isfinite(score) or score < 0 or score > max_points:
        raise api_error(
            422,
            "SCORE_OUT_OF_RANGE",
            f"得分必须在 0 到本题满分 {max_points:g} 分之间",
            fields={"score": [f"得分必须在 0 到 {max_points:g} 之间"]},
        )

    if answer.grading_status in ("pending", "queued", "running"):
        # 在途判题/AI 评分：人工改分会让迟到写入与新分数竞争，必须先受控取消或转人工
        raise api_error(
            409,
            "GRADING_IN_PROGRESS",
            "该题正在判题，请等待判题结束或先转入人工处理后再改分",
        )

    current_revision = answer.result_revision or 0
    if expected_result_revision != current_revision:
        raise api_error(409, "RESULT_REVISION_CONFLICT", "答案结果已更新，请刷新后重试")

    code_grades = []
    if question.question_type == "code":
        code_grades = db.scalars(
            select(CodeGrade).where(CodeGrade.exam_answer_id == answer.id)
            .order_by(CodeGrade.id).with_for_update()
        ).all()
        if any(grade.status in ("pending", "queued", "running") for grade in code_grades):
            raise api_error(409, "AI_GRADING_IN_PROGRESS", "AI 评分仍在进行，请等待或先转入人工处理")

    previous_score = answer.score
    now = utc_now()
    final_score = _round_manual_score(score)
    from sqlalchemy import update

    cas = db.execute(
        update(ExamAnswer)
        .execution_options(synchronize_session=False)
        .where(
            ExamAnswer.id == answer.id,
            ExamAnswer.result_revision == current_revision,
            ExamAnswer.grading_status.notin_(("pending", "queued", "running")),
        )
        .values(
            score=final_score,
            grading_status="completed",
            finished_at=now,
            manual_score_reason=reason.strip(),
            manual_score_at=now,
            claim_token=None,
            heartbeat_at=None,
            result_revision=ExamAnswer.result_revision + 1,
        )
    )
    if cas.rowcount != 1:
        db.rollback()
        raise api_error(409, "RESULT_REVISION_CONFLICT", "答案结果已更新，请刷新后重试")
    db.refresh(answer)

    db.add(ManualScoreAudit(
        target_kind="exam_answer", target_id=answer.id, score=final_score,
        reason=reason.strip(), actor_id=actor.id, actor_role=actor.role,
        result_revision=current_revision + 1, previous_score=previous_score,
        source="manual_score",
    ))

    db.flush()

    # 待复核提交：所有题目都有分数后自动转为已完成，并清除复核标记。
    if submission.status == "review_required":
        # 只要还有任何一道题没有分数（包括整题未作答、尚无 ExamAnswer 行），
        # 就保持待复核，不允许提前按已存在的答案汇总。
        missing = db.scalar(
            select(ExamQuestion.id)
            .outerjoin(
                ExamAnswer,
                and_(
                    ExamAnswer.question_id == ExamQuestion.id,
                    ExamAnswer.submission_id == submission.id,
                ),
            )
            .where(
                ExamQuestion.exam_id == submission.exam_id,
                or_(ExamAnswer.id.is_(None), ExamAnswer.score.is_(None)),
            )
            .limit(1)
        )
        if missing is not None:
            db.commit()
            db.refresh(submission)
            return _exam_grade_detail_payload(exam, submission, db)

    from app.services.exam_grading import refresh_exam_totals
    if not refresh_exam_totals(submission.id, db) and submission.status == "graded":
        db.rollback()
        raise api_error(409, "SUBMISSION_NOT_SETTLEABLE", "答卷仍有未完成的评分，请处理后再调整分数")

    db.commit()
    db.refresh(submission)
    return _exam_grade_detail_payload(exam, submission, db)


def _require_editable_submission(exam: Exam, submission_id: int, db: Session) -> ExamSubmission:
    submission = db.scalar(select(ExamSubmission).where(
        ExamSubmission.id == submission_id,
    ).with_for_update().execution_options(populate_existing=True))
    if not submission or submission.exam_id != exam.id:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    if submission.status not in ("graded", "review_required"):
        raise api_error(409, "SUBMISSION_NOT_EDITABLE", "仅已完成评分或待复核的提交可手动修改分数")
    return submission


@router.patch("/{exam_id}/grades/{submission_id}/answers/{answer_id}/score")
def update_exam_answer_score(
    exam_id: int,
    submission_id: int,
    answer_id: int,
    payload: ExamAnswerScoreUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """教师手动修改某道题的得分，并同步重算总分。"""
    exam = require_exam(exam_id, db)
    _require_grade_detail_access(exam, current_user)
    from app.services.offering_service import require_task_manager
    require_task_manager(db, exam, current_user, write=True)
    submission = _require_editable_submission(exam, submission_id, db)

    answer = db.scalar(
        select(ExamAnswer).where(
            ExamAnswer.id == answer_id,
            ExamAnswer.submission_id == submission_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    if answer is None:
        raise api_error(404, "ANSWER_NOT_FOUND", "答题记录不存在")
    question = db.get(ExamQuestion, answer.question_id)
    if question is None or question.exam_id != exam_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
    return _set_manual_answer_score(exam, submission, answer, question, float(payload.score),
                                    payload.reason, payload.expected_result_revision, current_user, db)


@router.patch("/{exam_id}/grades/{submission_id}/questions/{question_id}/score")
def update_exam_question_score(
    exam_id: int,
    submission_id: int,
    question_id: int,
    payload: ExamAnswerScoreUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """对尚未生成答题记录的题目手动给分（例如学生整题未作答）。"""
    exam = require_exam(exam_id, db)
    _require_grade_detail_access(exam, current_user)
    from app.services.offering_service import require_task_manager
    require_task_manager(db, exam, current_user, write=True)
    submission = _require_editable_submission(exam, submission_id, db)

    question = db.scalar(
        select(ExamQuestion).where(
            ExamQuestion.id == question_id,
            ExamQuestion.exam_id == exam_id,
        )
    )
    if question is None:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
    answer = db.scalar(
        select(ExamAnswer).where(
            ExamAnswer.submission_id == submission_id,
            ExamAnswer.question_id == question_id,
        )
    )
    if answer is None:
        answer = ExamAnswer(
            submission_id=submission_id,
            question_id=question_id,
            selected_options=None,
            code_answer=None,
            text_answers=None,
            version=1,
            grading_status="completed",
        )
        db.add(answer)
        db.flush()
        # 批次三 3B：人工评分入口补建答案时同样从冻结映射复制版本
        from app.services.grading_version_service import bind_exam_answer_version

        bind_exam_answer_version(db, answer)
    return _set_manual_answer_score(exam, submission, answer, question, float(payload.score),
                                    payload.reason, payload.expected_result_revision, current_user, db)


# ── 考试题目管理 ──

@router.get("/{exam_id}/questions", response_model=PaginatedResponse)
def get_questions(
    exam_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
):
    exam = require_exam(exam_id, db)
    if current_user.role == "student":
        # 学生必须已选课且考试已发布
        if exam.status != "published":
            raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布")
        if not can_access_course_content(exam.course, current_user, db):
            raise api_error(403, "FORBIDDEN", "请先选课")
        if not _student_exam_allowed(exam, current_user, db):
            raise api_error(403, "FORBIDDEN", "没有权限查看该考试")
        if not student_in_exam_audience(db, exam, current_user.id):
            raise api_error(403, "NOT_IN_EXAM_AUDIENCE", "你不在本次考试范围内")
        session = build_student_exam_session(exam, current_user, db, settings=settings)
        if not session["questions"]:
            raise api_error(403, "EXAM_NOT_STARTED", "请先开始考试或等待教师发布讲评")
        return PaginatedResponse(
            items=session["questions"], page=1, page_size=len(session["questions"]), total=len(session["questions"])
        )
    elif current_user.role == "teacher":
        # 教师只能看自己课程的考试题目
        course = db.get(Course, exam.course_id)
        ensure_exam_manager(exam, current_user, db)
    elif current_user.role not in ("admin",):
        # Unsupported roles cannot inspect exam questions.
        raise api_error(403, "FORBIDDEN", "无权查看考试题目")
    # admin 可以查看全部

    questions = list_questions(db, exam_id)
    if current_user.role in ("teacher", "admin"):
        locked_ids = set(db.scalars(select(QuestionRubric.exam_question_id).where(
            QuestionRubric.exam_question_id.in_([q.id for q in questions]),
            QuestionRubric.status == "locked",
        )).all()) if questions else set()
        items = [ExamQuestionTeacherRead.model_validate({
            **{column.name: getattr(q, column.name) for column in q.__table__.columns},
            "has_locked_rubric": q.id in locked_ids,
        }) for q in questions]
    else:
        items = [ExamQuestionRead.model_validate(q) for q in questions]
    return PaginatedResponse(items=items, page=1, page_size=len(items), total=len(items))

@router.post("/{exam_id}/questions", response_model=ExamQuestionRead, status_code=status.HTTP_201_CREATED)
def post_question(exam_id: int, payload: ExamQuestionCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return create_question(db, exam_id, payload.model_dump(exclude_unset=True), current_user)

@router.patch("/{exam_id}/questions/{question_id}", response_model=ExamQuestionRead)
def patch_question(exam_id: int, question_id: int, payload: ExamQuestionUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return update_question(db, exam_id, question_id, payload.model_dump(exclude_unset=True), current_user)

@router.delete("/{exam_id}/questions/{question_id}", status_code=status.HTTP_204_NO_CONTENT)
def del_question(exam_id: int, question_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    delete_question(db, exam_id, question_id, current_user)
    return None

# ── 学生答题 ──

def _save_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if rid:
        return str(rid)[:80]
    header = (request.headers.get("X-Client-Request-ID") or request.headers.get("X-Request-ID") or "").strip()
    return (header or f"local_{uuid.uuid4().hex[:16]}")[:80]


def _save_submission_identity(db: Session, exam_id: int, student_id: int):
    row = db.execute(
        select(ExamSubmission.id, ExamSubmission.write_generation).where(
            ExamSubmission.exam_id == exam_id, ExamSubmission.student_id == student_id,
        )
    ).first()
    if row is None:
        return None, None
    return int(row[0]), int(row[1] or 1)


_EXPECTED_SAVE_REJECTION_CODES = {
    "EXAM_EXPIRED", "EXAM_NOT_STARTED", "DEVICE_TAKEOVER_REQUIRED",
    "DEVICE_SUPERSEDED", "ANSWER_VERSION_CONFLICT", "SUBMISSION_NOT_ACTIVE",
}
# 按规则拒绝（开考规则/到期）的事件直接标记为 rejected_by_rule；版本冲突与
# 设备被替代保持 pending，直到后续成功保存或接管真正恢复。
_RULE_REJECTED_EVENT_CODES = {"EXAM_EXPIRED", "EXAM_NOT_STARTED", "SUBMISSION_NOT_ACTIVE"}


def _record_save_failure(db, *, exam_id, student_id, question_id, entry, request_id,
                         error_code, expected_write_generation=None, detail=None,
                         item_seq=0, items_total=1):
    from app.services import op_metrics
    from app.services.exam_assurance_service import record_save_events

    # End any failed/read-only business transaction first so both the lookup
    # and the isolated monitoring write see a clean state (SQLite writer lock).
    try:
        db.rollback()
    except Exception:
        pass
    submission_id, generation = _save_submission_identity(db, exam_id, student_id)
    try:
        db.rollback()
    except Exception:
        pass
    expected = error_code in _EXPECTED_SAVE_REJECTION_CODES
    outcome = "rejected_by_rule" if error_code in _RULE_REJECTED_EVENT_CODES else "pending"
    events = []
    if submission_id is not None:
        events.append({
            "exam_id": exam_id, "submission_id": submission_id,
            "question_id": question_id, "entry": entry, "request_id": request_id,
            "item_seq": item_seq,
            "write_generation": (expected_write_generation if expected_write_generation is not None else generation),
            "error_code": error_code, "detail": detail or {}, "outcome": outcome,
        })
    failed_items = 1 if question_id is not None else max(0, int(items_total or 0))
    record_save_events(
        db, events,
        attempt={
            "exam_id": exam_id, "requests": 1,
            "failed_requests": 0 if expected else 1,
            "expected_rejections": 1 if expected else 0,
            "items": max(0, int(items_total or 0)), "failed_items": failed_items,
        },
    )
    group = "exam_save_batch" if entry.endswith("batch") else "exam_save_answer"
    op_metrics.record_business_result(
        group, items=max(0, int(items_total or 0)),
        failed_items=failed_items, request_failed=not expected,
    )
    return submission_id


@router.put("/{exam_id}/answers/{question_id}", status_code=status.HTTP_201_CREATED)
def put_answer(exam_id: int, question_id: int, payload: dict, request: Request,
               db: Session = Depends(get_db),
               settings: Settings = Depends(get_settings),
               current_user: User = Depends(require_roles("student"))):
    from app.services import op_metrics
    from app.services.exam_assurance_service import mark_save_recovered, record_save_events

    exam = require_exam(exam_id, db)
    if exam.status != "published" or not can_access_course_content(exam.course, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    ip_hash, ua_hash = _client_fingerprint(request, settings)
    request_id = _save_request_id(request)
    expected_generation = _require_write_generation(payload)
    try:
        ans = save_answer(db, exam_id, question_id, current_user, payload,
                          expected_write_generation=expected_generation,
                          device_token=request.cookies.get(_exam_device_cookie_name(exam_id)),
                          ip_hash=ip_hash, ua_hash=ua_hash, settings=settings)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else "HTTP_ERROR"
        code = str(code or "HTTP_ERROR")
        try:
            _record_save_failure(
                db, exam_id=exam_id, student_id=current_user.id, question_id=question_id,
                entry="save_answer", request_id=request_id, error_code=code,
                expected_write_generation=expected_generation, detail={"http_status": exc.status_code},
            )
        except Exception:
            db.rollback()
        raise
    except Exception:
        try:
            _record_save_failure(
                db, exam_id=exam_id, student_id=current_user.id, question_id=question_id,
                entry="save_answer", request_id=request_id, error_code="INTERNAL_ERROR",
                expected_write_generation=expected_generation,
            )
        except Exception:
            db.rollback()
        raise
    try:
        db.rollback()
    except Exception:
        pass
    submission_id = int(ans.submission_id)
    mark_save_recovered(
        db, exam_id=exam_id, submission_id=submission_id, question_id=question_id,
        server_version=int(ans.version), basis=f"single_save_v{int(ans.version)}",
    )
    record_save_events(
        db, [],
        attempt={"exam_id": exam_id, "requests": 1, "failed_requests": 0,
                 "expected_rejections": 0, "items": 1, "failed_items": 0},
    )
    op_metrics.record_business_result("exam_save_answer", items=1, failed_items=0)
    return ans


@router.put("/{exam_id}/answers", status_code=status.HTTP_200_OK)
def put_answers_batch(
    exam_id: int,
    payload: ExamAnswerBatchRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("student")),
):
    from app.services import op_metrics
    from app.services.exam_assurance_service import mark_save_recovered, record_save_events
    from app.services.exam_service import save_answers_batch

    exam = require_exam(exam_id, db)
    # Reject closed or unauthorized teaching scopes before revealing device
    # credential state. Device/generation and every answer are validated in one
    # service transaction so a batch does not commit once per answer.
    exam = require_student_task_write(db, exam, current_user)
    if exam.status != "published" or not can_access_course_content(exam.course, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    ip_hash, ua_hash = _client_fingerprint(request, settings)
    request_id = _save_request_id(request)
    answers_in = list(payload.answers or [])
    submission_id, _generation_before = _save_submission_identity(db, exam_id, current_user.id)
    try:
        result = save_answers_batch(
            db, exam, current_user, answers_in,
            expected_write_generation=payload.expected_write_generation,
            device_token=request.cookies.get(_exam_device_cookie_name(exam_id)),
            ip_hash=ip_hash, ua_hash=ua_hash,
            events=[item.model_dump() for item in payload.events],
            settings=settings,
        )
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else "HTTP_ERROR"
        code = str(code or "HTTP_ERROR")
        try:
            _record_save_failure(
                db, exam_id=exam_id, student_id=current_user.id, question_id=None,
                entry="save_answer_batch", request_id=request_id, error_code=code,
                expected_write_generation=payload.expected_write_generation,
                detail={"http_status": exc.status_code}, item_seq=0,
                items_total=len(answers_in),
            )
        except Exception:
            db.rollback()
        raise
    except Exception:
        try:
            _record_save_failure(
                db, exam_id=exam_id, student_id=current_user.id, question_id=None,
                entry="save_answer_batch", request_id=request_id, error_code="INTERNAL_ERROR",
                expected_write_generation=payload.expected_write_generation,
                item_seq=0, items_total=len(answers_in),
            )
        except Exception:
            db.rollback()
        raise

    results = result.get("results") or []
    failed = [r for r in results if not r.get("ok")]
    ok_items = [r for r in results if r.get("ok")]
    try:
        db.rollback()
    except Exception:
        pass
    events: list[dict] = []
    if submission_id is not None:
        for index, item in enumerate(failed):
            code = str(item.get("code") or "ITEM_FAILED")
            expected = code in ("EXAM_EXPIRED", "EXAM_NOT_STARTED")
            events.append({
                "exam_id": exam_id, "submission_id": submission_id,
                "question_id": item.get("question_id"), "entry": "save_answer_batch",
                "request_id": request_id, "item_seq": index,
                "write_generation": result.get("write_generation"),
                "expected_version": None, "server_version": None,
                "error_code": code, "detail": {"message": str(item.get("message") or "")[:120]},
                "outcome": "rejected_by_rule" if expected else "pending",
            })
        expected_count = sum(1 for e in events if e["error_code"] in _EXPECTED_SAVE_REJECTION_CODES)
        unexpected_failures = sum(1 for e in events if e["error_code"] not in _EXPECTED_SAVE_REJECTION_CODES)
        record_save_events(
            db, events,
            attempt={
                "exam_id": exam_id, "requests": 1,
                "failed_requests": 1 if unexpected_failures else 0,
                "expected_rejections": expected_count,
                "items": len(results), "failed_items": len(failed),
            },
        )
        if ok_items:
            from app.services.exam_assurance_service import mark_save_recovered_batch

            mark_save_recovered_batch(
                db, exam_id=exam_id, submission_id=submission_id,
                items=[{"question_id": item.get("question_id"), "version": item.get("version")}
                       for item in ok_items],
                basis="subsequent_batch_save_success", mark_submission_level=True,
            )
    op_metrics.record_business_result(
        "exam_save_batch", items=len(results), failed_items=len(failed),
        request_failed=any(e["error_code"] not in _EXPECTED_SAVE_REJECTION_CODES for e in events),
    )
    return result


@router.get("/{exam_id}/my-grade")
def my_grade(exam_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles("student"))):
    exam = require_exam(exam_id, db)
    if exam.status != "published" or not can_access_course_content(exam.course, current_user, db):
        raise api_error(403, "EXAM_NOT_AVAILABLE", "考试未发布或无权参加")
    return get_my_grade(exam_id, current_user, db)
