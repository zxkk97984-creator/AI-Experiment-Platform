"""考试系统业务逻辑"""
from __future__ import annotations

import hashlib
import hmac
import logging
import math
import random
import re
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from fastapi import HTTPException
from sqlalchemy import and_, delete, false as sa_false, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session
from app.config import get_settings
from app.errors import api_error
from app.models import (AuditEvent, CodeGrade, Exam, ExamAnswer, ExamEvent, ExamGrade, ExamQuestion,
                        ExamSubmission, JudgeGradingVersion, QuestionRubric, SchedulerCursor,
                        User)
from app.services.student_ai_results import build_student_grading_breakdown
from app.services.offering_service import require_student_task_write, task_content_manager
from app.services.exam_roster_service import (
    build_status_groups,
    classify_exam_status,
    exam_roster_summary,
    expected_exam_roster,
    eligible_exam_roster,
    normalize_status_filter,
    roster_payload,
    status_filter_matches,
)

logger = logging.getLogger("dai.exam_service")

_BLANK_PATTERN = re.compile(r"\[\[blank:([A-Za-z0-9_-]+)\]\]")
_COMPLETED_SUBMISSION_STATUSES = ("submitted", "grading", "graded", "review_required")
_LIVE_POINTS = object()
# 学生端可上报的监考事件；device_switch / autosave_rejected / warning 只由服务端生成
_CLIENT_EVENT_KINDS = ("blur", "focus", "reconnect")
_MAX_EVENT_DURATION_MS = 24 * 60 * 60 * 1000

def require_exam_editable(exam, user, db: Session | None = None):
    if exam is None:
        raise api_error(404, "EXAM_NOT_FOUND", "考试不存在")
    session = db or object_session(exam)
    if session is not None:
        task_content_manager(session, exam, user, write=True)
    elif user.role != "admin" and exam.created_by_id != user.id:
        raise api_error(403, "FORBIDDEN", "只能管理自己的考试")
    if exam.status != "draft":
        raise api_error(403, "EXAM_LOCKED", "考试已发布，不能修改题目")

def _decimal_points(question, points: float | None = None) -> Decimal:
    """用十进制分值计算，避免 1.2 * 3 变成 3.5999999999999996。"""
    raw = question.points if points is None else points
    return Decimal(str(raw or 0))


def round_score(value: float | Decimal, *, points: float | Decimal | None = None) -> float:
    """新题保留一位，旧试卷保留开考时满分所需的精度。"""
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    exponent = min(-1, Decimal(str(points)).normalize().as_tuple().exponent) if points is not None else -1
    return float(dec.quantize(Decimal(1).scaleb(exponent), rounding=ROUND_HALF_UP))


def score_choice_answer(question, selected_options, *, points: float | None = None) -> float:
    """选择题评分；历史数据默认完全匹配，多选可启用无错选部分得分。"""
    answer_config = question.correct_answer or {}
    correct = set(answer_config.get("correct", []))
    selected = set(selected_options or [])
    base = _decimal_points(question, points)
    if question.question_type == "multi_choice" \
            and answer_config.get("scoring_mode", "all_or_nothing") == "partial_no_wrong":
        if selected - correct or not correct:
            return 0.0
        return round_score(base * Decimal(len(selected & correct)) / Decimal(len(correct)), points=base)
    return float(base) if correct == selected else 0.0


def score_true_false_answer(question, selected_options, *, points: float | None = None) -> float:
    """判断题评分：T/F 单值完全匹配，满分或 0 分（沿用 score_choice_answer 骨架）。

    答案载体沿用 ExamAnswer.selected_options（["T"] / ["F"]），因此评分、冻结与
    _frozen_exam_max_score 都不需要额外的数据类型分支。
    """
    correct = set((question.correct_answer or {}).get("correct", []))
    selected = set(selected_options or [])
    return float(_decimal_points(question, points)) if correct == selected else 0.0


def score_non_code_answer(question, answer, *, points: float | None = None) -> float:
    """非代码题统一评分入口：选择题、判断题、填空题各走既有评分骨架。"""
    if question.question_type == "fill_blank":
        return score_fill_blank_answer(question, answer.text_answers, points=points)
    if question.question_type == "true_false":
        return score_true_false_answer(question, answer.selected_options, points=points)
    return score_choice_answer(question, answer.selected_options, points=points)


def _normalized_fill_value(value, *, case_sensitive: bool) -> str:
    # 旧题可能保存 JSON 数值 0 或 0.0，只有 null 表示未提供答案。
    if value is None:
        return ""
    normalized = "0" if type(value) in (int, float) and value == 0 else str(value).strip()
    return normalized if case_sensitive else normalized.casefold()

def score_fill_blank_answer(question, text_answers, *, points: float | None = None) -> float:
    """多空填空题按空等分；每空支持多个可接受答案与大小写设置。"""
    blanks = (question.correct_answer or {}).get("blanks", [])
    if not blanks:
        return 0.0
    total = _decimal_points(question, points)
    per_blank = total / Decimal(len(blanks))
    earned = Decimal(0)
    provided = text_answers or {}
    for blank in blanks:
        blank_id = str(blank.get("id", ""))
        case_sensitive = bool(blank.get("case_sensitive", False))
        actual = _normalized_fill_value(provided.get(blank_id, ""), case_sensitive=case_sensitive)
        accepted = {
            _normalized_fill_value(candidate, case_sensitive=case_sensitive)
            for candidate in blank.get("accepted_answers", [])
        }
        if actual and actual in accepted:
            earned += per_blank
    return round_score(earned, points=total)


def validate_question(question, *, publish: bool = False, number: int | None = None,
                      allow_legacy_points: bool = False) -> list[str]:
    """逐题校验，返回错误列表（空=通过）

    number：展示给教师的题号（1 起始，与题目列表序号一致）。
    缺省时退回 order_index + 1（order_index 为 0 起始存储值）。
    """
    label = number if number is not None else (question.order_index or 0) + 1
    errors = []

    # 所有题型通用校验
    if not question.points or not math.isfinite(question.points) or question.points <= 0:
        errors.append(f"题目 {label}: 分值必须大于 0，当前为 {question.points}")
    elif not allow_legacy_points and Decimal(str(question.points)).normalize().as_tuple().exponent < -1:
        errors.append(f"题目 {label}: 分值最多保留一位小数，最小为 0.1 分")

    if question.question_type in ("single_choice", "multi_choice"):
        options = question.options or {}
        if len(options) < 2:
            errors.append(f"题目 {label}: 选项至少需要 2 个，当前 {len(options)} 个")
        correct = (question.correct_answer or {}).get("correct", [])
        if not isinstance(correct, list) or not all(isinstance(key, str) for key in correct):
            return errors + [f"题目 {label}: 正确答案必须为选项标识列表"]
        if question.question_type == "single_choice":
            if len(correct) != 1:
                errors.append(f"题目 {label}: 单选题必须有恰好 1 个正确答案，当前 {len(correct)} 个")
        if question.question_type == "multi_choice":
            if len(correct) < 1:
                errors.append(f"题目 {label}: 多选题至少需要 1 个正确答案")
        for key in correct:
            if key not in options:
                errors.append(f"题目 {label}: 正确答案 '{key}' 不在选项中")
        if any(not str(key).strip() or not str(value).strip() for key, value in options.items()):
            errors.append(f"题目 {label}: 选项标识和内容不能为空")
        scoring_mode = (question.correct_answer or {}).get("scoring_mode", "all_or_nothing")
        if scoring_mode not in ("all_or_nothing", "partial_no_wrong"):
            errors.append(f"题目 {label}: 不支持的多选计分方式 '{scoring_mode}'")
        if question.question_type == "single_choice" and scoring_mode != "all_or_nothing":
            errors.append(f"题目 {label}: 单选题只支持完全匹配计分")

    elif question.question_type == "true_false":
        # 判断题不配置选项：答案仍由 ExamAnswer.selected_options 承载 ["T"] / ["F"]。
        if question.options:
            errors.append(f"题目 {label}: 判断题不能配置选项")
        correct = (question.correct_answer or {}).get("correct", [])
        if not isinstance(correct, list) or len(correct) != 1 or correct[0] not in ("T", "F"):
            errors.append(f"题目 {label}: 判断题正确答案必须是 T 或 F 中的恰好一个")

    elif question.question_type == "fill_blank":
        markers = _BLANK_PATTERN.findall(question.prompt or "")
        configured = (question.correct_answer or {}).get("blanks", [])
        if not isinstance(configured, list) or not all(isinstance(blank, dict) for blank in configured):
            return errors + [f"题目 {label}: 填空题答案配置必须为空格对象列表"]
        configured_ids = [str(blank.get("id", "")) for blank in configured]
        if not markers:
            errors.append(f"题目 {label}: 填空题至少需要插入一个空格")
        if len(markers) != len(set(markers)):
            errors.append(f"题目 {label}: 填空题空格标识不能重复")
        if markers != configured_ids:
            errors.append(f"题目 {label}: 填空题占位符与答案配置不一致")
        for blank in configured:
            accepted = blank.get("accepted_answers", [])
            if not isinstance(accepted, list) or not accepted or any(
                value is None or not str(value).strip() for value in accepted
            ):
                errors.append(f"题目 {label}: 每个空格至少需要一个非空可接受答案")

    elif question.question_type == "code":
        mode = question.grading_mode or "active"
        if publish and mode in ("legacy", "shadow") and not (question.hidden_tests or "").strip():
            errors.append(f"题目 {label}: {mode} 模式必须配置隐藏测试")
        if publish and mode in ("shadow", "active") and not (question.test_groups or []):
            errors.append(f"题目 {label}: {mode} 模式必须配置 AI 测试组")
        if question.time_limit_ms is not None and question.time_limit_ms <= 0:
            errors.append(f"题目 {label}: 时间限制必须为正数")
        if question.time_limit_ms is None:
            # 默认 10000ms
            pass
        if question.memory_limit_mb is not None and question.memory_limit_mb <= 0:
            errors.append(f"题目 {label}: 内存限制必须为正数")

    else:
        errors.append(f"题目 {label}: 不支持的题型 '{question.question_type}'")

    return errors


