"""练习判题 worker（批次 5）：``python -m app.worker.practice_worker``。

职责与容量边界：

* 只消费 ``practice:judge:queue`` 与 ``practice:ai:queue``，**绝不**监听
  ``judge:queue`` / ``judge:ai:queue``——正式作业与考试容量不受练习积压影响；
* 并发上限来自 ``practice_settings.max_concurrent_practice_jobs``（管理员可配），
  超额任务留在库内 ``queued``，学生看到「排队中（第 N 位）」；
* MySQL 是唯一事实源：认领、结果写入、失败都走 ``services/practice_queue`` 的
  认领栅栏；Redis 只做唤醒，故障时轮询 + 恢复扫描照常工作。
"""
from __future__ import annotations

import json
import logging
import math
import os
import secrets
import socket
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import redis
from sqlalchemy import select

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models import JudgeGradingVersion
from app.models.practice import PracticeProblem, PracticeSubmission, PracticeSettings
from app.services import practice_queue
from app.services.data_grading import DataGradingConfigError, plan_cases, write_runner_files

logger = logging.getLogger("dai.practice_worker")


def _docker_runner():
    """间接层：真实容器执行器（测试可替换为本地桩，避免依赖 Docker）。"""
    from app.worker.judge_worker import _run_docker_data_runner

    return _run_docker_data_runner


def _work_root(settings: Settings) -> Path:
    base = (Path(settings.judge_work_dir).resolve() if settings.judge_work_dir
            else settings.studio_storage_path.parent / "judge-work")
    return base / "practice"


def worker_queue_names(settings: Settings) -> tuple[str, ...]:
    """本 worker 独占消费的队列：与正式判题队列零交集（可被测试直接断言）。"""
    return (settings.practice_judge_queue_name, settings.practice_ai_queue_name)


MAX_PRACTICE_WORKERS = 16


def _concurrency(db) -> int:
    row = db.get(PracticeSettings, 1)
    raw = int(row.max_concurrent_practice_jobs) if row is not None else 1
    return max(1, min(MAX_PRACTICE_WORKERS, raw))


def _case_timeout_seconds(problem: PracticeProblem) -> int:
    return max(1, int(math.ceil((problem.time_limit_ms or 10000) / 1000.0)))


