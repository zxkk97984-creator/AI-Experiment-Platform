#!/usr/bin/env python3
"""Long-running stability analysis across load/idle rounds (plan 05.5).

Collects resource snapshots per round (or reads `--snapshots` JSON) covering
process memory/threads/connections/subprocesses, Redis keys, containers,
temp volumes, logs, metric-table rows and disk usage.  Compares idle baselines
across rounds, reports unbounded growth (>threshold) and whether resources
return toward baseline after each idle period.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

DEFAULT_FIELDS = (
    "api_memory_mb", "worker_memory_mb", "connections", "threads", "subprocesses",
    "redis_keys", "containers", "volumes", "log_bytes", "metric_rows", "disk_used_mb",
)
GROWTH_TOLERANCE = {
    "api_memory_mb": 0.10, "worker_memory_mb": 0.10, "connections": 0.10,
    "threads": 0.10, "subprocesses": 0.0, "redis_keys": 0.15,
    "containers": 0.0, "volumes": 0.0, "log_bytes": 0.50, "metric_rows": 0.50,
    "disk_used_mb": 0.10,
}


def analyze_rounds(snapshots: list[dict], *, loaded_each: bool = True) -> dict:
    """Analyze sequence of snapshots: [{round, phase: 'load'|'idle', metrics: {...}}]."""
    rounds: dict[int, dict] = {}
    for item in snapshots:
        round_no = int(item.get("round", len(rounds) + 1))
        phase = item.get("phase") or "idle"
        rounds.setdefault(round_no, {})[phase] = item
    idle_baselines = []
    loaded_peaks = []
    growth = []
    for round_no in sorted(rounds):
        entry = rounds[round_no]
        idle = (entry.get("idle") or {}).get("metrics") or {}
        load = (entry.get("load") or {}).get("metrics") or {}
        if idle:
            idle_baselines.append((round_no, idle))
        if load:
            loaded_peaks.append((round_no, load))
    if len(idle_baselines) >= 2:
        first = idle_baselines[0][1]
        for round_no, metrics in idle_baselines[1:]:
            for field in DEFAULT_FIELDS:
                if first.get(field) is None or metrics.get(field) is None:
                    continue
                base, current = float(first[field]), float(metrics[field])
                if base == 0:
                    grown = current > 0
                    ratio = None
                else:
                    ratio = (current - base) / base
                    grown = ratio > GROWTH_TOLERANCE.get(field, 0.1)
                if grown:
                    growth.append({
                        "field": field, "first_idle": base, "round": round_no,
                        "value": current, "growth_ratio": round(ratio, 4) if ratio is not None else None,
                    })
    recoveries = []
    for round_no in sorted(rounds):
        entry = rounds[round_no]
        idle = (entry.get("idle") or {}).get("metrics") or {}
        load = (entry.get("load") or {}).get("metrics") or {}
        if not idle or not load:
            continue
        for field in ("containers", "volumes", "subprocesses", "threads", "connections"):
            if field not in idle or field not in load:
                continue
            if float(idle[field]) > float(load[field]):
                recoveries.append({"round": round_no, "field": field,
                                   "idle": idle[field], "load": load[field],
                                   "detail": "空闲后高于负载峰值，疑似未回收"})
    return {
        "ok": not growth and not recoveries,
        "rounds_analyzed": len(rounds),
        "idle_baselines": len(idle_baselines),
        "unbounded_growth": growth,
        "unrecovered_resources": recoveries,
        "metrics_checked": list(DEFAULT_FIELDS),
    }


def snapshot_resources(monitoring_client=None) -> dict:
    """Collect best-effort local OS metrics for a live round snapshot."""
    try:
        import psutil  # type: ignore
    except Exception:
        psutil = None
    metrics: dict[str, Any] = {}
    if psutil is not None:
        metrics["api_memory_mb"] = round(psutil.Process().memory_info().rss / 1024 / 1024, 1)
        metrics["threads"] = psutil.Process().num_threads()
        metrics["subprocesses"] = len(psutil.Process().children(recursive=True))
    if monitoring_client is not None:
        try:
            overview = monitoring_client()
            services = overview.get("services") or []
            mysql = next((s for s in services if s.get("key") == "mysql"), {})
            pool = (mysql.get("details") or {}).get("checked_out")
            if pool is not None:
                metrics["connections"] = pool
            infra = overview.get("infra") or []
            host = next((i for i in infra if i.get("source") == "host"), {})
            if host.get("disk_free_bytes") is not None:
                metrics["disk_free_mb"] = round(host["disk_free_bytes"] / 1024 / 1024, 1)
            queues = overview.get("queues") or {}
            metrics["redis_keys"] = queues.get("total_pending")
        except Exception:
            pass
    return metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshots", type=Path, required=True,
                        help="JSON 列表：[{round, phase, metrics}]")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    snaps = json.loads(args.snapshots.read_text(encoding="utf-8"))
    report = analyze_rounds(snaps)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