def validate_publish(exam, db, *, allow_legacy_points: bool = False):
    from app.services.time_utils import as_utc

    start_at, end_at = as_utc(exam.start_at), as_utc(exam.end_at)
    if start_at is None or end_at is None:
        raise api_error(422, "PUBLISH_INVALID", "发布考试前必须设置开始时间和最晚进入时间")
    if start_at >= end_at:
        raise api_error(422, "PUBLISH_INVALID", "开始时间必须早于结束时间")
    if exam.show_answers_after_review and not exam.show_questions_after_review:
        raise api_error(422, "PUBLISH_INVALID", "公开标准答案时必须同时公开题目")
    if not exam.duration_minutes or exam.duration_minutes <= 0:
        raise api_error(422, "PUBLISH_INVALID", "考试时长必须大于0")
    questions = db.scalars(
        select(ExamQuestion).where(ExamQuestion.exam_id == exam.id)
        .order_by(ExamQuestion.order_index, ExamQuestion.id)
    ).all()
    if not questions:
        raise api_error(422, "PUBLISH_INVALID", "至少需要一道题目")
    total = sum(q.points for q in questions)
    if total <= 0:
        raise api_error(422, "PUBLISH_INVALID", "总分必须大于0")
    # 逐题校验（题号按排序后的展示位置 1 起始，与题目列表一致）
    all_errors = []
    for position, q in enumerate(questions, start=1):
        all_errors.extend(validate_question(q, publish=True, number=position,
                                            allow_legacy_points=allow_legacy_points))
    if all_errors:
        raise api_error(422, "QUESTION_INVALID", "题目校验失败：" + "; ".join(all_errors))
def _submission_expiry(exam, now):
    """按时间模式计算个人交卷时刻。

    unified：与考试结束时间取 min（G-2 时长收敛：晚入场者不再拿到越过 end_at 的时长）；
    per_student：进入后获得完整时长，此时 end_at 只表示「最晚可开考时间」。
    """
    from app.services.time_utils import as_utc
    full_window = now + timedelta(minutes=exam.duration_minutes)
    if (exam.timing_mode or "unified") != "unified" or exam.end_at is None:
        return full_window
    return min(full_window, as_utc(exam.end_at))


def _exam_shuffle_seed(exam_id: int, student_id: int, settings) -> int:
    digest = hmac.new(
        settings.secret_key.encode("utf-8"), f"{exam_id}:{student_id}".encode("utf-8"), hashlib.sha256,
    ).hexdigest()
    return int(digest, 16)


def freeze_exam_shuffle(exam, submission, db, *, settings=None) -> None:
    """开考时把乱序结果写入提交并冻结；之后一切以库中持久化顺序为准，不再按种子重算。"""
    if not (exam.shuffle_questions or exam.shuffle_options):
        return
    settings = settings or get_settings()
    randomizer = random.Random(_exam_shuffle_seed(exam.id, submission.student_id, settings))
    questions = db.scalars(
        select(ExamQuestion).where(ExamQuestion.exam_id == exam.id)
        .order_by(ExamQuestion.order_index, ExamQuestion.id)
    ).all()
    if exam.shuffle_questions:
        order = [question.id for question in questions]
        randomizer.shuffle(order)
        submission.question_order = order
    if exam.shuffle_options:
        option_order = {}
        for question in questions:
            keys = list((question.options or {}).keys())
            randomizer.shuffle(keys)
            option_order[str(question.id)] = keys
        submission.option_order = option_order
    db.flush()


def hash_client_identity(settings, value: str | None) -> str | None:
    """IP / User-Agent 只保存 HMAC 摘要，永不落明文（考试页有可见的隐私告知）。"""
    if not value:
        return None
    return hmac.new(settings.secret_key.encode("utf-8"), value.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _append_exam_events(db, submission, rows, *, ip_hash=None, ua_hash=None) -> int:
    """写入监考事件；同 (submission, kind, client_ts) 幂等，随后按事件表重算计数。"""
    from app.services.time_utils import utc_now
    now = utc_now()
    keys = {row["dedupe_key"] for row in rows if row.get("dedupe_key")}

    def existing_keys(*, after_conflict=False):
        if not keys:
            return set()
        query = select(ExamEvent.dedupe_key).where(
            ExamEvent.submission_id == submission.id,
            ExamEvent.dedupe_key.in_(keys),
        )
        # 首次预读不得锁住尚不存在的键：不同学生同时写第一条事件时会互锁。
        # 若旧快照确实漏读，唯一约束会触发保存点回滚，此时再读已提交的键。
        if after_conflict:
            query = query.with_for_update(read=True)
        return set(db.scalars(query))

    # begin_nested() 在创建存档点前会先 flush；调用方已有变更不属于本次去重。
    db.flush()
    seen = existing_keys()
    pending = []
    for row in rows:
        key = row.get("dedupe_key")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        pending.append(row)

    while pending:
        try:
            with db.begin_nested():
                for row in pending:
                    db.add(ExamEvent(
                        exam_id=submission.exam_id, submission_id=submission.id, kind=row["kind"],
                        payload=row.get("payload") or {}, client_ts=row.get("client_ts"), server_ts=now,
                        duration_ms=row.get("duration_ms"), ip_hash=ip_hash, ua_hash=ua_hash,
                        dedupe_key=row.get("dedupe_key"),
                    ))
                db.flush()
            break
        except IntegrityError:
            # 整批已回滚，只移除确认已写入的键。每次重试都严格缩小批次，否则原样抛出。
            committed = existing_keys(after_conflict=True)
            remaining = [row for row in pending if row.get("dedupe_key") not in committed]
            if len(remaining) == len(pending):
                raise
            pending = remaining
    _recompute_integrity_counters(db, submission)
    return len(pending)


def _recompute_integrity_counters(db, submission) -> None:
    """监考计数一律由事件表幂等重算：重复补报、并发补报都不会累加两次。"""
    rows = db.execute(
        select(ExamEvent.kind, func.count(ExamEvent.id), func.coalesce(func.sum(ExamEvent.duration_ms), 0))
        .where(ExamEvent.submission_id == submission.id)
        .group_by(ExamEvent.kind)
        .with_for_update()  # InnoDB 当前读，避免旧快照漏算已确认的重复事件。
    ).all()
    stats = {kind: (int(count), int(total or 0)) for kind, count, total in rows}
    submission.blur_count = stats.get("blur", (0, 0))[0]
    # 离开时长由回到页面时的 focus 事件带回（离开那一刻还不知道本次离开多久）。
    submission.away_total_ms = stats.get("focus", (0, 0))[1]
    submission.device_switch_count = stats.get("device_switch", (0, 0))[0]


def record_exam_events(db, submission, events, *, ip_hash=None, ua_hash=None) -> int:
    """学生端上报的监考事件（blur / focus / reconnect），按 client_ts 幂等去重。"""
    from app.services.time_utils import as_utc, utc_now
    now = utc_now()
    rows = []
    for item in events or []:
        kind = str(item.get("kind") or "")
        if kind not in _CLIENT_EVENT_KINDS:
            raise api_error(422, "EVENT_KIND_INVALID", f"不支持的监考事件类型 '{kind}'")
        client_ts = as_utc(item.get("client_ts")) or now
        duration_ms = item.get("duration_ms")
        if duration_ms is not None:
            duration_ms = int(duration_ms)
            if duration_ms < 0 or duration_ms > _MAX_EVENT_DURATION_MS:
                raise api_error(422, "EVENT_DURATION_INVALID", "监考事件时长超出允许范围")
        rows.append({
            "kind": kind, "client_ts": client_ts, "duration_ms": duration_ms,
            "dedupe_key": f"{kind}:{int(client_ts.timestamp() * 1000)}",
        })
    return _append_exam_events(db, submission, rows, ip_hash=ip_hash, ua_hash=ua_hash)


def reject_superseded_write(db, submission, *, source: str) -> None:
    """写入代次不匹配：只落 autosave_rejected 事件，绝不写任何答案数据。"""
    from app.services.time_utils import utc_now
    key = f"autosave_rejected:{source}"
    exists = db.scalar(select(ExamEvent.id).where(
        ExamEvent.submission_id == submission.id, ExamEvent.dedupe_key == key).limit(1))
    if exists is None:
        db.add(ExamEvent(
            exam_id=submission.exam_id, submission_id=submission.id, kind="autosave_rejected",
            payload={"source": source}, client_ts=None, server_ts=utc_now(), dedupe_key=key,
        ))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
    raise api_error(409, "DEVICE_SUPERSEDED", "本设备已失去答题写入权限，请在新设备继续作答")


def _guard_exam_maintenance(db, settings=None, *, paused_only: bool, message: str) -> None:
    """Enforce the persistent maintenance policy inside exam service entry points.

    HTTP middleware already rejects frozen business writes; direct service
    callers (background paths, scripts, tests) must observe the same boundary.
    """
    from app.services.maintenance_service import (
        consumption_paused, current_maintenance_state, maintenance_active,
    )

    settings = settings or get_settings()
    blocked = (
        consumption_paused(settings, db=db) if paused_only
        else maintenance_active(settings, db=db)
    )
    if blocked:
        raise api_error(
            503, "MAINTENANCE_IN_PROGRESS", message,
            fields={"maintenance": current_maintenance_state(settings, db=db)},
            retryable=True,
        )


def require_exam_device_write(db, submission, *, expected_write_generation: int,
                              device_token: str | None, source: str) -> None:
    """Require both the current write generation and its HttpOnly device credential."""
    import hashlib
    import secrets

    if submission.write_generation != expected_write_generation:
        reject_superseded_write(db, submission, source=source)
    stored_hash = submission.active_device_token_hash
    if not stored_hash or not device_token:
        raise api_error(
            409, "DEVICE_TAKEOVER_REQUIRED",
            "本设备没有当前考试写入凭证，请使用当前密码接管后继续。",
        )
    actual_hash = hashlib.sha256(device_token.encode("utf-8")).hexdigest()
    if not secrets.compare_digest(stored_hash, actual_hash):
        reject_superseded_write(db, submission, source=source)


def start_exam(exam, student, db, *, settings=None, return_device_token: bool = False):
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=False,
        message="系统维护中：暂停新增任务与写入，在考答卷保存与交卷不受影响",
    )
    exam = require_student_task_write(db, exam, student)
    now = utc_now()
    existing = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id)
        .with_for_update().execution_options(populate_existing=True))
    if existing:
        if existing.status == "started":
            if existing.expires_at and as_utc(existing.expires_at) <= now:
                _auto_submit(existing, db, now)
                db.refresh(existing)
            return (existing, None) if return_device_token else existing
        raise api_error(403, "EXAM_ALREADY_SUBMITTED", "考试已提交")
    if exam.start_at is not None and as_utc(exam.start_at) > now:
        raise api_error(403, 'EXAM_NOT_STARTED', '考试尚未开始')
    if exam.end_at is not None and as_utc(exam.end_at) <= now:
        raise api_error(403, 'EXAM_EXPIRED', '考试已结束')
    if exam.review_released_at:
        raise api_error(409, 'REVIEW_RELEASED', '已发布讲评，不能开考')
    expires_at = _submission_expiry(exam, now)
    issued_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(issued_token.encode("utf-8")).hexdigest()
    sub = ExamSubmission(
        exam_id=exam.id,
        student_id=student.id,
        status="started",
        started_at=now,
        expires_at=expires_at,
        write_generation=1,
        active_device_token_hash=token_hash,
    )
    db.add(sub)
    try:
        db.flush()
        # 批次三 3B：开始考试即冻结逐代码题的评分版本；
        # 之后创建/补建答案只从该映射复制，考试中途改题目配置不影响本场考试。
        from app.services.grading_version_service import freeze_exam_versions

        freeze_exam_versions(db, sub)
        # 乱序快照与评分版本/分值在同一事务写入并冻结：刷新与换机都不改变顺序。
        freeze_exam_shuffle(exam, sub, db, settings=settings)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(ExamSubmission).where(
            ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id))
        if existing is None:
            raise
        if existing.status == "started":
            if existing.expires_at and as_utc(existing.expires_at) <= now:
                _auto_submit(existing, db, now)
                db.refresh(existing)
            return (existing, None) if return_device_token else existing
        raise api_error(403, "EXAM_ALREADY_SUBMITTED", "考试已提交")
    db.refresh(sub)
    return (sub, issued_token) if return_device_token else sub