def _memory_limit_mb(problem: PracticeProblem) -> int:
    return max(64, int((problem.memory_limit_kb or 262144) // 1024))


def practice_ai_gate(settings: Settings) -> tuple[bool, str]:
    """练习 AI 模块门禁：总开关、凭据与模块允许清单同时满足才允许外部调用。"""
    from app.services.ai_accounting_service import module_gate

    return module_gate(settings, "practice")


def _settle_blocked_practice_ai(session_factory, settings: Settings, code_grade_id: int,
                                reason: str, *, redis_client=None) -> None:
    """练习 AI 被门禁拦截：不构造客户端、零外呼，显式拒绝并结算预扣额度。"""
    from app.models import CodeGrade
    from app.services import ai_accounting_service
    from app.services.ai_grading_queue import claim_ai_grade, fail_ai_grade

    claimed = False
    submission_id = None
    with session_factory() as db:
        cg = db.get(CodeGrade, code_grade_id)
        if cg is not None:
            submission_id = cg.practice_submission_id
        if submission_id is not None and claim_ai_grade(db, code_grade_id):
            claimed = True
            message = f"练习 AI 模块未启用：{reason}"
            if redis_client is not None:
                fail_ai_grade(db, redis_client, code_grade_id, message, retryable=False)
            else:
                with closing(_get_redis()) as client:
                    fail_ai_grade(db, client, code_grade_id, message, retryable=False)
    if claimed:
        ai_accounting_service.record_policy_blocked(
            settings, module="practice", operation="ai_grading", reason=reason,
            session_factory=session_factory,
        )
    if submission_id is None:
        return
    with session_factory() as db:
        cg_after = db.scalar(
            select(CodeGrade).where(CodeGrade.id == code_grade_id)
            .execution_options(populate_existing=True)
        )
        terminal = cg_after is not None and cg_after.status in ("completed", "review_required")
        stored_usage = cg_after.ai_token_usage if cg_after is not None else None
        actual = max(int(stored_usage or 0), 0)
        if terminal and not (cg_after.status == "completed" and stored_usage is None):
            from app.services.practice_service import settle_practice_ai_usage

            settle_practice_ai_usage(
                db, submission_id, actual_tokens=actual,
                fallback_reserved_tokens=settings.practice_ai_token_estimate,
                allow_zero=(cg_after.status == "review_required"),
            )
        from app.services.practice_service import reconcile_after_ai

        reconcile_after_ai(db, submission_id)


# ─────────────────────────────────────────────────────────────
# 确定性判题
# ─────────────────────────────────────────────────────────────

def grade_submission(session_factory, submission_id: int, settings: Settings,
                     redis_client) -> None:
    """单次练习判题：认领 → 容器执行 → 按 mode 落确定性分 / 入队 AI。"""
    with session_factory() as db:
        token = practice_queue.claim_submission(db, submission_id)
        if token is None:
            return
        submission = db.get(PracticeSubmission, submission_id)
        if submission is None:
            return
        try:
            _grade_claimed(db, submission, settings, redis_client)
        except Exception as exc:  # noqa: BLE001 - 未知异常也必须落库并留痕
            logger.exception("练习判题异常: id=%s", submission_id)
            db.rollback()
            practice_queue.fail_submission(
                db, redis_client, submission_id, f"判题异常: {exc}", retryable=True)


def _grade_claimed(db, submission: PracticeSubmission, settings: Settings,
                   redis_client) -> None:
    problem = db.get(PracticeProblem, submission.problem_id)
    version = (db.get(JudgeGradingVersion, submission.grading_version_id)
               if submission.grading_version_id else None)
    if problem is None or version is None or version.practice_problem_id != submission.problem_id:
        # 配置缺失是平台问题：转终态，绝不折算成学生 0 分
        practice_queue.fail_submission(
            db, redis_client, submission.id, "题目或评分版本不存在", retryable=False)
        return

    try:
        container_payload, expectations = plan_cases(version)
    except DataGradingConfigError as exc:
        practice_queue.fail_submission(
            db, redis_client, submission.id, f"评分版本配置错误: {exc}", retryable=False)
        return

    work_root = _work_root(settings)
    work_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="practice-", dir=work_root) as tmp:
        workdir = Path(tmp)
        # The Docker daemon resolves bind sources on its host, not in the
        # worker's private filesystem. Preserve the same relative path under
        # the shared volume when Compose mounts it at /judge-work.
        host_workdir = (
            Path(settings.judge_host_work_dir).resolve()
            / workdir.relative_to(work_root.parent)
            if settings.judge_host_work_dir else workdir
        )
        write_runner_files(workdir, entry_function=version.entry_function,
                           container_payload=container_payload,
                           student_code=submission.code)
        from app.services.grading_runner import build_case_stream

        try:
            stdout, stderr, returncode, elapsed = _docker_runner()(
                workdir, settings, _case_timeout_seconds(problem),
                _memory_limit_mb(problem),
                host_workdir=host_workdir, image_ref=settings.judge_image,
                cases=build_case_stream(container_payload),
                heartbeat_callback=lambda: practice_queue.heartbeat_submission(
                    db, submission.id),
            )
        except Exception as exc:  # noqa: BLE001 - Docker/基础设施异常可重试
            practice_queue.fail_submission(
                db, redis_client, submission.id, f"Docker 判题失败: {exc}", retryable=True)
            return

    if returncode != 0:
        # Docker/容器基础设施异常（或失去认领）：可重试；达上限后转 review_required（不写 0 分）
        practice_queue.fail_submission(
            db, redis_client, submission.id,
            f"runner 退出码 {returncode}: {stderr[-500:]}", retryable=True)
        return

    # 结果帧走 stderr（签名协议通道）；stdout 只作学生输出留档；
    # 学生代码超时/输出超限/OOM/异常退出/缺入口函数由 runner 转为 student_error 帧并按 FAILED 计分。
    from app.services.data_grading import grade_output

    graded = grade_output(stderr, expectations, entry_function=version.entry_function,
                          diagnostic_text=stdout)

    base_values = {
        "functional_score": graded.get("f_score"),
        "robustness_score": graded.get("r_score"),
        "tests_passed": graded.get("tests_passed"),
        "tests_total": graded.get("tests_total"),
        "result_details": {
            "groups": graded["groups"],
            "platform_errors": graded["platform_errors"],
            "grading_version_id": version.id,
        },
        "stdout": stdout[-8000:],
        "stderr": stderr[-8000:],
        "execution_time_ms": elapsed,
    }
    if graded["needs_review"]:
        # 平台问题（结果不可验证/缺帧）：终态但不计分，等待管理员修正配置
        base_values.update({
            "grading_status": "review_required",
            "score": None,
            "deterministic_score": None,
            "last_error": "判题结果不可验证: " + "; ".join(graded["platform_errors"][:3]),
        })
        practice_queue.finish_submission(db, submission.id, base_values)
        return

    passed = int(graded["tests_passed"] or 0)
    total = int(graded["tests_total"] or 0)
    if submission.grading_mode == "deterministic":
        score = round(100.0 * passed / total, 4) if total else None
        base_values.update({
            "grading_status": "completed",
            "score": score,
            "deterministic_score": score,
            "last_error": None,
        })
        practice_queue.finish_submission(db, submission.id, base_values)
        return

    _start_ai_phase(db, submission, version, base_values)


def _start_ai_phase(db, submission: PracticeSubmission, version: JudgeGradingVersion,
                    base_values: dict) -> None:
    """AI 模式：先把确定性分落库（保留认领），再复用/创建唯一 CodeGrade 并入队。

    恢复扫描会把 running 超时的提交重置为 queued；重跑必须复用该提交已有的
    CodeGrade——``code_grades.practice_submission_id`` 唯一约束会拒绝第二次插入。
    """
    from app.models import CodeGrade

    submission_id = submission.id
    f_score = float(base_values.get("functional_score") or 0.0)
    r_score = float(base_values.get("robustness_score") or 0.0)
    deterministic_score = round(f_score + r_score, 4)
    values = {**base_values,
              "deterministic_score": deterministic_score,
              # 判题仍在进行（AI 未完成）：分数先留空，绝不展示未完成的 AI 成绩
              "grading_status": "running",
              "score": None,
              # 重试已重新进入运行态：清除恢复扫描写入的超时错误
              "last_error": None}
    if not practice_queue.apply_guarded_update(db, submission_id, values,
                                              release_claim=False,
                                              stamp_finished=False):
        return
    revision = db.get(PracticeSubmission, submission_id).result_revision
    deterministic_details = {
        "groups": base_values["result_details"]["groups"],
        "grading_version_id": version.id,
        # retry/regrade 的来源校验读这两个字段（与作业/考试同一契约）
        "source": {"result_revision": revision, "grading_version_id": version.id},
    }

    grade = db.scalar(select(CodeGrade).where(
        CodeGrade.practice_submission_id == submission_id))
    if grade is None:
        grade = CodeGrade(
            practice_submission_id=submission_id,
            rubric_id=version.rubric_id,
            mode="active",
            status="pending",
            functional_score=f_score,
            robustness_score=r_score,
            deterministic_details=deterministic_details,
        )
        db.add(grade)
        db.flush()
    elif grade.status == "review_required":
        logger.warning("练习提交 %s 的 AI 评分已转人工，不再重跑", submission_id)
        from app.services.practice_service import mark_practice_ai_incomplete

        mark_practice_ai_incomplete(db, submission_id)
        return
    elif grade.status == "completed":
        logger.warning("练习提交 %s 的 AI 评分已完成，复用结果修复提交行", submission_id)
        if grade.final_score_100 is None:
            from app.services.practice_service import mark_practice_ai_incomplete

            mark_practice_ai_incomplete(db, submission_id)
            return
        practice_queue.apply_guarded_update(db, submission_id, {
            "score": grade.final_score_100,
            "grading_status": "completed",
            "last_error": None,
            "code_grade_id": grade.id,
        })
        return
    else:
        # pending/queued/running：重置同一行（保留 id），避免唯一约束冲突
        grade.rubric_id = version.rubric_id
        grade.mode = "active"
        grade.status = "pending"
        grade.functional_score = f_score
        grade.robustness_score = r_score
        grade.algorithm_score = None
        grade.quality_score = None
        grade.raw_total = None
        grade.score_cap = None
        grade.final_score_100 = None
        grade.scaled_score = None
        grade.deterministic_details = deterministic_details
        grade.static_analysis = {}
        grade.ai_result = None
        grade.raw_response = None
        grade.needs_teacher_review = False
        grade.review_reason = None
        grade.queued_at = None
        grade.started_at = None
        grade.finished_at = None
        grade.last_error = None
        grade.claim_token = None
        db.flush()

    if not practice_queue.apply_guarded_update(
            db, submission_id, {"code_grade_id": grade.id},
            release_claim=True, stamp_finished=False, bump_revision=False):
        return

    from app.services.ai_grading_queue import enqueue_ai_grade

    with closing(_get_redis()) as client:
        enqueue_ai_grade(db, client, grade.id)


def _get_redis():
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True,
                                socket_connect_timeout=2, socket_timeout=3)


