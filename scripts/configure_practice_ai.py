#!/usr/bin/env python3
"""Bulk-configure AI grading for the published practice-problem bank.

For every selected problem:

1. Generate (or reuse) a per-problem Rubric with the configured AI model.
2. Reuse the problem's existing hidden-test cases as deterministic F/R cases:
   - F1: all cases, 60 points
   - R1: the last case (renamed), 10 points
3. Create, confirm and activate an ``active`` grading version bound to that
   Rubric, then switch the problem's creation-side mode to ``ai``.
4. Optionally switch the global practice grading mode to ``ai`` once the
   preflight reports every published problem ready.

The script is idempotent: problems with a healthy active AI version are skipped.
Failed AI generations are retried and can be resumed by rerunning the command;
use ``--template-fallback`` to finish a failed problem with a generic Rubric.

Run from the repository root:

    backend/.venv/bin/python scripts/configure_practice_ai.py --dry-run
    backend/.venv/bin/python scripts/configure_practice_ai.py --ids 1,2,3
    backend/.venv/bin/python scripts/configure_practice_ai.py --concurrency 3 \\
        --enable-global
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
# The Settings env_file is relative to CWD; pin it so the script works from the
# repository root as documented.
os.environ.setdefault("DAI_ENV_FILE", str(ROOT / "backend" / ".env"))

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import AuditEvent, QuestionRubric, User  # noqa: E402
from app.models.ai_setup import AiGradingSetupJob  # noqa: E402
from app.models.practice import PracticeProblem  # noqa: E402
from app.schemas.ai_grading import RubricDocument  # noqa: E402
from app.services import grading_version_service as versions  # noqa: E402
from app.services import practice_service, rubric_service  # noqa: E402
from app.services.ai_client import AIServiceError, DeepSeekClient  # noqa: E402
from app.services.op_metrics import ai_metrics_sink  # noqa: E402

F_TOTAL = 60.0
R_TOTAL = 10.0
MAX_CASES = 256
FATAL_AI_CODES = {"http_401", "http_403"}


class FatalSetupError(RuntimeError):
    """A global configuration problem (e.g. bad API key) that must stop the batch."""


class Progress:
    def __init__(self, log_path: Path, total: int):
        self.log_path = log_path
        self.total = total
        self.done = 0
        self._lock = threading.Lock()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = log_path.open("a", encoding="utf-8")

    def emit(self, event: dict[str, Any]) -> None:
        event = {"ts": datetime.now(timezone.utc).isoformat(), **event}
        line = json.dumps(event, ensure_ascii=False)
        terminal = event.get("event") in ("done", "skipped", "failed", "stopped")
        with self._lock:
            if terminal:
                self.done += 1
            self._file.write(line + "\n")
            self._file.flush()
            prefix = f"[{self.done}/{self.total}]" if terminal else "   ..."
            print(f"{prefix} {event.get('message', line)}", flush=True)

    def close(self) -> None:
        self._file.close()


def _snapshot(problem: PracticeProblem) -> dict:
    return rubric_service.build_question_snapshot(
        title=problem.title,
        description=problem.prompt,
        function_name=problem.function_name,
        teacher_constraints=problem.teacher_constraints,
        test_groups=problem.test_groups,
        reference_solution=problem.reference_solution,
        is_exam=False,
    )


def _source_hash(snapshot: dict) -> str:
    hash_snapshot = {k: v for k, v in snapshot.items() if k != "reference_solution"}
    return rubric_service._sha256(rubric_service._canonical_json(hash_snapshot))


def _reusable_rubric(db, problem_id: int, source_hash: str) -> QuestionRubric | None:
    return db.scalars(
        select(QuestionRubric)
        .where(
            QuestionRubric.practice_problem_id == problem_id,
            QuestionRubric.source_hash == source_hash,
            QuestionRubric.status.in_(("draft", "locked")),
        )
        .order_by(QuestionRubric.version.desc())
        .limit(1)
    ).first()


def _template_rubric(problem: PracticeProblem, snapshot: dict) -> RubricDocument:
    lines = [line.strip() for line in (problem.prompt or "").splitlines() if line.strip()]
    requirements = [line[:300] for line in lines[:3]] or [problem.title[:300]]
    return RubricDocument(
        rubric_version=1,
        question_type="函数实现",
        learning_objective=f"掌握「{problem.title}」对应的实现方法",
        explicit_requirements=requirements,
        teacher_constraints=[],
        accepted_strategies=["按题目要求实现 solve 函数，返回正确且完整的结果"],
        algorithm_criteria=[
            {
                "id": "A1", "name": "功能正确性",
                "description": "核心逻辑与题目要求一致，主流程结果正确。",
                "points": 10,
            },
            {
                "id": "A2", "name": "边界与完整性",
                "description": "覆盖题目要求的边界、异常与特殊输入，输出完整。",
                "points": 10,
            },
        ],
        quality_criteria=[
            {"id": "Q1", "name": "可读性与命名", "points": 3},
            {"id": "Q2", "name": "代码结构", "points": 3},
            {"id": "Q3", "name": "重复与冗余", "points": 2},
            {"id": "Q4", "name": "接口、规范与安全", "points": 2},
        ],
        uncertain_items=[],
    )


def _create_template_rubric(db, problem: PracticeProblem, snapshot: dict) -> QuestionRubric:
    max_version = db.scalar(
        select(func.max(QuestionRubric.version)).where(
            QuestionRubric.practice_problem_id == problem.id
        )
    ) or 0
    rubric = QuestionRubric(
        practice_problem_id=problem.id,
        version=int(max_version) + 1,
        status="draft",
        source_hash=_source_hash(snapshot),
        source_snapshot=snapshot,
        rubric_json=_template_rubric(problem, snapshot).model_dump(),
        model_name="template-fallback",
        raw_response=None,
    )
    db.add(rubric)
    db.flush()
    rubric_service.lock_rubric(db, rubric.id, commit=False)
    return rubric


def generate_or_get_rubric(
    problem_id: int, snapshot: dict, *, retries: int, template_fallback: bool,
    stop_event: threading.Event, log,
) -> tuple[int, bool, str]:
    """Return (rubric_id, used_template_fallback, note)."""
    with SessionLocal() as db:
        problem = db.get(PracticeProblem, problem_id)
        if problem is None:
            raise FatalSetupError(f"题目 {problem_id} 不存在")
        source_hash = _source_hash(snapshot)
        existing = _reusable_rubric(db, problem_id, source_hash)
        if existing is not None:
            return existing.id, existing.model_name == "template-fallback", "reused"

    last_error: Exception | None = None
    attempts = max(1, retries + 1)
    for attempt in range(1, attempts + 1):
        if stop_event.is_set():
            raise FatalSetupError("批量任务已因全局错误停止")
        client = DeepSeekClient(get_settings(), metrics_sink=ai_metrics_sink())
        started = time.monotonic()
        try:
            with SessionLocal() as db:
                problem = db.get(PracticeProblem, problem_id)
                if problem is None:
                    raise FatalSetupError(f"题目 {problem_id} 不存在")
                rubric = rubric_service.generate_rubric(
                    db, client, kind="practice_problem", question_id=problem_id,
                    snapshot=snapshot,
                )
                db.commit()
                log({
                    "problem_id": problem_id,
                    "event": "rubric_generated",
                    "rubric_id": rubric.id,
                    "rubric_version": rubric.version,
                    "attempt": attempt,
                    "duration_ms": round((time.monotonic() - started) * 1000),
                    "message": f"#{problem_id} 评分标准已生成（rubric#{rubric.id}，第 {attempt} 次）",
                })
                return rubric.id, False, "ai"
        except AIServiceError as exc:
            last_error = exc
            if exc.code in FATAL_AI_CODES:
                stop_event.set()
                raise FatalSetupError(f"AI 认证失败（{exc.code}），批量任务已停止") from exc
            log({
                "problem_id": problem_id,
                "event": "rubric_retry",
                "attempt": attempt,
                "error_code": exc.code,
                "error": str(exc)[:500],
                "message": f"#{problem_id} AI 调用失败（{exc.code}），准备重试",
            })
        except rubric_service.RubricGenerationError as exc:
            last_error = exc
            log({
                "problem_id": problem_id,
                "event": "rubric_retry",
                "attempt": attempt,
                "error_code": "INVALID_RUBRIC",
                "error": str(exc)[:500],
                "message": f"#{problem_id} 评分标准格式不合规，准备重试",
            })
        except FatalSetupError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单题异常不能终止整个批次
            last_error = exc
            log({
                "problem_id": problem_id,
                "event": "rubric_retry",
                "attempt": attempt,
                "error_code": type(exc).__name__,
                "error": str(exc)[:500],
                "message": f"#{problem_id} 评分标准生成异常，准备重试",
            })
        finally:
            client.close()
        if attempt < attempts:
            time.sleep(min(60, 2 * attempt))

    if template_fallback:
        with SessionLocal() as db:
            problem = db.get(PracticeProblem, problem_id)
            if problem is None:
                raise FatalSetupError(f"题目 {problem_id} 不存在")
            rubric = _create_template_rubric(db, problem, snapshot)
            db.commit()
            log({
                "problem_id": problem_id,
                "event": "rubric_template_fallback",
                "rubric_id": rubric.id,
                "error": str(last_error)[:500] if last_error else None,
                "message": f"#{problem_id} AI 生成失败，已使用模板评分标准",
            })
            return rubric.id, True, "template"

    raise RuntimeError(
        f"题目 {problem_id} 评分标准生成失败: {last_error}"
    ) from last_error


def _build_payload(problem: PracticeProblem) -> dict:
    raw_cases = problem.hidden_tests or []
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError("题目没有 hidden_tests，无法生成 F/R 用例")
    if len(raw_cases) + 1 > MAX_CASES:
        raise ValueError(f"隐藏测试过多（{len(raw_cases)}），超过评分版本上限")

    def clean(case: dict) -> dict:
        if not isinstance(case, dict):
            raise ValueError("hidden_tests 中存在非对象用例")
        item = {
            "id": str(case["id"]),
            "input": case["input"],
            "expected": case["expected"],
        }
        if case.get("compare"):
            item["compare"] = case["compare"]
        return item

    f_cases = [clean(case) for case in raw_cases]
    r_case = dict(f_cases[-1])
    used_ids = {case["id"] for case in f_cases}
    base_r_id = f"R1_{r_case['id']}"
    r_case["id"] = base_r_id
    suffix = 1
    while r_case["id"] in used_ids:
        suffix += 1
        r_case["id"] = f"{base_r_id}_{suffix}"

    function_name = problem.function_name or "solve"
    if not function_name.isidentifier():
        raise ValueError(f"入口函数名不合法: {function_name!r}")
    return {
        "schema_version": 2,
        "entry_function": function_name,
        "execution_model": "isolated_case_v2",
        "binary_cases": [],
        "groups": [
            {
                "id": "F1",
                "name": "功能与主流程",
                "dimension": "F",
                "max_score": F_TOTAL,
                "cases": f_cases,
            },
            {
                "id": "R1",
                "name": "边界与稳定性",
                "dimension": "R",
                "max_score": R_TOTAL,
                "cases": [r_case],
            },
        ],
    }


def activate_problem(
    problem_id: int, rubric_id: int, *, actor_id: int, used_template: bool,
    log,
) -> tuple[int, int]:
    with SessionLocal() as db:
        problem = db.get(PracticeProblem, problem_id)
        if problem is None:
            raise RuntimeError(f"题目 {problem_id} 不存在")
        rubric = db.get(QuestionRubric, rubric_id)
        if rubric is None or rubric.practice_problem_id != problem_id:
            raise RuntimeError("评分标准不存在或不属于该题目")
        if rubric.status == "draft":
            rubric_service.lock_rubric(db, rubric.id, commit=False)
        elif rubric.status != "locked":
            raise RuntimeError(f"评分标准状态不可用: {rubric.status}")

        payload = _build_payload(problem)
        version = versions.create_draft(
            db,
            question_kind="practice_problem",
            question_id=problem_id,
            payload=payload,
            entry_function=problem.function_name or "solve",
            context_snapshot={"title": problem.title, "source": "bulk_ai_setup"},
            rubric_id=rubric.id,
            source_kind="manual" if used_template else "ai_draft",
            grading_mode_snapshot="active",
            actor_id=actor_id,
            commit=False,
        )
        versions.confirm_version(
            db, version, actor_id=actor_id, confirm_isolated_case_v2=True, commit=False,
        )
        versions.activate_version(db, version, actor_id=actor_id, commit=False)
        versions.set_question_current_version(
            db, question_kind="practice_problem", question_id=problem_id,
            version_id=version.id,
        )
        problem.grading_mode = "ai"

        now = datetime.now(timezone.utc)
        job = db.scalar(
            select(AiGradingSetupJob)
            .where(
                AiGradingSetupJob.question_kind == "practice_problem",
                AiGradingSetupJob.question_id == problem_id,
                AiGradingSetupJob.stage == "draft_ready",
            )
            .order_by(AiGradingSetupJob.id.desc())
            .limit(1)
        )
        if job is not None:
            if job.draft_rubric_id == rubric.id:
                job.stage = "enabled"
                job.progress = 100
                job.active_key = None
                job.lease_token = None
                job.lease_until = None
                job.error_code = None
                job.error_message = None
                job.finished_at = now
            else:
                job.stage = "failed"
                job.active_key = None
                job.lease_token = None
                job.lease_until = None
                job.error_code = "SUPERSEDED_BY_BULK_SETUP"
                job.error_message = "已由批量 AI 配置生成新的评分版本，无需再启用此草稿"
                job.finished_at = now

        db.add(AuditEvent(
            actor_id=actor_id,
            action="practice.ai_bulk_configure",
            target_type="practice_problem",
            target_id=str(problem_id),
            reason="批量配置题库 AI 判题",
            changes={
                "rubric_id": rubric.id,
                "version_id": version.id,
                "version": version.version,
                "rubric_source": "template" if used_template else "ai",
            },
        ))
        db.commit()
        log({
            "problem_id": problem_id,
            "event": "configured",
            "rubric_id": rubric.id,
            "version_id": version.id,
            "version": version.version,
            "rubric_source": "template" if used_template else "ai",
            "message": (
                f"#{problem_id} 已启用 AI 评分版本 v{version.version}"
                f"（rubric#{rubric.id}，{'模板' if used_template else 'AI'}）"
            ),
        })
        return rubric.id, version.id


def process_problem(
    problem_id: int, *, actor_id: int, retries: int, template_fallback: bool,
    force: bool, stop_event: threading.Event, log,
) -> str:
    started = time.monotonic()
    if stop_event.is_set():
        return "stopped"
    with SessionLocal() as db:
        problem = db.get(PracticeProblem, problem_id)
        if problem is None:
            log({"problem_id": problem_id, "event": "failed", "error": "题目不存在",
                 "message": f"#{problem_id} 跳过：题目不存在"})
            return "failed"
        if problem.status != "published":
            log({"problem_id": problem_id, "event": "skipped", "reason": "not_published",
                 "message": f"#{problem_id} 跳过：未发布"})
            return "skipped"
        active = practice_service.latest_version_for_mode(db, problem_id=problem_id, mode="ai")
        if active is not None and active.status == "active" and versions.rubric_binding_ok(db, active):
            if not force:
                log({"problem_id": problem_id, "event": "skipped", "reason": "already_active",
                     "version_id": active.id,
                     "message": f"#{problem_id} 跳过：AI 版本 v{active.version} 已启用"})
                return "skipped"
        snapshot = _snapshot(problem)

    rubric_id = None
    used_template = False
    try:
        rubric_id, used_template, note = generate_or_get_rubric(
            problem_id, snapshot, retries=retries, template_fallback=template_fallback,
            stop_event=stop_event, log=log,
        )
        _rubric_id, version_id = activate_problem(
            problem_id, rubric_id, actor_id=actor_id, used_template=used_template, log=log,
        )
        log({
            "problem_id": problem_id,
            "event": "done",
            "rubric_id": rubric_id,
            "version_id": version_id,
            "rubric_note": note,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "message": f"#{problem_id} 完成（{note}，用时 {time.monotonic() - started:.1f}s）",
        })
        return "configured"
    except FatalSetupError:
        raise
    except Exception as exc:  # noqa: BLE001 - 记录失败并继续其他题目
        log({
            "problem_id": problem_id,
            "event": "failed",
            "rubric_id": rubric_id,
            "error": f"{type(exc).__name__}: {exc}"[:1000],
            "trace": traceback.format_exc()[-2000:],
            "duration_ms": round((time.monotonic() - started) * 1000),
            "message": f"#{problem_id} 失败：{type(exc).__name__}: {exc}"[:500],
        })
        return "failed"


def select_problems(ids: list[int] | None, limit: int | None) -> list[int]:
    with SessionLocal() as db:
        stmt = (
            select(PracticeProblem.id)
            .where(PracticeProblem.status == "published")
            .order_by(PracticeProblem.id)
        )
        if ids:
            stmt = stmt.where(PracticeProblem.id.in_(ids))
        if limit:
            stmt = stmt.limit(limit)
        return [int(row) for row in db.scalars(stmt).all()]


def admin_user_id() -> int:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.role == "admin").order_by(User.id).limit(1))
        if user is None:
            raise FatalSetupError("没有找到 admin 用户，无法写入审计与评分版本")
        return int(user.id)


def switch_global_ai(actor_id: int) -> None:
    with SessionLocal() as db:
        admin = db.get(User, actor_id)
        report = practice_service.ai_preflight(db)
        if not report["ready"]:
            pending = report["problems"]
            print(f"\n预检未通过：仍有 {len(pending)} 道题未就绪", flush=True)
            for item in pending[:20]:
                print(f"  #{item['id']} {item['title']} 缺少 {item['missing']}", flush=True)
            if len(pending) > 20:
                print(f"  ... 其余 {len(pending) - 20} 道略", flush=True)
            raise SystemExit(2)
        row = practice_service.settings_row(db)
        if row.grading_mode == "ai":
            print("\n全局判题方式已经是 AI 综合判题，无需切换", flush=True)
            return
        practice_service.update_settings(db, actor=admin, values={"grading_mode": "ai"})
        db.add(AuditEvent(
            actor_id=admin.id,
            action="practice.settings_updated",
            target_type="practice_settings",
            target_id="1",
            reason="批量配置题库 AI 判题后切换全局模式",
            changes={"grading_mode": "ai", "source": "bulk_ai_setup"},
        ))
        db.commit()
        report_after = practice_service.ai_preflight(db)
        print(
            f"\n全局判题方式已切换为 AI 综合判题；预检 ready={report_after['ready']}",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="批量配置练习题库 AI 判题")
    parser.add_argument("--ids", help="仅处理指定题目 ID，逗号分隔")
    parser.add_argument("--limit", type=int, default=None, help="最多处理多少道题")
    parser.add_argument("--concurrency", type=int, default=3, help="AI 生成并发数（默认 3）")
    parser.add_argument("--retries", type=int, default=2, help="单题 AI 生成失败后的重试次数")
    parser.add_argument("--template-fallback", action="store_true",
                        help="AI 多次失败后用模板评分标准补齐（默认关闭）")
    parser.add_argument("--force", action="store_true", help="即使已有 active AI 版本也重建")
    parser.add_argument("--enable-global", action="store_true",
                        help="全部就绪后自动切换全局判题方式为 AI")
    parser.add_argument("--dry-run", action="store_true", help="只列出要处理的题目")
    parser.add_argument("--log-file", default=None, help="JSONL 进度日志路径")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.ai_ready:
        print("AI 服务未就绪（DAI_AI_ENABLED / DAI_AI_API_KEY），无法生成评分标准", file=sys.stderr)
        return 2

    ids = None
    if args.ids:
        ids = [int(part.strip()) for part in args.ids.split(",") if part.strip()]
    problem_ids = select_problems(ids, args.limit)
    if not problem_ids:
        print("没有匹配的已发布练习题", file=sys.stderr)
        return 2

    print(f"AI 模型: {settings.ai_model}", flush=True)
    print(f"待处理题目: {len(problem_ids)} 道", flush=True)
    if args.dry_run:
        with SessionLocal() as db:
            for pid in problem_ids:
                problem = db.get(PracticeProblem, pid)
                active = practice_service.latest_version_for_mode(db, problem_id=pid, mode="ai")
                state = "已配置" if (
                    active is not None and active.status == "active"
                    and versions.rubric_binding_ok(db, active)
                ) else "待配置"
                print(f"  #{pid} {problem.title} -> {state}", flush=True)
        return 0

    actor_id = admin_user_id()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = Path(args.log_file) if args.log_file else (
        ROOT / ".runtime" / f"practice-ai-setup-{stamp}.jsonl"
    )
    progress = Progress(log_path, len(problem_ids))
    print(f"进度日志: {log_path}", flush=True)

    stop_event = threading.Event()
    counts = {"configured": 0, "skipped": 0, "failed": 0, "stopped": 0}
    fatal: FatalSetupError | None = None
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
            futures = {
                pool.submit(
                    process_problem, pid,
                    actor_id=actor_id, retries=args.retries,
                    template_fallback=args.template_fallback, force=args.force,
                    stop_event=stop_event, log=progress.emit,
                ): pid for pid in problem_ids
            }
            for future in as_completed(futures):
                pid = futures[future]
                try:
                    status = future.result()
                    counts[status] = counts.get(status, 0) + 1
                except FatalSetupError as exc:
                    fatal = exc
                    stop_event.set()
                    print(f"\n致命错误，停止提交新任务: {exc}", file=sys.stderr, flush=True)
                except Exception as exc:  # noqa: BLE001
                    counts["failed"] += 1
                    print(f"\n#{pid} 任务异常: {exc}", file=sys.stderr, flush=True)
    finally:
        progress.close()

    print("\n汇总:", flush=True)
    print(f"  已配置: {counts['configured']}", flush=True)
    print(f"  已跳过: {counts['skipped']}", flush=True)
    print(f"  失败:   {counts['failed']}", flush=True)
    print(f"  停止:   {counts['stopped']}", flush=True)

    if fatal is not None:
        return 3
    if counts["failed"]:
        print("存在失败题目；修复后可重跑同一命令（已成功的会自动跳过）", file=sys.stderr)
        return 1

    if args.enable_global:
        switch_global_ai(actor_id)
    else:
        with SessionLocal() as db:
            report = practice_service.ai_preflight(db)
            print(f"\nAI 预检 ready={report['ready']}，未就绪 {len(report['problems'])} 道", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