def save_answer(db, exam_id, question_id, student, payload, *, expected_write_generation,
                device_token=None, ip_hash=None, ua_hash=None, settings=None):
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    exam = db.get(Exam, exam_id)
    if not exam:
        raise api_error(404, 'EXAM_NOT_FOUND', '考试不存在')
    require_student_task_write(db, exam, student)
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam_id, ExamSubmission.student_id == student.id)
        .with_for_update().execution_options(populate_existing=True))
    if not sub or sub.status != "started":
        raise api_error(403, "EXAM_NOT_STARTED", "考试未开始或已结束")
    require_exam_device_write(db, sub, expected_write_generation=expected_write_generation,
                              device_token=device_token, source="save_answer")
    now = utc_now()
    if sub.expires_at and as_utc(sub.expires_at) <= as_utc(now):
        decision_now = utc_now()
        if sub.expires_at and as_utc(sub.expires_at) <= decision_now:
            _auto_submit(sub, db, decision_now)
            raise api_error(403, "EXAM_EXPIRED", "考试已过期")
    q = db.get(ExamQuestion, question_id)
    if not q or q.exam_id != exam_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
    ans = db.scalar(select(ExamAnswer).where(
        ExamAnswer.submission_id == sub.id, ExamAnswer.question_id == question_id)
        .with_for_update().execution_options(populate_existing=True))
    if not ans:
        expected_version = payload.get("expected_version")
        if expected_version not in (None, 0):
            raise api_error(409, "ANSWER_VERSION_CONFLICT", "答案版本已变化，请刷新后重试")
        ans = ExamAnswer(submission_id=sub.id, question_id=question_id)
        db.add(ans)
    else:
        expected_version = payload.get("expected_version")
        incoming_matches = (
            (q.question_type == "code" and ans.code_answer == payload.get("code_answer", ""))
            or (q.question_type == "fill_blank" and (ans.text_answers or {}) == (payload.get("text_answers") or {}))
            or (q.question_type in ("single_choice", "multi_choice", "true_false") and (ans.selected_options or []) == (payload.get("selected_options") or []))
        )
        if expected_version is not None and expected_version != ans.version:
            if incoming_matches:
                return ans
            raise api_error(409, "ANSWER_VERSION_CONFLICT", "答案已在其他页面更新，请刷新后重试")
    if q.question_type == "code":
        ans.code_answer = payload.get("code_answer", "")
    elif q.question_type == "fill_blank":
        raw_answers = payload.get("text_answers", {})
        configured_ids = {str(blank.get("id")) for blank in (q.correct_answer or {}).get("blanks", [])}
        ans.text_answers = {str(key): str(value) for key, value in raw_answers.items() if str(key) in configured_ids}
    else:
        ans.selected_options = payload.get("selected_options", [])
    if ans.id is not None:
        ans.version += 1
    else:
        # 批次三 3B：新答案落库后再绑定版本。
        # 必须放在版本号判定之后：既有语义用 ans.id is None 判断"首次保存"，
        # 提前 flush 会让首次保存被当作更新而多记一个版本号。
        db.flush()
        from app.services.grading_version_service import bind_exam_answer_version

        bind_exam_answer_version(db, ans)
    sub.last_saved_at = now
    db.commit()
    db.refresh(ans)
    return ans


def save_answers_batch(db, exam, student, items, *, expected_write_generation,
                        device_token=None, ip_hash=None, ua_hash=None, events=None,
                        settings=None):
    """一次锁定事务内保存整批答案，不再逐题提交。"""
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )

    raw_items = [item.model_dump(exclude_none=True) if hasattr(item, 'model_dump') else dict(item)
                 for item in (items or [])]
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id,
    ).with_for_update().execution_options(populate_existing=True))
    # The lock may have been held until the deadline. Use decision time,
    # not the stale timestamp from before the locking read.
    now = utc_now()
    events_recorded = 0
    if sub is None or sub.status != "started":
        results = [{'question_id': int(item['question_id']), 'ok': False,
                    'code': 'EXAM_NOT_STARTED', 'message': '考试未开始或已结束'}
                   for item in raw_items]
        return {'results': results, 'server_now': now, 'events_recorded': 0,
                'write_generation': int(sub.write_generation) if sub is not None else None}

    require_exam_device_write(
        db, sub, expected_write_generation=expected_write_generation,
        device_token=device_token, source="save_answer_batch",
    )
    if events:
        events_recorded = record_exam_events(
            db, sub, list(events), ip_hash=ip_hash, ua_hash=ua_hash)
    if sub.expires_at and as_utc(sub.expires_at) <= now:
        _auto_submit(sub, db, now)
        results = [{'question_id': int(item['question_id']), 'ok': False,
                    'code': 'EXAM_EXPIRED', 'message': '考试已过期'}
                   for item in raw_items]
        return {'results': results, 'server_now': now, 'events_recorded': events_recorded,
                'write_generation': int(sub.write_generation)}

    qids = sorted({int(item['question_id']) for item in raw_items})
    questions = {q.id: q for q in db.scalars(select(ExamQuestion).where(
        ExamQuestion.exam_id == exam.id, ExamQuestion.id.in_(qids),
    )).all()} if qids else {}
    answers = {a.question_id: a for a in db.scalars(select(ExamAnswer).where(
        ExamAnswer.submission_id == sub.id, ExamAnswer.question_id.in_(qids),
    ).order_by(ExamAnswer.question_id).with_for_update().execution_options(
        populate_existing=True)).all()} if qids else {}
    mapping = sub.grading_version_map if isinstance(sub.grading_version_map, dict) else {}
    results, saved_any = [], False

    def failed(question_id, code, message):
        results.append({'question_id': question_id, 'ok': False, 'code': code, 'message': message})

    for item in raw_items:
        qid = int(item['question_id'])
        question = questions.get(qid)
        if question is None:
            failed(qid, 'QUESTION_NOT_FOUND', '题目不存在')
            continue
        ans = answers.get(qid)
        expected_version = item.get('expected_version')
        if ans is None:
            if expected_version not in (None, 0):
                failed(qid, 'ANSWER_VERSION_CONFLICT', '答案版本已变化，请刷新后重试')
                continue
            ans = ExamAnswer(submission_id=sub.id, question_id=qid, version=1)
            entry = mapping.get(str(qid))
            if isinstance(entry, dict):
                ans.grading_version_id = entry.get('version_id')
            elif isinstance(entry, int):
                ans.grading_version_id = entry
            db.add(ans)
            answers[qid] = ans
        else:
            incoming_matches = (
                (question.question_type == 'code' and ans.code_answer == item.get('code_answer', ''))
                or (question.question_type == 'fill_blank'
                    and (ans.text_answers or {}) == (item.get('text_answers') or {}))
                or (question.question_type in ('single_choice', 'multi_choice', 'true_false')
                    and (ans.selected_options or []) == (item.get('selected_options') or []))
            )
            if expected_version is not None and expected_version != ans.version:
                if incoming_matches:
                    results.append({'question_id': qid, 'ok': True, 'version': ans.version,
                                    'saved_at': ans.updated_at or now})
                    continue
                failed(qid, 'ANSWER_VERSION_CONFLICT', '答案已在其他页面更新，请刷新后重试')
                continue
            ans.version += 1

        if question.question_type == 'code':
            ans.code_answer = item.get('code_answer', '')
        elif question.question_type == 'fill_blank':
            raw_answers = item.get('text_answers') or {}
            configured_ids = {str(blank.get('id')) for blank in
                              (question.correct_answer or {}).get('blanks', [])}
            ans.text_answers = {str(key): str(value) for key, value in raw_answers.items()
                                if str(key) in configured_ids}
        else:
            ans.selected_options = item.get('selected_options', [])
        answers[qid] = ans
        saved_any = True
        results.append({'question_id': qid, 'ok': True, 'version': ans.version,
                        'saved_at': now})

    if saved_any:
        sub.last_saved_at = now
    db.flush()
    db.commit()
    return {'results': results, 'server_now': now, 'events_recorded': events_recorded,
            'write_generation': int(sub.write_generation)}


