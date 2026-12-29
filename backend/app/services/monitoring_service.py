"""Operations monitoring service (plan 01).

Collects request metrics into minute/hour history buckets, samples host and
data-layer infrastructure, evaluates unified service status (liveness /
dependency readiness / task executability), builds queue views and lab
resource attribution.  All monitoring writes are isolated from business
transactions: failures are counted and surfaced as visible gaps.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import (
    AdminBatch, CodeGrade, EnvironmentBuildJob, Exam, ExamAnswer, ExamSubmission,
    JudgeQuestion, KernelExecution, LabRun, LabResourceLease, OpsAlertEvent,
    OpsBackupHeartbeat, OpsInfraSample, OpsMaintenanceControl, OpsMetricBatch,
    OpsMetricBucket, PracticeSubmission, Submission, Assignment,
)
from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun
from app.services import op_metrics
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now
from app.services.worker_heartbeat import (
    WORKER_ROLES, latest_worker_heartbeats, heartbeat_ttl_seconds,
    stale_after_seconds,
)

logger = logging.getLogger("dai.monitoring")

INFRA_SOURCES = ("host", "container", "mysql", "redis", "collector")
STATE_OK = "ok"
STATE_DEGRADED = "degraded"
STATE_UNAVAILABLE = "unavailable"
STATE_DISABLED = "disabled"
STATE_UNKNOWN = "unknown"
STATE_READY = "ready"
STATE_EXECUTABLE = "executable"

_DOCKER_CACHE: dict = {"at": 0.0, "result": None}
_DOCKER_CACHE_TTL = 5.0

_COLLECTOR_LOCK = threading.Lock()
_COLLECTOR = {
    "last_flush_at": None,
    "last_flush_ok_at": None,
    "last_flush_error": None,
    "flush_failures": 0,
    "dropped_rows": 0,
    "last_infra_at": None,
    "last_infra_ok_at": None,
    "last_infra_error": None,
}
_BATCH_LOCK = threading.Lock()
_BATCH_SEQ = 0
_LAST_HOST_SAMPLE: dict = {}
_LAST_REDIS_SAMPLE: dict = {}


def _naive_utc(value: datetime | None = None) -> datetime | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.replace(tzinfo=None) if normalized is not None else None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.isoformat() if normalized else None


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return as_utc(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


def collector_status() -> dict:
    with _COLLECTOR_LOCK:
        return dict(_COLLECTOR)


def _note_collector(**updates) -> None:
    with _COLLECTOR_LOCK:
        for key, value in updates.items():
            if key in ("flush_failures", "dropped_rows"):
                _COLLECTOR[key] = int(_COLLECTOR.get(key) or 0) + int(value)
            else:
                _COLLECTOR[key] = value


def reset_monitoring_runtime() -> None:
    with _COLLECTOR_LOCK:
        for key in _COLLECTOR:
            _COLLECTOR[key] = 0 if key in ("flush_failures", "dropped_rows") else None
    global _BATCH_SEQ
    with _BATCH_LOCK:
        _BATCH_SEQ = 0
    _LAST_HOST_SAMPLE.clear()
    _LAST_REDIS_SAMPLE.clear()


def _next_batch_seq() -> int:
    global _BATCH_SEQ
    with _BATCH_LOCK:
        _BATCH_SEQ += 1
        return _BATCH_SEQ


def _session_factory(session_factory=None):
    if session_factory is not None:
        return session_factory
    from app.database import SessionLocal

    return SessionLocal


# ── 01.2 指标落库与查询 ───────────────────────────────────────────────────


def _empty_bucket_values() -> dict:
    return {
        "requests": 0, "client_errors": 0, "server_errors": 0,
        "business_failed_requests": 0, "item_count": 0, "failed_item_count": 0,
        "latency_ms_sum": 0, "histogram": [0] * op_metrics.HISTOGRAM_BUCKET_COUNT,
    }


def _accumulate_values(target: dict, values: dict, histogram: list | None = None) -> None:
    for field in ("requests", "client_errors", "server_errors", "business_failed_requests",
                  "item_count", "failed_item_count", "latency_ms_sum"):
        target[field] = int(target.get(field) or 0) + int(values.get(field) or 0)
    merged = [int(x or 0) for x in target.get("histogram") or []]
    if len(merged) < op_metrics.HISTOGRAM_BUCKET_COUNT:
        merged.extend([0] * (op_metrics.HISTOGRAM_BUCKET_COUNT - len(merged)))
    op_metrics.merge_histograms(merged, histogram if histogram is not None else values.get("histogram"))
    target["histogram"] = merged[:op_metrics.HISTOGRAM_BUCKET_COUNT]


def _add_bucket_values(row: OpsMetricBucket, values: dict, histogram: list | None = None) -> None:
    row.requests = int(row.requests or 0) + int(values.get("requests") or 0)
    row.client_errors = int(row.client_errors or 0) + int(values.get("client_errors") or 0)
    row.server_errors = int(row.server_errors or 0) + int(values.get("server_errors") or 0)
    row.business_failed_requests = int(row.business_failed_requests or 0) + int(values.get("business_failed_requests") or 0)
    row.item_count = int(row.item_count or 0) + int(values.get("item_count") or 0)
    row.failed_item_count = int(row.failed_item_count or 0) + int(values.get("failed_item_count") or 0)
    row.latency_ms_sum = int(row.latency_ms_sum or 0) + int(values.get("latency_ms_sum") or 0)
    merged = [int(x or 0) for x in (row.histogram or [])]
    if len(merged) < op_metrics.HISTOGRAM_BUCKET_COUNT:
        merged.extend([0] * (op_metrics.HISTOGRAM_BUCKET_COUNT - len(merged)))
    op_metrics.merge_histograms(merged, histogram if histogram is not None else values.get("histogram"))
    row.histogram = merged[:op_metrics.HISTOGRAM_BUCKET_COUNT]


def _merge_bucket(
    db: Session, *, instance_id: str, window_start: datetime, granularity: str,
    version: str, endpoint_group: str, values: dict,
) -> OpsMetricBucket:
    conditions = (
        OpsMetricBucket.instance_id == instance_id,
        OpsMetricBucket.window_start == window_start,
        OpsMetricBucket.granularity == granularity,
        OpsMetricBucket.version == version,
        OpsMetricBucket.endpoint_group == endpoint_group,
    )
    row = db.scalar(select(OpsMetricBucket).where(*conditions).with_for_update())
    if row is None:
        row = OpsMetricBucket(
            instance_id=instance_id, window_start=window_start, granularity=granularity,
            version=version, endpoint_group=endpoint_group, **_empty_bucket_values(),
        )
        db.add(row)
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            row = db.scalar(select(OpsMetricBucket).where(*conditions))
            if row is None:
                raise
    _add_bucket_values(row, values)
    db.flush()
    return row


def _recompute_hour(
    db: Session, *, instance_id: str, hour_start: datetime, version: str, endpoint_group: str,
) -> None:
    hour_end = hour_start + timedelta(hours=1)
    minutes = db.scalars(
        select(OpsMetricBucket).where(
            OpsMetricBucket.instance_id == instance_id,
            OpsMetricBucket.granularity == "minute",
            OpsMetricBucket.version == version,
            OpsMetricBucket.endpoint_group == endpoint_group,
            OpsMetricBucket.window_start >= hour_start,
            OpsMetricBucket.window_start < hour_end,
        )
    ).all()
    conditions = (
        OpsMetricBucket.instance_id == instance_id,
        OpsMetricBucket.window_start == hour_start,
        OpsMetricBucket.granularity == "hour",
        OpsMetricBucket.version == version,
        OpsMetricBucket.endpoint_group == endpoint_group,
    )
    hour_row = db.scalar(select(OpsMetricBucket).where(*conditions).with_for_update())
    if not minutes:
        if hour_row is not None:
            db.delete(hour_row)
        return
    if hour_row is None:
        hour_row = OpsMetricBucket(
            instance_id=instance_id, window_start=hour_start, granularity="hour",
            version=version, endpoint_group=endpoint_group, **_empty_bucket_values(),
        )
        db.add(hour_row)
    else:
        for key, value in _empty_bucket_values().items():
            setattr(hour_row, key, value)
    for minute in minutes:
        _add_bucket_values(hour_row, {
            "requests": minute.requests, "client_errors": minute.client_errors,
            "server_errors": minute.server_errors,
            "business_failed_requests": minute.business_failed_requests,
            "item_count": minute.item_count, "failed_item_count": minute.failed_item_count,
            "latency_ms_sum": minute.latency_ms_sum,
        }, minute.histogram)
    db.flush()


def flush_metrics_to_db(session_factory=None, settings=None, *, now: datetime | None = None) -> dict:
    """Persist the current process' metric buffer as one idempotent batch."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if not getattr(settings, "monitoring_enabled", True):
        return {"skipped": True, "reason": "monitoring_disabled"}
    payload = op_metrics.take_detail_payload()
    if not payload["rows"] and not payload["business"]:
        return {"rows": 0, "business": 0, "batch_seq": None}
    identity = get_instance_identity(settings)
    batch_seq = _next_batch_seq()
    ts = _naive_utc(now or utc_now())
    row_count = len(payload["rows"]) + len(payload["business"])
    _note_collector(last_flush_at=_iso(ts))
    factory = _session_factory(session_factory)
    try:
        with factory() as db:
            batch = OpsMetricBatch(
                instance_id=identity.instance_id, boot_id=identity.boot_id,
                batch_seq=batch_seq, payload=payload, row_count=row_count,
                state="pending", received_at=ts,
            )
            db.add(batch)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                return {"duplicate": True, "batch_seq": batch_seq}
            affected_hours: set[tuple[datetime, str, str]] = set()
            combined: dict[tuple[datetime, str, str], dict] = {}
            for item in payload["rows"] + payload["business"]:
                window = _parse_iso(item.get("window_start"))
                if window is None:
                    continue
                minute = window.replace(second=0, microsecond=0)
                key = (minute, str(item.get("version") or "unknown")[:64],
                       op_metrics.normalize_endpoint_group(item.get("endpoint_group")))
                entry = combined.setdefault(key, _empty_bucket_values())
                for field in ("requests", "client_errors", "server_errors",
                              "business_failed_requests", "item_count",
                              "failed_item_count", "latency_ms_sum"):
                    entry[field] += int(item.get(field) or 0)
                if item.get("histogram"):
                    op_metrics.merge_histograms(entry["histogram"], item.get("histogram"))
            for (minute, version, group), values in combined.items():
                _merge_bucket(
                    db, instance_id=identity.instance_id,
                    window_start=_naive_utc(minute), granularity="minute",
                    version=version, endpoint_group=group, values=values,
                )
                hour_start = _naive_utc(minute.replace(minute=0, second=0, microsecond=0))
                affected_hours.add((hour_start, version, group))
            for hour_start, version, group in sorted(affected_hours):
                _recompute_hour(
                    db, instance_id=identity.instance_id, hour_start=hour_start,
                    version=version, endpoint_group=group,
                )
            batch.state = "merged"
            batch.merged_at = ts
            db.commit()
        _note_collector(last_flush_ok_at=_iso(ts), last_flush_error=None)
        return {"rows": len(payload["rows"]), "business": len(payload["business"]),
                "batch_seq": batch_seq, "merged": row_count}
    except Exception as exc:  # noqa: BLE001 - monitoring failure must not break requests
        _note_collector(last_flush_error=type(exc).__name__, flush_failures=1, dropped_rows=row_count)
        logger.warning("监控指标落库失败，批次 %s 丢失 %s 行: %s", batch_seq, row_count, type(exc).__name__)
        return {"rows": 0, "batch_seq": batch_seq, "error": type(exc).__name__}