# ─────────────────────────────────────────────────────────────
# AI 评分（独立队列，正式 judge:ai:queue 不受影响）
# ─────────────────────────────────────────────────────────────

def process_ai_grade_message(session_factory, settings: Settings, code_grade_id: int,
                             *, redis_client=None) -> None:
    allowed, gate_reason = practice_ai_gate(settings)
    if not allowed:
        # 总开关关闭、缺凭据或练习模块不在允许清单：不构造 AI 客户端、零外呼。
        _settle_blocked_practice_ai(
            session_factory, settings, code_grade_id, gate_reason,
            redis_client=redis_client,
        )
        return

    from app.worker.judge_worker import process_ai_grade

    from app.services.practice_service import ai_token_sink

    totals, sink = ai_token_sink()
    with session_factory() as db:
        from app.services.ai_accounting_service import bind_accounting_engine

        bind_accounting_engine(db.get_bind())
        submission_id = None
        from app.models import CodeGrade

        cg = db.get(CodeGrade, code_grade_id)
        if cg is not None:
            submission_id = cg.practice_submission_id
        if redis_client is not None:
            process_ai_grade(db, redis_client, settings, code_grade_id, metrics_sink=sink)
        else:
            with closing(_get_redis()) as client:
                process_ai_grade(db, client, settings, code_grade_id, metrics_sink=sink)
        if submission_id is not None:
            cg_after = db.scalar(select(CodeGrade).where(
                CodeGrade.id == code_grade_id).execution_options(populate_existing=True))
            terminal = cg_after is not None and cg_after.status in ("completed", "review_required")
            current_usage = int(totals["prompt_tokens"] + totals["completion_tokens"])
            stored_usage = cg_after.ai_token_usage if cg_after is not None else None
            actual = max(int(stored_usage or 0), current_usage)
            # A replay of a legacy completed row with unknown usage must not refund
            # the whole reservation as zero tokens. Review-required/no-call rows may
            # legitimately settle to zero once.
            if terminal and not (cg_after.status == "completed" and stored_usage is None):
                from app.services.practice_service import settle_practice_ai_usage

                settle_practice_ai_usage(
                    db, submission_id, actual_tokens=actual,
                    fallback_reserved_tokens=settings.practice_ai_token_estimate,
                    allow_zero=(cg_after.status == "review_required"),
                )
            from app.services.practice_service import reconcile_after_ai

            reconcile_after_ai(db, submission_id)


