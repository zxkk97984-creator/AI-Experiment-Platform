"""AI 评分 API——题目配置、Rubric 管理、教师复核、重评"""
from __future__ import annotations

import logging
import math
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, or_
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.config import Settings, get_settings
from app.dependencies import PaginationParams, get_db, get_redis_client, pagination, require_roles
from app.errors import api_error
from app.models import (
    Assignment, AuditEvent, CodeGrade, Course, Exam, ExamAnswer, ExamQuestion,
    AiGradingSetupJob, ExamSubmission, GradeOverride, JudgeGradingVersion, JudgeQuestion,
    QuestionRubric, Submission, User,
)
from app.schemas import AIServiceStatus, PaginatedResponse
from app.schemas.ai_grading import (
    AIQuestionConfigUpdate, AISetupDraftUpdate, AISetupEnableRequest, AISetupJobCreate,
    AISetupTrialRunCreate, GradeOverrideCreate, GradeReviewConfirm, RubricDocument,
    TestGroupsGenerateRequest, TestGroupsGenerateResponse,
)
from app.services.ai_client import AIServiceError, DeepSeekClient
from app.services.op_metrics import ai_metrics_sink
from app.services.ai_prompts import build_test_group_snapshot
from app.services.rubric_service import (
    RubricGenerationError, build_question_snapshot, generate_rubric,
    get_latest_locked_rubric, lock_rubric, update_draft_rubric,
)
from app.services.test_group_generator import (
    PreflightUnavailableError,
    TestGroupValidationError,
    generate_test_groups,
    judge_preflight_workdir,
)

logger = logging.getLogger("dai.ai_grading")
from app.services.ai_grading_queue import enqueue_ai_grade
from app.services.score_merger import merge_scores
from app.services.ai_grading_source import source_revision, accept_legacy_publication
from app.services.grading_evidence import evidence_version, tests_from_groups, valid_test_counts
from app.services.grading_mutation import lock_grade_for_write, lock_result_for_write, lock_exam_parent

router = APIRouter(prefix="/ai-grading", tags=["AI 评分"])


def _teacher_or_admin(user: User):
    if user.role not in ("teacher", "admin"):
        raise api_error(403, "FORBIDDEN", "仅教师和管理员可访问")


def _lock_retry_target_and_validate_source(db: Session, cg: CodeGrade):
    """Lock target before CodeGrade and require same trusted version/revision evidence."""
    if cg.submission_id:
        target = db.scalar(select(Submission).where(Submission.id == cg.submission_id)
                            .with_for_update().execution_options(populate_existing=True))
        target_kind = "submission"
        version_id = target.grading_version_id if target is not None else None
        target_id = cg.submission_id
        details = (target.result_details or {}) if target is not None else {}
        manual = details.get("manual_review")
        if isinstance(manual, dict) and manual.get("score") is not None:
            raise api_error(409, "MANUAL_SCORE_FINAL", "人工最终分已生效，不能重试或重评 AI 分")
    elif cg.exam_answer_id:
        reference = db.get(ExamAnswer, cg.exam_answer_id)
        if reference is not None:
            lock_exam_parent(db, reference)
        target = db.scalar(select(ExamAnswer).where(ExamAnswer.id == cg.exam_answer_id)
                           .with_for_update().execution_options(populate_existing=True))
        target_kind = "exam_answer"
        version_id = target.grading_version_id if target is not None else None
        target_id = cg.exam_answer_id
        if target is not None and (target.manual_score_at is not None
                                   or target.manual_score_reason is not None):
            raise api_error(409, "MANUAL_SCORE_FINAL", "人工最终分已生效，不能重试或重评 AI 分")
    elif cg.practice_submission_id:
        # 自主练习（批次 5）：目标行锁与判题认领同一把栅栏，锁序仍是 target → CodeGrade
        from app.models.practice import PracticeSubmission

        target = db.scalar(select(PracticeSubmission)
                           .where(PracticeSubmission.id == cg.practice_submission_id)
                           .with_for_update().execution_options(populate_existing=True))
        target_kind = "practice_submission"
        version_id = target.grading_version_id if target is not None else None
        target_id = cg.practice_submission_id
        if target is not None and target.grading_status in ("queued", "running"):
            raise api_error(409, "GRADING_IN_PROGRESS", "练习判题仍在进行，请稍后重试")
    else:
        raise api_error(409, "GRADING_TARGET_MISSING", "评分记录没有绑定提交")
    if target is None or version_id is None:
        raise api_error(409, "GRADING_VERSION_REQUIRED", "没有可验证的评分版本基线，请转人工处理")
    cg = db.scalar(select(CodeGrade).where(CodeGrade.id == cg.id).with_for_update()
                   .execution_options(populate_existing=True))
    version = db.get(JudgeGradingVersion, version_id)
    source = ((cg.deterministic_details or {}).get("source")
              if isinstance(cg.deterministic_details, dict) else None) or {}
    if not isinstance(source, dict):
        source = {}
    expected_revision = source_revision(cg.deterministic_details)
    expected_version = source.get("grading_version_id")
    if (version is None or version.id != expected_version
            or version.status not in ("active", "retired")
            or version.rubric_id != cg.rubric_id
            or version.grading_mode_snapshot not in ("active", "shadow")
            or (version.payload or {}).get("schema_version") != 2
            or (version.payload or {}).get("execution_model") != "isolated_case_v2"
            or not isinstance(expected_revision, int)
            or isinstance(expected_revision, bool)
            or expected_revision < 0
            or getattr(version, {"submission": "judge_question_id", "exam_answer": "exam_question_id", "practice_submission": "practice_problem_id"}[target_kind]) != (target.problem_id if target_kind == "practice_submission" else target.question_id)):
        raise api_error(409, "STALE_GRADING_SOURCE", "评分记录与当前可信版本/结果修订号不匹配，请人工复核")
    if (target.result_revision or 0) != expected_revision and not accept_legacy_publication(db, cg, target, version, target_kind):
        raise api_error(409, "STALE_GRADING_SOURCE", "评分记录与当前可信版本/结果修订号不匹配，请人工复核")
    return target_kind, target_id, target, version


def _lock_override_target(db: Session, cg: CodeGrade):
    """人工覆盖前锁定评分目标：与 AI 终态写入同序（target → CodeGrade）。

    不加这把行锁，"检查不在途"与"写入覆盖"之间 worker 可以完成认领，
    教师改分随后被 AI 终态写入静默覆盖（栅栏条件依旧满足）。

    与 retry 的区别：**不要求**评分版本基线匹配——覆盖恰恰是版本失配、
    AI 结果不可用时教师的兜底通道，加上该约束会让它在最需要时不可用。
    """
    if cg.submission_id:
        target = db.scalar(select(Submission).where(Submission.id == cg.submission_id)
                           .with_for_update().execution_options(populate_existing=True))
        manual = (target.result_details or {}).get("manual_review") if target is not None else None
        manual_final = isinstance(manual, dict) and manual.get("score") is not None
    elif cg.exam_answer_id:
        reference = db.get(ExamAnswer, cg.exam_answer_id)
        if reference is not None:
            lock_exam_parent(db, reference)
        target = db.scalar(select(ExamAnswer).where(ExamAnswer.id == cg.exam_answer_id)
                           .with_for_update().execution_options(populate_existing=True))
        manual_final = target is not None and (target.manual_score_at is not None
                                               or target.manual_score_reason is not None)
    elif cg.practice_submission_id:
        # 自主练习：练习提交自身的人工/最终分不在本通道维护，
        # 这里只保证行锁顺序（target → CodeGrade）与在途判题拒绝。
        from app.models.practice import PracticeSubmission

        target = db.scalar(select(PracticeSubmission)
                           .where(PracticeSubmission.id == cg.practice_submission_id)
                           .with_for_update().execution_options(populate_existing=True))
        manual_final = False
    else:
        raise api_error(409, "GRADING_TARGET_MISSING", "评分记录没有绑定提交")

    if target is None:
        raise api_error(404, "NOT_FOUND", "关联的提交或答案不存在")
    # 在途主判题持有认领，会晚于本次覆盖写回并覆盖教师改分
    if target.grading_status in ("queued", "running"):
        raise api_error(409, "GRADING_IN_PROGRESS", "判题仍在进行，请稍后重试")
    # 人工最终分是权威结果，只能走 manual-score 通道修改（有 CAS 与 append-only 审计）
    if manual_final:
        raise api_error(409, "MANUAL_SCORE_FINAL", "人工最终分已生效，请改用人工评分通道修改")
    return target


@router.get("/status", response_model=AIServiceStatus)
def ai_service_status(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin", "teacher")),
):
    """TASK-020 / 07.1：AI 服务状态——区分开关、配置就绪、模块允许清单与近期调用健康。"""
    from app.services.ai_accounting_service import ai_status_for_settings

    return AIServiceStatus(**ai_status_for_settings(db, settings))


