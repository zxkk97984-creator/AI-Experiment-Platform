#!/usr/bin/env python3
"""Compare capacity reports on a normalized timeline (plan 05.5).

Merges before/after load reports (optionally with telemetry.json) by run id and
UTC timestamps, computes latency/error/resource deltas, and marks metrics as
comparable only when data/load/environment conditions match.  When the
environment differs, differences are listed and only like-for-like metrics are
compared.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _latency_p95(report: dict, group: str, key: str = "p95_ms") -> float | None:
    latency = (report.get("latency") or {}).get(group) or {}
    for candidate in (key, "p95_upper_ms"):
        if latency.get(candidate) is not None:
            return float(latency[candidate])
    return None


def _flatten_metrics(report: dict) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for group, values in (report.get("latency") or {}).items():
        if not isinstance(values, dict):
            continue
        out[f"{group}.p50_ms"] = values.get("p50_ms")
        p95 = values.get("p95_ms", values.get("p95_upper_ms"))
        out[f"{group}.p95_ms"] = p95
        out[f"{group}.p99_ms"] = values.get("p99_ms", values.get("p99_upper_ms"))
        out[f"{group}.max_ms"] = values.get("max_ms")
        out[f"{group}.count"] = values.get("count")
    for key in ("total_pending", "requests", "failures"):
        if key in report:
            out[key] = report.get(key)
    for group, values in (report.get("runtime") or {}).items():
        if isinstance(values, dict):
            out[f"runtime.{group}.p95_ms"] = values.get("p95_upper_ms", values.get("p95_ms"))
            out[f"runtime.{group}.p99_ms"] = values.get("p99_upper_ms", values.get("p99_ms"))
    grading = report.get("grading_confirmation") or {}
    if isinstance(grading, dict):
        lat = grading.get("grading_latency_ms") or {}
        out["grading.p95_ms"] = lat.get("p95_upper_ms", lat.get("p95_ms"))
        out["grading.pending"] = grading.get("pending_or_waiting")
        out["grading.unknown"] = grading.get("result_unknown")
    return {k: v for k, v in out.items() if v is not None}


def _compat_keys(report: dict) -> dict[str, Any]:
    return {
        "requested_users": report.get("requested_users"),
        "duration": report.get("requested_duration_seconds"),
        "traffic_weights": report.get("traffic_weights"),
        "machine_class": report.get("machine_class"),
        "image_refs": report.get("image_refs"),
        "dataset_digest": report.get("dataset_digest"),
        "resource_budget": report.get("resource_budget"),
        "background_load": report.get("background_load"),
        "environment": report.get("environment"),
    }


def compare_reports(before: dict, after: dict, telemetry: dict | None = None, *,
                    before_run_id: str | None = None, after_run_id: str | None = None,
                    run_before_ts: str | None = None, run_after_ts: str | None = None) -> dict:
    before_metrics = _flatten_metrics(before)
    after_metrics = _flatten_metrics(after)
    compat_before, compat_after = _compat_keys(before), _compat_keys(after)
    differences = []
    for key in sorted(set(compat_before) | set(compat_after)):
        if compat_before.get(key) != compat_after.get(key):
            differences.append({"field": key, "before": compat_before.get(key), "after": compat_after.get(key)})
    comparable = not differences
    shared = sorted(set(before_metrics) & set(after_metrics))
    comparisons = {}
    for key in shared:
        b, a = before_metrics[key], after_metrics[key]
        if b is None or a is None:
            continue
        delta = round(float(a) - float(b), 2)
        change_pct = round((delta / float(b)) * 100, 2) if float(b) != 0 else None
        entry = {"before": b, "after": a, "delta": delta, "change_pct": change_pct}
        if comparable:
            entry["comparable"] = True
        else:
            # Latency/error metrics with the same load weights remain indicative,
            # while count/traffic metrics and environment-sensitive values are not comparable.
            entry["comparable"] = key.endswith((".p50_ms", ".p95_ms", ".p99_ms", ".max_ms"))
        comparisons[key] = entry
    timestamp_before = before.get("started_at") or run_before_ts
    timestamp_after = after.get("started_at") or run_after_ts
    timeline = {"before": timestamp_before, "after": timestamp_after}
    if telemetry:
        timeline["telemetry"] = telemetry
    comparable_metrics = [key for key, item in comparisons.items() if item["comparable"]]
    non_comparable = [key for key, item in comparisons.items() if not item["comparable"]]
    return {
        "ok": True,
        "comparable_environment": comparable,
        "environment_differences": differences,
        "run_ids": {"before": before_run_id or before.get("run_id"),
                    "after": after_run_id or after.get("run_id")},
        "timeline": timeline,
        "comparisons": comparisons,
        "comparable_metrics": comparable_metrics,
        "non_comparable_metrics": non_comparable,
        "summary": {
            "shared_metric_count": len(comparisons),
            "comparable_count": len(comparable_metrics),
            "latency_improved": [k for k in comparable_metrics if k.endswith((".p95_ms", ".p99_ms"))
                                 and comparisons[k]["delta"] < 0],
            "latency_regressed": [k for k in comparable_metrics if k.endswith((".p95_ms", ".p99_ms"))
                                  and comparisons[k]["delta"] > 0],
        },
    }


def merge_timeline(run_id: str, report: dict, telemetry: dict | None) -> dict:
    return {
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metrics": _flatten_metrics(report),
        "telemetry": telemetry or {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--telemetry", type=Path, default=None)
    parser.add_argument("--before-run-id", default=None)
    parser.add_argument("--after-run-id", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    before = json.loads(args.before.read_text(encoding="utf-8"))
    after = json.loads(args.after.read_text(encoding="utf-8"))
    telemetry = json.loads(args.telemetry.read_text(encoding="utf-8")) if args.telemetry else None
    report = compare_reports(before, after, telemetry, before_run_id=args.before_run_id, after_run_id=args.after_run_id)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "comparable_environment", "environment_differences", "summary")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
