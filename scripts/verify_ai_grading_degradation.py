#!/usr/bin/env python3
"""AI grading & manual takeover acceptance evaluator (plan 07.5).

Uses the same sample batch across disabled, partially-enabled, normal,
unknown-cost, retry, manual-score, pricing-change and recovery paths.  The
evaluator checks actual attempt counts, ledger rows, provider receipts,
review states and final scores, ensures closed modules perform zero outbound
calls, and that platform failures are never booked as wrong student answers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def evaluate_observation(observation: dict) -> dict:
    checks: list[dict] = []
    errors: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    def section(name: str) -> dict:
        value = observation.get(name)
        return value if isinstance(value, dict) else {}

    samples = observation.get("samples") or []
    check("same_sample_batch", len(samples) >= 1 and len({str(s.get("sample_id")) for s in samples}) == len(samples),
          f"samples={len(samples)}")

    disabled = section("disabled")
    check("disabled_zero_outbound", disabled.get("outbound_attempts") == 0,
          f"outbound={disabled.get('outbound_attempts')}")
    check("disabled_modules_reported",
          isinstance(disabled.get("affected_modules"), list) and len(disabled.get("affected_modules")) > 0
          and all(m.get("configured_ready") is False or m.get("enabled") is False
                  for m in (disabled.get("status_modules") or {}).values()) if disabled.get("status_modules") else True,
          str(disabled.get("affected_modules"))[:120])

    partial = section("partial")
    check("partial_enabled_module_calls_allowed",
          int(partial.get("enabled_module_attempts") or 0) > 0,
          f"attempts={partial.get('enabled_module_attempts')}")
    check("partial_disabled_module_zero_outbound",
          partial.get("blocked_module_attempts") == 0 and partial.get("policy_events", 0) >= 1,
          f"blocked={partial.get('blocked_module_attempts')} events={partial.get('policy_events')}")

    normal = section("normal")
    attempts = int(normal.get("actual_attempts") or 0)
    check("normal_ledger_matches_actual_attempts",
          attempts > 0 and normal.get("ledger_rows") == attempts,
          f"attempts={attempts} ledger={normal.get('ledger_rows')}")
    check("normal_provider_receipts_match",
          int(normal.get("provider_receipts") or 0) == attempts,
          f"receipts={normal.get('provider_receipts')} attempts={attempts}")
    check("normal_scores_recorded",
          bool(normal.get("final_scores")) and all(v is not None for v in (normal.get("final_scores") or {}).values()),
          str(normal.get("final_scores"))[:120])

    unknown = section("unknown_cost")
    check("unknown_cost_tracked", int(unknown.get("billed_unknown_rows") or 0) >= 1
          and int(unknown.get("pending_review_items") or 0) >= 1,
          f"unknown={unknown.get('billed_unknown_rows')} pending={unknown.get('pending_review_items')}")

    retry = section("retry")
    retry_attempts = retry.get("attempts") or []
    check("retry_attempts_distinct_and_counted",
          len(retry_attempts) >= 2 and len(set(retry_attempts)) == len(retry_attempts)
          and int(retry.get("ledger_attempt_count") or 0) == len(retry_attempts),
          f"attempts={retry_attempts} ledger={retry.get('ledger_attempt_count')}")
    check("retry_single_effective_result", retry.get("single_final_effect") is True, str(retry)[:120])

    manual = section("manual_override")
    check("manual_final_score_preserved",
          manual.get("score_before") is not None and manual.get("score_after") == manual.get("score_before")
          and manual.get("ai_late_result_rejected") is True,
          f"{manual.get('score_before')} -> {manual.get('score_after')} late_rejected={manual.get('ai_late_result_rejected')}")

    pricing = section("pricing_change")
    check("pricing_version_preserved_on_change",
          bool(pricing.get("version_before")) and bool(pricing.get("version_after"))
          and pricing.get("version_before") != pricing.get("version_after")
          and pricing.get("old_version_preserved") is True and pricing.get("new_version_used") is True,
          str(pricing)[:140])

    recovery = section("recovery")
    check("service_recovery_reconciled",
          recovery.get("service_restored") is True
          and recovery.get("pending_resolved_or_review") is True
          and int(recovery.get("duplicate_charges") or 0) == 0,
          str(recovery)[:140])

    bills = section("bills")
    check("simulated_bill_reconciliation",
          bills.get("simulated_matched") is True,
          f"simulated_matched={bills.get('simulated_matched')}")

    final = section("final")
    check("student_teacher_final_consistent",
          final.get("student_score") is not None
          and final.get("student_score") == final.get("teacher_score"),
          f"student={final.get('student_score')} teacher={final.get('teacher_score')}")
    check("platform_failure_not_student_wrong",
          final.get("platform_failure_not_counted_as_wrong") is True,
          str(final.get("platform_failure_not_counted_as_wrong")))
    check("adopted_results_match_ledger",
          final.get("adopted_results_match_ledger") is True,
          str(final.get("adopted_results_match_ledger")))
    return {"ok": not errors, "checks": checks, "errors": errors,
            "sample_count": len(samples)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observation", type=Path, default=None)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.plan:
        print(json.dumps({
            "ok": True,
            "steps": [
                "准备同一批样本：正常样本、触发超时/限流/无效输出的样本、存在人工最终分的样本",
                "关闭 AI：模拟传输层断言零外呼，状态接口按模块列出受影响功能",
                "部分启用：仅允许模块外呼成功，未允许模块被拦截并记录策略事件",
                "正常调用与重试：台账按（逻辑调用，尝试号）记录，重复回放不重复计费",
                "异常路径：超时/额度不足/无效输出进入复核或受控重试，不把平台故障记作答错",
                "人工接管：教师最终分不被迟到 AI 结果覆盖；恢复后核对修订号、调用状态与最终成绩",
                "计价变更与账单：旧版本保留原值，模拟账单核对差异保留调整记录",
            ],
            "observation_schema": "见 evaluate_observation 各字段（disabled/partial/normal/unknown_cost/retry/manual_override/pricing_change/recovery/bills/final）",
        }, ensure_ascii=False, indent=2))
        return 0
    try:
        if not args.observation:
            raise SystemExit("需要 --observation 观测 JSON 或 --plan")
        report = evaluate_observation(json.loads(args.observation.read_text(encoding="utf-8")))
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