_RATE_LIMIT_LUA = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if count == 1 or ttl < 0 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return count
"""


def _check_generation_rate_limit(redis_client, user_id: int, scope: str) -> None:
    """AI 高成本生成的用户级限流：同一 scope 每 60 秒最多 5 次。

    TASK-028/F-23：Redis 故障时 fail-closed 返回 503——限流失效不得放行
    高成本生成（生成路径每用户每次调用都有真实成本）。
    """
    limit_key = f"ai:gen:{scope}:{user_id}"
    try:
        eval_fn = getattr(redis_client, "eval", None)
        used_eval = False
        if callable(eval_fn):
            try:
                count = int(eval_fn(_RATE_LIMIT_LUA, 1, limit_key, 60))
                used_eval = True
            except Exception as eval_exc:
                err_text = str(eval_exc).lower()
                if isinstance(eval_exc, (NotImplementedError, AttributeError, ImportError)) or any(
                    token in err_text for token in ("unknown command", "lupa", "lua", "not implemented")
                ):
                    used_eval = False
                else:
                    raise
        if not used_eval:
            count = int(redis_client.incr(limit_key))
            ttl_fn = getattr(redis_client, "ttl", None)
            if count == 1 or (callable(ttl_fn) and int(ttl_fn(limit_key)) < 0):
                redis_client.expire(limit_key, 60)
    except Exception as exc:
        logger.error(
            "ai_rate_limit_unavailable",
            extra={"scope": scope, "user_id": user_id},
        )
        raise api_error(
            503, "AI_RATE_LIMIT_UNAVAILABLE", "限流服务不可用，请稍后再试"
        ) from exc
    if count > 5:
        raise api_error(429, "AI_RATE_LIMITED", "生成过于频繁，请稍后再试")


def _ensure_assignment_scoring_editable(db: Session, kind: str, question_id: int) -> None:
    """作业类题目的 AI 配置/Rubric 属于评分事实：发布后或存在提交后禁止修改。

    考试题由考试自身生命周期管理，不受此守卫限制。
    """
    if kind != "assignment":
        return
    question = db.get(JudgeQuestion, question_id)
    if question is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")
    assignment = db.get(Assignment, question.assignment_id)
    if assignment is None:
        raise api_error(404, "NOT_FOUND", "作业不存在")
    from app.api.assignments import ensure_scoring_editable

    ensure_scoring_editable(db, assignment)


def _ensure_course_teacher(db: Session, course_id: int, user: User, *, write: bool = False):
    """验证用户是该课程的教师或 admin；绑定教学班的任务写操作对教师和管理员均校验只读态。"""
    if course_id == 0:
        if user.role != "admin":
            # course_id==0 是平台级目标（自主练习题库）的哨兵值：只有管理员可写
            raise api_error(403, "FORBIDDEN", "自主练习题库仅管理员可维护")
        return
    task = db.info.get("teaching_question_task")
    if task is not None and task.course_id == course_id and task.offering_id:
        from app.services.offering_service import task_content_manager

        task_content_manager(db, task, user, write=write)
        return
    if user.role == "admin":
        return
    course = db.get(Course, course_id)
    if not course:
        raise api_error(404, "NOT_FOUND", "课程不存在")
    if course.teacher_id != user.id:
        raise api_error(403, "FORBIDDEN", "仅课程负责人可修改共享评分配置")


def _get_question(db: Session, kind: str, question_id: int):
    if kind == "assignment":
        return db.get(JudgeQuestion, question_id)
    if kind == "exam":
        return db.get(ExamQuestion, question_id)
    if kind == "practice_problem":
        from app.models.practice import PracticeProblem

        return db.get(PracticeProblem, question_id)
    raise api_error(400, "INVALID_KIND", "kind 必须为 assignment、exam 或 practice_problem")


def _rubric_question_column(kind: str):
    if kind == "assignment":
        return QuestionRubric.judge_question_id
    if kind == "exam":
        return QuestionRubric.exam_question_id
    if kind == "practice_problem":
        return QuestionRubric.practice_problem_id
    raise api_error(400, "INVALID_KIND", "kind 必须为 assignment、exam 或 practice_problem")


def _rubric_target(rubric: QuestionRubric) -> tuple[str, int]:
    if rubric.judge_question_id is not None:
        return "assignment", rubric.judge_question_id
    if rubric.exam_question_id is not None:
        return "exam", rubric.exam_question_id
    if rubric.practice_problem_id is not None:
        return "practice_problem", rubric.practice_problem_id
    raise api_error(404, "NOT_FOUND", "Rubric 未关联题目")


def _task_read_only(db: Session, task) -> bool:
    offering_id = getattr(task, "offering_id", None)
    if not offering_id:
        return False
    from app.models import AcademicTerm, TeachingClass
    from app.models.teaching import CourseOffering
    from app.services.offering_service import offering_read_only

    row = db.execute(
        select(CourseOffering, AcademicTerm, TeachingClass)
        .outerjoin(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .where(CourseOffering.id == offering_id)
    ).first()
    if row is None:
        return True
    return bool(offering_read_only(*row))


def _get_course_id_for_question(db: Session, kind: str, question_id: int) -> int:
    if kind == "assignment":
        q = db.get(JudgeQuestion, question_id)
        if q is None:
            raise api_error(404, "NOT_FOUND", "题目不存在")
        a = db.get(Assignment, q.assignment_id)
        if a is None:
            raise api_error(404, "NOT_FOUND", "作业不存在")
        db.info["teaching_question_task"] = a
        return a.course_id
    elif kind == "exam":
        q = db.get(ExamQuestion, question_id)
        if q is None:
            raise api_error(404, "NOT_FOUND", "题目不存在")
        e = db.get(Exam, q.exam_id)
        if e is None:
            raise api_error(404, "NOT_FOUND", "考试不存在")
        db.info["teaching_question_task"] = e
        return e.course_id
    elif kind == "practice_problem":
        # 平台级公共题库：没有课程归属，返回哨兵 0（写权限由 _ensure_course_teacher 收口）
        from app.models.practice import PracticeProblem

        db.info.pop("teaching_question_task", None)
        if db.get(PracticeProblem, question_id) is None:
            raise api_error(404, "NOT_FOUND", "练习题不存在")
        return 0
    raise api_error(400, "INVALID_KIND", "kind 必须为 assignment、exam 或 practice_problem")


def _teacher_course_ids(db: Session, user: User) -> list[int]:
    """返回教师所教的所有课程 ID（admin 返回空列表表示不限制）"""
    if user.role == "admin":
        return []
    rows = db.scalars(
        select(Course.id).where(teacher_course_condition(user.id))
    ).all()
    return list(rows)


def _check_grade_permission(db: Session, cg: CodeGrade, user: User):
    """验证教师有权访问该评分记录——fail-closed（关联缺失时拒绝）

    自主练习不属于任何课程：教师一律 403（拿不到学生源码与他人评分详情），
    练习评分只对管理员与提交者本人开放。
    """
    if cg.practice_submission_id:
        if user.role != "admin":
            raise api_error(403, "FORBIDDEN", "自主练习评分仅管理员与提交者本人可见")
        return
    course_ids = _teacher_course_ids(db, user)
    if not course_ids:
        raise api_error(403, "FORBIDDEN", "无权操作")
    if cg.submission_id:
        sub = db.get(Submission, cg.submission_id)
        if not sub:
            raise api_error(403, "FORBIDDEN", "提交记录不存在")
        q = db.get(JudgeQuestion, sub.question_id)
        if not q:
            raise api_error(403, "FORBIDDEN", "题目不存在")
        a = db.get(Assignment, q.assignment_id)
        if not a or a.course_id not in course_ids:
            raise api_error(403, "FORBIDDEN", "无权操作")
    elif cg.exam_answer_id:
        ans = db.get(ExamAnswer, cg.exam_answer_id)
        if not ans:
            raise api_error(403, "FORBIDDEN", "答案记录不存在")
        q = db.get(ExamQuestion, ans.question_id)
        if not q:
            raise api_error(403, "FORBIDDEN", "题目不存在")
        e = db.get(Exam, q.exam_id)
        if not e or e.course_id not in course_ids:
            raise api_error(403, "FORBIDDEN", "无权操作")
    else:
        raise api_error(403, "FORBIDDEN", "无效的评分记录")


# ── 题目配置 ──

@router.get("/questions/{kind}/{question_id}/config")
def get_question_ai_config(
    kind: str, question_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user)

    q = _get_question(db, kind, question_id)
    if q is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")

    return {
        "grading_mode": q.grading_mode,
        "teacher_constraints": q.teacher_constraints,
        "reference_solution": q.reference_solution,
        "test_groups": q.test_groups,
        "score_cap_rules": q.score_cap_rules,
        "hidden_tests": q.hidden_tests if hasattr(q, "hidden_tests") else None,
    }


@router.put("/questions/{kind}/{question_id}/config")
def update_question_ai_config(
    kind: str, question_id: int,
    data: AIQuestionConfigUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, kind, question_id)

    q = _get_question(db, kind, question_id)
    if q is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")
    if kind == "exam" and q.question_type != "code" and data.grading_mode != "legacy":
        raise api_error(400, "CHOICE_LEGACY_ONLY", "选择题只支持 legacy 模式")

    if kind == "practice_problem":
        q.grading_mode = "ai" if data.grading_mode in ("active", "shadow") else "deterministic"
    else:
        q.grading_mode = data.grading_mode
    q.teacher_constraints = data.teacher_constraints
    q.reference_solution = data.reference_solution
    q.test_groups = [g.model_dump() for g in data.test_groups]
    q.score_cap_rules = [r.model_dump() for r in data.score_cap_rules]
    db.commit()
    return {"ok": True, "grading_mode": q.grading_mode}


# ── Rubric 管理 ──

@router.get("/questions/{kind}/{question_id}/rubrics")
def list_rubrics(
    kind: str, question_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user)

    col = _rubric_question_column(kind)
    rubrics = db.scalars(
        select(QuestionRubric).where(col == question_id).order_by(QuestionRubric.version.desc())
    ).all()
    return {"items": [{
        "id": r.id, "version": r.version, "status": r.status,
        "source_hash": r.source_hash, "model_name": r.model_name,
        "locked_at": r.locked_at.isoformat() if r.locked_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rubrics]}


@router.post("/questions/{kind}/{question_id}/rubrics/generate")
def generate_rubric_endpoint(
    kind: str, question_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    redis_client=Depends(get_redis_client),
):
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, kind, question_id)

    if not settings.ai_ready:
        raise api_error(503, "AI_NOT_READY", "AI 服务未配置 API Key")

    # TASK-028：Rubric 生成同样纳入限流（每用户每题目 60 秒 5 次，Redis 故障 503）
    _check_generation_rate_limit(redis_client, current_user.id, f"rubric:{kind}:{question_id}")

    q = _get_question(db, kind, question_id)
    if q is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")

    title = getattr(q, 'title', None) or getattr(q, 'prompt', '')
    desc = getattr(q, 'description', None) if hasattr(q, 'description') else getattr(q, 'prompt', None)
    fn = getattr(q, 'function_name', None) if hasattr(q, 'function_name') else getattr(q, 'prompt', None)

    snapshot = build_question_snapshot(
        title=title, description=desc, function_name=fn,
        teacher_constraints=q.teacher_constraints,
        test_groups=q.test_groups,
        reference_solution=q.reference_solution,
        is_exam=(kind == "exam"),
    )

    from app.services.ai_accounting_service import bind_accounting_engine
    bind_accounting_engine(db.get_bind())
    ledger_ids: list[int] = []
    try:
        with closing(DeepSeekClient(settings, metrics_sink=ai_metrics_sink())) as client:
            rubric = generate_rubric(db, client, kind=kind, question_id=question_id, snapshot=snapshot)
            ledger_ids = list(getattr(client, "last_ledger_ids", []) or [])
    except RubricGenerationError as exc:
        # AI 输出结构不合规：可读错误 + 可重试，而非 500
        raise api_error(502, "AI_GENERATION_INVALID", str(exc), fields={"retryable": True})
    except AIServiceError as exc:
        if exc.code == "timeout":
            raise api_error(504, "AI_GENERATION_TIMEOUT", "AI 生成超时，请稍后重试")
        if exc.code == "http_429":
            raise api_error(429, "AI_RATE_LIMITED", "AI 服务限流，请稍后重试")
        if exc.retryable:
            raise api_error(502, "AI_GENERATION_INVALID", f"AI 服务暂时不可用: {exc}", fields={"retryable": True})
        raise api_error(502, "AI_GENERATION_INVALID", f"AI 生成失败: {exc}", fields={"retryable": False})
    try:
        db.commit()
    except Exception:
        if ledger_ids:
            from app.services.ai_accounting_service import mark_ledger_outcomes
            try:
                mark_ledger_outcomes(ledger_ids, "not_adopted")
            except Exception:
                pass
        raise
    return {"id": rubric.id, "version": rubric.version, "status": rubric.status, "rubric_json": rubric.rubric_json}


@router.post(
    "/questions/{kind}/{question_id}/test-groups/generate",
    response_model=TestGroupsGenerateResponse,
)
def generate_test_groups_endpoint(
    kind: str, question_id: int,
    data: TestGroupsGenerateRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    redis_client=Depends(get_redis_client),
):
    """AI 生成 F/R 测试组——只生成、不保存。

    教师草稿字段（teacher_constraints / reference_solution）未传时读取
    数据库配置；hidden_tests、题干等权威数据一律取自服务端，不接受
    客户端伪造。响应与错误日志均不含 hidden_tests 原文。
    """
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user)

    if not settings.ai_ready:
        raise api_error(503, "AI_NOT_READY", "AI 服务未配置 API Key")

    # TASK-028/F-23：每用户每题目 60 秒内最多 5 次；Redis 故障时 fail-closed 返回
    # 503（高成本生成不得在限流失效时放行）
    _check_generation_rate_limit(redis_client, current_user.id, f"testgroups:{kind}:{question_id}")

    q = _get_question(db, kind, question_id)
    if q is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")

    teacher_constraints = (
        data.teacher_constraints
        if data is not None and data.teacher_constraints is not None
        else q.teacher_constraints
    )
    reference_solution = (
        data.reference_solution
        if data is not None and data.reference_solution is not None
        else q.reference_solution
    )

    snapshot = build_test_group_snapshot(
        title=getattr(q, "title", None) or getattr(q, "prompt", ""),
        description=(
            getattr(q, "description", None)
            if hasattr(q, "description") else getattr(q, "prompt", None)
        ),
        function_name=getattr(q, "function_name", None),
        signature=getattr(q, "signature", None),
        starter_code=getattr(q, "starter_code", None),
        hidden_tests=getattr(q, "hidden_tests", None),
        reference_solution=reference_solution,
        teacher_constraints=teacher_constraints,
    )

    from app.services.ai_accounting_service import bind_accounting_engine
    bind_accounting_engine(db.get_bind())
    try:
        with (
            closing(DeepSeekClient(settings, metrics_sink=ai_metrics_sink())) as client,
            judge_preflight_workdir(settings, prefix="dai-testgen-") as (workdir, host_workdir),
        ):
            tg_module = {"assignment": "assignment", "exam": "exam", "practice_problem": "practice"}.get(kind, "assignment")
            result = generate_test_groups(
                client, snapshot, settings,
                module=tg_module, task_type=str(kind), task_id=str(question_id),
                workdir=workdir,
                host_workdir=host_workdir,
            )
    except TestGroupValidationError as exc:
        # 生成的 issues 只描述生成结果的缺陷，不含 hidden_tests 原文
        raise api_error(
            502, "AI_GENERATION_INVALID",
            "AI 生成测试组不合规，请重新生成或手动修改",
            fields={"issues": exc.issues, "retryable": True},
        )
    except PreflightUnavailableError as exc:
        raise api_error(503, "JUDGE_UNAVAILABLE", str(exc))
    except AIServiceError as exc:
        if exc.code == "timeout":
            raise api_error(504, "AI_GENERATION_TIMEOUT", "AI 生成超时，请稍后重试")
        if exc.code == "http_429":
            raise api_error(429, "AI_RATE_LIMITED", "AI 服务限流，请稍后重试")
        if exc.retryable:
            raise api_error(502, "AI_GENERATION_INVALID", f"AI 服务暂时不可用: {exc}", fields={"retryable": True})
        raise api_error(502, "AI_GENERATION_INVALID", f"AI 生成失败: {exc}", fields={"retryable": False})

    logger.info(
        "test_groups_generated",
        extra={
            "generation_id": result.generation_id,
            "kind": kind, "question_id": question_id, "user_id": current_user.id,
            "group_count": result.validation.group_count,
            "f_group_count": result.validation.f_group_count,
            "r_group_count": result.validation.r_group_count,
            "warnings": result.warnings,
        },
    )
    return result


@router.patch("/rubrics/{rubric_id}")
def patch_rubric(
    rubric_id: int, document: RubricDocument,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    rubric = db.get(QuestionRubric, rubric_id)
    if rubric is None:
        raise api_error(404, "NOT_FOUND", "Rubric 不存在")

    k, qid = _rubric_target(rubric)
    course_id = _get_course_id_for_question(db, k, qid)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, k, qid)

    try:
        updated = update_draft_rubric(db, rubric_id, document)
    except ValueError as exc:
        raise api_error(400, "INVALID_STATE", str(exc))
    return {"id": updated.id, "status": updated.status}


@router.post("/rubrics/{rubric_id}/lock")
def lock_rubric_endpoint(
    rubric_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    rubric = db.get(QuestionRubric, rubric_id)
    if rubric is None:
        raise api_error(404, "NOT_FOUND", "Rubric 不存在")

    k, qid = _rubric_target(rubric)
    course_id = _get_course_id_for_question(db, k, qid)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, k, qid)

    try:
        locked = lock_rubric(db, rubric_id)
    except ValueError as exc:
        raise api_error(400, "INVALID_STATE", str(exc))
    return {"id": locked.id, "status": locked.status, "locked_at": locked.locked_at.isoformat()}


# ── 评分列表与详情 ──

def _build_grade_base_query(db: Session, user: User, kind: str | None,
                             question_id: int | None, student_id: int | None, status: str | None,
                             student_name: str | None = None, course_id: int | None = None,
                             offering_id: int | None = None, entry_id: int | None = None):
    """构建带权限筛选的 CodeGrade 查询。按 kind 构建单一路径避免重复 JOIN。"""
    if kind not in (None, "assignment", "exam"):
        raise api_error(400, "INVALID_KIND", "kind 必须为 assignment 或 exam")

    course_ids = _teacher_course_ids(db, user)
    is_admin = user.role == "admin"

    if kind == "assignment":
        # 单一路径：CodeGrade → Submission → JudgeQuestion → Assignment
        query = select(CodeGrade).join(Submission, CodeGrade.submission_id == Submission.id).join(
            JudgeQuestion, Submission.question_id == JudgeQuestion.id).join(
            Assignment, JudgeQuestion.assignment_id == Assignment.id)
        count_q = select(func.count()).select_from(CodeGrade).join(
            Submission, CodeGrade.submission_id == Submission.id).join(
            JudgeQuestion, Submission.question_id == JudgeQuestion.id).join(
            Assignment, JudgeQuestion.assignment_id == Assignment.id)
        if not is_admin:
            query = query.where(Assignment.course_id.in_(course_ids))
            count_q = count_q.where(Assignment.course_id.in_(course_ids))
    elif kind == "exam":
        # 单一路径：CodeGrade → ExamAnswer → ExamQuestion → Exam
        query = select(CodeGrade).join(ExamAnswer, CodeGrade.exam_answer_id == ExamAnswer.id).join(
            ExamQuestion, ExamAnswer.question_id == ExamQuestion.id).join(
            Exam, ExamQuestion.exam_id == Exam.id)
        count_q = select(func.count()).select_from(CodeGrade).join(
            ExamAnswer, CodeGrade.exam_answer_id == ExamAnswer.id).join(
            ExamQuestion, ExamAnswer.question_id == ExamQuestion.id).join(
            Exam, ExamQuestion.exam_id == Exam.id)
        if not is_admin:
            query = query.where(Exam.course_id.in_(course_ids))
            count_q = count_q.where(Exam.course_id.in_(course_ids))
    else:
        # 无 kind 筛选：一次性 JOIN 两条路径，后续组合筛选不得重复 JOIN。
        query = select(CodeGrade).distinct().outerjoin(
            Submission, CodeGrade.submission_id == Submission.id).outerjoin(
            JudgeQuestion, Submission.question_id == JudgeQuestion.id).outerjoin(
            Assignment, JudgeQuestion.assignment_id == Assignment.id).outerjoin(
            ExamAnswer, CodeGrade.exam_answer_id == ExamAnswer.id).outerjoin(
            ExamQuestion, ExamAnswer.question_id == ExamQuestion.id).outerjoin(
            Exam, ExamQuestion.exam_id == Exam.id)
        count_q = select(func.count(func.distinct(CodeGrade.id))).select_from(CodeGrade).outerjoin(
            Submission, CodeGrade.submission_id == Submission.id).outerjoin(
            JudgeQuestion, Submission.question_id == JudgeQuestion.id).outerjoin(
            Assignment, JudgeQuestion.assignment_id == Assignment.id).outerjoin(
            ExamAnswer, CodeGrade.exam_answer_id == ExamAnswer.id).outerjoin(
            ExamQuestion, ExamAnswer.question_id == ExamQuestion.id).outerjoin(
            Exam, ExamQuestion.exam_id == Exam.id)
        if not is_admin:
            permission_filter = or_(
                Assignment.course_id.in_(course_ids) if course_ids else False,
                Exam.course_id.in_(course_ids) if course_ids else False,
            )
            query = query.where(permission_filter)
            count_q = count_q.where(permission_filter)
        # 练习评分不进正式 AI 复核列表：练习由管理员在练习复核页处理
        query = query.where(CodeGrade.practice_submission_id.is_(None))
        count_q = count_q.where(CodeGrade.practice_submission_id.is_(None))

    # question_id 筛选：需要时添加 JOIN（admin 可能尚未 JOIN 相关表）
    if question_id is not None:
        if kind == "exam":
            query = query.where(ExamAnswer.question_id == question_id)
            count_q = count_q.where(ExamAnswer.question_id == question_id)
        elif kind == "assignment":
            query = query.where(Submission.question_id == question_id)
            count_q = count_q.where(Submission.question_id == question_id)
        else:
            query = query.where(or_(
                Submission.question_id == question_id,
                ExamAnswer.question_id == question_id))
            count_q = count_q.where(or_(
                Submission.question_id == question_id,
                ExamAnswer.question_id == question_id))

    # student_id 筛选
    if student_id is not None:
        if kind == "exam":
            from app.models import ExamSubmission as _ES
            query = query.outerjoin(_ES, ExamAnswer.submission_id == _ES.id).where(_ES.student_id == student_id)
            count_q = count_q.outerjoin(_ES, ExamAnswer.submission_id == _ES.id).where(_ES.student_id == student_id)
        elif kind == "assignment":
            query = query.where(Submission.student_id == student_id)
            count_q = count_q.where(Submission.student_id == student_id)
        else:
            from app.models import ExamSubmission as _ES2
            query = query.outerjoin(
                _ES2, ExamAnswer.submission_id == _ES2.id).where(or_(
                Submission.student_id == student_id,
                _ES2.student_id == student_id))
            count_q = count_q.outerjoin(
                _ES2, ExamAnswer.submission_id == _ES2.id).where(or_(
                Submission.student_id == student_id,
                _ES2.student_id == student_id))

    # student_name 筛选：通过学生真实姓名、学号或用户名模糊匹配，分别覆盖作业和考试路径。
    if student_name and student_name.strip():
        like = f"%{student_name.strip()}%"
        assignment_student_match = select(1).select_from(Submission).join(
            User, Submission.student_id == User.id
        ).where(
            Submission.id == CodeGrade.submission_id,
            or_(User.real_name.ilike(like), User.username.ilike(like), User.student_no.ilike(like)),
        ).exists()
        exam_student_match = select(1).select_from(ExamAnswer).join(
            ExamSubmission, ExamAnswer.submission_id == ExamSubmission.id
        ).join(User, ExamSubmission.student_id == User.id).where(
            ExamAnswer.id == CodeGrade.exam_answer_id,
            or_(User.real_name.ilike(like), User.username.ilike(like), User.student_no.ilike(like)),
        ).exists()
        name_filter = exam_student_match if kind == "exam" else (
            assignment_student_match if kind == "assignment" else or_(
                assignment_student_match, exam_student_match
            )
        )
        query = query.where(name_filter)
        count_q = count_q.where(name_filter)

    if status in ("review_required", "completed"):
        # A completed model run may still be waiting for teacher review.
        from app.services.grading_source_service import official_ai_review_condition
        from app.services.submission_status import manual_final_condition

        targets = []
        if kind != "exam":
            targets.append(Submission.id.is_not(None) & ~manual_final_condition())
        if kind != "assignment":
            pending_exams = select(ExamSubmission.id).where(ExamSubmission.status == "review_required")
            targets.append(ExamAnswer.manual_score_at.is_(None) & ExamAnswer.manual_score_reason.is_(None)
                           & ExamAnswer.submission_id.in_(pending_exams))
        pending = official_ai_review_condition() & or_(*targets)
        condition = pending if status == "review_required" else (
            (CodeGrade.status == "completed") & ~func.coalesce(pending, False)
        )
        query = query.where(condition)
        count_q = count_q.where(condition)
    elif status:
        query = query.where(CodeGrade.status == status)
        count_q = count_q.where(CodeGrade.status == status)

    # 可选课程/教学班范围只做交集收窄，不替代上面的课程权限过滤。
    if course_id is not None:
        if kind == "assignment":
            query = query.where(Assignment.course_id == course_id)
            count_q = count_q.where(Assignment.course_id == course_id)
        elif kind == "exam":
            query = query.where(Exam.course_id == course_id)
            count_q = count_q.where(Exam.course_id == course_id)
        else:
            condition = or_(Assignment.course_id == course_id, Exam.course_id == course_id)
            query = query.where(condition)
            count_q = count_q.where(condition)
    if offering_id is not None:
        if kind == "assignment":
            query = query.where(Assignment.offering_id == offering_id)
            count_q = count_q.where(Assignment.offering_id == offering_id)
        elif kind == "exam":
            query = query.where(Exam.offering_id == offering_id)
            count_q = count_q.where(Exam.offering_id == offering_id)
        else:
            condition = or_(Assignment.offering_id == offering_id, Exam.offering_id == offering_id)
            query = query.where(condition)
            count_q = count_q.where(condition)

    if entry_id is not None:
        if kind is None:
            raise api_error(400, "INVALID_KIND", "按任务筛选时请选择作业或考试")
        task_id = Assignment.id if kind == "assignment" else Exam.id
        query = query.where(task_id == entry_id)
        count_q = count_q.where(task_id == entry_id)
    return query, count_q


def _score_text(value) -> str | None:
    if value is None:
        return None
    try:
        return format(Decimal(str(value)), "f")
    except (InvalidOperation, ValueError):
        return str(value)


def _effective_raw_total(cg: CodeGrade) -> float | None:
    """统一原始分派生：优先返回落库 raw_total（含 0）；缺失时若四维分项齐全且非在途状态，则按 F+A+R+Q 求和。"""
    if cg.raw_total is not None:
        return cg.raw_total
    if cg.status in ("pending", "queued", "running"):
        return None
    parts = (cg.functional_score, cg.algorithm_score, cg.robustness_score, cg.quality_score)
    if all(v is not None for v in parts):
        return round(sum(float(v) for v in parts), 4)
    return None


def _grade_review_snapshot(db: Session, cg: CodeGrade, target, target_kind: str, *,
                            result_revision: int | None = None) -> dict:
    """完整、不可变的前后分项/换算/规则快照；不改写未调整的分数。"""
    score_fields = (
        "functional_score", "algorithm_score", "robustness_score", "quality_score",
        "raw_total", "score_cap", "final_score_100", "scaled_score",
    )
    scores = {name: getattr(cg, name, None) for name in score_fields}
    details = cg.deterministic_details if isinstance(cg.deterministic_details, dict) else {}
    source = details.get("source") if isinstance(details.get("source"), dict) else {}
    version_id = source.get("grading_version_id") or details.get("grading_version_id")
    version = db.get(JudgeGradingVersion, version_id) if isinstance(version_id, int) else None
    rubric = db.get(QuestionRubric, cg.rubric_id) if cg.rubric_id else None
    ai_result = cg.ai_result if isinstance(cg.ai_result, dict) else {}
    rubric_version = rubric.version if rubric is not None else ai_result.get("rubric_version")
    exam_points = None
    if target_kind == "exam_answer" and target is not None:
        from app.services.grading_version_service import frozen_points_for_question

        parent = db.get(ExamSubmission, target.submission_id)
        exam_points = frozen_points_for_question(parent, target.question_id) if parent is not None else None
    target_score = getattr(target, "score", None) if target is not None else None
    target_revision = getattr(target, "result_revision", None) if target is not None else None
    target_status = (
        getattr(target, "status", None) if target_kind == "submission"
        else getattr(target, "grading_status", None)
    ) if target is not None else None
    revision = int(cg.result_revision or 0) if result_revision is None else int(result_revision)
    rules = {
        "rubric_id": cg.rubric_id,
        "rubric_version": rubric_version,
        "grading_version_id": version_id,
        "grading_version": version.version if version is not None else None,
        "grading_version_status": version.status if version is not None else None,
        "grading_mode_snapshot": version.grading_mode_snapshot if version is not None else None,
        "execution_mode": version.execution_mode if version is not None else None,
        "source_result_revision": source.get("result_revision"),
        "accepted_result_revision": source.get("accepted_result_revision"),
        "spec_digest": version.spec_digest if version is not None else None,
        "source_digest": version.source_digest if version is not None else None,
        "score_cap_rules": version.score_cap_rules if version is not None else None,
        "deterministic_groups": details.get("groups"),
        "cap": scores["score_cap"],
        "formula": "F60 + A20 + R10 + Q10; raw_total=round(F+A+R+Q, 4); "
                   "final=min(raw_total, score_cap) when capped; scaled=round(final/100*exam_points, 4)",
    }
    conversion = {
        "base_score_max": 100,
        "base_unit": "percent",
        "exam_points": exam_points,
        "target_unit": "points" if target_kind == "exam_answer" else "percent",
        "target_score": target_score,
        "rounding_digits": 4,
        "score_cap_applied": cg.score_cap is not None,
        "scaled_score": scores["scaled_score"],
        "description": "final_score_100 → scaled_score = round(final_score_100 / 100 * frozen_points, 4)"
                       if target_kind == "exam_answer" else "final_score_100 kept on the 0-100 scale",
    }
    return {
        "result_revision": revision,
        "mode": cg.mode,
        "status": cg.status,
        "needs_teacher_review": bool(cg.needs_teacher_review),
        "review_reason": cg.review_reason,
        **scores,
        "components": {name: scores[name] for name in score_fields[:4]},
        "totals": {name: scores[name] for name in score_fields[4:]},
        "score_decimal": {name: _score_text(value) for name, value in scores.items()} | {
            "target_score": _score_text(target_score),
        },
        "rubric_id": cg.rubric_id,
        "rubric_version": rubric_version,
        "grading_version_id": version_id,
        "rules": rules,
        "conversion": conversion,
        "target": {
            "kind": target_kind,
            "id": (target.id if target is not None else None),
            "score": target_score,
            "result_revision": target_revision,
            "status": target_status,
        },
    }


def _confirmation_read(event: AuditEvent) -> dict:
    changes = event.changes if isinstance(event.changes, dict) else {}
    original = changes.get("original_snapshot") or {}
    replacement = changes.get("replacement_snapshot") or {}
    score_fields = (
        "functional_score", "algorithm_score", "robustness_score", "quality_score",
        "raw_total", "score_cap", "final_score_100", "scaled_score",
    )
    return {
        "id": event.id,
        "event_type": "confirmed_no_change",
        "action": "confirmed_no_change",
        "reason": changes.get("reason", event.reason),
        "reviewer_id": event.actor_id,
        "created_at": event.created_at.isoformat() if event.created_at else None,
        "result_revision_before": changes.get("result_revision_before", original.get("result_revision")),
        "result_revision_after": changes.get("result_revision_after", replacement.get("result_revision")),
        "original_snapshot": original,
        "replacement_snapshot": replacement,
        "scores_before": {name: original.get(name) for name in score_fields},
        "scores_after": {name: replacement.get(name) for name in score_fields},
        "no_score_change": True,
        "grade_id": changes.get("grade_id", event.target_id),
    }


@router.get("/grades", response_model=PaginatedResponse)
def list_grades(
    kind: str | None = Query(None),
    entry_id: int | None = None,
    question_id: int | None = Query(None),
    student_id: int | None = Query(None),
    student_name: str | None = Query(None),
    status: str | None = Query(None),
    course_id: int | None = None,
    offering_id: int | None = None,
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    page, page_size = pagination.page, pagination.page_size
    _teacher_or_admin(current_user)

    query, count_q = _build_grade_base_query(
        db, current_user, kind, question_id, student_id, status, student_name,
        course_id=course_id, offering_id=offering_id, entry_id=entry_id,
    )

    total = db.scalar(count_q) or 0
    grades = db.scalars(
        query.order_by(CodeGrade.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()

    submission_ids = [cg.submission_id for cg in grades if cg.submission_id]
    exam_answer_ids = [cg.exam_answer_id for cg in grades if cg.exam_answer_id]
    students_by_submission = {}
    students_by_exam_answer = {}
    assignment_context = {}
    exam_context = {}
    assignment_manual_scores = {}
    if submission_ids:
        # Keep the existing page-sized lookup. Never fetch the review reason
        # or full judge output just to distinguish a manual zero from no mark.
        for sid, uid, name, score, has_manual in db.execute(
            select(Submission.id, User.id, User.real_name, Submission.score,
                   Submission.result_details["manual_review"]["score"].as_float().is_not(None))
            .join(User, Submission.student_id == User.id)
            .where(Submission.id.in_(submission_ids))
        ):
            students_by_submission[sid] = (uid, name)
            if has_manual:
                assignment_manual_scores[sid] = score
        for sid, aid, atitle, cid, ctitle, qid, qtitle in db.execute(
            select(Submission.id, Assignment.id, Assignment.title, Course.id, Course.title,
                   JudgeQuestion.id, JudgeQuestion.title)
            .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
            .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)
            .join(Course, Course.id == Assignment.course_id)
            .where(Submission.id.in_(submission_ids))
        ):
            assignment_context[sid] = {
                "course_id": cid, "course_title": ctitle, "question_id": qid,
                "question_title": qtitle, "task_id": aid, "task_title": atitle,
            }
    if exam_answer_ids:
        students_by_exam_answer = {
            exam_answer_id: (student_id, student_name, student_username)
            for exam_answer_id, student_id, student_name, student_username in db.execute(
                select(ExamAnswer.id, User.id, User.real_name, User.username)
                .join(ExamSubmission, ExamAnswer.submission_id == ExamSubmission.id)
                .join(User, ExamSubmission.student_id == User.id)
                .where(ExamAnswer.id.in_(exam_answer_ids))
            ).all()
        }
        for answer_id, exam_id, exam_title, course_id_, course_title_, question_id_, question_title_ in db.execute(
            select(ExamAnswer.id, Exam.id, Exam.title, Course.id, Course.title,
                   ExamQuestion.id, ExamQuestion.prompt)
            .join(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)
            .join(Exam, Exam.id == ExamQuestion.exam_id)
            .join(Course, Course.id == Exam.course_id)
            .where(ExamAnswer.id.in_(exam_answer_ids))
        ):
            exam_context[answer_id] = {
                "course_id": course_id_, "course_title": course_title_,
                "question_id": question_id_, "question_title": question_title_,
                "task_id": exam_id, "task_title": exam_title,
            }

    items = []
    for cg in grades:
        student = students_by_submission.get(cg.submission_id) if cg.submission_id else None
        if student is None and cg.exam_answer_id:
            student = students_by_exam_answer.get(cg.exam_answer_id)
        if cg.submission_id:
            grade_kind, context = "assignment", assignment_context.get(cg.submission_id, {})
        elif cg.exam_answer_id:
            grade_kind, context = "exam", exam_context.get(cg.exam_answer_id, {})
        else:
            grade_kind, context = "practice", {}
        items.append({
            "id": cg.id, "submission_id": cg.submission_id, "exam_answer_id": cg.exam_answer_id,
            "student_id": student[0] if student else None,
            "student_name": student[1] if student else None,
            "kind": grade_kind, "mode": cg.mode, "status": cg.status,
            "result_revision": int(cg.result_revision or 0),
            **context,
            "entry_title": context.get("task_title"),
            "functional_score": cg.functional_score, "algorithm_score": cg.algorithm_score,
            "robustness_score": cg.robustness_score, "quality_score": cg.quality_score,
            "raw_total": _effective_raw_total(cg), "score_cap": cg.score_cap,
            "assignment_manual_score_100": assignment_manual_scores.get(cg.submission_id),
            "final_score_100": cg.final_score_100,
            "needs_teacher_review": cg.needs_teacher_review,
            "attempt_count": cg.attempt_count,
            "created_at": cg.created_at.isoformat() if cg.created_at else None,
        })
    return PaginatedResponse(items=items, page=page, page_size=page_size, total=total)


@router.get("/grades/{grade_id}")
def get_grade_detail(
    grade_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    cg = db.get(CodeGrade, grade_id)
    if cg is None:
        raise api_error(404, "NOT_FOUND", "评分记录不存在")
    if cg.practice_submission_id and current_user.role != "admin":
        # 练习详情可能带学生源码与评分明细：教师一律 403，绝不静默返回空字段
        raise api_error(403, "FORBIDDEN", "自主练习评分仅管理员可见")

    # 权限：fail-closed——关联缺失时拒绝访问
    if current_user.role != "admin":
        course_ids = _teacher_course_ids(db, current_user)
        if not course_ids:
            raise api_error(403, "FORBIDDEN", "无权访问")
        if cg.submission_id:
            sub = db.get(Submission, cg.submission_id)
            if not sub:
                raise api_error(403, "FORBIDDEN", "提交记录不存在")
            q = db.get(JudgeQuestion, sub.question_id)
            if not q:
                raise api_error(403, "FORBIDDEN", "题目不存在")
            a = db.get(Assignment, q.assignment_id)
            if not a or a.course_id not in course_ids:
                raise api_error(403, "FORBIDDEN", "无权访问")
        elif cg.exam_answer_id:
            ans = db.get(ExamAnswer, cg.exam_answer_id)
            if not ans:
                raise api_error(403, "FORBIDDEN", "答案记录不存在")
            q = db.get(ExamQuestion, ans.question_id)
            if not q:
                raise api_error(403, "FORBIDDEN", "题目不存在")
            e = db.get(Exam, q.exam_id)
            if not e or e.course_id not in course_ids:
                raise api_error(403, "FORBIDDEN", "无权访问")
        else:
            raise api_error(403, "FORBIDDEN", "无效的评分记录")

    overrides = db.scalars(
        select(GradeOverride).where(GradeOverride.code_grade_id == grade_id).order_by(GradeOverride.id.desc())
    ).all()
    confirmations = db.scalars(
        select(AuditEvent).where(
            AuditEvent.action == "ai_grade.review_confirmed",
            AuditEvent.target_type == "code_grade",
            AuditEvent.target_id == str(grade_id),
        ).order_by(AuditEvent.id.desc())
    ).all()

    # 获取学生代码与只读上下文（关联缺失时字段为 None，不抛错）
    student_code = None
    student_name = student_username = question_title = course_title = None
    course_id = question_id = task_id = task_title = None
    grade_kind = ("assignment" if cg.submission_id else "exam" if cg.exam_answer_id
                  else "practice" if cg.practice_submission_id else None)
    submitted_at = None
    execution_time_ms = None
    tests_passed = None
    tests_total = None
    grading_version_id = None
    evidence_source = None
    evidence_target = None
    assignment_manual_score = None
    read_only = False
    if cg.submission_id:
        sub = db.get(Submission, cg.submission_id)
        if sub:
            student_code = sub.code
            submitted_at = sub.created_at
            execution_time_ms = sub.execution_time_ms
            evidence_target = sub
            evidence_source = "submission"
            # Preserve the AI evidence. Only the separate manual-score path
            # makes an assignment score authoritative over this grade record.
            manual = (sub.result_details or {}).get("manual_review")
            if isinstance(manual, dict) and manual.get("score") is not None:
                assignment_manual_score = sub.score
            student = db.get(User, sub.student_id)
            if student:
                student_name = student.real_name
                student_username = student.username
            q = db.get(JudgeQuestion, sub.question_id)
            if q:
                question_id = q.id
                question_title = q.title
                a = db.get(Assignment, q.assignment_id)
                if a:
                    task_id, task_title = a.id, a.title
                    read_only = _task_read_only(db, a)
                    c = db.get(Course, a.course_id)
                    course_id = c.id if c else a.course_id
                    course_title = c.title if c else None
    elif cg.exam_answer_id:
        ans = db.get(ExamAnswer, cg.exam_answer_id)
        if ans:
            student_code = ans.code_answer
            evidence_target = ans
            evidence_source = "exam_answer"
            es = db.get(ExamSubmission, ans.submission_id)
            # 保存草稿时已创建答案。按试卷交卷时间展示，历史数据缺失时沿用原回退。
            submitted_at = (es.submitted_at if es else None) or ans.created_at
            if es:
                student = db.get(User, es.student_id)
                if student:
                    student_name = student.real_name
                    student_username = student.username
            eq = db.get(ExamQuestion, ans.question_id)
            if eq:
                question_id = eq.id
                question_title = eq.prompt
                ex = db.get(Exam, eq.exam_id)
                if ex:
                    task_id, task_title = ex.id, ex.title
                    read_only = _task_read_only(db, ex)
                    c = db.get(Course, ex.course_id)
                    course_id = c.id if c else ex.course_id
                    course_title = c.title if c else None
    elif cg.practice_submission_id:
        from app.models.practice import PracticeProblem, PracticeSubmission
        ps = db.get(PracticeSubmission, cg.practice_submission_id)
        if ps:
            student_code = ps.code
            submitted_at = ps.created_at
            execution_time_ms = ps.execution_time_ms
            evidence_target = ps
            evidence_source = "practice_submission"
            student = db.get(User, ps.student_id)
            if student:
                student_name = student.real_name
                student_username = student.username
            pp = db.get(PracticeProblem, ps.problem_id)
            if pp:
                question_id = pp.id
                question_title = pp.title
                task_id, task_title = pp.id, pp.title

    # 复核的是这一次评分。重评后提交上的新版本和耗时不能拼到旧评分的确定性证据中。
    details = cg.deterministic_details
    recorded_version = evidence_version(details)
    if evidence_target is not None:
        grading_version_id = evidence_target.grading_version_id
        tests_passed, tests_total = valid_test_counts(evidence_target.tests_passed, evidence_target.tests_total)
    recorded_revision = source_revision(details)
    version_changed = recorded_version is not None and recorded_version != grading_version_id
    revision_changed = recorded_revision is not None and recorded_revision != getattr(evidence_target, "result_revision", None)
    if version_changed or revision_changed:
        execution_time_ms = None
    if tests_total is None or version_changed or revision_changed:
        tests_passed, tests_total = tests_from_groups(details)
        evidence_source = "deterministic_details" if tests_total is not None else None
        grading_version_id = recorded_version

    return {
        "id": cg.id, "submission_id": cg.submission_id, "exam_answer_id": cg.exam_answer_id,
        "rubric_id": cg.rubric_id, "mode": cg.mode, "status": cg.status,
        "kind": grade_kind, "result_revision": int(cg.result_revision or 0),
        "read_only": read_only,
        "course_id": course_id, "course_title": course_title,
        "question_id": question_id, "question_title": question_title,
        "task_id": task_id, "task_title": task_title, "entry_title": task_title,
        "functional_score": cg.functional_score, "algorithm_score": cg.algorithm_score,
        "robustness_score": cg.robustness_score, "quality_score": cg.quality_score,
        "raw_total": _effective_raw_total(cg), "score_cap": cg.score_cap,
        "final_score_100": cg.final_score_100, "scaled_score": cg.scaled_score,
        "deterministic_details": cg.deterministic_details,
        "static_analysis": cg.static_analysis,
        "ai_result": cg.ai_result, "raw_response": cg.raw_response,
        "student_code": student_code,
        "needs_teacher_review": cg.needs_teacher_review,
        "review_reason": cg.review_reason,
        "attempt_count": cg.attempt_count, "last_error": cg.last_error,
        "student_name": student_name, "student_username": student_username,
        "question_title": question_title, "course_title": course_title,
        "submitted_at": submitted_at.isoformat() if submitted_at else None,
        "finished_at": cg.finished_at.isoformat() if cg.finished_at else None,
        "execution_time_ms": execution_time_ms,
        "tests_passed": tests_passed,
        "tests_total": tests_total,
        "grading_version_id": grading_version_id,
        "evidence_source": evidence_source,
        "evidence_snapshot_changed": version_changed or revision_changed,
        "assignment_manual_score_100": assignment_manual_score,
        "overrides": [{
            "id": o.id, "original_snapshot": o.original_snapshot,
            "replacement_snapshot": o.replacement_snapshot,
            "reason": o.reason, "reviewer_id": o.reviewer_id,
            "created_at": o.created_at.isoformat() if o.created_at else None,
            "result_revision_before": (o.original_snapshot or {}).get("result_revision")
            if isinstance(o.original_snapshot, dict) else None,
            "result_revision_after": (o.replacement_snapshot or {}).get("result_revision")
            if isinstance(o.replacement_snapshot, dict) else None,
        } for o in overrides],
        # “核对无误”是独立不可变事件，不伪装成改分/覆盖，也不混入 overrides。
        "confirmations": [_confirmation_read(event) for event in confirmations],
    }


def _requeue_grade(
    db: Session, redis_client, cg_ref: CodeGrade, *,
    allow_completed: bool = False, commit: bool = True, actor: User | None = None,
) -> dict:
    """retry 的事务内核心：锁 target → 校验来源版本 → 重置为 pending 并重新入队。

    ``allow_completed=True`` 供成绩异议重评使用——异议本身就是对已完成结果的
    合法重评理由；其余保护（来源版本校验、三类 409、清认领、代次递增）完全一致。
    ``commit=False`` 时由调用方（异议处理）把 reset 与 appeal 状态收在同一事务里。
    """
    if actor is not None:
        lock_grade_for_write(db, actor, cg_ref)
    if cg_ref.status in ("running", "queued", "pending"):
        return {"ok": True, "grade_id": cg_ref.id, "status": cg_ref.status,
                "message": "评分进行中，不重复入队"}
    if cg_ref.status == "completed" and not allow_completed:
        raise api_error(400, "ALREADY_COMPLETED", "评分已成功完成，无需重试。如需重新评分请使用重评功能。")

    kind, _, target, _ = _lock_retry_target_and_validate_source(db, cg_ref)
    cg = db.scalar(select(CodeGrade).where(CodeGrade.id == cg_ref.id).with_for_update()
                   .execution_options(populate_existing=True))
    if cg is None:
        raise api_error(404, "NOT_FOUND", "评分记录不存在")

    # 目标锁定后重新确认状态，挡住锁等待期间已被其他 worker 改变的任务。
    if cg.status in ("running", "queued", "pending"):
        return {"ok": True, "grade_id": cg.id, "status": cg.status, "message": "评分进行中，不重复入队"}
    if cg.status == "completed" and not allow_completed:
        raise api_error(400, "ALREADY_COMPLETED", "评分已成功完成，无需重试。如需重新评分请使用重评功能。")

    grade_id = cg.id
    if kind == "exam_answer" and cg.mode == "active":
        from app.services.exam_grading import reopen_for_ai_regrade
        reopen_for_ai_regrade(db, target)
    cg.status = "pending"
    cg.needs_teacher_review = False
    cg.review_reason = None
    cg.last_error = None
    cg.attempt_count = 0
    # 受控重试：旧代次必须失效，否则上一轮仍在运行的写入会与新结果竞争
    cg.claim_token = None
    cg.result_revision = (cg.result_revision or 0) + 1
    if commit:
        db.commit()
    else:
        db.flush()

    ok = enqueue_ai_grade(db, redis_client, grade_id, commit=commit)
    if commit:
        db.commit()
    return {"ok": ok, "grade_id": grade_id, "status": "queued" if ok else "pending"}


@router.post("/grades/{grade_id}/retry")
def retry_grade(
    grade_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    redis_client=Depends(get_redis_client),
):
    _teacher_or_admin(current_user)
    cg_ref = db.get(CodeGrade, grade_id)
    if cg_ref is None:
        raise api_error(404, "NOT_FOUND", "评分记录不存在")

    # 权限：教师只能操作自己课程的评分
    if current_user.role != "admin":
        _check_grade_permission(db, cg_ref, current_user)

    return _requeue_grade(db, redis_client, cg_ref, actor=current_user)


def _target_kind_for_grade(cg: CodeGrade) -> str:
    if cg.submission_id:
        return "submission"
    if cg.exam_answer_id:
        return "exam_answer"
    if cg.practice_submission_id:
        return "practice_submission"
    raise api_error(409, "GRADING_TARGET_MISSING", "评分记录没有绑定提交")


def _assert_result_revision(cg: CodeGrade, expected: int) -> None:
    current = int(cg.result_revision or 0)
    if expected != current:
        raise api_error(
            409, "RESULT_REVISION_CONFLICT",
            "评分结果已被其他操作更新，请刷新后核对当前分数再重试",
            fields={
                "expected_result_revision": [str(expected)],
                "current_result_revision": [str(current)],
            },
        )


def _lock_grade_for_review(db: Session, grade_id: int, current_user: User):
    cg_ref = db.get(CodeGrade, grade_id)
    if cg_ref is None:
        raise api_error(404, "NOT_FOUND", "评分记录不存在")
    if current_user.role != "admin":
        _check_grade_permission(db, cg_ref, current_user)
    # 先锁 target 再锁 CodeGrade：AI 终态写入遵循同一顺序，本次写入不会被抢插。
    lock_grade_for_write(db, current_user, cg_ref)
    target = _lock_override_target(db, cg_ref)
    cg = db.scalar(select(CodeGrade).where(CodeGrade.id == grade_id).with_for_update()
                   .execution_options(populate_existing=True))
    if cg is None:
        raise api_error(404, "NOT_FOUND", "评分记录不存在")
    # 锁等待期间可能已转为在途；此时它持有有效认领，晚到的终态写入会覆盖本次写回。
    if cg.status in ("pending", "queued", "running"):
        raise api_error(409, "AI_GRADING_IN_PROGRESS", "AI 评分仍在进行，请稍后重试")
    return cg, target


def _finalize_active_review(db: Session, cg: CodeGrade, target) -> None:
    """按现有复核状态机把 active 评分同步到正式目标；shadow 只清待复核标记。"""
    if cg.mode != "active":
        return
    cg.status = "completed"
    cg.finished_at = datetime.now(timezone.utc)
    if cg.submission_id:
        target.score = cg.final_score_100
        target.status = "graded"
    elif cg.exam_answer_id and cg.scaled_score is not None:
        from app.services.exam_service import round_score
        from app.services.exam_grading import refresh_exam_totals
        from app.services.grading_version_service import frozen_points_for_question

        parent = db.get(ExamSubmission, target.submission_id)
        points = frozen_points_for_question(parent, target.question_id) if parent else None
        target.score = round_score(cg.scaled_score, points=points)
        target.grading_status = "completed"
        db.flush()
        refresh_exam_totals(target.submission_id, db)
    elif cg.practice_submission_id:
        # 自主练习：管理员复核与 CodeGrade 同一事务落到练习提交上
        target.score = cg.final_score_100
        target.grading_status = "completed"
        target.finished_at = datetime.now(timezone.utc)
        target.last_error = None
    target.result_revision = (target.result_revision or 0) + 1
    if cg.practice_submission_id:
        db.flush()
        from app.services import practice_badge_service

        practice_badge_service.settle_after_terminal_write(db, target.id)


def _scores_changed(original: dict, replacement: dict) -> bool:
    fields = (
        "functional_score", "algorithm_score", "robustness_score", "quality_score",
        "raw_total", "score_cap", "final_score_100", "scaled_score",
    )
    for field in fields:
        left, right = original.get(field), replacement.get(field)
        if left is None or right is None:
            if left is not right:
                return True
        elif not math.isclose(float(left), float(right), rel_tol=0, abs_tol=1e-12):
            return True
    left_target = (original.get("target") or {}).get("score")
    right_target = (replacement.get("target") or {}).get("score")
    if left_target is None or right_target is None:
        return left_target is not right_target
    return not math.isclose(float(left_target), float(right_target), rel_tol=0, abs_tol=1e-12)


def _apply_grade_override(
    db: Session, grade_id: int, data: GradeOverrideCreate, current_user: User,
) -> dict:
    """override 端点的事务内核心：不提交，由调用方收口。

    拒绝条件（与 judge.py 人工最终分保持同一套不变量）：
    * 主判题在途（``grading_status in queued/running``）→ 409 GRADING_IN_PROGRESS；
    * AI 评分在途（``CodeGrade.status in pending/queued/running``）→ 409 AI_GRADING_IN_PROGRESS；
    * 人工最终分已生效 → 409 MANUAL_SCORE_FINAL（只能走 manual-score 通道修改）；
    * expected_result_revision 与锁内结果修订不一致 → 409 RESULT_REVISION_CONFLICT。
    """
    cg, target = _lock_grade_for_review(db, grade_id, current_user)
    _assert_result_revision(cg, data.expected_result_revision)
    target_kind = _target_kind_for_grade(cg)
    original = _grade_review_snapshot(db, cg, target, target_kind)

    a_score = float(data.algorithm_score) if data.algorithm_score is not None else cg.algorithm_score or 0
    q_score = float(data.quality_score) if data.quality_score is not None else cg.quality_score or 0
    # 确定性分缺失时**不得**按 0 合分。
    # 注意：functional_score/robustness_score 列有 default=0，因此"没有确定性判题"的记录
    # 与"真实 0 分"在数值上无法区分；判据是 deterministic_details 是否记录了确定性结果。
    deterministic_present = bool((cg.deterministic_details or {}).get("groups"))
    f_score = float(data.functional_score) if data.functional_score is not None else cg.functional_score
    r_score = float(data.robustness_score) if data.robustness_score is not None else cg.robustness_score
    if data.final_score_100 is None and not deterministic_present \
            and (data.functional_score is None or data.robustness_score is None):
        raise api_error(
            422, "DETERMINISTIC_SCORES_REQUIRED",
            "该评分记录缺少确定性分（功能/边界），不能按 0 合分；请显式提供 functional_score "
            "与 robustness_score，或直接给出 final_score_100",
            fields={"missing": [name for name, value in (
                ("functional_score", data.functional_score),
                ("robustness_score", data.robustness_score)) if value is None]},
        )
    if data.functional_score is not None:
        cg.functional_score = float(data.functional_score)
    if data.robustness_score is not None:
        cg.robustness_score = float(data.robustness_score)

    if data.algorithm_score is not None:
        cg.algorithm_score = float(data.algorithm_score)
    if data.quality_score is not None:
        cg.quality_score = float(data.quality_score)

    if data.final_score_100 is not None:
        cg.final_score_100 = float(data.final_score_100)
    else:
        # 教师未指定总分→合并 F+A+R+Q 重算
        merged = merge_scores(f=f_score, a=a_score, r=r_score, q=q_score, cap=cg.score_cap, exam_points=None)
        cg.raw_total = merged.raw_total
        cg.final_score_100 = merged.final_score_100

    # 考试 CodeGrade：始终按题目分值重算 scaled_score（无论教师改 A/Q 还是总分）
    if cg.exam_answer_id:
        from app.services.grading_version_service import frozen_points_for_question

        exam_submission = db.get(ExamSubmission, target.submission_id)
        frozen_points = (frozen_points_for_question(exam_submission, target.question_id)
                         if exam_submission is not None else None)
        if frozen_points is None or frozen_points <= 0:
            raise api_error(409, "FROZEN_POINTS_MISSING",
                            "该考试提交缺少可信分值快照，不能修改正式成绩")
        cg.scaled_score = round((cg.final_score_100 or 0) / 100 * frozen_points, 4)

    if cg.needs_teacher_review:
        cg.needs_teacher_review = False
        cg.review_reason = None

    # 同步正式分 + 标记为已完成
    _finalize_active_review(db, cg, target)

    # 使任何滞留认领失效：ai_claim_guard 要求 status=='running' 且 claim_token 匹配，
    # 清空后晚到的 AI 终态写入必然被栅栏拒绝，不会静默回退本次覆盖。
    cg.claim_token = None
    cg.result_revision = (cg.result_revision or 0) + 1
    replacement = _grade_review_snapshot(db, cg, target, target_kind)
    replacement["requested_scores"] = {
        name: _score_text(value) for name, value in (
            ("functional_score", data.functional_score), ("robustness_score", data.robustness_score),
            ("algorithm_score", data.algorithm_score), ("quality_score", data.quality_score),
            ("final_score_100", data.final_score_100),
        ) if value is not None
    }
    override_record = GradeOverride(
        code_grade_id=grade_id, original_snapshot=original,
        replacement_snapshot=replacement, reason=data.reason, reviewer_id=current_user.id,
    )
    db.add(override_record)
    db.flush()
    from app.services.appeal_service import resolve_regrading_appeals

    resolve_regrading_appeals(db, grade_id)
    changed = _scores_changed(original, replacement)
    return {
        "ok": True, "grade_id": grade_id, "original": original, "replacement": replacement,
        "original_snapshot": original, "replacement_snapshot": replacement,
        "result_revision": int(cg.result_revision or 0), "changed": changed,
    }


def _confirm_grade_review(
    db: Session, grade_id: int, data: GradeReviewConfirm, current_user: User,
) -> dict:
    """核对无误：不改分数，只写不可变确认事件并清除待复核状态。"""
    cg, target = _lock_grade_for_review(db, grade_id, current_user)
    _assert_result_revision(cg, data.expected_result_revision)
    if not (cg.needs_teacher_review or cg.status == "review_required"):
        raise api_error(409, "REVIEW_NOT_PENDING", "当前评分没有待复核项，无需重复核对")
    if cg.final_score_100 is None or not math.isfinite(float(cg.final_score_100)):
        raise api_error(409, "GRADE_SCORE_MISSING", "当前评分没有可确认的正式分数，请先调整评分或重试")
    if cg.exam_answer_id and cg.scaled_score is None:
        from app.services.grading_version_service import frozen_points_for_question

        exam_submission = db.get(ExamSubmission, target.submission_id)
        frozen_points = (frozen_points_for_question(exam_submission, target.question_id)
                         if exam_submission is not None else None)
        if frozen_points is None or frozen_points <= 0:
            raise api_error(409, "FROZEN_POINTS_MISSING",
                            "该考试提交缺少可信分值快照，不能确认正式成绩")
        cg.scaled_score = round(cg.final_score_100 / 100 * frozen_points, 4)
    target_kind = _target_kind_for_grade(cg)
    original = _grade_review_snapshot(db, cg, target, target_kind)
    old_revision = int(cg.result_revision or 0)
    cg.needs_teacher_review = False
    cg.review_reason = None
    _finalize_active_review(db, cg, target)
    cg.claim_token = None
    cg.result_revision = old_revision + 1
    replacement = _grade_review_snapshot(db, cg, target, target_kind)
    event = AuditEvent(
        actor_id=current_user.id, action="ai_grade.review_confirmed",
        target_type="code_grade", target_id=str(grade_id), reason=data.reason,
        changes={
            "event_type": "confirmed_no_change", "grade_id": grade_id,
            "reason": data.reason, "result_revision_before": old_revision,
            "result_revision_after": int(cg.result_revision),
            "original_snapshot": original, "replacement_snapshot": replacement,
            "scores_changed": False, "no_override_record": True,
        },
    )
    db.add(event)
    db.flush()
    from app.services.appeal_service import resolve_regrading_appeals

    resolve_regrading_appeals(db, grade_id)
    confirmation = _confirmation_read(event)
    return {
        "ok": True, "grade_id": grade_id, "action": "confirmed_no_change",
        "changed": False, "scores_changed": False,
        "result_revision": int(cg.result_revision or 0),
        "original": original, "replacement": replacement,
        "original_snapshot": original, "replacement_snapshot": replacement,
        "confirmation": confirmation,
    }


@router.post("/grades/{grade_id}/override")
def override_grade(
    grade_id: int,
    data: GradeOverrideCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """教师覆盖 AI 评分维度分（HTTP 入口，事务在此收口）。"""
    _teacher_or_admin(current_user)
    result = _apply_grade_override(db, grade_id, data, current_user)
    db.commit()
    return result


@router.post("/grades/{grade_id}/confirm")
def confirm_grade_review(
    grade_id: int,
    data: GradeReviewConfirm,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """核对无误：无需改分即可完成复核，产生独立确认事件。"""
    _teacher_or_admin(current_user)
    result = _confirm_grade_review(db, grade_id, data, current_user)
    db.commit()
    return result


@router.post("/questions/{kind}/{question_id}/regrade")
def regrade_question(
    kind: str,
    question_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    redis_client=Depends(get_redis_client),
):
    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, kind, question_id)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    question = _get_question(db, kind, question_id)
    if question is None:
        raise api_error(404, "NOT_FOUND", "题目不存在")

    if kind in ("assignment", "exam"):
        from app.services.offering_service import require_task_manager
        task = db.get(Assignment if kind == "assignment" else Exam,
                      question.assignment_id if kind == "assignment" else question.exam_id)
        require_task_manager(db, task, current_user, write=True)

    from app.services.grading_version_service import (
        rubric_binding_ok,
        version_id_from_map_entry,
    )

    if kind == "assignment":
        target_model = Submission
        target_fk = "submission_id"
        target_lock_kind = "submission"
        target_question_col = Submission.question_id
    elif kind == "exam":
        target_model = ExamAnswer
        target_fk = "exam_answer_id"
        target_lock_kind = "exam_answer"
        target_question_col = ExamAnswer.question_id
    else:
        from app.models.practice import PracticeSubmission

        target_model = PracticeSubmission
        target_fk = "practice_submission_id"
        target_lock_kind = "practice_submission"
        target_question_col = PracticeSubmission.problem_id

    target_ids = db.scalars(
        select(target_model.id).where(target_question_col == question_id)
        .order_by(target_model.id)
    ).all()
    count = queued = skipped_manual = skipped_unbound = 0
    for target_id in target_ids:
        lock_result_for_write(db, current_user, target_lock_kind, target_id)
        # Keep the target -> CodeGrade lock order used by manual scoring and AI writes.
        target = db.scalar(
            select(target_model).where(target_model.id == target_id).with_for_update()
            .execution_options(populate_existing=True)
        )
        if target is None:
            continue
        if kind == "practice_problem" and target.grading_status in ("queued", "running"):
            continue
        details = target.result_details or {}
        manual = details.get("manual_review") if kind == "assignment" else None
        if ((isinstance(manual, dict) and manual.get("score") is not None)
                or (kind == "exam" and (target.manual_score_at is not None
                                        or target.manual_score_reason is not None))):
            skipped_manual += 1
            continue

        version_id = target.grading_version_id
        if kind == "exam":
            parent = db.get(ExamSubmission, target.submission_id)
            mapping = (parent.grading_version_map or {}) if parent is not None else {}
            frozen_id = version_id_from_map_entry(mapping.get(str(target.question_id)))
            if not version_id or frozen_id != version_id:
                skipped_unbound += 1
                continue
        version = db.get(JudgeGradingVersion, version_id) if version_id else None
        if (version is None or version.execution_mode != "data_v1"
                or version.grading_mode_snapshot not in ("active", "shadow")
                or (version.payload or {}).get("schema_version") != 2
                or (version.payload or {}).get("execution_model") != "isolated_case_v2"
                or not rubric_binding_ok(db, version)
                or details.get("grading_version_id") != version.id):
            skipped_unbound += 1
            continue
        f_score = details.get("f_score") if details.get("f_score") is not None else getattr(target, "functional_score", None)
        r_score = details.get("r_score") if details.get("r_score") is not None else getattr(target, "robustness_score", None)
        groups = details.get("groups")
        if (not isinstance(f_score, (int, float)) or isinstance(f_score, bool)
                or not isinstance(r_score, (int, float)) or isinstance(r_score, bool)
                or not isinstance(groups, list)):
            skipped_unbound += 1
            continue

        existing = db.scalar(
            select(CodeGrade).where(getattr(CodeGrade, target_fk) == target.id)
            .with_for_update().execution_options(populate_existing=True)
        )
        if existing is not None and existing.status in ("running", "queued", "pending"):
            continue
        if existing is not None and (existing.rubric_id != version.rubric_id
                                     or existing.mode != version.grading_mode_snapshot):
            # A CodeGrade from another version generation cannot be repurposed.
            skipped_unbound += 1
            continue
        source = {"result_revision": target.result_revision or 0,
                  "grading_version_id": version.id}
        deterministic = {"groups": groups, "source": source,
                         "grading_version_id": version.id}
        if existing is None:
            existing = CodeGrade(
                submission_id=target.id if kind == "assignment" else None,
                exam_answer_id=target.id if kind == "exam" else None,
                practice_submission_id=target.id if kind == "practice_problem" else None,
                rubric_id=version.rubric_id, mode=version.grading_mode_snapshot,
                status="pending", functional_score=float(f_score),
                robustness_score=float(r_score), deterministic_details=deterministic,
            )
            db.add(existing)
        else:
            existing.status = "pending"
            existing.rubric_id = version.rubric_id
            existing.mode = version.grading_mode_snapshot
            existing.functional_score = float(f_score)
            existing.robustness_score = float(r_score)
            existing.deterministic_details = deterministic
            existing.last_error = None
            existing.attempt_count = 0
            existing.claim_token = None
            existing.result_revision = (existing.result_revision or 0) + 1
        existing.needs_teacher_review = False
        existing.review_reason = None
        if kind == "exam" and existing.mode == "active":
            from app.services.exam_grading import reopen_for_ai_regrade
            reopen_for_ai_regrade(db, target)
        count += 1

    db.commit()

    # 仅入队目标题目的 pendings
    pends = db.scalars(
        select(CodeGrade).where(
            getattr(CodeGrade, target_fk).in_(
                select(target_model.id).where(target_question_col == question_id)
            ),
            CodeGrade.status == "pending",
        )
    ).all()

    for cg in pends:
        if enqueue_ai_grade(db, redis_client, cg.id):
            queued += 1
    db.commit()

    return {"ok": True, "total": count, "queued": queued}


# ── 一键 AI 配置与草稿试判（批次 2） ──────────────────────────────

def _setup_job_or_404(db: Session, job_id: int, user: User, *, write: bool = False):
    from app.models import AiGradingSetupJob

    job = db.get(AiGradingSetupJob, job_id)
    if job is None:
        raise api_error(404, "NOT_FOUND", "配置任务不存在")
    course_id = _get_course_id_for_question(db, job.question_kind, job.question_id)
    _ensure_course_teacher(db, course_id, user, write=write)
    return job


def _trial_run_read(run, job=None) -> dict:
    return {
        "id": run.id, "job_id": run.job_id, "status": run.status,
        "stage": run.stage, "trial_type": run.trial_type,
        "draft_revision": run.draft_revision,
        "candidate_digest": run.candidate_digest,
        "algorithm_score": run.algorithm_score, "quality_score": run.quality_score,
        "functional_score": run.functional_score, "robustness_score": run.robustness_score,
        "deterministic_details": run.deterministic_details,
        "preview_score_100": run.preview_score_100,
        "total_score": run.total_score, "score_max": run.score_max,
        "complete": bool(run.complete),
        "includes_deterministic": (run.trial_type == "full" and
                                   run.functional_score is not None and
                                   run.robustness_score is not None),
        "current_draft_revision": job.draft_revision if job is not None else None,
        "stale_draft": bool(job is not None and job.draft_revision != run.draft_revision),
        "ai_result": run.ai_result,
        "error_code": run.error_code, "error_message": run.error_message,
        "attempts": run.attempts,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def _setup_job_read(db: Session, job) -> dict:
    rubric = db.get(QuestionRubric, job.draft_rubric_id) if job.draft_rubric_id else None
    from app.services.ai_grading_setup_service import _draft_default_values

    defaults = _draft_default_values(db, job)
    return {
        "id": job.id, "question_kind": job.question_kind, "question_id": job.question_id,
        "stage": job.stage, "progress": job.progress, "attempts": job.attempts,
        "failed_stage": job.failed_stage,
        "draft_rubric_id": job.draft_rubric_id,
        "draft_rubric": rubric.rubric_json if rubric is not None else None,
        "draft_rubric_status": rubric.status if rubric is not None else None,
        "draft_test_groups": job.draft_test_groups or [],
        "draft_revision": int(job.draft_revision or 0),
        "draft_entry_function": job.draft_entry_function or defaults.get("draft_entry_function"),
        "draft_teacher_constraints": (job.draft_teacher_constraints
                                       if job.draft_teacher_constraints is not None
                                       else defaults.get("draft_teacher_constraints", {})),
        "draft_compare_rules": (job.draft_compare_rules
                                if job.draft_compare_rules is not None
                                else defaults.get("draft_compare_rules", {})),
        "draft_score_cap_rules": (job.draft_score_cap_rules
                                   if job.draft_score_cap_rules is not None
                                   else defaults.get("draft_score_cap_rules", [])),
        "generate_test_groups": bool(job.generate_test_groups),
        "error_code": job.error_code, "error_message": job.error_message,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


@router.post("/setup-jobs", status_code=202)
def create_setup_job(
    data: AISetupJobCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    redis_client=Depends(get_redis_client),
):
    """一键配置：异步生成草稿；同一题目的活跃任务唯一，重复点击返回既有任务。"""
    from app.services import ai_grading_setup_service as setup

    _teacher_or_admin(current_user)
    course_id = _get_course_id_for_question(db, data.question_kind, data.question_id)
    _ensure_course_teacher(db, course_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, data.question_kind, data.question_id)
    if not settings.ai_ready:
        raise api_error(503, "AI_NOT_READY", "AI 服务未配置 API Key")
    _check_generation_rate_limit(redis_client, current_user.id,
                                 f"setup:{data.question_kind}:{data.question_id}")

    job, created = setup.create_or_get_job(
        db, question_kind=data.question_kind, question_id=data.question_id,
        teacher_id=current_user.id, reference_solution=data.reference_solution,
        teacher_constraints=data.teacher_constraints, grading_mode=data.grading_mode,
        generate_test_groups=data.generate_test_groups,
    )
    if job.stage == "queued":
        setup.enqueue_setup_job(db, redis_client, job.id)
    payload = _setup_job_read(db, job)
    payload["reused"] = not created
    return payload


@router.patch("/setup-jobs/{job_id}/draft")
def save_setup_job_draft(
    job_id: int,
    data: AISetupDraftUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save draft edits with optimistic revision control; active scoring remains untouched."""
    from app.services import ai_grading_setup_service as setup

    _teacher_or_admin(current_user)
    job = _setup_job_or_404(db, job_id, current_user, write=True)
    try:
        job = setup.save_setup_draft(
            db, job_id=job_id, expected_revision=data.expected_revision,
            rubric=data.rubric.model_dump(),
            test_groups=[group.model_dump() for group in data.test_groups],
            entry_function=data.entry_function,
            teacher_constraints=data.teacher_constraints,
            compare_rules=data.compare_rules,
            score_cap_rules=[rule.model_dump() for rule in data.score_cap_rules],
        )
    except setup.DraftRevisionConflict as exc:
        raise api_error(409, "DRAFT_REVISION_CONFLICT", str(exc),
                        fields={"current_revision": job.draft_revision}) from exc
    except setup.SetupJobError as exc:
        raise api_error(409, "INVALID_STATE", str(exc)) from exc
    except ValueError as exc:
        raise api_error(422, "INVALID_DRAFT", str(exc)) from exc
    return _setup_job_read(db, job)