def _run_trial_deterministic_message(session_factory, redis_client, settings: Settings,
                                     trial_id: int) -> None:
    from app.services.ai_grading_setup_service import run_trial_deterministic

    with session_factory() as db:
        run_trial_deterministic(db, redis_client, settings, trial_id)


def recover_stale_practice_ai_grades(db, redis_client, settings: Settings) -> dict[str, int]:
    """恢复僵死的练习 CodeGrade（仅处理 practice_submission_id 非空的行，隔离正式队列）。"""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.models import CodeGrade
    from app.services.ai_grading_queue import STALE_RUNNING_SECONDS

    recovered = {"running": 0, "queued": 0, "pending": 0}
    now = datetime.now(timezone.utc)
    queue_name = settings.practice_ai_queue_name

    running_threshold = now - timedelta(seconds=STALE_RUNNING_SECONDS)
    stale_running = db.scalars(
        select(CodeGrade)
        .execution_options(populate_existing=True)
        .where(
            CodeGrade.practice_submission_id.is_not(None),
            CodeGrade.status == "running",
            CodeGrade.started_at < running_threshold,
        )
        .limit(100)
    ).all()
    for grade in stale_running:
        result = db.execute(
            update(CodeGrade)
            .execution_options(synchronize_session=False)
            .where(
                CodeGrade.id == grade.id,
                CodeGrade.status == "running",
                CodeGrade.claim_token.is_not_distinct_from(grade.claim_token),
                CodeGrade.started_at < running_threshold,
            )
            .values(status="queued", last_error="Worker 超时未响应", queued_at=now, claim_token=None)
        )
        if result.rowcount == 0:
            db.rollback()
            continue
        db.commit()
        if redis_client is not None:
            try:
                msg = json.dumps({"type": "ai_grade", "id": grade.id, "attempt": grade.attempt_count})
                redis_client.rpush(queue_name, msg)
            except Exception:
                logger.warning("练习 AI 队列补推失败（running→queued）: grade=%s", grade.id)
        recovered["running"] += 1

    queued_threshold = now - timedelta(seconds=300)
    stale_queued = db.scalars(
        select(CodeGrade)
        .execution_options(populate_existing=True)
        .where(
            CodeGrade.practice_submission_id.is_not(None),
            CodeGrade.status == "queued",
            CodeGrade.queued_at < queued_threshold,
        )
        .limit(100)
    ).all()
    for grade in stale_queued:
        result = db.execute(
            update(CodeGrade)
            .execution_options(synchronize_session=False)
            .where(
                CodeGrade.id == grade.id,
                CodeGrade.status == "queued",
                CodeGrade.queued_at == grade.queued_at,
                CodeGrade.queued_at < queued_threshold,
            )
            .values(queued_at=now)
        )
        if result.rowcount == 0:
            db.rollback()
            continue
        db.commit()
        if redis_client is not None:
            try:
                msg = json.dumps({"type": "ai_grade", "id": grade.id, "attempt": grade.attempt_count})
                redis_client.rpush(queue_name, msg)
            except Exception:
                logger.warning("练习 AI 队列补推失败（queued）: grade=%s", grade.id)
        recovered["queued"] += 1

    pending_threshold = now - timedelta(seconds=120)
    stale_pending = db.scalars(
        select(CodeGrade)
        .execution_options(populate_existing=True)
        .where(
            CodeGrade.practice_submission_id.is_not(None),
            CodeGrade.status == "pending",
            CodeGrade.created_at < pending_threshold,
        )
        .limit(100)
    ).all()
    for grade in stale_pending:
        result = db.execute(
            update(CodeGrade)
            .execution_options(synchronize_session=False)
            .where(
                CodeGrade.id == grade.id,
                CodeGrade.status == "pending",
                CodeGrade.created_at < pending_threshold,
            )
            .values(status="queued", queued_at=now)
        )
        if result.rowcount == 0:
            db.rollback()
            continue
        db.commit()
        if redis_client is not None:
            try:
                msg = json.dumps({"type": "ai_grade", "id": grade.id, "attempt": grade.attempt_count})
                redis_client.rpush(queue_name, msg)
            except Exception:
                logger.warning("练习 AI 队列补推失败（pending→queued）: grade=%s", grade.id)
        recovered["pending"] += 1

    if any(recovered.values()):
        logger.info("practice_ai_recovery", extra=recovered)
    return recovered