def submit_exam(exam, student, db, *, expected_write_generation, device_token=None,
                ip_hash=None, ua_hash=None, settings=None):
    """交卷：CAS 认领 → 评分准备 → 入队 Redis → 汇总成绩。

    幂等：已 submitted/grading/graded/review_required 的提交直接返回
    （review_required 不自动重试，只能走显式受控重试）。
    写入代次不匹配（换机后的旧设备）→ 409 DEVICE_SUPERSEDED，不改任何状态。
    """
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    now = utc_now()
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id))
    if sub and sub.status in _COMPLETED_SUBMISSION_STATUSES:
        return sub
    exam = require_student_task_write(db, exam, student)
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id)
        .with_for_update().execution_options(populate_existing=True))
    if not sub:
        raise api_error(403, 'EXAM_NOT_STARTED', '请先开始考试')
    if sub.status in _COMPLETED_SUBMISSION_STATUSES:
        # Only a locking current read saw the winner; the earlier RR snapshot
        # still says "started". End this read-only attempt now, not when HTTP
        # finishes rendering its receipt: it holds the whole exam's write lock.
        db.rollback()
        db.refresh(sub)
        return sub
    require_exam_device_write(db, sub, expected_write_generation=expected_write_generation,
                              device_token=device_token, source="submit")
    now = utc_now()

    # 截止时的交卷请求也必须幂等成功：服务端按超时原因收卷后直接返回
    # 当前提交，避免客户端在零秒不断重试并把成功状态误报为失败。
    if sub.status == "started" and sub.expires_at:
        if as_utc(sub.expires_at) <= now:
            _auto_submit(sub, db, now)
            db.refresh(sub)
            return sub

    sub, code_answers = _submit_and_prepare(sub, db, now, reason="manual")
    _enqueue_and_finalize(sub.id, code_answers, db)
    db.refresh(sub)
    return sub


def _prepare_answers(sub, db):
    """评分选择题、初始化代码题（有作答→pending 待入队；未作答→0 分 completed）。

    幂等：重复执行结果一致。配置错误（如缺 hidden_tests）交由 worker 永久错误路径
    处理（system_error + 父 review_required），绝不按 0 分结算。
    """
    questions = db.scalars(select(ExamQuestion).where(ExamQuestion.exam_id == sub.exam_id)).all()
    # A collector may have waited behind the student's parent-row lock after
    # caching an older answer. Grade the committed answer, not that RR snapshot.
    answers = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == sub.id)
                         .order_by(ExamAnswer.id).with_for_update()
                         .execution_options(populate_existing=True)).all()
    by_qid = {a.question_id: a for a in answers}
    code_answers = []

    from app.services.grading_version_service import frozen_points_for_question

    for q in questions:
        ans = by_qid.get(q.id)
        if not ans:
            ans = ExamAnswer(
                submission_id=sub.id, question_id=q.id, grading_status="completed",
                score=0.0,
            )
            db.add(ans)
        frozen_points = frozen_points_for_question(sub, q.id)
        if frozen_points is None:
            ans.score = None
            ans.grading_status = "system_error"
            ans.system_error = "考试开始时缺少可信分值快照，需教师人工复核"
            ans.finished_at = None
            continue
        if q.question_type in ("single_choice", "multi_choice", "true_false", "fill_blank"):
            # 客观题统一走 score_non_code_answer：判断题与填空题不再落到选择题分支。
            ans.score = score_non_code_answer(q, ans, points=frozen_points)
            ans.grading_status = "completed"
            ans.result_revision = (ans.result_revision or 0) + 1
        elif q.question_type == "code":
            if ans.code_answer and ans.code_answer.strip():
                ans.grading_status = "pending"
                code_answers.append((ans, q))
            else:
                ans.score = 0  # 未作答：正常 0 分
                ans.grading_status = "completed"
                ans.result_revision = (ans.result_revision or 0) + 1
    return code_answers


def _submit_and_prepare(sub, db, now, *, reason: str | None = None):
    """手动/自动交卷统一路径：CAS started→submitted → 评分准备 → CAS submitted→grading。

    短事务：认领、评分、父状态转换一次提交；返回 (sub, code_answers)。
    并发安全：条件 UPDATE 守卫，rowcount=0 表示已被并发实例处理。
    """
    if sub.status == "started":
        result = db.execute(
            update(ExamSubmission).execution_options(synchronize_session=False)
            .where(ExamSubmission.id == sub.id, ExamSubmission.status == "started")
            .values(status="submitted", submitted_at=now, submission_reason=reason or sub.submission_reason)
        )
        if result.rowcount == 0:
            db.rollback()
            return db.get(ExamSubmission, sub.id), []
        db.refresh(sub)  # 重新加载（db.get 会命中 identity map 返回旧状态对象）
    if sub.status != "submitted":
        return sub, []

    code_answers = _prepare_answers(sub, db)
    result = db.execute(
        update(ExamSubmission).execution_options(synchronize_session=False)
        .where(ExamSubmission.id == sub.id, ExamSubmission.status == "submitted")
        .values(status="grading")
    )
    if result.rowcount == 0:
        db.rollback()
        return db.get(ExamSubmission, sub.id), []
    db.commit()
    db.refresh(sub)
    return sub, code_answers


def _enqueue_and_finalize(submission_id, code_answers, db, metrics=None):
    """提交后统一入队 + 结构化汇总；metrics 为 None 时静默。"""
    from app.services.judge_queue import enqueue_job as _enq
    from app.services.exam_grading import finalize_if_ready
    for ans, _q in code_answers:
        _enq(db, job_type="exam", object_id=ans.id)
    r = finalize_if_ready(submission_id, db)
    if metrics is not None:
        metrics[r.outcome.value] += 1


def _auto_submit(sub, db, now, *, reason: str = "time_expired"):
    """自动交卷（调用方检测到已过期）：CAS 认领 → 准备 → grading → 入队 → 汇总"""
    sub, code_answers = _submit_and_prepare(sub, db, now, reason=reason)
    _enqueue_and_finalize(sub.id, code_answers, db)

def _finalize_grade(sub, score, db):
    """[已废弃] 直接写入成绩——请改用 exam_grading.finalize_if_ready。

    保留以兼容旧测试，新代码不应直接调用此函数。
    """
    sub.score = float(score)
    sub.status = "graded"
    from app.services.time_utils import utc_now
    sub.graded_at = utc_now()
    grade = db.scalar(select(ExamGrade).where(
        ExamGrade.exam_id == sub.exam_id, ExamGrade.student_id == sub.student_id))
    if grade:
        grade.score = float(score)
    else:
        db.add(ExamGrade(exam_id=sub.exam_id, student_id=sub.student_id, score=float(score)))


def retry_exam_submission(submission_id: int, answer_ids: list[int], actor, db, *,
                          settings=None):
    """显式重试 review_required 的考试提交（管理员/教师受控入口）。

    前置条件（全部满足才重置；配置缺失直接拒绝，避免第二轮无限失败）：
    - 父状态必须是 review_required
    - 每个选中答案必须是 system_error 且属于该提交
    - legacy 必须有 hidden_tests；shadow/active 必须有 test_groups 与锁定 Rubric

    只重置被选中的 system_error 答案：pending、attempt_count=0、清空队列/错误字段，
    score 保持 NULL。清空父 review 字段并转 grading；事务提交后再统一入队。
    """
    from app.services.time_utils import utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=False,
        message="系统维护中：暂停新增任务与写入，在考答卷保存与交卷不受影响",
    )

    sub = db.scalar(
        select(ExamSubmission).where(ExamSubmission.id == submission_id).with_for_update()
    )
    if not sub:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    if sub.status != "review_required":
        raise api_error(409, "NOT_REVIEW_REQUIRED", "仅 review_required 状态可显式重试")

    if not answer_ids:
        raise api_error(422, "NO_ANSWERS", "至少选择一道需要重试的答案")

    # 逐题校验配置完整（代码题还需有效版本；全部题型都必须有开始考试时的分值快照）。
    from app.services.grading_version_service import frozen_points_for_question

    for aid in answer_ids:
        ans = db.get(ExamAnswer, aid)
        if not ans or ans.submission_id != submission_id:
            raise api_error(404, "ANSWER_NOT_FOUND", "答案不存在")
        if ans.grading_status != "system_error":
            raise api_error(409, "NOT_SYSTEM_ERROR", "仅 system_error 答案可重试")
        q = db.get(ExamQuestion, ans.question_id)
        if not q:
            raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
        if frozen_points_for_question(sub, q.id) is None:
            raise api_error(409, "FROZEN_POINTS_MISSING", "该考试提交缺少可信分值快照，需管理员修复基线后再重试")
        if q.question_type == "code":
            entry = (sub.grading_version_map or {}).get(str(q.id))
            version_id = ans.grading_version_id or (
                entry.get("version_id") if isinstance(entry, dict) else entry
            )
            version = db.get(JudgeGradingVersion, version_id) if version_id else None
            if (version is None
                    or (version.payload or {}).get("schema_version") != 2
                    or (version.payload or {}).get("execution_model") != "isolated_case_v2"):
                raise api_error(409, "GRADING_VERSION_REQUIRED", "缺少可信的逐例隔离评分版本，不能自动重试，请人工处理")
            if version.grading_mode_snapshot in ("active", "shadow"):
                rubric_snapshot = (version.context_snapshot or {}).get("rubric_snapshot")
                if not version.rubric_id or not isinstance(rubric_snapshot, dict) or not rubric_snapshot:
                    raise api_error(409, "RUBRIC_BASELINE_MISSING", "冻结 Rubric 基线不可用，不能自动重试，请人工处理")
            try:
                from app.services.data_grading import DataGradingConfigError, plan_cases

                plan_cases(version)
            except DataGradingConfigError as exc:
                raise api_error(409, "GRADING_BASELINE_INVALID", "冻结评分版本不可执行，请教师人工处理") from exc

    # 原子重置/重评选中的答案：
    # - code 题：重置为 pending（score 保持 NULL），等待重新判题
    # - 选择题：直接评分（与 _prepare_answers 一致），不入判题队列
    code_answer_ids = []
    for aid in answer_ids:
        ans = db.get(ExamAnswer, aid)
        q = db.get(ExamQuestion, ans.question_id)
        if q.question_type == "code":
            ans.grading_status = "pending"
            ans.attempt_count = 0
            ans.queued_at = None
            ans.started_at = None
            ans.finished_at = None
            ans.last_error = None
            ans.system_error = None
            ans.result_details = None
            ans.score = None  # 原始方案：选中的 system_error 答案清理 score=NULL，等判题后定分
            # 受控重试必须让旧认领失效：清空代次后，旧 Worker 的迟到写入一律被拒。
            ans.claim_token = None
            ans.heartbeat_at = None
            ans.result_revision = (ans.result_revision or 0) + 1
            code_answer_ids.append(aid)
        else:
            frozen_points = frozen_points_for_question(sub, q.id)
            ans.score = score_non_code_answer(q, ans, points=frozen_points)
            ans.grading_status = "completed"
            ans.attempt_count = 0
            ans.queued_at = None
            ans.started_at = None
            ans.finished_at = None
            ans.last_error = None
            ans.system_error = None
            ans.result_details = None
            ans.claim_token = None
            ans.heartbeat_at = None
            ans.result_revision = (ans.result_revision or 0) + 1

    # 清父 review 字段并转 grading
    sub.status = "grading"
    sub.review_reason = None
    sub.review_required_at = None

    db.commit()

    # 提交后再统一入队（仅 code 题；Redis 推送失败由 stale recovery 补偿）
    from app.services.judge_queue import enqueue_job
    for aid in code_answer_ids:
        enqueue_job(db, job_type="exam", object_id=aid)

    # 结构化收尾：立即触发 finalize（无 code 题或全部已定分时父级当场 graded/review_required，
    # 不等 scanner 的 5 分钟阈值）。finalize 自身幂等：仍有 pending/queued 答案时返回
    # WAITING 不提前汇总，无副作用。
    from app.services.exam_grading import finalize_if_ready
    finalize_if_ready(submission_id, db)
    db.refresh(sub)  # finalize 用 core UPDATE（expire_on_commit=False 时不同步会话），
                     # 重读父状态，保证返回对象与数据库一致（API 不会误报 status=grading）

    # 审计日志：只记 id/操作者，禁止泄露隐藏测试或学生代码
    logger.info(
        "exam_retry submission=%s answer_ids=%s actor=%s",
        submission_id, answer_ids, getattr(actor, "username", None),
    )
    return sub