def _bucket_row_summary(row: OpsMetricBucket) -> dict:
    requests = int(row.requests or 0)
    client_errors = int(row.client_errors or 0)
    server_errors = int(row.server_errors or 0)
    business_failed = int(row.business_failed_requests or 0)
    hist = list(row.histogram or [])
    total_errors = client_errors + server_errors
    return {
        "window_start": _iso(row.window_start),
        "endpoint_group": row.endpoint_group,
        "version": row.version,
        "requests": requests,
        "client_errors": client_errors,
        "server_errors": server_errors,
        "error_rate": round(total_errors / requests, 4) if requests else None,
        "business_failed_requests": business_failed,
        "business_failure_rate": round(business_failed / requests, 4) if requests else None,
        "item_count": int(row.item_count or 0),
        "failed_item_count": int(row.failed_item_count or 0),
        "item_failure_rate": (
            round(int(row.failed_item_count or 0) / int(row.item_count), 4)
            if int(row.item_count or 0) else None
        ),
        "latency_ms_sum": int(row.latency_ms_sum or 0),
        "latency_ms": {
            "p50": op_metrics.histogram_quantile(hist, 0.50),
            "p95": op_metrics.histogram_quantile(hist, 0.95),
            "p99": op_metrics.histogram_quantile(hist, 0.99),
            "avg": round(int(row.latency_ms_sum or 0) / requests, 1) if requests else None,
        },
        "sample_count": requests,
        "bucket_bounds_ms": list(op_metrics.LATENCY_BUCKET_BOUNDS_MS),
        "histogram": [int(x or 0) for x in hist],
    }