@router.get("/setup-jobs/{job_id}")
def get_setup_job(
    job_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _teacher_or_admin(current_user)
    job = _setup_job_or_404(db, job_id, current_user)
    return _setup_job_read(db, job)


@router.post("/setup-jobs/{job_id}/retry", status_code=202)
def retry_setup_job(
    job_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    redis_client=Depends(get_redis_client),
):
    """失败重试：保留已生成草稿，从失败阶段续跑。"""
    from app.services import ai_grading_setup_service as setup

    _teacher_or_admin(current_user)
    job = _setup_job_or_404(db, job_id, current_user, write=True)
    try:
        job = setup.retry_setup_job(db, redis_client, job)
    except setup.SetupJobError as exc:
        raise api_error(409, "INVALID_STATE", str(exc)) from exc
    return _setup_job_read(db, job)


@router.post("/setup-jobs/{job_id}/trial-runs", status_code=202)
def create_trial_run(
    job_id: int,
    data: AISetupTrialRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    redis_client=Depends(get_redis_client),
):
    """草稿试判：独立任务运行，不创建正式提交、不消耗学生提交次数。"""
    from app.services import ai_grading_setup_service as setup

    _teacher_or_admin(current_user)
    job = _setup_job_or_404(db, job_id, current_user, write=True)
    if not settings.ai_ready:
        raise api_error(503, "AI_NOT_READY", "AI 服务未配置 API Key")
    _check_generation_rate_limit(redis_client, current_user.id, f"trial:{job.id}")
    try:
        run, created = setup.create_trial_run(
            db, job=job, teacher_id=current_user.id, code=data.code,
            client_request_id=data.client_request_id,
            expected_revision=data.expected_revision, settings=settings,
        )
    except setup.DraftRevisionConflict as exc:
        raise api_error(409, "DRAFT_REVISION_CONFLICT", str(exc),
                        fields={"current_revision": job.draft_revision}) from exc
    except setup.SetupJobError as exc:
        code = "TRIAL_IDEMPOTENCY_CONFLICT" if "请求标识" in str(exc) else "INVALID_STATE"
        raise api_error(409, code, str(exc)) from exc
    if created or run.status == "queued":
        setup.enqueue_trial_run(db, redis_client, run.id)
    payload = _trial_run_read(run, job)
    payload["reused"] = not created
    return payload


@router.get("/trial-runs/{run_id}")
def get_trial_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.models import RubricTrialRun

    _teacher_or_admin(current_user)
    run = db.get(RubricTrialRun, run_id)
    if run is None:
        raise api_error(404, "NOT_FOUND", "试判任务不存在")
    course_id = _get_course_id_for_question(db, run.question_kind, run.question_id)
    _ensure_course_teacher(db, course_id, current_user)
    job = db.get(AiGradingSetupJob, run.job_id)
    return _trial_run_read(run, job)


@router.post("/setup-jobs/{job_id}/enable")
def enable_setup_job(
    job_id: int,
    data: AISetupEnableRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """保存并启用：patch → lock → create_draft → confirm → activate 单事务，全成功或全回滚。"""
    from app.services import ai_grading_setup_service as setup
    from app.services.grading_version_service import GradingVersionError

    _teacher_or_admin(current_user)
    job = _setup_job_or_404(db, job_id, current_user, write=True)
    _ensure_assignment_scoring_editable(db, job.question_kind, job.question_id)
    changed_fields = any(value is not None for value in (
        data.rubric, data.test_groups, data.teacher_constraints,
        data.score_cap_rules, data.compare_rules, data.entry_function,
    ))
    if changed_fields and data.expected_revision is None:
        raise api_error(422, "DRAFT_REVISION_REQUIRED",
                        "携带草稿修改内容时必须提供 expected_revision")
    if data.expected_revision is not None and data.expected_revision != int(job.draft_revision or 0):
        raise api_error(409, "DRAFT_REVISION_CONFLICT", "草稿已更新，请刷新后重试",
                        fields={"current_revision": job.draft_revision})
    try:
        return setup.enable_setup_job(
            db, job=job, actor=current_user,
            rubric=data.rubric, test_groups=data.test_groups,
            teacher_constraints=data.teacher_constraints,
            score_cap_rules=data.score_cap_rules, compare_rules=data.compare_rules,
            entry_function=data.entry_function,
            acknowledge_in_flight=data.acknowledge_in_flight,
            expected_revision=data.expected_revision,
        )
    except setup.DraftRevisionConflict as exc:
        raise api_error(409, "DRAFT_REVISION_CONFLICT", str(exc),
                        fields={"current_revision": job.draft_revision}) from exc
    except setup.EnableScoreError as exc:
        raise api_error(422, "ENABLE_SCORE_LIMIT_EXCEEDED", str(exc),
                        fields={"violations": exc.violations}) from exc
    except GradingVersionError as exc:
        raise api_error(409, "ENABLEMENT_BLOCKED", str(exc)) from exc
    except setup.SetupJobError as exc:
        raise api_error(409, "INVALID_STATE", str(exc)) from exc
    except ValueError as exc:
        raise api_error(422, "INVALID_RUBRIC", str(exc)) from exc


from app.services.offering_service import teacher_course_condition