def get_my_grade(exam_id, student, db):
    exam = db.get(Exam, exam_id)
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam_id, ExamSubmission.student_id == student.id))
    if not sub:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "未找到考试记录")
    answers = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == sub.id)).all()

    score_visible = is_exam_score_visible(exam, sub)
    grading_details_visible = bool(score_visible and exam.review_released_at and exam.show_answers_after_review)
    grades_by_answer = {}
    if grading_details_visible and answers:
        for grade in db.scalars(select(CodeGrade).where(
            CodeGrade.exam_answer_id.in_([a.id for a in answers]),
            CodeGrade.mode == "active", CodeGrade.status == "completed",
        )).all():
            grades_by_answer[grade.exam_answer_id] = grade
    answer_list = []
    for a in answers:
        # 安全返回：system_error 只暴露通用状态，绝不返回内部错误原文
        # （禁止泄露 hidden tests、学生代码、密钥、堆栈）
        item = {"question_id": a.question_id, "grading_status": a.grading_status,
                "score": a.score if grading_details_visible else None,
                "system_error": "评分遇到系统问题，请联系教师" if a.system_error else None}
        if grading_details_visible:
            item["manual_score_reason"] = a.manual_score_reason
            item["manual_score_at"] = a.manual_score_at
            cg = grades_by_answer.get(a.id)
            if cg and cg.ai_result:
                item["grading_breakdown"] = build_student_grading_breakdown(cg)
        answer_list.append(item)

    max_score = _frozen_exam_max_score(sub)
    return {"submission_id": sub.id, "status": sub.status, "score": sub.score if score_visible else None,
            "score_visible": score_visible, "max_score": max_score,
            "started_at": sub.started_at.isoformat() if sub.started_at else None,
            "expires_at": sub.expires_at.isoformat() if sub.expires_at else None,
            "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
            "review_reason": sub.review_reason,
            "review_required_at": sub.review_required_at.isoformat() if sub.review_required_at else None,
            "answers": answer_list}


def exam_max_score(exam_id: int, db: Session) -> float:
    values = db.scalars(select(ExamQuestion.points).where(ExamQuestion.exam_id == exam_id)).all()
    total = Decimal(0)
    for value in values:
        if value is not None:
            total += Decimal(str(value))
    return float(total)


def _frozen_exam_max_score(submission: ExamSubmission | None) -> float | None:
    """用十进制求和返回冻结满分；绝不回退到当前题目分值。"""
    mapping = submission.grading_version_map if submission else None
    if not isinstance(mapping, dict) or not mapping:
        return None
    total = Decimal(0)
    for entry in mapping.values():
        if not isinstance(entry, dict) or entry.get("points") is None:
            return None
        try:
            point = Decimal(str(entry["points"]))
        except Exception:
            return None
        if not point.is_finite():
            return None
        total += point
    return float(total)


def student_exam_status(exam: Exam, submission: ExamSubmission | None, now=None) -> tuple[str, bool, bool]:
    """返回 (student_status, is_completed, can_start)，只依赖服务器时间。"""
    from app.services.time_utils import utc_now
    now = now or utc_now()
    # 与列表/监考/成绩/统计共用同一个状态分类：防御异常数据（如 Demo 种子曾把
    # 未来考试写成 started）及 MySQL DATETIME(0) 的 1 秒取整容差都在这里。
    status = classify_exam_status(exam, submission, now)
    if submission is not None:
        return status, submission.status in _COMPLETED_SUBMISSION_STATUSES, False
    return status, False, status == "ready" and exam.status == "published"


def build_student_exam_summary(
    exam: Exam,
    submission: ExamSubmission | None,
    db: Session,
    now=None,
    max_scores: dict[int, float] | None = None,
) -> dict:
    """max_scores 提供批量预聚合的最高分（TASK-022），避免逐考试查询；未提供时回退单查。"""
    from app.services.time_utils import as_utc, utc_now
    now = now or utc_now()
    status, is_completed, can_start = student_exam_status(exam, submission, now)
    if max_scores is not None:
        max_score = float(max_scores.get(exam.id, 0.0))
    else:
        max_score = exam_max_score(exam.id, db)
    if submission is not None:
        max_score = _frozen_exam_max_score(submission)
    return {
        "id": exam.id,
        "course_id": exam.course_id,
        "offering_id": exam.offering_id,
        "title": exam.title,
        "status": exam.status,
        "duration_minutes": exam.duration_minutes,
        "exam_kind": exam.exam_kind or "quiz",
        "timing_mode": exam.timing_mode or "unified",
        "shuffle_questions": bool(exam.shuffle_questions),
        "shuffle_options": bool(exam.shuffle_options),
        "start_at": as_utc(exam.start_at),
        "end_at": as_utc(exam.end_at),
        "student_status": status,
        "is_completed": is_completed,
        "is_submitted": is_completed,
        "can_start": can_start,
        "max_score": max_score,
        "server_now": now,
        "attempt_expires_at": as_utc(submission.expires_at) if submission and status == "in_progress" else None,
        "review_released_at": as_utc(exam.review_released_at),
    }


def _student_question_payload(question: ExamQuestion, *, include_correct_answers: bool = False,
                              points: float | None | object = _LIVE_POINTS) -> dict:
    payload = {
        "id": question.id,
        "exam_id": question.exam_id,
        "question_type": question.question_type,
        "prompt": question.prompt,
        "options": question.options,
        "points": float(question.points) if points is _LIVE_POINTS else points,
        "order_index": question.order_index,
        "starter_code": question.starter_code,
        "public_cases": question.public_cases,
    }
    if include_correct_answers:
        if question.question_type == "code":
            # 参考实现是讲评页唯一需要的编程题答案；旧版
            # correct_answer 可能包含评测代码，不能原样暴露给学生端。
            payload["reference_solution"] = question.reference_solution
        else:
            payload["correct_answer"] = question.correct_answer or {}
    return payload


def _saved_answer_payload(answer: ExamAnswer, *, include_score: bool = False) -> dict:
    payload = {
        "id": answer.id,
        "question_id": answer.question_id,
        "selected_options": answer.selected_options,
        "code_answer": answer.code_answer,
        "text_answers": answer.text_answers,
        "version": answer.version,
        "saved_at": answer.updated_at,
    }
    if include_score:
        payload["score"] = answer.score
        payload["grading_status"] = answer.grading_status
        payload["manual_score_reason"] = answer.manual_score_reason
        payload["manual_score_at"] = answer.manual_score_at
    return payload


def is_exam_score_visible(exam: Exam | None, submission: ExamSubmission | None) -> bool:
    """统一判断考试成绩是否对学生可见（F01：会话、通知、申诉共用同一真相源）。"""
    return bool(
        exam is not None
        and submission is not None
        and submission.status == "graded"
        and exam.show_score_after_grading
    )


def exam_score_visible_at(
    exam: Exam | None,
    submission: ExamSubmission | None,
    grade: CodeGrade | None = None,
    answer: ExamAnswer | None = None,
) -> datetime | None:
    """计算考试成绩实际对学生可见的起算时间（F04：延后公开从公开时点起算）。"""
    from app.services.time_utils import as_utc

    finished_times = (
        grade.finished_at if grade is not None else None,
        answer.finished_at if answer is not None else None,
        answer.manual_score_at if answer is not None else None,
        submission.graded_at if submission is not None else None,
    )
    legacy_time = (submission.submitted_at if submission is not None else None) or (
        answer.created_at if answer is not None else None
    ) or (submission.created_at if submission is not None else None)
    graded_at = max((as_utc(value) for value in finished_times if value is not None), default=as_utc(legacy_time))
    published_at = as_utc(exam.score_published_at or exam.review_released_at) if exam is not None else None
    return max((value for value in (published_at, graded_at) if value is not None), default=None)