def settle_disabled_practice_ai_grades(session_factory, redis_client,
                                       settings: Settings) -> dict[str, int]:
    """AI 未启用/未配置/练习模块未允许时，零外呼将练习 CodeGrade 收口为 review_required 并退还预扣额度。"""
    allowed, _ = practice_ai_gate(settings)
    if allowed:
        return {"settled": 0}
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import and_, or_, update
    from app.models import CodeGrade
    from app.services.ai_grading_queue import STALE_RUNNING_SECONDS

    now = datetime.now(timezone.utc)
    stale_running_cutoff = now - timedelta(seconds=STALE_RUNNING_SECONDS)
    to_settle: list[int] = []
    with session_factory() as db:
        candidates = db.scalars(
            select(CodeGrade)
            .execution_options(populate_existing=True)
            .where(
                CodeGrade.practice_submission_id.is_not(None),
                or_(
                    CodeGrade.status.in_(("pending", "queued")),
                    and_(CodeGrade.status == "running", CodeGrade.started_at < stale_running_cutoff),
                ),
            )
            .order_by(CodeGrade.id)
            .limit(100)
        ).all()
        for grade in candidates:
            if grade.status == "pending":
                res = db.execute(
                    update(CodeGrade)
                    .execution_options(synchronize_session=False)
                    .where(CodeGrade.id == grade.id, CodeGrade.status == "pending")
                    .values(status="queued", queued_at=now)
                )
                if res.rowcount == 0:
                    db.rollback()
                    continue
                db.commit()
            elif grade.status == "running":
                res = db.execute(
                    update(CodeGrade)
                    .execution_options(synchronize_session=False)
                    .where(
                        CodeGrade.id == grade.id,
                        CodeGrade.status == "running",
                        CodeGrade.claim_token.is_not_distinct_from(grade.claim_token),
                        CodeGrade.started_at < stale_running_cutoff,
                    )
                    .values(status="queued", claim_token=None, queued_at=now)
                )
                if res.rowcount == 0:
                    db.rollback()
                    continue
                db.commit()
            to_settle.append(grade.id)

    settled = 0
    for grade_id in to_settle:
        process_ai_grade_message(session_factory, settings, grade_id, redis_client=redis_client)
        settled += 1
    if redis_client is not None:
        for _ in range(100):
            try:
                raw = redis_client.lpop(settings.practice_ai_queue_name)
            except Exception:
                break
            if not raw:
                break
            try:
                msg = json.loads(raw)
                gid = msg.get("id") if isinstance(msg, dict) else None
                if isinstance(gid, int) and gid > 0:
                    with session_factory() as db:
                        row = db.get(CodeGrade, gid)
                        eligible = (row is not None and row.practice_submission_id is not None
                                    and row.status in ("pending", "queued"))
                    if eligible:
                        process_ai_grade_message(session_factory, settings, gid, redis_client=redis_client)
                        settled += 1
            except Exception:
                continue
    return {"settled": settled}