def query_api_trends(
    db: Session,
    *,
    window_from: datetime | None = None,
    window_to: datetime | None = None,
    version: str | None = None,
    endpoint_group: str | None = None,
    granularity: str = "auto",
    instance_id: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Query minute/hour buckets and return aggregated quantiles + series."""
    current = as_utc(now) or utc_now()
    to_dt = as_utc(window_to) or current
    from_dt = as_utc(window_from) or (to_dt - timedelta(hours=6))
    if from_dt > to_dt:
        from_dt, to_dt = to_dt, from_dt
    range_seconds = (to_dt - from_dt).total_seconds()
    if granularity not in ("auto", "minute", "hour"):
        granularity = "auto"
    chosen = granularity
    if chosen == "auto":
        chosen = "minute" if range_seconds <= 12 * 3600 else "hour"
    if chosen == "minute" and (current - from_dt).total_seconds() > 72 * 3600:
        chosen = "hour"
    group = endpoint_group or None
    if group and group not in op_metrics.ENDPOINT_GROUPS:
        group = "other"
    # The selected range includes the first partial minute/hour as well as the last.
    first = _naive_utc(from_dt).replace(second=0, microsecond=0)
    if chosen == "hour":
        first = first.replace(minute=0)
    conditions = [
        OpsMetricBucket.granularity == chosen,
        OpsMetricBucket.window_start >= first,
        OpsMetricBucket.window_start <= _naive_utc(to_dt),
    ]
    if version:
        conditions.append(OpsMetricBucket.version == version)
    if group:
        conditions.append(OpsMetricBucket.endpoint_group == group)
    if instance_id:
        conditions.append(OpsMetricBucket.instance_id == instance_id)
    rows = db.scalars(
        select(OpsMetricBucket).where(*conditions).order_by(OpsMetricBucket.window_start)
    ).all()

    aggregates: dict[tuple[str, str], dict] = {}
    series: list[dict] = []
    windows: dict[datetime, dict] = {}
    for row in rows:
        key = (row.version, row.endpoint_group)
        agg = aggregates.setdefault(key, _empty_bucket_values())
        point = _bucket_row_summary(row)
        _accumulate_values(agg, point)
        window = windows.setdefault(_naive_utc(row.window_start), _empty_bucket_values())
        _accumulate_values(window, point)
        series.append(point)

    # Percentiles are not additive across endpoints, instances or releases.
    timeline = []
    for stamp, values in windows.items():
        hist = values.pop("histogram")
        timeline.append({
            "window_start": _iso(stamp), **values,
            "latency_ms": {
                f"p{p}": op_metrics.histogram_quantile(hist, p / 100)
                for p in (50, 95, 99)
            },
        })

    summary = []
    for (ver, grp), agg in sorted(aggregates.items()):
        requests = agg["requests"]
        errors = agg["client_errors"] + agg["server_errors"]
        hist = agg["histogram"]
        summary.append({
            "version": ver,
            "endpoint_group": grp,
            "requests": requests,
            "client_errors": agg["client_errors"],
            "server_errors": agg["server_errors"],
            "error_rate": round(errors / requests, 4) if requests else None,
            "business_failed_requests": agg["business_failed_requests"],
            "business_failure_rate": round(agg["business_failed_requests"] / requests, 4) if requests else None,
            "item_count": agg["item_count"],
            "failed_item_count": agg["failed_item_count"],
            "item_failure_rate": round(agg["failed_item_count"] / agg["item_count"], 4) if agg["item_count"] else None,
            "latency_ms_sum": agg["latency_ms_sum"],
            "latency_ms": {
                "p50": op_metrics.histogram_quantile(hist, 0.50),
                "p95": op_metrics.histogram_quantile(hist, 0.95),
                "p99": op_metrics.histogram_quantile(hist, 0.99),
                "avg": round(agg["latency_ms_sum"] / requests, 1) if requests else None,
            },
            "sample_count": requests,
        })

    # Missing windows: compute visible gaps instead of assuming zero traffic.
    step = timedelta(minutes=1) if chosen == "minute" else timedelta(hours=1)
    cursor = first
    end = _naive_utc(to_dt)
    missing: list[str] = []
    total_windows = (end - first) // step + 1
    while cursor <= end and len(missing) < 200:
        if cursor not in windows:
            missing.append(cursor.replace(tzinfo=timezone.utc).isoformat())
        if end - cursor < step:
            break
        cursor += step
    return {
        "granularity": chosen,
        "window_from": _iso(from_dt),
        "window_to": _iso(to_dt),
        "endpoint_group": group or "all",
        "version": version or "all",
        "bucket_bounds_ms": list(op_metrics.LATENCY_BUCKET_BOUNDS_MS),
        "bucket_precision_ms": list(op_metrics.LATENCY_BUCKET_BOUNDS_MS) + [None],
        "sample_count": sum(s["sample_count"] for s in summary),
        "summary": summary,
        "series": series,
        "windows": timeline,
        "missing_intervals": {
            "count": total_windows - len(windows),
            "expected_windows": total_windows,
            "items": missing,
        },
        "note": "零样本时 P50/P95/P99 为空（未知），不以 0 代替",
    }


# ── 01.3 基础设施采集 ─────────────────────────────────────────────────────


def _read_proc_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _parse_cpu_line(text: str) -> tuple[int, int] | None:
    for line in text.splitlines():
        if line.startswith("cpu "):
            parts = [int(x) for x in line.split()[1:]]
            if len(parts) >= 4:
                idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
                total = sum(parts)
                return total, idle
    return None


def collect_host_metrics(settings=None, *, storage_path: Path | None = None) -> dict:
    """Best-effort host metrics using /proc on Linux and portable fallbacks."""
    now = utc_now()
    payload: dict = {"sampled_at": _iso(now), "platform": os.name}
    unavailable: list[str] = []
    status = "ok"

    proc = _read_proc_text("/proc/stat")
    if proc:
        parsed = _parse_cpu_line(proc)
        if parsed:
            total, idle = parsed
            previous = _LAST_HOST_SAMPLE.get("cpu")
            if previous and total > previous[0]:
                delta_total = total - previous[0]
                delta_idle = idle - previous[1]
                payload["cpu_percent"] = round(max(0.0, (1 - delta_idle / delta_total) * 100), 2)
            else:
                payload["cpu_percent"] = None
            _LAST_HOST_SAMPLE["cpu"] = (total, idle)
    else:
        unavailable.append("cpu")

    meminfo = _read_proc_text("/proc/meminfo")
    if meminfo:
        values = {}
        for line in meminfo.splitlines():
            if ":" in line:
                key, raw = line.split(":", 1)
                parts = raw.strip().split()
                if parts and parts[0].isdigit():
                    values[key] = int(parts[0])
        total_kb = values.get("MemTotal")
        available_kb = values.get("MemAvailable") or values.get("MemFree")
        if total_kb and available_kb is not None:
            payload["memory_total_mb"] = round(total_kb / 1024, 1)
            payload["memory_available_mb"] = round(available_kb / 1024, 1)
            payload["memory_used_percent"] = round((total_kb - available_kb) / total_kb * 100, 2)
        else:
            unavailable.append("memory")
        swap_total = values.get("SwapTotal")
        swap_free = values.get("SwapFree")
        if swap_total is not None and swap_free is not None:
            payload["swap_total_mb"] = round(swap_total / 1024, 1)
            payload["swap_used_mb"] = round((swap_total - swap_free) / 1024, 1)
    else:
        unavailable.append("memory")

    vmstat = _read_proc_text("/proc/vmstat")
    if vmstat:
        swap_in = swap_out = None
        for line in vmstat.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == "pswpin":
                swap_in = int(parts[1])
            elif len(parts) == 2 and parts[0] == "pswpout":
                swap_out = int(parts[1])
        if swap_in is not None and swap_out is not None:
            prev = _LAST_HOST_SAMPLE.get("swap_io")
            if prev:
                payload["swap_in_pages_delta"] = swap_in - prev[0]
                payload["swap_out_pages_delta"] = swap_out - prev[1]
            _LAST_HOST_SAMPLE["swap_io"] = (swap_in, swap_out)

    disk_target = storage_path or (Path(getattr(settings, "studio_storage_dir", ".")).resolve() if settings else Path("."))
    root = disk_target
    while not root.exists() and root.parent != root:
        root = root.parent
    try:
        usage = shutil.disk_usage(str(root))
        payload["disk_total_bytes"] = usage.total
        payload["disk_free_bytes"] = usage.free
        payload["disk_free_percent"] = round(usage.free / usage.total * 100, 2) if usage.total else None
        try:
            stat = os.statvfs(str(root))
            payload["inode_free_percent"] = round(stat.f_bavail / stat.f_files * 100, 2) if stat.f_files else None
        except (AttributeError, OSError):
            payload["inode_free_percent"] = None
    except OSError:
        unavailable.append("disk")

    diskstats = _read_proc_text("/proc/diskstats")
    if diskstats:
        sectors = 0
        for line in diskstats.splitlines():
            parts = line.split()
            if len(parts) >= 10 and parts[2].startswith(("sd", "vd", "nvme", "xvd")):
                try:
                    sectors += int(parts[5]) + int(parts[9])
                except ValueError:
                    continue
        prev = _LAST_HOST_SAMPLE.get("disk_io")
        if prev is not None:
            payload["disk_io_bytes_delta"] = max(0, sectors - prev) * 512
        _LAST_HOST_SAMPLE["disk_io"] = sectors
    netdev = _read_proc_text("/proc/net/dev")
    if netdev:
        rx = tx = 0
        for line in netdev.splitlines()[2:]:
            if ":" not in line:
                continue
            name, data = line.split(":", 1)
            if name.strip() == "lo":
                continue
            parts = data.split()
            if len(parts) >= 9:
                rx += int(parts[0])
                tx += int(parts[8])
        prev = _LAST_HOST_SAMPLE.get("net_io")
        if prev is not None:
            payload["network_rx_bytes_delta"] = max(0, rx - prev[0])
            payload["network_tx_bytes_delta"] = max(0, tx - prev[1])
        _LAST_HOST_SAMPLE["net_io"] = (rx, tx)

    if len(unavailable) >= 3 and "disk_total_bytes" not in payload:
        status = "failed"
    payload["unavailable_metrics"] = unavailable
    payload["partial"] = bool(unavailable)
    return {"status": status, "payload": payload}


_DOCKER_UNAVAILABLE = object()


def _run_docker(args: list[str], timeout: float = 3.0) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def probe_docker(timeout: float = 2.0, *, use_cache: bool = True) -> dict:
    now_mono = time.monotonic()
    if use_cache and _DOCKER_CACHE["result"] is not None and now_mono - _DOCKER_CACHE["at"] < _DOCKER_CACHE_TTL:
        return dict(_DOCKER_CACHE["result"])
    proc = _run_docker(["info", "--format", "{{.ServerVersion}}|{{.OperatingSystem}}|{{.NCPU}}|{{.MemTotal}}"], timeout=timeout)
    if proc is None:
        result = {"available": False, "reason": "docker CLI 不可用或超时"}
    elif proc.returncode != 0:
        result = {"available": False, "reason": "Docker daemon 不可达"}
    else:
        parts = (proc.stdout or "").strip().split("|")
        result = {
            "available": True,
            "server_version": parts[0] if parts else "",
            "operating_system": parts[1] if len(parts) > 1 else "",
            "cpus": _int_or_none(parts[2]) if len(parts) > 2 else None,
            "memory_bytes": _int_or_none(parts[3]) if len(parts) > 3 else None,
        }
    _DOCKER_CACHE["at"] = now_mono
    _DOCKER_CACHE["result"] = result
    return dict(result)


def _int_or_none(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_percent(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return round(float(str(value).replace("%", "").strip()), 2)
    except ValueError:
        return None


def collect_container_metrics(settings=None) -> dict:
    """Summarise service containers and student sandboxes through Docker stats."""
    proc = _run_docker([
        "stats", "--no-stream", "--no-trunc",
        "--format", "{{json .}}",
    ], timeout=4.0)
    if proc is None or proc.returncode != 0:
        payload = {"items": [], "service_containers": 0, "sandbox_containers": 0}
        return {"status": "failed", "payload": payload, "reason": "Docker 不可达，无法采样容器"}

    ps = _run_docker([
        "ps", "-a", "--no-trunc", "--format", "{{json .}}",
    ], timeout=3.0)
    container_meta: dict[str, dict] = {}
    if ps is not None and ps.returncode == 0:
        for line in (ps.stdout or "").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            name = str(item.get("Names") or "").lstrip("/")
            if name:
                container_meta[name] = {
                    "state": str(item.get("State") or ""),
                    "status": str(item.get("Status") or ""),
                    "image": str(item.get("Image") or ""),
                    "labels": str(item.get("Labels") or ""),
                }

    items: list[dict] = []
    service_count = 0
    sandbox_count = 0
    exited = 0
    for line in (proc.stdout or "").splitlines():
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        name = str(raw.get("Name") or "").lstrip("/")
        is_sandbox = name.startswith(("dai-kernel-", "lab-", "judge-", "task-", "dai-lab-", "dai-judge-", "dai-env-"))
        if is_sandbox:
            sandbox_count += 1
        else:
            service_count += 1
        meta = container_meta.get(name, {})
        if str(meta.get("state") or "").lower() == "exited":
            exited += 1
        items.append({
            "name": name,
            "kind": "sandbox" if is_sandbox else "service",
            "cpu_percent": _parse_percent(raw.get("CPUPerc")),
            "memory_percent": _parse_percent(raw.get("MemPerc")),
            "memory_usage": str(raw.get("MemUsage") or ""),
            "pids": _int_or_none(str(raw.get("PIDs") or "").split("/")[0]),
            "state": meta.get("state", "running"),
            "status": meta.get("status", ""),
            "image": meta.get("image", ""),
        })
    # Inactive/exited containers do not appear in `docker stats`; keep them visible as residues.
    for name, meta in container_meta.items():
        if str(meta.get("state") or "").lower() in ("exited", "dead", "created") and name not in {i["name"] for i in items}:
            items.append({
                "name": name, "kind": "service" if not name.startswith(("dai-", "lab-", "judge-")) else "sandbox",
                "cpu_percent": None, "memory_percent": None, "memory_usage": None, "pids": 0,
                "state": meta.get("state"), "status": meta.get("status"), "image": meta.get("image"),
            })
            exited += 1
    payload = {
        "items": items,
        "service_containers": service_count,
        "sandbox_containers": sandbox_count,
        "residual_containers": exited,
    }
    return {"status": "ok", "payload": payload}


def collect_mysql_metrics(engine=None) -> dict:
    from app.database import engine as default_engine, pool_runtime_stats, slow_query_snapshot

    target = engine or default_engine
    stats = pool_runtime_stats()
    payload: dict = {
        "dialect": target.dialect.name,
        "pool": {
            "size": None, "checked_out": None, "overflow": None,
            "max_overflow": None, "utilization": None,
            "checkout_timeouts": stats["checkout_timeouts"],
            "checkouts": stats["checkouts"],
            "wait_ms_avg": stats["wait_ms_avg"],
            "wait_ms_max": stats["wait_ms_max"],
        },
        "slow_queries": slow_query_snapshot(20),
        "global": {},
    }
    pool = getattr(target, "pool", None)
    try:
        size = int(pool.size()) if hasattr(pool, "size") else None
        checked_out = int(pool.checkedout()) if hasattr(pool, "checkedout") else None
        max_overflow = int(getattr(pool, "_max_overflow", 0)) if pool is not None else None
        overflow = int(pool.overflow()) if hasattr(pool, "overflow") else None
        capacity = (size or 0) + max(0, max_overflow or 0)
        payload["pool"].update({
            "size": size, "checked_out": checked_out, "overflow": overflow,
            "max_overflow": max_overflow,
            "utilization": round(checked_out / capacity, 4) if capacity and checked_out is not None else None,
        })
    except Exception:
        pass
    if target.dialect.name == "sqlite":
        payload["global"] = {
            "status_note": "SQLite（开发/测试）无 MySQL 全局状态",
            "threads_connected": None,
            "lock_waits": None,
            "max_connections": None,
        }
        return {"status": "ok", "payload": payload}

    try:
        with target.connect() as conn:
            rows = conn.exec_driver_sql(
                "SHOW GLOBAL STATUS WHERE Variable_name IN ("
                "'Threads_connected','Threads_running','Max_used_connections',"
                "'Innodb_row_lock_waits','Innodb_row_lock_current_waits',"
                "'Innodb_row_lock_time_avg','Slow_queries','Questions','Uptime')"
            ).fetchall()
            globals_map = {str(row[0]): _int_or_none(row[1]) for row in rows}
            max_conn_row = conn.exec_driver_sql(
                "SHOW GLOBAL VARIABLES WHERE Variable_name IN ('max_connections','slow_query_log')"
            ).fetchall()
            variables = {str(row[0]): row[1] for row in max_conn_row}
            slow_log = conn.exec_driver_sql("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE COMMAND <> 'Sleep' AND TIME >= 2").scalar()
        payload["global"] = {
            "threads_connected": globals_map.get("Threads_connected"),
            "threads_running": globals_map.get("Threads_running"),
            "max_used_connections": globals_map.get("Max_used_connections"),
            "lock_waits_total": globals_map.get("Innodb_row_lock_waits"),
            "lock_waits_current": globals_map.get("Innodb_row_lock_current_waits"),
            "lock_wait_avg_ms": globals_map.get("Innodb_row_lock_time_avg"),
            "slow_queries": globals_map.get("Slow_queries"),
            "questions": globals_map.get("Questions"),
            "uptime_seconds": globals_map.get("Uptime"),
            "max_connections": _int_or_none(variables.get("max_connections")),
            "slow_query_log": variables.get("slow_query_log"),
            "active_slow_processes": _int_or_none(slow_log),
        }
    except Exception as exc:  # noqa: BLE001
        payload["global_error"] = type(exc).__name__
        return {"status": "failed", "payload": payload, "reason": "MySQL 状态读取失败"}
    return {"status": "ok", "payload": payload}


def collect_redis_metrics(redis_client=None, settings=None) -> dict:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if redis_client is None:
        try:
            from app.redis_client import build_metrics_redis

            redis_client = build_metrics_redis(settings)
        except Exception as exc:  # noqa: BLE001
            return {"status": "failed", "payload": {**_LAST_REDIS_SAMPLE}, "reason": type(exc).__name__}
    started = time.perf_counter()
    try:
        redis_client.ping()
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        info = redis_client.info() or {}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "payload": {**_LAST_REDIS_SAMPLE}, "reason": type(exc).__name__}
    payload = {
        "latency_ms": latency_ms,
        "used_memory_bytes": _int_or_none(info.get("used_memory")),
        "maxmemory_bytes": _int_or_none(info.get("maxmemory")),
        "connected_clients": _int_or_none(info.get("connected_clients")),
        "rdb_last_bgsave_status": info.get("rdb_last_bgsave_status"),
        "aof_enabled": info.get("aof_enabled"),
        "rejected_connections": _int_or_none(info.get("rejected_connections")),
        "keyspace_hits": _int_or_none(info.get("keyspace_hits")),
        "keyspace_misses": _int_or_none(info.get("keyspace_misses")),
    }
    _LAST_REDIS_SAMPLE.clear()
    _LAST_REDIS_SAMPLE.update(payload)
    return {"status": "ok", "payload": payload}


def _store_infra_sample(db: Session, *, instance_id: str, node: str, sampled_at: datetime,
                        source: str, status: str, payload: dict, expires_at: datetime) -> None:
    row = db.scalar(select(OpsInfraSample).where(
        OpsInfraSample.instance_id == instance_id,
        OpsInfraSample.node == node,
        OpsInfraSample.sampled_at == sampled_at,
        OpsInfraSample.source == source,
    ))
    if row is None:
        row = OpsInfraSample(
            instance_id=instance_id, node=node, sampled_at=sampled_at, source=source,
            status=status, payload=payload, expires_at=expires_at,
        )
        db.add(row)
    else:
        row.status = status
        row.payload = payload
        row.expires_at = expires_at
    db.flush()


def collect_and_store_infra(
    session_factory=None,
    settings=None,
    *,
    redis_client=None,
    host_sampler=None,
    container_sampler=None,
    mysql_sampler=None,
    redis_sampler=None,
    now: datetime | None = None,
) -> dict:
    """Collect host/container/MySQL/Redis samples and persist them."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    ts = _naive_utc(now or utc_now())
    ts = ts.replace(microsecond=0)
    identity = get_instance_identity(settings)
    interval = max(5, int(getattr(settings, "monitoring_infra_interval_seconds", 60) or 60))
    expires_at = ts + timedelta(seconds=max(interval * 10, 3600))
    started = time.perf_counter()

    results: dict[str, dict] = {}
    results["host"] = (host_sampler or (lambda: collect_host_metrics(settings)))()
    results["container"] = (container_sampler or (lambda: collect_container_metrics(settings)))()
    results["mysql"] = (mysql_sampler or collect_mysql_metrics)()
    results["redis"] = (redis_sampler or (lambda: collect_redis_metrics(redis_client, settings)))()

    failures: list[str] = []
    for source in ("host", "container", "mysql", "redis"):
        item = results.get(source) or {"status": "failed", "payload": {}, "reason": "无采样结果"}
        if item.get("status") != "ok":
            failures.append(source)
            item["payload"] = {**item.get("payload", {}), "error_reason": item.get("reason") or "采集失败"}

    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    collector_payload = {
        "duration_ms": duration_ms,
        "sources_failed": failures,
        "last_success_at": _iso(ts) if not failures else None,
        "flush": collector_status(),
        "dropped_rows": collector_status()["dropped_rows"],
    }
    results["collector"] = {"status": "ok" if not failures else "failed", "payload": collector_payload}

    factory = _session_factory(session_factory)
    stored = 0
    try:
        with factory() as db:
            for source in INFRA_SOURCES:
                item = results[source]
                _store_infra_sample(
                    db, instance_id=identity.instance_id, node=identity.hostname,
                    sampled_at=ts, source=source, status=item.get("status", "ok"),
                    payload=item.get("payload", {}), expires_at=expires_at,
                )
                stored += 1
            # Retention: keep infra samples bounded (7 days).
            cutoff = ts - timedelta(days=7)
            db.query(OpsInfraSample).filter(OpsInfraSample.sampled_at < cutoff).delete(synchronize_session=False)
            db.commit()
        _note_collector(last_infra_at=_iso(ts), last_infra_ok_at=_iso(ts) if not failures else collector_status()["last_infra_ok_at"],
                        last_infra_error=None if not failures else ",".join(failures))
        return {"sampled_at": _iso(ts), "stored": stored, "failed_sources": failures,
                "status": "ok" if not failures else "partial"}
    except Exception as exc:  # noqa: BLE001
        _note_collector(last_infra_at=_iso(ts), last_infra_error=type(exc).__name__)
        logger.warning("基础设施监控样本落库失败: %s", type(exc).__name__)
        return {"sampled_at": _iso(ts), "stored": 0, "error": type(exc).__name__}


def latest_infra_overview(db: Session, settings=None, *, now: datetime | None = None) -> dict:
    """Return latest sample / last valid sample per infrastructure source."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = _naive_utc(now or utc_now())
    identity = get_instance_identity(settings)
    interval = max(5, int(getattr(settings, "monitoring_infra_interval_seconds", 60) or 60))
    stale_after = max(interval * 3, int(getattr(settings, "monitoring_stale_seconds", 180) or 180))
    collector = collector_status()
    items = []
    for source in INFRA_SOURCES:
        latest = db.scalar(
            select(OpsInfraSample).where(
                OpsInfraSample.instance_id == identity.instance_id,
                OpsInfraSample.source == source,
            ).order_by(OpsInfraSample.sampled_at.desc()).limit(1)
        )
        last_ok = db.scalar(
            select(OpsInfraSample).where(
                OpsInfraSample.instance_id == identity.instance_id,
                OpsInfraSample.source == source,
                OpsInfraSample.status == "ok",
            ).order_by(OpsInfraSample.sampled_at.desc()).limit(1)
        )
        latest_ts = as_utc(latest.sampled_at) if latest else None
        last_ok_ts = as_utc(last_ok.sampled_at) if last_ok else None
        age = int((current - latest_ts.replace(tzinfo=None)).total_seconds()) if latest_ts else None
        if latest is None:
            sample_state = "missing"
            reason = "尚无采集样本"
        elif (latest.status != "ok"):
            sample_state = "collection_failed"
            reason = (latest.payload or {}).get("error_reason") or "最近一次采集失败"
        elif age is not None and age > stale_after:
            sample_state = "stale"
            reason = f"样本已 {age} 秒未更新"
        else:
            sample_state = "valid"
            reason = None
        items.append({
            "source": source,
            "status": latest.status if latest else "missing",
            "sample_state": sample_state,
            "sampled_at": _iso(latest_ts),
            "last_valid_at": _iso(last_ok_ts),
            "age_seconds": age,
            "stale_after_seconds": stale_after,
            "reason": reason,
            "payload": (latest.payload if latest and latest.status == "ok" else None)
            or (last_ok.payload if last_ok else None)
            or {},
            "latest_failed_payload": (latest.payload if latest and latest.status != "ok" else None),
        })
    return {
        "items": items,
        "collector": collector,
        "sampled_at": _iso(current),
    }


def query_infra_history(db: Session, *, hours: int = 1, settings=None,
                        now: datetime | None = None, point_limit: int = 240) -> dict:
    """Down-sampled infra time series on one UTC timeline (plan 01.3)."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = _naive_utc(now or utc_now())
    hours = max(1, min(int(hours or 1), 168))
    since = current - timedelta(hours=hours)
    identity = get_instance_identity(settings)
    rows = db.scalars(
        select(OpsInfraSample).where(
            OpsInfraSample.instance_id == identity.instance_id,
            OpsInfraSample.sampled_at >= since,
            OpsInfraSample.sampled_at <= current,
        ).order_by(OpsInfraSample.sampled_at)
    ).all()

    def _pick(source: str, payload: dict, status: str) -> dict:
        if source == "host":
            return {
                "status": status,
                "cpu_percent": payload.get("cpu_percent"),
                "memory_used_percent": payload.get("memory_used_percent"),
                "memory_available_mb": payload.get("memory_available_mb"),
                "disk_free_percent": payload.get("disk_free_percent"),
                "disk_free_bytes": payload.get("disk_free_bytes"),
                "disk_io_bytes_delta": payload.get("disk_io_bytes_delta"),
                "swap_out_pages_delta": payload.get("swap_out_pages_delta"),
            }
        if source == "container":
            return {
                "status": status,
                "service_containers": payload.get("service_containers"),
                "sandbox_containers": payload.get("sandbox_containers"),
                "residual_containers": payload.get("residual_containers"),
            }
        if source == "mysql":
            pool = payload.get("pool") or {}
            glob = payload.get("global") or {}
            return {
                "status": status,
                "pool_utilization": pool.get("utilization"),
                "checked_out": pool.get("checked_out"),
                "checkout_timeouts": pool.get("checkout_timeouts"),
                "threads_connected": glob.get("threads_connected"),
                "threads_running": glob.get("threads_running"),
                "lock_waits_current": glob.get("lock_waits_current"),
                "slow_queries": glob.get("slow_queries"),
            }
        if source == "redis":
            return {
                "status": status,
                "latency_ms": payload.get("latency_ms"),
                "used_memory_bytes": payload.get("used_memory_bytes"),
                "connected_clients": payload.get("connected_clients"),
                "rdb_last_bgsave_status": payload.get("rdb_last_bgsave_status"),
            }
        return {
            "status": status,
            "duration_ms": payload.get("duration_ms"),
            "sources_failed": payload.get("sources_failed"),
        }

    series: dict[str, list[dict]] = {source: [] for source in INFRA_SOURCES}
    for row in rows:
        source = row.source if row.source in series else None
        if source is None:
            continue
        entry = {"sampled_at": _iso(row.sampled_at), **_pick(source, row.payload or {}, row.status)}
        series[source].append(entry)
    for source in series:
        items = series[source]
        if len(items) > point_limit:
            step = max(1, len(items) // point_limit)
            series[source] = items[::step][-point_limit:]
    return {
        "window_from": _iso(since.replace(tzinfo=timezone.utc)),
        "window_to": _iso(current.replace(tzinfo=timezone.utc)),
        "series": series,
        "source": "ops_infra_samples",
    }


# ── 01.1 统一服务状态 ──────────────────────────────────────────────────────


def _state_payload(state: str, reason: str | None = None, *, sampled_at=None, **extra) -> dict:
    return {"state": state, "reason": reason, "sampled_at": _iso(sampled_at) if isinstance(sampled_at, datetime) else sampled_at, **extra}


def _overall_state(liveness: str, readiness: str, executability: str) -> str:
    states = {liveness, readiness, executability}
    if states == {STATE_DISABLED}:
        return STATE_DISABLED
    if STATE_UNAVAILABLE in states:
        return STATE_UNAVAILABLE
    if STATE_DEGRADED in states or "stalled" in states:
        return STATE_DEGRADED
    if STATE_UNKNOWN in states:
        return STATE_UNKNOWN
    return STATE_OK


def current_maintenance_record(db: Session, settings=None) -> dict | None:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    identity = get_instance_identity(settings)
    row = db.scalar(
        select(OpsMaintenanceControl).where(
            OpsMaintenanceControl.instance_id == identity.instance_id,
            OpsMaintenanceControl.state != "normal",
        ).order_by(OpsMaintenanceControl.id.desc()).limit(1)
    )
    if row is None:
        return None
    return {
        "operation_id": row.operation_id,
        "state": row.state,
        "target_version": row.target_version,
        "generation": row.generation,
        "reason": row.reason,
        "updated_at": _iso(row.state_changed_at),
    }


def _db_check(db: Session) -> tuple[bool, str | None]:
    try:
        db.execute(select(1))
        return True, None
    except Exception as exc:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:
            pass
        return False, type(exc).__name__


def _recent_error_rate(db: Session, now: datetime, minutes: int = 5) -> tuple[int, float | None]:
    since = _naive_utc(now - timedelta(minutes=minutes))
    row = db.execute(
        select(func.coalesce(func.sum(OpsMetricBucket.requests), 0),
               func.coalesce(func.sum(OpsMetricBucket.server_errors), 0))
        .where(OpsMetricBucket.granularity == "minute", OpsMetricBucket.window_start >= since)
    ).first()
    requests = int(row[0] or 0) if row else 0
    errors = int(row[1] or 0) if row else 0
    return requests, (errors / requests if requests >= 20 else None)


def build_service_status(db: Session, redis_client=None, settings=None, *, now: datetime | None = None,
                         docker_probe: dict | None = None) -> dict:
    """Build unified status for API, dependencies and the seven worker roles."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = as_utc(now) or utc_now()
    sampled_iso = current.isoformat()
    identity = get_instance_identity(settings)
    stale_after = int(getattr(settings, "monitoring_stale_seconds", 180) or 180)
    maintenance = None
    try:
        maintenance = current_maintenance_record(db, settings)
    except SQLAlchemyError:
        db.rollback()

    services: list[dict] = []

    def add_service(key: str, label: str, group: str, *, liveness: str, readiness: str,
                    executability: str, reasons: dict | None = None, last_valid_at=None,
                    sampled_at=None, affected_features=None, details=None, sample_state=None,
                    data_status=None):
        reasons = reasons or {}
        overall = _overall_state(liveness, readiness, executability)
        if sample_state is None:
            if overall == STATE_DISABLED:
                sample_state = "disabled"
            elif readiness == STATE_UNAVAILABLE or liveness == STATE_UNAVAILABLE:
                sample_state = "collection_failed"
            else:
                sample_state = "valid"
        services.append({
            "key": key,
            "label": label,
            "group": group,
            "state": overall,
            "liveness": _state_payload(liveness, reasons.get("liveness"), sampled_at=sampled_at or sampled_iso),
            "readiness": _state_payload(readiness, reasons.get("readiness"), sampled_at=sampled_at or sampled_iso),
            "executability": _state_payload(executability, reasons.get("executability"), sampled_at=sampled_at or sampled_iso),
            "sampled_at": sampled_at or sampled_iso,
            "last_valid_at": last_valid_at or sampled_at or sampled_iso,
            "stale_after_seconds": stale_after,
            "sample_state": sample_state,
            "reason": reasons.get("liveness") or reasons.get("readiness") or reasons.get("executability"),
            "affected_features": affected_features or [],
            "data_status": data_status or "value",
            "details": details or {},
        })

    # API
    db_ok, db_err = _db_check(db)
    api_requests, recent_err_rate = (_recent_error_rate(db, current)
                                     if db_ok else (0, None))
    redis_ok = False
    redis_err = None
    redis_latency = None
    if redis_client is not None:
        started = time.perf_counter()
        try:
            redis_client.ping()
            redis_ok = True
            redis_latency = round((time.perf_counter() - started) * 1000, 2)
        except Exception as exc:  # noqa: BLE001
            redis_err = type(exc).__name__
    api_ready = STATE_READY if (db_ok and redis_ok) else STATE_UNAVAILABLE
    api_reason = None
    if not db_ok:
        api_reason = "数据库不可用"
    elif not redis_ok:
        api_reason = "Redis 认证依赖不可用"
    api_exec = STATE_EXECUTABLE
    api_exec_reason = None
    if maintenance and maintenance["state"] in ("freeze_new", "quiesced", "migrating"):
        api_exec = STATE_DEGRADED
        api_exec_reason = f"维护状态：{maintenance['state']}"
    elif recent_err_rate is not None and recent_err_rate >= 0.5:
        api_exec = STATE_DEGRADED
        api_exec_reason = f"近 5 分钟 5xx 比例 {recent_err_rate:.0%}"
    add_service(
        "api", "API 服务", "core", liveness="alive", readiness=api_ready,
        executability=api_exec,
        reasons={"readiness": api_reason, "executability": api_exec_reason},
        details={
            "version": identity.app_version, "git_sha": identity.git_sha,
            "instance_id": identity.instance_id, "boot_id": identity.boot_id,
            "config_digest": _config_digest(settings),
            "maintenance": maintenance,
            "recent_requests": api_requests,
        },
    )

    # MySQL
    from app.database import pool_runtime_stats

    pool = pool_runtime_stats()
    mysql_details = {"pool": pool, "error": db_err}
    utilization = None
    try:
        bind = db.get_bind()
        raw_pool = bind.pool
        mysql_details["dialect"] = bind.dialect.name
        if bind.dialect.name == "mysql":
            size = int(raw_pool.size()) if hasattr(raw_pool, "size") else None
            checked_out = int(raw_pool.checkedout()) if hasattr(raw_pool, "checkedout") else None
            max_overflow = int(getattr(raw_pool, "_max_overflow", 0))
            capacity = (size or 0) + max(0, max_overflow)
            utilization = (checked_out / capacity) if capacity and checked_out is not None else None
            mysql_details.update({"pool_size": size, "checked_out": checked_out,
                                  "max_overflow": max_overflow, "capacity": capacity,
                                  "utilization": round(utilization, 4) if utilization is not None else None})
    except Exception:
        utilization = None
    if not db_ok:
        my_live, my_ready, my_exec = STATE_UNAVAILABLE, STATE_UNAVAILABLE, STATE_UNAVAILABLE
        my_reason = "数据库连接失败"
        my_sample = "collection_failed"
    else:
        my_live = "alive"
        if pool["checkout_timeouts"] > 0 or (utilization is not None and utilization >= 0.95):
            my_ready = STATE_UNAVAILABLE
            my_reason = "连接池耗尽或出现获取连接超时"
        elif utilization is not None and utilization >= 0.85:
            my_ready = STATE_DEGRADED
            my_reason = f"连接池占用 {utilization:.0%}，接近上限"
        else:
            my_ready = STATE_READY
            my_reason = None
        my_exec = STATE_EXECUTABLE if my_ready != STATE_UNAVAILABLE else STATE_DEGRADED
        my_sample = "valid"
        if utilization is None:
            mysql_details["utilization"] = None
    add_service(
        "mysql", "MySQL 数据库", "dependency", liveness=my_live, readiness=my_ready,
        executability=my_exec, reasons={"readiness": my_reason},
        affected_features=["登录", "答题保存", "交卷", "判题", "成绩查询"],
        details=mysql_details, sample_state=my_sample,
        data_status="unknown" if utilization is None and db_ok else "value",
    )

    # Redis
    redis_details = {"latency_ms": redis_latency, "error": redis_err}
    if redis_ok:
        add_service(
            "redis", "Redis 缓存与队列唤醒", "dependency", liveness="alive",
            readiness=STATE_READY, executability=STATE_EXECUTABLE,
            affected_features=["登录会话", "队列唤醒", "限流"],
            details=redis_details,
        )
    else:
        add_service(
            "redis", "Redis 缓存与队列唤醒", "dependency", liveness=STATE_UNAVAILABLE,
            readiness=STATE_UNAVAILABLE, executability=STATE_DEGRADED,
            reasons={
                "liveness": f"Redis 不可达: {redis_err}",
                "readiness": "认证、限流与队列唤醒依赖不可用",
                "executability": "任务仍可由数据库轮询兜底执行，但唤醒延迟",
            },
            affected_features=["登录会话", "队列唤醒", "限流"],
            details=redis_details, sample_state="collection_failed",
        )

    # Docker
    docker_enabled = bool(getattr(settings, "judge_use_docker", False)) or bool(getattr(settings, "lab_enabled", True))
    if not docker_enabled:
        add_service(
            "docker", "Docker 执行引擎", "dependency", liveness=STATE_DISABLED,
            readiness=STATE_DISABLED, executability=STATE_DISABLED,
            reasons={"liveness": "未启用容器执行（judge_use_docker=false 且 lab 关闭）"},
            affected_features=[], details={}, data_status="disabled",
        )
    else:
        docker = docker_probe if docker_probe is not None else probe_docker()
        if docker["available"]:
            add_service(
                "docker", "Docker 执行引擎", "dependency", liveness="alive",
                readiness=STATE_READY, executability=STATE_EXECUTABLE,
                affected_features=["判题", "Notebook 内核", "实验训练"],
                details=docker,
            )
        else:
            add_service(
                "docker", "Docker 执行引擎", "dependency", liveness=STATE_UNAVAILABLE,
                readiness=STATE_UNAVAILABLE, executability=STATE_UNAVAILABLE,
                reasons={"liveness": docker.get("reason") or "Docker 不可达",
                         "readiness": "无法执行判题与实验任务",
                         "executability": "容器执行全部不可用"},
                affected_features=["判题", "Notebook 内核", "实验训练"],
                details=docker, sample_state="collection_failed",
            )

    # Storage
    storage_backend = str(getattr(settings, "storage_backend", "local") or "local")
    storage_root = Path(getattr(settings, "studio_storage_path", Path(".")))
    if storage_backend == "local":
        check_path = storage_root if storage_root.exists() else storage_root.parent
        writable = check_path.exists() and os.access(check_path, os.W_OK)
        storage_details = {"backend": "local", "path": str(storage_root)}
        if writable:
            add_service("storage", "文件与对象存储", "dependency", liveness="alive",
                        readiness=STATE_READY, executability=STATE_EXECUTABLE,
                        affected_features=["课程资料", "实验数据", "提交文件"], details=storage_details)
        else:
            add_service("storage", "文件与对象存储", "dependency", liveness=STATE_UNAVAILABLE,
                        readiness=STATE_UNAVAILABLE, executability=STATE_UNAVAILABLE,
                        reasons={"liveness": "存储目录不存在或不可写"},
                        affected_features=["课程资料", "实验数据", "提交文件"],
                        details=storage_details, sample_state="collection_failed")
    else:
        configured = bool(
            getattr(settings, "storage_s3_bucket", "")
            and getattr(settings, "storage_s3_access_key_id", None)
            and getattr(settings, "storage_s3_access_key_id").get_secret_value()
        )
        storage_details = {"backend": "s3", "bucket": getattr(settings, "storage_s3_bucket", ""),
                           "endpoint_configured": bool(getattr(settings, "storage_s3_endpoint_url", None))}
        add_service(
            "storage", "文件与对象存储", "dependency",
            liveness="alive" if configured else STATE_UNAVAILABLE,
            readiness=STATE_READY if configured else STATE_UNAVAILABLE,
            executability=STATE_EXECUTABLE if configured else STATE_UNAVAILABLE,
            reasons={"readiness": None if configured else "S3 存储配置不完整"},
            affected_features=["课程资料", "实验数据", "提交文件"],
            details=storage_details, sample_state="valid" if configured else "collection_failed",
        )

    # External AI
    ai_enabled = bool(getattr(settings, "ai_enabled", False))
    allowed_modules = sorted(getattr(settings, "ai_allowed_module_set", set()))
    all_ai_modules = ["assignment", "exam", "lab", "practice"]
    disabled_modules = [m for m in all_ai_modules if m not in allowed_modules]
    if not ai_enabled:
        add_service(
            "ai", "外部 AI 服务", "external", liveness=STATE_DISABLED,
            readiness=STATE_DISABLED, executability=STATE_DISABLED,
            reasons={"liveness": "外部 AI 未启用（DAI_AI_ENABLED=false），零外呼"},
            affected_features=["作业 AI 评分", "考试 AI 评分", "实验 AI 评分", "自主练习 AI", "Rubric/测试组生成"],
            details={"allowed_modules": allowed_modules, "model": settings.ai_model,
                     "configured": bool(settings.ai_api_key.get_secret_value().strip())},
            data_status="disabled",
        )
    else:
        ai_ready = bool(getattr(settings, "ai_ready", False))
        ai_details = {"allowed_modules": allowed_modules, "disabled_modules": disabled_modules,
                      "model": settings.ai_model, "verified_recent_success": False}
        try:
            since = _naive_utc(current - timedelta(minutes=30))
            from app.models import AiUsageLedger

            total, failed = db.execute(
                select(func.count(AiUsageLedger.id),
                       func.coalesce(func.sum(case((AiUsageLedger.outcome != "success", 1), else_=0)), 0))
                .where(AiUsageLedger.created_at >= since)
            ).one()
            ai_details["recent_attempts"] = int(total or 0)
            ai_details["recent_failures"] = int(failed or 0)
            failure_rate = (int(failed or 0) / int(total)) if total else None
            ai_details["verified_recent_success"] = bool(total and int(failed or 0) < int(total))
        except Exception:
            failure_rate = None
        if not ai_ready:
            ai_live, ai_ready_state, ai_exec = STATE_DEGRADED, STATE_UNAVAILABLE, STATE_UNAVAILABLE
            ai_reason = "AI 已开启但缺少可用 API Key"
        elif not allowed_modules:
            ai_live, ai_ready_state, ai_exec = STATE_READY, STATE_DEGRADED, STATE_DISABLED
            ai_reason = "未配置任何允许模块，所有 AI 功能保持关闭"
            ai_details["verified_recent_success"] = False
        elif failure_rate is not None and failure_rate >= 0.5 and (ai_details.get("recent_attempts") or 0) >= 3:
            ai_live, ai_ready_state, ai_exec = "alive", STATE_DEGRADED, STATE_DEGRADED
            ai_reason = f"近 30 分钟 AI 调用失败比例 {failure_rate:.0%}"
        else:
            ai_live, ai_ready_state, ai_exec = "alive", STATE_READY, STATE_EXECUTABLE
            ai_reason = None
        add_service(
            "ai", "外部 AI 服务", "external", liveness=ai_live, readiness=ai_ready_state,
            executability=ai_exec, reasons={"readiness": ai_reason},
            affected_features=[f"未启用模块: {', '.join(disabled_modules)}"] if disabled_modules else [],
            details=ai_details,
        )

    # Workers (7 roles)
    workers = latest_worker_heartbeats(db, settings)
    ttl = heartbeat_ttl_seconds(settings)
    for role in WORKER_ROLES:
        info = workers[role]
        rep = info["representative"]
        label = info["label"]
        if not info["enabled"]:
            add_service(
                f"worker:{role}", label, "worker", liveness=STATE_DISABLED,
                readiness=STATE_DISABLED, executability=STATE_DISABLED,
                reasons={"liveness": "该角色在当前配置下未启用"},
                details={"role": role, "online_replicas": 0, "replicas": []},
                data_status="disabled",
            )
            continue
        if rep is None or not rep["alive"]:
            last_seen = rep["heartbeat_at"] if rep else None
            add_service(
                f"worker:{role}", label, "worker", liveness=STATE_UNAVAILABLE,
                readiness=STATE_UNAVAILABLE, executability=STATE_UNAVAILABLE,
                reasons={"liveness": (rep["reason"] if rep else "尚无 Worker 心跳"),
                         "readiness": "没有在线的 Worker 副本",
                         "executability": "该角色队列无法被消费"},
                last_valid_at=last_seen, sampled_at=last_seen,
                affected_features=[label], details={"role": role, **info},
                sample_state="stale" if last_seen else "missing",
            )
            continue
        age = rep.get("heartbeat_age_seconds")
        liveness_state = STATE_DEGRADED if (age is not None and age > ttl) else "alive"
        exec_state = STATE_EXECUTABLE
        exec_reason = None
        if rep["state"] == "recovering":
            exec_state = STATE_DEGRADED
            exec_reason = rep["reason"]
        elif rep["state"] == "stalled":
            exec_state = "stalled"
            exec_reason = rep["reason"]
        elif age is not None and age > ttl:
            exec_state = "stalled"
            exec_reason = f"心跳已 {age} 秒未更新（阈值 {ttl} 秒）"
        add_service(
            f"worker:{role}", label, "worker", liveness=liveness_state,
            readiness=STATE_READY if info["online_replicas"] > 0 else STATE_DEGRADED,
            executability=exec_state,
            reasons={"liveness": None if liveness_state == "alive" else rep["reason"],
                     "executability": exec_reason},
            sampled_at=rep["heartbeat_at"], last_valid_at=rep["heartbeat_at"],
            affected_features=rep.get("queues") or [],
            details={"role": role, "online_replicas": info["online_replicas"],
                     "total_replicas": info["total_replicas"],
                     "representative": rep, "replicas": info["replicas"]},
        )

    counts = {STATE_OK: 0, STATE_DEGRADED: 0, STATE_UNAVAILABLE: 0, STATE_DISABLED: 0, STATE_UNKNOWN: 0}
    for service in services:
        counts[service["state"]] = counts.get(service["state"], 0) + 1
    return {
        "generated_at": sampled_iso,
        "identity": identity.as_dict(),
        "config_digest": _config_digest(settings),
        "maintenance": maintenance,
        "summary": counts,
        "services": services,
    }


def _config_digest(settings) -> str:
    from app.services.instance_identity import public_config_digest

    return public_config_digest(settings)


# ── 01.4 统一任务队列与 Worker 视图 ────────────────────────────────────────


def _oldest_age(db: Session, model, ts_column, time_filter, now: datetime) -> int | None:
    value = db.scalar(select(func.min(ts_column)).where(*time_filter))
    if value is None:
        return None
    normalized = as_utc(value)
    return max(0, int((now - normalized).total_seconds()))


def _max_time(db: Session, model, ts_column, *filters) -> str | None:
    value = db.scalar(select(func.max(ts_column)).where(*filters)) if filters else db.scalar(select(func.max(ts_column)))
    return _iso(value) if value else None


def _redis_depth(redis_client, queue_name: str) -> int | None:
    if redis_client is None:
        return None
    try:
        return int(redis_client.llen(queue_name))
    except Exception:
        return None


def _affected_offerings(db: Session, workload: str, now: datetime) -> dict:
    """Count distinct teaching offerings affected by pending/running/failed work."""
    try:
        if workload == "assignment_judge":
            rows = db.execute(
                select(Assignment.offering_id)
                .join(JudgeQuestion, JudgeQuestion.assignment_id == Assignment.id)
                .join(Submission, Submission.question_id == JudgeQuestion.id)
                .where(Submission.grading_status.in_(("pending", "queued", "running", "system_error")))
                .distinct()
            ).scalars().all()
        elif workload == "exam_judge":
            rows = db.execute(
                select(Exam.offering_id)
                .join(ExamSubmission, ExamSubmission.exam_id == Exam.id)
                .join(ExamAnswer, ExamAnswer.submission_id == ExamSubmission.id)
                .where(ExamAnswer.grading_status.in_(("pending", "queued", "running", "system_error")))
                .distinct()
            ).scalars().all()
        elif workload == "lab_run":
            from app.models import ExperimentRecord

            rows = db.execute(
                select(ExperimentRecord.offering_id)
                .join(LabRun, LabRun.record_id == ExperimentRecord.id)
                .where(LabRun.status.in_(("queued", "running", "recovering")))
                .distinct()
            ).scalars().all()
        elif workload == "kernel":
            from app.models import ExperimentRecord

            rows = db.execute(
                select(ExperimentRecord.offering_id)
                .join(KernelExecution, KernelExecution.record_id == ExperimentRecord.id)
                .where(KernelExecution.status.in_(("queued", "running")))
                .distinct()
            ).scalars().all()
        else:
            rows = []
        return {"offering_ids": [int(x) for x in rows if x is not None],
                "affected_offering_count": len([x for x in rows if x is not None])}
    except Exception:
        return {"offering_ids": [], "affected_offering_count": 0}


def build_queue_overview(db: Session, redis_client, settings, *, now: datetime | None = None) -> dict:
    """Unified queue/worker view across all task families (plan 01.4)."""
    from app.worker.judge_worker import EXAM_JUDGE_QUEUE
    from app.services import practice_queue

    current = as_utc(now) or utc_now()
    workers = latest_worker_heartbeats(db, settings)
    items: list[dict] = []

    def worker_info(roles: list[str]) -> dict:
        replicas = []
        for role in roles:
            info = workers.get(role) or {}
            replicas.extend(info.get("replicas") or [])
        online = sum(1 for r in replicas if r.get("alive"))
        return {
            "roles": roles,
            "online_replicas": online,
            "total_replicas": len(replicas),
            "latest_heartbeat": max((r.get("heartbeat_at") or "" for r in replicas), default=None),
            "stalled": any(r.get("state") == "stalled" for r in replicas),
            "recovering": any(r.get("state") == "recovering" for r in replicas),
            "replicas": replicas[:10],
        }

    def add(workload: str, label: str, *, task_type: str, pending: int, running: int,
            failed: int, review: int, oldest_wait: int | None, recent_completed: str | None,
            roles: list[str], transport: str, queue_name: str | None,
            enabled: bool = True, details: dict | None = None, extra: dict | None = None):
        wi = worker_info(roles)
        depth = _redis_depth(redis_client, queue_name) if (queue_name and transport == "list") else None
        if transport == "list":
            depth_status = "value" if depth is not None else "unknown"
        elif transport in ("pubsub", "db_poll"):
            depth_status = "not_applicable"
        else:
            depth_status = "unknown"
        if not enabled:
            status = "disabled"
        elif pending > 0 and wi["online_replicas"] == 0:
            status = "stalled"
        elif wi["stalled"]:
            status = "stalled"
        elif wi["recovering"]:
            status = "recovering"
        elif oldest_wait is not None and oldest_wait > 120:
            status = "blocked"
        elif pending > 0 or running > 0:
            status = "working"
        elif wi["online_replicas"] == 0:
            status = "offline"
        else:
            status = "idle"
        item = {
            "workload": workload,
            "label": label,
            "task_type": task_type,
            "status": status,
            "pending": pending,
            "running": running,
            "failed": failed,
            "pending_review": review,
            "oldest_wait_seconds": oldest_wait,
            "recent_completed_at": recent_completed,
            "worker": wi,
            "transport": transport,
            "queue_name": queue_name,
            "redis_depth": depth,
            "redis_depth_status": depth_status,
            "enabled": enabled,
            "details": details or {},
            **({"extra": extra} if extra else {}),
        }
        items.append(item)

    # 作业判题
    sub_filter = Submission.grading_status.in_(("pending", "queued"))
    add(
        "assignment_judge", "作业判题", task_type="judge_assignment",
        pending=int(db.scalar(select(func.count()).select_from(Submission).where(sub_filter)) or 0),
        running=int(db.scalar(select(func.count()).select_from(Submission).where(Submission.grading_status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(Submission).where(Submission.grading_status == "system_error")) or 0),
        review=int(db.scalar(select(func.count()).select_from(Submission).where(Submission.status == "review_required")) or 0),
        oldest_wait=_oldest_age(db, Submission, Submission.queued_at, [Submission.grading_status == "queued"], current),
        recent_completed=_max_time(db, Submission, Submission.finished_at, Submission.grading_status == "completed"),
        roles=["judge"], transport="list", queue_name=settings.judge_queue_name,
        extra=_affected_offerings(db, "assignment_judge", current),
    )
    # 考试判题
    add(
        "exam_judge", "考试判题", task_type="judge_exam",
        pending=int(db.scalar(select(func.count()).select_from(ExamAnswer).where(ExamAnswer.grading_status.in_(("pending", "queued")))) or 0),
        running=int(db.scalar(select(func.count()).select_from(ExamAnswer).where(ExamAnswer.grading_status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(ExamAnswer).where(ExamAnswer.grading_status == "system_error")) or 0),
        review=int(db.scalar(select(func.count()).select_from(ExamSubmission).where(ExamSubmission.status == "review_required")) or 0),
        oldest_wait=_oldest_age(db, ExamAnswer, ExamAnswer.queued_at, [ExamAnswer.grading_status == "queued"], current),
        recent_completed=_max_time(db, ExamAnswer, ExamAnswer.finished_at, ExamAnswer.grading_status == "completed"),
        roles=["judge"], transport="list", queue_name=EXAM_JUDGE_QUEUE,
        extra=_affected_offerings(db, "exam_judge", current),
    )
    # Notebook 内核执行
    add(
        "kernel", "Notebook 内核执行", task_type="kernel_exec",
        pending=int(db.scalar(select(func.count()).select_from(KernelExecution).where(KernelExecution.status == "queued")) or 0),
        running=int(db.scalar(select(func.count()).select_from(KernelExecution).where(KernelExecution.status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(KernelExecution).where(KernelExecution.status == "failed")) or 0),
        review=0,
        oldest_wait=_oldest_age(db, KernelExecution, KernelExecution.created_at, [KernelExecution.status == "queued"], current),
        recent_completed=_max_time(db, KernelExecution, KernelExecution.finished_at, KernelExecution.status == "succeeded"),
        roles=["kernel"], transport="pubsub", queue_name="kernel-executions",
        enabled=bool(getattr(settings, "lab_enabled", True)),
        extra=_affected_offerings(db, "kernel", current),
    )
    # 实验训练/评分/检查
    lab_statuses = ("queued", "running", "recovering")
    kind_rows = db.execute(
        select(LabRun.kind, func.count()).where(LabRun.status.in_(lab_statuses)).group_by(LabRun.kind)
    ).all()
    add(
        "lab_run", "实验训练与评分", task_type="lab_run",
        pending=int(db.scalar(select(func.count()).select_from(LabRun).where(LabRun.status == "queued")) or 0),
        running=int(db.scalar(select(func.count()).select_from(LabRun).where(LabRun.status.in_(("running", "recovering")))) or 0),
        failed=int(db.scalar(select(func.count()).select_from(LabRun).where(LabRun.status == "failed")) or 0),
        review=int(db.scalar(select(func.count()).select_from(LabRun).where(LabRun.status == "needs_review")) or 0),
        oldest_wait=_oldest_age(db, LabRun, LabRun.created_at, [LabRun.status == "queued"], current),
        recent_completed=_max_time(db, LabRun, LabRun.finished_at, LabRun.status == "succeeded"),
        roles=["lab"], transport="pubsub", queue_name="lab-runs",
        enabled=bool(getattr(settings, "lab_enabled", True)),
        details={"by_kind": {str(k): int(v) for k, v in kind_rows}},
        extra=_affected_offerings(db, "lab_run", current),
    )
    # 自主练习判题 / AI
    try:
        practice_diag = practice_queue.queue_diagnostics(
            db, redis_client, max_concurrent=1, limit=5, now=current,
        )
    except Exception:
        practice_diag = {}
    add(
        "practice_judge", "自主练习判题", task_type="practice_judge",
        pending=int(db.scalar(select(func.count()).select_from(PracticeSubmission).where(PracticeSubmission.grading_status.in_(("pending", "queued")))) or 0),
        running=int(db.scalar(select(func.count()).select_from(PracticeSubmission).where(PracticeSubmission.grading_status == "running")) or 0),
        failed=0, review=int(db.scalar(select(func.count()).select_from(PracticeSubmission).where(PracticeSubmission.grading_status == "review_required")) or 0),
        oldest_wait=_oldest_age(db, PracticeSubmission, PracticeSubmission.queued_at, [PracticeSubmission.grading_status == "queued"], current),
        recent_completed=_max_time(db, PracticeSubmission, PracticeSubmission.finished_at, PracticeSubmission.grading_status == "completed"),
        roles=["practice"], transport="list", queue_name=settings.practice_judge_queue_name,
        details={"diagnosis": practice_diag.get("diagnosis") if isinstance(practice_diag, dict) else None},
    )
    practice_ai_cond = (CodeGrade.practice_submission_id.is_not(None),)
    add(
        "practice_ai", "自主练习 AI 评分", task_type="ai_grade_practice",
        pending=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*practice_ai_cond, CodeGrade.status.in_(("pending", "queued")))) or 0),
        running=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*practice_ai_cond, CodeGrade.status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*practice_ai_cond, CodeGrade.status == "failed")) or 0),
        review=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*practice_ai_cond, CodeGrade.status == "review_required")) or 0),
        oldest_wait=_oldest_age(db, CodeGrade, CodeGrade.queued_at, [CodeGrade.practice_submission_id.is_not(None), CodeGrade.status == "queued"], current),
        recent_completed=_max_time(db, CodeGrade, CodeGrade.finished_at, CodeGrade.practice_submission_id.is_not(None), CodeGrade.status == "completed"),
        roles=["practice"], transport="list", queue_name=settings.practice_ai_queue_name,
        enabled=bool(getattr(settings, "ai_enabled", False)),
        extra={"ai_scope": "practice"},
    )
    # 正式 AI 评分
    formal_cond = (CodeGrade.practice_submission_id.is_(None),)
    add(
        "ai_grading", "正式 AI 评分", task_type="ai_grade_formal",
        pending=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*formal_cond, CodeGrade.status.in_(("pending", "queued")))) or 0),
        running=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*formal_cond, CodeGrade.status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*formal_cond, CodeGrade.status == "failed")) or 0),
        review=int(db.scalar(select(func.count()).select_from(CodeGrade).where(*formal_cond, CodeGrade.status == "review_required")) or 0),
        oldest_wait=_oldest_age(db, CodeGrade, CodeGrade.queued_at, [CodeGrade.practice_submission_id.is_(None), CodeGrade.status == "queued"], current),
        recent_completed=_max_time(db, CodeGrade, CodeGrade.finished_at, CodeGrade.practice_submission_id.is_(None), CodeGrade.status == "completed"),
        roles=["ai"], transport="list", queue_name=settings.ai_queue_name,
        enabled=bool(getattr(settings, "ai_enabled", False)),
    )
    # 正式 AI 配置生成
    add(
        "ai_setup", "AI 配置生成与试判", task_type="ai_setup",
        pending=int(db.scalar(select(func.count()).select_from(AiGradingSetupJob).where(AiGradingSetupJob.stage.in_(("queued", "generating_rubric", "generating_test_groups")))) or 0),
        running=int(db.scalar(select(func.count()).select_from(RubricTrialRun).where(RubricTrialRun.status == "running")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(AiGradingSetupJob).where(AiGradingSetupJob.stage == "failed")) or 0),
        review=0,
        oldest_wait=_oldest_age(db, AiGradingSetupJob, AiGradingSetupJob.created_at, [AiGradingSetupJob.stage == "queued"], current),
        recent_completed=_max_time(db, AiGradingSetupJob, AiGradingSetupJob.updated_at, AiGradingSetupJob.stage == "enabled"),
        roles=["ai"], transport="list", queue_name=settings.ai_setup_queue_name,
        enabled=bool(getattr(settings, "ai_enabled", False)),
    )
    # 账号批处理
    add(
        "account_batch", "账号批处理", task_type="account_batch",
        pending=int(db.scalar(select(func.count()).select_from(AdminBatch).where(AdminBatch.status == "queued")) or 0),
        running=int(db.scalar(select(func.count()).select_from(AdminBatch).where(AdminBatch.status.in_(("preparing", "applying")))) or 0),
        failed=int(db.scalar(select(func.count()).select_from(AdminBatch).where(AdminBatch.status == "failed")) or 0),
        review=int(db.scalar(select(func.count()).select_from(AdminBatch).where(AdminBatch.status == "preview")) or 0),
        oldest_wait=_oldest_age(db, AdminBatch, AdminBatch.created_at, [AdminBatch.status == "queued"], current),
        recent_completed=_max_time(db, AdminBatch, AdminBatch.finished_at, AdminBatch.status.in_(("completed", "succeeded"))),
        roles=["account"], transport="pubsub", queue_name="account-batches",
    )
    # 环境镜像构建
    add(
        "environment_build", "环境镜像构建", task_type="environment_build",
        pending=int(db.scalar(select(func.count()).select_from(EnvironmentBuildJob).where(EnvironmentBuildJob.status == "queued")) or 0),
        running=int(db.scalar(select(func.count()).select_from(EnvironmentBuildJob).where(EnvironmentBuildJob.status == "building")) or 0),
        failed=int(db.scalar(select(func.count()).select_from(EnvironmentBuildJob).where(EnvironmentBuildJob.status == "failed")) or 0),
        review=0,
        oldest_wait=_oldest_age(db, EnvironmentBuildJob, EnvironmentBuildJob.created_at, [EnvironmentBuildJob.status == "queued"], current),
        recent_completed=_max_time(db, EnvironmentBuildJob, EnvironmentBuildJob.finished_at, EnvironmentBuildJob.status == "succeeded"),
        roles=["environment_builder"], transport="list", queue_name=settings.env_build_queue_name,
    )

    return {
        "generated_at": current.isoformat(),
        "items": items,
        "workers": workers,
        "summary": {
            "total_pending": sum(i["pending"] for i in items),
            "total_running": sum(i["running"] for i in items),
            "blocked_workloads": [i["workload"] for i in items if i["status"] in ("blocked", "stalled")],
        },
    }


# ── 01.5 实验资源余量与容器归属 ────────────────────────────────────────────


def build_lab_resource_overview(db: Session, settings=None, *, docker_probe: dict | None = None,
                                containers: list[dict] | None = None, now: datetime | None = None) -> dict:
    """Correlate resource leases with live containers and execution states."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = as_utc(now) or utc_now()
    leases = db.scalars(select(LabResourceLease).where(LabResourceLease.key != "__lab_resource_lock__")).all()
    lease_items = []
    used_cpu = used_mem = 0.0
    by_gpu: dict[str, list[dict]] = {}
    counts = {"active": 0, "idle": 0, "starting": 0, "recovering": 0, "pending_reclaim": 0, "unknown_owner": 0}
    lease_keys = set()
    for lease in leases:
        expired = as_utc(lease.expires_at) <= current if lease.expires_at else True
        if expired:
            state = "pending_reclaim"
        elif lease.kind == "kernel":
            state = "active"
        else:
            state = "running"
        if lease.kind == "lock":
            continue
        counts[state] = counts.get(state, 0) + 1
        item = {
            "key": lease.key, "token_prefix": (lease.token or "")[:6], "kind": lease.kind,
            "cpus": float(lease.cpus or 0), "memory_mb": int(lease.memory_mb or 0),
            "gpu": lease.gpu, "expires_at": _iso(lease.expires_at), "expired": expired,
            "state": state, "container_state": "unknown", "container": None,
        }
        lease_items.append(item)
        lease_keys.add(lease.key)
        if not expired:
            used_cpu += float(lease.cpus or 0)
            used_mem += int(lease.memory_mb or 0)
        if lease.gpu:
            by_gpu.setdefault(lease.gpu, []).append(item)

    # Execution states for attribution (KernelExecution / LabRun)
    kernel_counts = dict(db.execute(
        select(KernelExecution.status, func.count()).group_by(KernelExecution.status)
    ).all())
    lab_counts = dict(db.execute(
        select(LabRun.status, func.count()).group_by(LabRun.status)
    ).all())

    docker_info = docker_probe if docker_probe is not None else (probe_docker() if getattr(settings, "judge_use_docker", False) or getattr(settings, "lab_enabled", True) else {"available": False, "reason": "disabled"})
    if containers is None:
        containers_meta = []
        if docker_info.get("available"):
            proc = _run_docker(["ps", "-a", "--no-trunc", "--format", "{{json .}}"], timeout=3.0)
            if proc is not None and proc.returncode == 0:
                for line in (proc.stdout or "").splitlines():
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    containers_meta.append({
                        "name": str(row.get("Names") or "").lstrip("/"),
                        "state": str(row.get("State") or ""),
                        "status": str(row.get("Status") or ""),
                        "image": str(row.get("Image") or ""),
                        "labels": str(row.get("Labels") or ""),
                    })
        containers = containers_meta
    container_names = {c["name"] for c in containers}
    orphan_containers = []
    for c in containers:
        name = c["name"]
        matched = any(name == lease.key or name.endswith(lease.key) or lease.key.endswith(name)
                      or name in lease.key for lease in leases)
        if not matched and (name.startswith(("dai-kernel-", "dai-lab-", "dai-judge-", "lab-", "judge-", "kernel-"))):
            orphan_containers.append(c)
            counts["unknown_owner"] += 1
    for item in lease_items:
        matching = next((c for c in containers if c["name"] == item["key"] or c["name"].endswith(item["key"])
                         or item["key"].endswith(c["name"])), None)
        if matching:
            item["container"] = {"name": matching["name"], "state": matching.get("state")}
            item["container_state"] = matching.get("state") or "unknown"
            if item["container_state"].lower() == "running" and item["expired"]:
                item["state"] = "pending_reclaim"
        elif docker_info.get("available"):
            item["container_state"] = "missing"

    total_cpu = float(getattr(settings, "lab_total_cpus", 4) or 4)
    total_mem = int(getattr(settings, "lab_total_memory_mb", 8192) or 8192)
    interactive_reserved = int(getattr(settings, "lab_interactive_reserved_memory_mb", 2048) or 2048)
    gpu_enabled = bool(getattr(settings, "lab_gpu_enabled", False))
    gpu_devices = [d.strip() for d in str(getattr(settings, "lab_gpu_devices", "") or "").split(",") if d.strip()]

    # Attribution for failures: image missing vs quota vs execution failure.
    failures = db.execute(
        select(KernelExecution.error_code, func.count()).where(KernelExecution.status == "failed").group_by(KernelExecution.error_code)
    ).all()
    lab_failures = db.execute(
        select(LabRun.error_code, func.count()).where(LabRun.status == "failed").group_by(LabRun.error_code)
    ).all()
    failure_codes = {}
    for code, count in list(failures) + list(lab_failures):
        key = str(code or "unknown")
        failure_codes[key] = failure_codes.get(key, 0) + int(count or 0)
    attribution = []
    if used_cpu >= total_cpu or used_mem >= total_mem:
        attribution.append({"cause": "quota_exhausted", "message": "实验资源配额已满，新任务需排队等待"})
    if any("IMAGE" in k.upper() or "IMAGE" in k.upper() for k in failure_codes):
        attribution.append({"cause": "image_missing", "message": "存在因镜像缺失/不可用导致的失败"})
    if "WORKER_LOST" in failure_codes or "TIMEOUT" in failure_codes or "OOM" in failure_codes:
        attribution.append({"cause": "execution_failed", "message": "存在执行中断、超时或退出失败"})
    if gpu_enabled and any(len(v) > 0 for v in by_gpu.values()):
        pass
    if gpu_enabled and any(d not in by_gpu for d in gpu_devices):
        pass  # free devices are listed below

    disk_free_mb = None
    try:
        root = Path(getattr(settings, "lab_storage_path", "."))
        while not root.exists() and root.parent != root:
            root = root.parent
        disk_free_mb = round(shutil.disk_usage(str(root)).free / (1024 * 1024), 1)
    except OSError:
        pass

    return {
        "generated_at": current.isoformat(),
        "docker": docker_info,
        "capacity": {
            "total_cpus": total_cpu, "used_cpus": round(used_cpu, 2),
            "free_cpus": round(max(0.0, total_cpu - used_cpu), 2),
            "total_memory_mb": total_mem, "used_memory_mb": used_mem,
            "free_memory_mb": max(0, total_mem - used_mem),
            "background_memory_budget_mb": max(0, total_mem - interactive_reserved),
            "interactive_reserved_memory_mb": interactive_reserved,
            "max_kernels": int(getattr(settings, "lab_max_kernels", 20) or 20),
            "training_concurrency": int(getattr(settings, "lab_training_concurrency", 1) or 1),
            "min_free_disk_mb": int(getattr(settings, "lab_min_free_disk_mb", 2048) or 2048),
            "disk_free_mb": disk_free_mb,
            "gpu_enabled": gpu_enabled,
            "gpu_devices": [
                {"device": d, "leases": by_gpu.get(d, []), "exclusive_used": bool(by_gpu.get(d))}
                for d in gpu_devices
            ],
        },
        "counts": counts,
        "leases": lease_items,
        "executions": {
            "kernel": {str(k): int(v) for k, v in kernel_counts.items()},
            "lab": {str(k): int(v) for k, v in lab_counts.items()},
        },
        "containers": {
            "available": bool(docker_info.get("available")),
            "total": len(containers),
            "unknown_owner": orphan_containers[:50],
        },
        "failure_codes": failure_codes,
        "attribution": attribution,
        "note": "监控查询只读；处置动作由任务恢复服务执行",
    }


def prune_monitoring_history(session_factory=None, settings=None, *, now: datetime | None = None) -> dict:
    """Expire monitoring history according to configured retention windows."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    current = _naive_utc(now or utc_now())
    minute_cutoff = current - timedelta(hours=int(getattr(settings, "monitoring_metric_retention_hours", 72) or 72))
    hour_cutoff = current - timedelta(days=int(getattr(settings, "monitoring_metric_rollup_days", 90) or 90))
    batch_cutoff = current - timedelta(days=7)
    infra_cutoff = current - timedelta(days=7)
    from app.models import OpsExamSaveEvent, OpsTaskExecution

    deleted: dict[str, int] = {}
    factory = _session_factory(session_factory)
    try:
        with factory() as db:
            deleted["minute_buckets"] = db.query(OpsMetricBucket).filter(
                OpsMetricBucket.granularity == "minute",
                OpsMetricBucket.window_start < minute_cutoff,
            ).delete(synchronize_session=False)
            deleted["hour_buckets"] = db.query(OpsMetricBucket).filter(
                OpsMetricBucket.granularity == "hour",
                OpsMetricBucket.window_start < hour_cutoff,
            ).delete(synchronize_session=False)
            deleted["metric_batches"] = db.query(OpsMetricBatch).filter(
                OpsMetricBatch.received_at < batch_cutoff,
            ).delete(synchronize_session=False)
            deleted["infra_samples"] = db.query(OpsInfraSample).filter(
                OpsInfraSample.sampled_at < infra_cutoff,
            ).delete(synchronize_session=False)
            deleted["exam_save_events"] = db.query(OpsExamSaveEvent).filter(
                OpsExamSaveEvent.occurred_at < infra_cutoff,
            ).delete(synchronize_session=False)
            deleted["task_executions"] = db.query(OpsTaskExecution).filter(
                OpsTaskExecution.created_at < hour_cutoff,
            ).delete(synchronize_session=False)
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("监控历史清理失败: %s", type(exc).__name__)
        return {"error": type(exc).__name__}
    return {"deleted": deleted}


# ── 02.3 请求追踪 ──────────────────────────────────────────────────────────


def trace_request(db: Session, request_id: str, *, limit: int = 100) -> dict:
    """Resolve request id -> logical tasks -> execution attempts -> final states."""
    from app.models import OpsExamSaveEvent, OpsTaskExecution

    rid = (request_id or "").strip()[:80]
    executions = db.scalars(
        select(OpsTaskExecution).where(OpsTaskExecution.request_id == rid)
        .order_by(OpsTaskExecution.id).limit(limit)
    ).all()
    save_events = db.scalars(
        select(OpsExamSaveEvent).where(OpsExamSaveEvent.request_id == rid)
        .order_by(OpsExamSaveEvent.id).limit(limit)
    ).all()
    tasks: dict[tuple[str, str], dict] = {}
    for row in executions:
        key = (row.task_type, row.task_id)
        entry = tasks.setdefault(key, {
            "task_type": row.task_type, "task_id": row.task_id,
            "client_idempotency_key": row.client_idempotency_key,
            "attempts": [], "logical_requests": set(),
        })
        if row.request_id:
            entry["logical_requests"].add(row.request_id)
        entry["attempts"].append({
            "attempt_no": row.attempt_no, "outcome": row.outcome,
            "result_revision": row.result_revision, "worker_role": row.worker_role,
            "execution_instance": row.execution_instance,
            "started_at": _iso(row.started_at), "ended_at": _iso(row.ended_at),
            "error_class": row.error_class,
            "request_id": row.request_id,
        })
    for entry in tasks.values():
        entry["logical_requests"] = sorted(entry["logical_requests"])
        entry["final_outcome"] = entry["attempts"][-1]["outcome"] if entry["attempts"] else None

    chains = []
    for (task_type, task_id), entry in tasks.items():
        all_attempts = db.scalars(
            select(OpsTaskExecution).where(
                OpsTaskExecution.task_type == task_type,
                OpsTaskExecution.task_id == task_id,
            ).order_by(OpsTaskExecution.id).limit(limit)
        ).all()
        ordinal = [{
            "attempt_no": a.attempt_no, "outcome": a.outcome, "update": a.result_revision,
            "result_revision": a.result_revision,
            "worker_role": a.worker_role, "execution_instance": a.execution_instance,
            "started_at": _iso(a.started_at), "ended_at": _iso(a.ended_at),
            "error_class": a.error_class, "request_id": a.request_id,
        } for a in all_attempts]
        chains.append({**entry, "all_attempts": ordinal})

    logs: list[dict] = []
    try:
        from app.api.admin_logs import search_log_records

        logs = search_log_records(request_id=rid, limit=50)
    except Exception:
        logs = []
    return {
        "request_id": rid,
        "found": bool(chains or save_events or logs),
        "tasks": chains,
        "exam_save_events": [{
            "id": e.id, "exam_id": e.exam_id, "submission_id": e.submission_id,
            "question_id": e.question_id, "entry": e.entry, "error_code": e.error_code,
            "outcome": e.outcome, "occurred_at": _iso(e.occurred_at),
            "recovered_at": _iso(e.recovered_at), "recovery_basis": e.recovery_basis,
        } for e in save_events],
        "logs": logs,
    }


__all__ = [
    "flush_metrics_to_db", "query_api_trends", "collect_host_metrics",
    "collect_container_metrics", "collect_mysql_metrics", "collect_redis_metrics",
    "collect_and_store_infra", "latest_infra_overview", "build_service_status",
    "build_queue_overview", "build_lab_resource_overview", "trace_request",
    "collector_status", "reset_monitoring_runtime", "probe_docker",
    "query_infra_history", "prune_monitoring_history", "current_maintenance_record",
]