def build_student_exam_session(
    exam: Exam, student: User, db: Session, *, settings=None
) -> dict:
    """统一构建候考、作答恢复与结果页会话；任何正确答案公开都在此处集中控制。"""
    from app.services.time_utils import as_utc, utc_now
    now = utc_now()
    submission = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id,
        ExamSubmission.student_id == student.id,
    ))
    from app.config import get_settings
    from app.services.maintenance_service import consumption_paused

    if settings is None:
        settings = get_settings()
    if (submission is not None and submission.status == "started" and submission.expires_at
            and as_utc(submission.expires_at) <= now
            and not consumption_paused(settings, db=db)):
        try:
            require_student_task_write(db, exam, student)
        except HTTPException as exc:
            if not isinstance(exc.detail, dict) or exc.detail.get('code') != 'OFFERING_READ_ONLY':
                raise
            # Legacy inconsistent attempts in a closed context are recovered
            # by the system scanner; a student's GET remains strictly read-only.
            db.rollback()
        else:
            submission = db.scalar(select(ExamSubmission).where(ExamSubmission.id == submission.id)
                                   .with_for_update().execution_options(populate_existing=True))
            decision_now = utc_now()
            if (submission.status == 'started' and submission.expires_at
                    and as_utc(submission.expires_at) <= decision_now):
                _auto_submit(submission, db, decision_now)
                db.refresh(submission)

    summary = build_student_exam_summary(exam, submission, db, now)
    score_visible = is_exam_score_visible(exam, submission)
    questions_visible = bool(exam.review_released_at and exam.show_questions_after_review)
    answers_visible = bool(questions_visible and exam.show_answers_after_review)
    student_status, _is_completed, _can_start = student_exam_status(exam, submission, now)
    active = bool(submission and student_status == "in_progress")
    if submission and submission.status == "started":
        answers_visible = questions_visible = False
    include_questions = active or questions_visible
    questions = list_questions(db, exam.id) if include_questions else []
    saved_answers = []
    if submission and include_questions:
        answers = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == submission.id)).all()
        grading_details_visible = bool(score_visible and answers_visible)
        saved_answers = [_saved_answer_payload(answer, include_score=grading_details_visible) for answer in answers]

    submission_payload = None
    if submission:
        submission_payload = {
            "id": submission.id,
            "exam_id": submission.exam_id,
            "student_id": submission.student_id,
            "status": submission.status,
            "score": submission.score if score_visible else None,
            "score_visible": score_visible,
            # MySQL 的 DATETIME 会丢失 tzinfo；API 边界必须恢复 UTC 标识，
            # 否则浏览器会按本地时区解析并导致倒计时提前归零。
            "started_at": as_utc(submission.started_at),
            "expires_at": as_utc(submission.expires_at),
            "last_saved_at": as_utc(submission.last_saved_at),
            "submitted_at": as_utc(submission.submitted_at),
            "submission_reason": submission.submission_reason,
            "review_reason": submission.review_reason,
            # 客户端后续每次写入都必须回传该代次；换机接管后旧设备将被 409 拒绝。
            "write_generation": int(submission.write_generation or 1),
        }
    from app.services.grading_version_service import frozen_points_for_question

    student_questions = [
        _student_question_payload(
            q, include_correct_answers=answers_visible,
            points=(frozen_points_for_question(submission, q.id)
                    if submission is not None else _LIVE_POINTS),
        )
        for q in questions
    ]
    student_questions = _apply_frozen_shuffle(submission, student_questions)
    return {
        "exam": summary,
        "submission": submission_payload,
        "questions": student_questions,
        "saved_answers": saved_answers,
        "visibility": {
            "score": score_visible,
            "questions": questions_visible,
            "answers": answers_visible,
            "review_released": bool(exam.review_released_at),
        },
        "server_now": now,
    }


def _apply_frozen_shuffle(submission: ExamSubmission | None, payloads: list[dict]) -> list[dict]:
    """展示顺序一律以提交里冻结的快照为准：刷新、换设备、重算都不会改变顺序。

    答案始终按原题目 id 与原选项键存储，所以只调整展示顺序，不影响评分与讲评。
    """
    if submission is None or not payloads:
        return payloads
    by_key = {str(item["id"]): item for item in payloads}
    ordered: list[dict] = []
    for question_id in (submission.question_order or []):
        item = by_key.pop(str(question_id), None)
        if item is not None:
            ordered.append(item)
    # 教师在本场考试开始后新增的题目没有冻结位置：按原顺序补在末尾，绝不丢题。
    ordered.extend(item for item in payloads if str(item["id"]) in by_key)
    option_order = submission.option_order or {}
    for item in ordered:
        keys = option_order.get(str(item["id"]))
        options = item.get("options")
        if not keys or not isinstance(options, dict):
            continue
        shuffled = {key: options[key] for key in keys if key in options}
        for key, value in options.items():
            shuffled.setdefault(key, value)
        item["options"] = shuffled
    return ordered


def release_exam_review(exam: Exam, actor: User, db: Session, *, settings=None) -> Exam:
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    now = utc_now()
    db.refresh(exam, with_for_update=True)
    if exam.status != 'published':
        raise api_error(409, 'EXAM_NOT_AVAILABLE', '试卷尚未发布')
    if not exam.end_at or now < as_utc(exam.end_at):
        raise api_error(409, "REVIEW_TOO_EARLY", "最晚进入时间尚未结束，不能发布讲评")
    active_rows = db.scalars(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id,
        ExamSubmission.status == "started",
    )).all()
    for submission in active_rows:
        if submission.expires_at and as_utc(submission.expires_at) <= now:
            _auto_submit(submission, db, now)
    # 自动收卷可能提交事务，重新锁定试卷并核对当前开放窗口。
    db.refresh(exam, with_for_update=True)
    if exam.status != 'published' or not exam.end_at or now < as_utc(exam.end_at):
        raise api_error(409, "REVIEW_TOO_EARLY", "考试开放状态已改变，请刷新后再发布讲评")
    active = db.scalar(select(ExamSubmission.id).where(
        ExamSubmission.exam_id == exam.id,
        ExamSubmission.status == "started",
    ).limit(1).with_for_update())
    if active is not None:
        raise api_error(409, "ACTIVE_EXAMS_EXIST", "仍有学生正在考试，不能发布讲评")
    exam.review_released_at = now
    exam.review_released_by_id = actor.id
    db.commit()
    db.refresh(exam)
    logger.info("exam_review_released exam=%s actor=%s", exam.id, actor.id)
    return exam