# ─────────────────────────────────────────────────────────────
# 主循环
# ─────────────────────────────────────────────────────────────

def _make_worker_id() -> str:
    return f"practice:{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"


def _prune_futures(in_flight_submissions: dict[Future, int], ai_futures: dict[Future, int],
                   trial_futures: dict[Future, int] | None = None) -> None:
    # 线程池不会主动报告认领失败或写回异常；保留定位信息，避免记录原始异常中的凭据。
    groups = [("submission", in_flight_submissions), ("ai_grade", ai_futures)]
    if trial_futures is not None:
        groups.append(("trial_deterministic", trial_futures))
    for kind, tasks in groups:
        for future in list(tasks):
            if not future.done():
                continue
            task_id = tasks.pop(future)
            if future.cancelled():
                logger.warning("练习判题任务已取消: %s=%s", kind, task_id)
            elif error := future.exception():
                logger.error("练习判题任务异常退出: %s=%s error=%s", kind, task_id, type(error).__name__)


def _dispatch_queued_submissions(
    session_factory,
    pool: ThreadPoolExecutor,
    in_flight_submissions: dict[Future, int],
    *,
    limit: int,
    active_other: int,
    settings: Settings,
    redis_client,
) -> int:
    """按并发余量拉取未在途的 queued 提交，避免同一 submission 被重复派发到线程池。"""
    available = max(0, limit - (len(in_flight_submissions) + active_other))
    if available <= 0:
        return 0
    active_ids = set(in_flight_submissions.values())
    with session_factory() as db:
        query = select(PracticeSubmission.id).where(
            PracticeSubmission.grading_status == "queued"
        )
        if active_ids:
            query = query.where(PracticeSubmission.id.notin_(active_ids))
        ids = list(db.scalars(query.order_by(PracticeSubmission.id).limit(available)).all())
    dispatched = 0
    for submission_id in ids:
        future = pool.submit(grade_submission, session_factory, submission_id,
                             settings, redis_client)
        in_flight_submissions[future] = submission_id
        dispatched += 1
    return dispatched