def extend_exam_submission(submission: ExamSubmission, minutes: int, actor: User, db: Session,
                           *, settings=None) -> ExamSubmission:
    """教师延时——明确、留痕的例外：写 AuditEvent + exam_events，且累计不得超过配置上限。"""
    from app.services.time_utils import as_utc, utc_now
    settings = settings or get_settings()
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    cap = int(getattr(settings, "exam_extension_max_minutes", 60))
    locked = db.scalar(
        select(ExamSubmission)
        .where(ExamSubmission.id == submission.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "考试提交不存在")
    submission = locked
    # 06.1: decide expiry with the time observed AFTER acquiring the answer
    # sheet lock. Waiting on the lock may have crossed the deadline.
    now = utc_now()
    if submission.status != "started":
        raise api_error(409, "SUBMISSION_NOT_ACTIVE", "仅进行中的考试可以延长时间")
    if not submission.expires_at or as_utc(submission.expires_at) <= now:
        _auto_submit(submission, db, now)
        raise api_error(409, "EXAM_EXPIRED", "考试已经到期，无法延长")
    # 累计值以事件表为准（可审计、可回溯），在答卷行锁内做当前读避免并发突破上限。
    prior = db.scalars(
        select(ExamEvent)
        .where(ExamEvent.submission_id == submission.id, ExamEvent.kind == "warning")
        .with_for_update(read=True)
    ).all()
    used = sum(
        int((event.payload or {}).get("minutes") or 0) for event in prior
        if (event.payload or {}).get("action") == "extend"
    )
    if used + minutes > cap:
        raise api_error(422, "EXTENSION_LIMIT_EXCEEDED",
                        f"累计延长不得超过 {cap} 分钟（已使用 {used} 分钟）")
    submission.expires_at = as_utc(submission.expires_at) + timedelta(minutes=minutes)
    db.add(ExamEvent(
        exam_id=submission.exam_id, submission_id=submission.id, kind="warning",
        payload={"action": "extend", "minutes": minutes, "total_extended_minutes": used + minutes,
                 "expires_at": submission.expires_at.isoformat()},
        client_ts=None, server_ts=now, dedupe_key=None,
    ))
    db.add(AuditEvent(
        actor_id=actor.id, action="exam.extend_submission", target_type="exam_submission",
        target_id=str(submission.id),
        reason=f"教师延时 +{minutes} 分钟（累计 {used + minutes}/{cap}）",
        changes={"minutes": minutes, "total_extended_minutes": used + minutes, "exam_id": submission.exam_id},
    ))
    db.commit()
    db.refresh(submission)
    logger.info("exam_time_extended submission=%s minutes=%s actor=%s", submission.id, minutes, actor.id)
    return submission


def takeover_exam_session(db, exam: Exam, student: User, *, expected_write_generation: int,
                          device_id: str | None = None, ip_hash=None, ua_hash=None,
                          settings=None) -> dict:
    """换机接管：二次验密后提升写入代次，旧设备立即失去写入权限，剩余时间不重置。

    代次 CAS 保证两设备并发接管只有一个成功：行锁串行化后，第二个请求的
    expected_write_generation 已过期，直接 409 DEVICE_SUPERSEDED。
    """
    from app.services.time_utils import as_utc, utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    sub = db.scalar(select(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == student.id)
        .with_for_update().execution_options(populate_existing=True))
    if not sub:
        raise api_error(403, "EXAM_NOT_STARTED", "请先开始考试")
    # 06.1: the lock may have been waited past the deadline; judge with the
    # fresh timestamp after locking so takeover never extends an expired sheet.
    now = utc_now()
    if sub.status != "started":
        raise api_error(409, "SUBMISSION_NOT_ACTIVE", "考试已交卷，不能换机接管")
    if sub.expires_at and as_utc(sub.expires_at) <= now:
        _auto_submit(sub, db, now)
        raise api_error(403, "EXAM_EXPIRED", "考试已过期，不能换机接管")

    device_token = secrets.token_urlsafe(32)
    result = db.execute(
        update(ExamSubmission)
        .execution_options(synchronize_session=False)
        .where(
            ExamSubmission.id == sub.id,
            ExamSubmission.status == "started",
            ExamSubmission.write_generation == expected_write_generation,
        )
        .values(
            write_generation=ExamSubmission.write_generation + 1,
            active_device_id=device_id,
            active_device_token_hash=hashlib.sha256(device_token.encode("utf-8")).hexdigest(),
        )
    )
    if result.rowcount != 1:
        db.rollback()
        current = db.get(ExamSubmission, sub.id)
        reject_superseded_write(db, current, source="takeover")
    # 保持答卷行锁直到换机事件和计数一起提交；并发请求不能在此间先写拒绝事件。
    db.refresh(sub)
    generation = int(sub.write_generation)
    _append_exam_events(db, sub, [{
        "kind": "device_switch", "client_ts": None, "duration_ms": None,
        "payload": {"generation": generation, "device_id": device_id},
        "dedupe_key": f"device_switch:{generation}",
    }], ip_hash=ip_hash, ua_hash=ua_hash)
    db.commit()
    db.refresh(sub)
    answers = db.scalars(select(ExamAnswer).where(ExamAnswer.submission_id == sub.id)).all()
    return {
        "submission": {
            "id": sub.id,
            "exam_id": sub.exam_id,
            "status": sub.status,
            "started_at": as_utc(sub.started_at),
            "expires_at": as_utc(sub.expires_at),
            "last_saved_at": as_utc(sub.last_saved_at),
            "write_generation": generation,
            "device_token": device_token,
            "device_id": device_id,
        },
        "saved_answers": [_saved_answer_payload(answer) for answer in answers],
        "server_now": now,
    }


def force_submit_exam_submission(submission: ExamSubmission, actor: User, db: Session,
                                 *, settings=None) -> ExamSubmission:
    from app.services.time_utils import utc_now
    _guard_exam_maintenance(
        db, settings, paused_only=True,
        message="系统维护中：业务写入已暂停，等待维护完成",
    )
    if submission.status != "started":
        return submission
    _auto_submit(submission, db, utc_now(), reason="teacher_forced")
    db.refresh(submission)
    logger.info("exam_force_submitted submission=%s actor=%s", submission.id, actor.id)
    return submission


def build_proctor_overview(exam: Exam, db: Session, *, limit: int = 200,
                           student_id: int | None = None, q: str | None = None,
                           status: str | None = None) -> dict:
    """教师只读监考视图：完整名单 + 统一状态 + 过程事件。

    * ``students`` 返回「应考名单 ∪ 名单外有答卷者」的全量去重人员，不按
      ``limit`` 截断；仅 ``events`` 仍受 ``limit`` 限制。
    * 每个学生带统一派生状态（与列表/成绩/统计同一快照时刻）以及原始
      ``submission_status``、``in_roster`` 标记；无答卷的应考学生也会出现。
    * ``q``/``status`` 只过滤 ``students``；``totals`` 与 ``summary`` 始终是
      未过滤的完整快照，卡片与名册严格同口径。
    * 只读：不做任何写操作，既不自动交卷也不扣分。
    """
    from app.services.time_utils import utc_now
    limit = max(1, min(int(limit), 500))
    now = utc_now()
    normalized_status = normalize_status_filter(status, error_code="INVALID_PROCTOR_STATUS_FILTER")
    eligible = eligible_exam_roster([exam.id])
    eligible_ids = set(db.scalars(select(eligible.c.student_id).where(eligible.c.exam_id == exam.id)).all())
    people = expected_exam_roster([exam.id])
    rows = db.execute(
        select(User, ExamSubmission)
        .select_from(people)
        .join(User, User.id == people.c.student_id)
        .outerjoin(
            ExamSubmission,
            and_(
                ExamSubmission.exam_id == people.c.exam_id,
                ExamSubmission.student_id == people.c.student_id,
            ),
        )
        .where(people.c.exam_id == exam.id)
        .order_by(User.id)
    ).all()
    all_students: list[dict] = []
    for user, submission in rows:
        in_roster = user.id in eligible_ids
        derived_status = classify_exam_status(exam, submission, now)
        all_students.append({
            "submission_id": submission.id if submission else None,
            "student_id": user.id,
            "username": user.username,
            "display_name": user.real_name or user.username,
            "student_number": user.student_no or user.username,
            "in_roster": in_roster,
            "out_of_roster": not in_roster,
            "status": derived_status,
            "submission_status": submission.status if submission else None,
            "started_at": submission.started_at if submission else None,
            "expires_at": submission.expires_at if submission else None,
            "submitted_at": submission.submitted_at if submission else None,
            "last_saved_at": submission.last_saved_at if submission else None,
            "blur_count": int(submission.blur_count or 0) if submission else 0,
            "away_total_ms": int(submission.away_total_ms or 0) if submission else 0,
            "device_switch_count": int(submission.device_switch_count or 0) if submission else 0,
            "write_generation": int(submission.write_generation or 1) if submission else 0,
            "score": submission.score if submission else None,
        })
    keyword = (q or "").strip().lower()
    students = [
        row for row in all_students
        if status_filter_matches(row["status"], row["in_roster"], normalized_status)
        and (
            not keyword
            or keyword in (row["display_name"] or "").lower()
            or keyword in (row["username"] or "").lower()
            or keyword in (row["student_number"] or "").lower()
        )
    ]
    event_query = select(ExamEvent).where(ExamEvent.exam_id == exam.id)
    if student_id is not None:
        event_query = event_query.join(
            ExamSubmission, ExamSubmission.id == ExamEvent.submission_id,
        ).where(ExamSubmission.student_id == student_id)
    events = db.scalars(
        event_query.order_by(ExamEvent.server_ts.desc(), ExamEvent.id.desc()).limit(limit)
    ).all()
    student_by_submission = {
        row["submission_id"]: row["student_id"] for row in all_students if row["submission_id"] is not None
    }
    snapshot = exam_roster_summary(db, exam.id, now=now)
    summary = roster_payload(snapshot)
    totals = {
        # 兼容旧键：students 过去是答卷记录行数，现在是去重后的完整人员数。
        "students": summary["total_people_count"],
        "in_progress": summary["in_progress_count"],
        "blur_count": sum(row["blur_count"] for row in all_students),
        "away_total_ms": sum(row["away_total_ms"] for row in all_students),
        "device_switch_count": sum(row["device_switch_count"] for row in all_students),
        "eligible_count": summary["eligible_count"],
        "out_of_roster_count": summary["out_of_roster_count"],
        "not_entered_count": summary["not_entered_count"],
        "submitted_total": summary["submitted_total"],
        "missed_count": summary["missed_count"],
    }
    return {
        "exam": {
            "id": exam.id, "title": exam.title, "status": exam.status,
            "exam_kind": exam.exam_kind or "quiz", "timing_mode": exam.timing_mode or "unified",
            "duration_minutes": exam.duration_minutes, "start_at": exam.start_at, "end_at": exam.end_at,
            "shuffle_questions": bool(exam.shuffle_questions),
            "shuffle_options": bool(exam.shuffle_options),
        },
        "students": students,
        "events": [{
            "id": event.id, "submission_id": event.submission_id,
            "student_id": student_by_submission.get(event.submission_id),
            "kind": event.kind, "payload": event.payload or {}, "client_ts": event.client_ts,
            "server_ts": event.server_ts, "duration_ms": event.duration_ms,
        } for event in events],
        "totals": totals,
        "summary": summary,
        "groups": build_status_groups(snapshot),
        "as_of": now,
        "server_now": now,
        "refreshed_at": now,
        "filtered_count": len(students),
        "total_people_count": summary["total_people_count"],
        "status_filter": normalized_status,
    }


EXPIRY_SCAN_BATCH = 200
EXPIRY_SCAN_MAX_BATCHES = 10

_EXPIRY_CURSOR = "exam_expiry"
_SUBMITTED_CURSOR = "exam_submitted"
_GRADING_CURSOR = "exam_grading"


def _load_scan_cursor(db, name: str) -> int:
    value = db.scalar(select(SchedulerCursor.last_id).where(SchedulerCursor.name == name))
    return int(value or 0)


def _save_scan_cursor(db, name: str, last_id: int, previous: int) -> None:
    """Persist the keyset position only when it moved.

    Wrapping to 0 after the last ID makes the next round revisit rows that
    stayed in their state (e.g. grading waiting on AI) instead of starving them.
    """
    if last_id == previous:
        return
    row = db.get(SchedulerCursor, name)
    if row is None:
        db.add(SchedulerCursor(name=name, last_id=last_id))
    else:
        row.last_id = last_id
    db.commit()


def scan_expired_exams(db, now, *, settings=None) -> dict:
    """扫描：过期自动交卷 + submitted 崩溃恢复 + grading finalize（多实例 CAS 安全）。

    职责边界：只做 exam expiry/finalization 扫描，不做 judge recovery
    （judge/AI stale recovery 由 Judge Worker 在 grading-recovery 租约下执行）。

    有界性：三段扫描都按 id 键集分页，每段最多 ``EXPIRY_SCAN_MAX_BATCHES`` 批、
    每批 ``EXPIRY_SCAN_BATCH`` 行，避免一次性把全部提交载入内存；超出上限时
    ``truncated=True``。游标持久化在 ``scheduler_cursors``，下一轮从上一批末尾
    继续，扫到末尾后回到 0——状态无法推进的行（如等待 AI 的 grading）不会永久
    占住扫描窗口。每批之间结束事务，不把读快照或行锁带过批次边界。

    返回真实转换计数（不含候选数）：
    {"expired_claimed": N, "auto_submitted": N, "submitted_resumed": N,
     "graded": N, "review_required": N, "waiting": N, "noop": N, "truncated": bool}
    """
    from datetime import timedelta as _td
    from app.services.time_utils import as_utc
    from app.services.exam_grading import finalize_if_ready
    from app.services.maintenance_service import consumption_paused

    metrics = {"expired_claimed": 0, "auto_submitted": 0, "submitted_resumed": 0,
               "graded": 0, "review_required": 0, "waiting": 0, "noop": 0,
               "truncated": False}
    if consumption_paused(settings, db=db):
        return metrics

    def _finish_read_txn():
        if db.in_transaction():
            db.rollback()

    # 1. 过期认领：started + 已过期 → 条件 UPDATE 转 submitted（带过期阈值，双实例只一个成功）
    claimed_ids = set()
    expired_previous = _load_scan_cursor(db, _EXPIRY_CURSOR)
    expired_last_id = expired_previous
    more_expired = False
    for _batch_index in range(EXPIRY_SCAN_MAX_BATCHES):
        expired_ids = db.scalars(select(ExamSubmission.id).where(
            ExamSubmission.status == "started",
            ExamSubmission.expires_at <= now,
            ExamSubmission.id > expired_last_id,
        ).order_by(ExamSubmission.id).limit(EXPIRY_SCAN_BATCH)).all()
        if not expired_ids:
            expired_last_id = 0
            break
        for sub_id in expired_ids:
            result = db.execute(
                update(ExamSubmission).execution_options(synchronize_session=False)
                .where(
                    ExamSubmission.id == sub_id,
                    ExamSubmission.status == "started",
                    ExamSubmission.expires_at <= now,
                )
                .values(status="submitted", submitted_at=now, submission_reason="time_expired")
            )
            if result.rowcount == 0:
                db.rollback()
                continue  # 已被并发实例认领
            db.commit()
            metrics["expired_claimed"] += 1
            claimed_ids.add(sub_id)
        expired_last_id = expired_ids[-1]
        if len(expired_ids) < EXPIRY_SCAN_BATCH:
            expired_last_id = 0
            break
    else:
        more_expired = True
    _save_scan_cursor(db, _EXPIRY_CURSOR, expired_last_id, expired_previous)

    # 2. submitted 处理：本轮认领的 + 崩溃恢复（submitted_at 超时）→ 评分准备 + CAS grading
    resumed_deadline = now - _td(minutes=5)

    def _resume_submitted(sub, *, is_new: bool):
        code_answers = _prepare_answers(sub, db)
        result = db.execute(
            update(ExamSubmission).execution_options(synchronize_session=False)
            .where(ExamSubmission.id == sub.id, ExamSubmission.status == "submitted")
            .values(status="grading")
        )
        if result.rowcount == 0:
            db.rollback()
            return  # 已被并发实例处理
        db.commit()
        # 条件 UPDATE 跳过 ORM 同步，且会话提交后不自动过期。让汇总的
        # SELECT 读取真实状态，否则仍会看到 submitted，跳过当轮出分。
        db.expire(sub, ["status"])
        metrics["auto_submitted" if is_new else "submitted_resumed"] += 1
        _enqueue_and_finalize(sub.id, code_answers, db, metrics)
        _finish_read_txn()

    if claimed_ids:
        claimed_rows = db.scalars(select(ExamSubmission).where(
            ExamSubmission.id.in_(claimed_ids),
            ExamSubmission.status == "submitted",
        ).order_by(ExamSubmission.id)).all()
        for sub in claimed_rows:
            _resume_submitted(sub, is_new=True)

    resumed_previous = _load_scan_cursor(db, _SUBMITTED_CURSOR)
    resumed_last_id = resumed_previous
    more_resumed = False
    for _batch_index in range(EXPIRY_SCAN_MAX_BATCHES):
        # 只查已超时的 submitted；仍在处理中的行不占用扫描窗口
        resumed_rows = db.scalars(select(ExamSubmission).where(
            ExamSubmission.status == "submitted",
            ExamSubmission.submitted_at < resumed_deadline,
            ExamSubmission.id > resumed_last_id,
        ).order_by(ExamSubmission.id).limit(EXPIRY_SCAN_BATCH)).all()
        if not resumed_rows:
            resumed_last_id = 0
            break
        batch_ids = [sub.id for sub in resumed_rows]
        for sub in resumed_rows:
            _resume_submitted(sub, is_new=False)
        resumed_last_id = batch_ids[-1]
        if len(resumed_rows) < EXPIRY_SCAN_BATCH:
            resumed_last_id = 0
            break
    else:
        more_resumed = True
    _save_scan_cursor(db, _SUBMITTED_CURSOR, resumed_last_id, resumed_previous)

    # 3. grading 超时 → 结构化汇总（真实转换计数，waiting 只 debug/限频）
    stuck_deadline = now - _td(minutes=5)
    stuck_previous = _load_scan_cursor(db, _GRADING_CURSOR)
    stuck_last_id = stuck_previous
    more_stuck = False
    for _batch_index in range(EXPIRY_SCAN_MAX_BATCHES):
        stuck_ids = db.scalars(select(ExamSubmission.id).where(
            ExamSubmission.status == "grading",
            ExamSubmission.submitted_at < stuck_deadline,
            ExamSubmission.id > stuck_last_id,
        ).order_by(ExamSubmission.id).limit(EXPIRY_SCAN_BATCH)).all()
        if not stuck_ids:
            stuck_last_id = 0
            break
        for sub_id in stuck_ids:
            r = finalize_if_ready(sub_id, db)
            metrics[r.outcome.value] += 1
            _finish_read_txn()
        stuck_last_id = stuck_ids[-1]
        if len(stuck_ids) < EXPIRY_SCAN_BATCH:
            stuck_last_id = 0
            break
    else:
        more_stuck = True
    _save_scan_cursor(db, _GRADING_CURSOR, stuck_last_id, stuck_previous)

    if more_expired or more_resumed or more_stuck:
        metrics["truncated"] = True

    return metrics

def create_question(db, exam_id, payload, user):
    exam = db.get(Exam, exam_id)
    require_exam_editable(exam, user, db=db)
    q = ExamQuestion(exam_id=exam_id, **payload)
    requested_mode = payload.get("grading_mode")
    if q.question_type == "code":
        # JSON null 与未提供字段语义一致：新建编程题默认进入 active。
        if requested_mode is None:
            q.grading_mode = "active"
    else:
        # 选择题只能使用确定性的 legacy 评分。
        if requested_mode not in (None, "legacy"):
            raise api_error(422, "CHOICE_LEGACY_ONLY", "选择题只支持 legacy 模式")
        q.grading_mode = "legacy"

    # 创建时立即校验（新题追加到末尾，展示题号 = 现有题数 + 1）
    position = db.scalar(select(func.count()).where(ExamQuestion.exam_id == exam_id)) or 0
    errors = validate_question(q, number=position + 1)
    if errors:
        raise api_error(422, "QUESTION_INVALID", "题目校验失败：" + "; ".join(errors))

    db.add(q)
    db.commit()
    db.refresh(q)
    return q

def list_questions(db, exam_id):
    return list(db.scalars(select(ExamQuestion).where(ExamQuestion.exam_id == exam_id).order_by(ExamQuestion.order_index)))

def get_question(db, exam_id, question_id):
    q = db.get(ExamQuestion, question_id)
    if not q or q.exam_id != exam_id:
        raise api_error(404, "QUESTION_NOT_FOUND", "题目不存在")
    return q

def update_question(db, exam_id, question_id, payload, user):
    exam = db.get(Exam, exam_id)
    require_exam_editable(exam, user, db=db)
    q = get_question(db, exam_id, question_id)
    for key, value in payload.items():
        setattr(q, key, value)

    if q.question_type != "code":
        q.grading_mode = "legacy"

    # 更新后校验（按排序位置计算展示题号，删除造成的 order_index 空洞不影响编号）
    with db.no_autoflush:
        position = db.scalar(
            select(func.count()).where(
                ExamQuestion.exam_id == exam_id,
                ExamQuestion.id != question_id,
                ExamQuestion.order_index < q.order_index,
            )
        ) or 0
    errors = validate_question(q, number=position + 1)
    if errors:
        raise api_error(422, "QUESTION_INVALID", "题目校验失败：" + "; ".join(errors))

    db.commit()
    db.refresh(q)
    return q

def delete_question(db, exam_id, question_id, user):
    from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun

    exam = db.get(Exam, exam_id)
    require_exam_editable(exam, user, db=db)
    q = get_question(db, exam_id, question_id)

    active_setup = db.scalar(
        select(AiGradingSetupJob.id).where(
            AiGradingSetupJob.question_kind == "exam",
            AiGradingSetupJob.question_id == question_id,
            AiGradingSetupJob.stage.in_(("queued", "generating_rubric", "generating_test_groups")),
        ).limit(1)
    )
    if active_setup is not None:
        raise api_error(409, "AI_SETUP_IN_PROGRESS", "该题目存在正在进行的 AI 配置任务，请等待完成后再删除")
    active_trial = db.scalar(
        select(RubricTrialRun.id).where(
            RubricTrialRun.question_kind == "exam",
            RubricTrialRun.question_id == question_id,
            RubricTrialRun.status.in_(("queued", "running")),
        ).limit(1)
    )
    if active_trial is not None:
        raise api_error(409, "AI_TRIAL_IN_PROGRESS", "该题目存在正在进行的试判任务，请等待完成后再删除")

    rubric_ids = db.scalars(
        select(QuestionRubric.id).where(QuestionRubric.exam_question_id == question_id)
    ).all()
    job_ids = db.scalars(
        select(AiGradingSetupJob.id).where(
            or_(
                and_(AiGradingSetupJob.question_kind == "exam", AiGradingSetupJob.question_id == question_id),
                AiGradingSetupJob.draft_rubric_id.in_(rubric_ids) if rubric_ids else sa_false(),
            )
        )
    ).all()
    trial_conds = [and_(RubricTrialRun.question_kind == "exam", RubricTrialRun.question_id == question_id)]
    if job_ids:
        trial_conds.append(RubricTrialRun.job_id.in_(job_ids))
    if rubric_ids:
        trial_conds.append(RubricTrialRun.draft_rubric_id.in_(rubric_ids))
    db.execute(delete(RubricTrialRun).where(or_(*trial_conds)))
    if job_ids:
        db.execute(delete(AiGradingSetupJob).where(AiGradingSetupJob.id.in_(job_ids)))

    db.execute(delete(JudgeGradingVersion).where(JudgeGradingVersion.exam_question_id == question_id))
    db.execute(delete(QuestionRubric).where(QuestionRubric.exam_question_id == question_id))
    db.delete(q)
    db.flush()
    # 重新收拢 order_index（0 起始连续），避免删除后题号与展示序号错位
    remaining = db.scalars(
        select(ExamQuestion).where(ExamQuestion.exam_id == exam_id)
        .order_by(ExamQuestion.order_index, ExamQuestion.id)
    ).all()
    for index, row in enumerate(remaining):
        if row.order_index != index:
            row.order_index = index
    db.commit()