def main(force: bool = False) -> None:
    settings = get_settings()
    if settings.worker_role != "practice" and not force:
        logger.error("worker_role=%s 不是 practice，练习 worker 退出"
                     "（请设置 DAI_WORKER_ROLE=practice）", settings.worker_role)
        return
    logging.basicConfig(level=logging.INFO)
    practice_ai_ok, practice_ai_reason = practice_ai_gate(settings)
    if not practice_ai_ok:
        logger.info("练习 AI 未启用或模块未允许，零外呼收口: %s", practice_ai_reason)
    client = _get_redis()
    queues = list(worker_queue_names(settings))
    worker_id = _make_worker_id()
    from app.services.worker_heartbeat import WorkerHeartbeat

    heartbeat = WorkerHeartbeat(
        "practice", queues, settings=settings, session_factory=SessionLocal,
        redis_client=client,
    )
    heartbeat.start()
    pool = ThreadPoolExecutor(max_workers=MAX_PRACTICE_WORKERS, thread_name_prefix="practice-job")
    in_flight_submissions: dict[Future, int] = {}
    ai_futures: dict[Future, int] = {}
    trial_futures: dict[Future, int] = {}
    next_recovery = time.monotonic()
    next_heartbeat = 0.0
    last_limit = 1
    logger.info("practice worker 启动（worker=%s，队列隔离：%s）", worker_id, queues)
    try:
        from app.services.maintenance_service import consumption_paused

        while True:
            _prune_futures(in_flight_submissions, ai_futures, trial_futures)
            active_total = len(in_flight_submissions) + len(ai_futures) + len(trial_futures)
            heartbeat.sync_active(active_total)
            if consumption_paused(settings, session_factory=SessionLocal):
                time.sleep(min(1.0, settings.practice_queue_poll_seconds))
                continue
            try:
                with SessionLocal() as db:
                    limit = _concurrency(db)
                last_limit = limit
                now_mono = time.monotonic()
                if now_mono >= next_heartbeat:
                    practice_queue.publish_worker_heartbeat(
                        client,
                        worker_id=worker_id,
                        active_jobs=active_total,
                        max_concurrent=limit,
                        queues=queues,
                    )
                    next_heartbeat = now_mono + practice_queue.WORKER_HEARTBEAT_INTERVAL_SECONDS
                if now_mono >= next_recovery:
                    with SessionLocal() as db:
                        practice_queue.recover_stale_submissions(db, client)
                        if practice_ai_ok:
                            recover_stale_practice_ai_grades(db, client, settings)
                        from app.services.ai_grading_setup_service import recover_durable_setup_work

                        recover_durable_setup_work(
                            db, client, deterministic_kinds={"practice_problem"}, include_ai=False)
                    if not practice_ai_ok:
                        settle_disabled_practice_ai_grades(SessionLocal, client, settings)
                    next_recovery = now_mono + 60
                dispatched = _dispatch_queued_submissions(
                    SessionLocal,
                    pool,
                    in_flight_submissions,
                    limit=limit,
                    active_other=len(ai_futures) + len(trial_futures),
                    settings=settings,
                    redis_client=client,
                )
                active_total = len(in_flight_submissions) + len(ai_futures) + len(trial_futures)
                if dispatched > 0:
                    practice_queue.publish_worker_heartbeat(
                        client,
                        worker_id=worker_id,
                        active_jobs=active_total,
                        max_concurrent=limit,
                        queues=queues,
                    )
                    next_heartbeat = time.monotonic() + practice_queue.WORKER_HEARTBEAT_INTERVAL_SECONDS
                    continue
                if active_total >= limit:
                    # Capacity is full. Do not pull another Redis message only to
                    # requeue it or bypass the configured limit through the pool.
                    time.sleep(min(0.2, settings.practice_queue_poll_seconds))
                    continue
                # 阻塞等待必须短于 Redis 客户端的 3 秒读取超时。
                message = client.blpop(queues, timeout=min(2, settings.practice_queue_poll_seconds))
                if message is None:
                    continue
                queue_name, raw = message
                queues.remove(queue_name)
                queues.append(queue_name)
                payload = json.loads(raw)
                if (payload.get("type") == "trial_deterministic"
                        and type(payload.get("id")) is int and payload["id"] > 0):
                    if active_total >= limit:
                        # Student submissions already own the configured practice
                        # capacity; leave this advisory trial queued for later.
                        client.rpush(queue_name, raw)
                        time.sleep(0.2)
                        continue
                    trial_id = int(payload["id"])
                    future = pool.submit(
                        _run_trial_deterministic_message, SessionLocal, client, settings, trial_id
                    )
                    trial_futures[future] = trial_id
                elif payload.get("type") == "ai_grade":
                    if active_total >= limit:
                        client.rpush(queue_name, raw)
                        time.sleep(0.2)
                        continue
                    # 无论 settings.ai_ready 是否开启都交由 process_ai_grade_message 处理：
                    # AI 关闭时会零外呼将提交转成明确的未完成终态并退还预扣额度，不丢弃消息。
                    grade_id = int(payload["id"])
                    future = pool.submit(process_ai_grade_message, SessionLocal, settings, grade_id)
                    ai_futures[future] = grade_id
            except redis.exceptions.RedisError as exc:
                logger.warning("练习 Worker 读取 Redis 队列失败，将继续轮询数据库: %s", type(exc).__name__)
                time.sleep(min(5, settings.practice_queue_poll_seconds))
            except Exception:
                logger.exception("练习 worker 轮询异常；任务仍留在库内")
                time.sleep(min(5, settings.practice_queue_poll_seconds))
    except KeyboardInterrupt:
        logger.info("practice worker 正在退出（等待当前任务结束）")
    finally:
        try:
            heartbeat.stop()
            practice_queue.mark_worker_stopped(
                client, worker_id=worker_id, max_concurrent=last_limit, queues=queues
            )
            pool.shutdown(wait=True)
            _prune_futures(in_flight_submissions, ai_futures, trial_futures)
        finally:
            client.close()


if __name__ == "__main__":
    from app.logging_config import setup_logging

    setup_logging(get_settings().environment, process_name="practice-worker",
                  settings=get_settings())
    main()
