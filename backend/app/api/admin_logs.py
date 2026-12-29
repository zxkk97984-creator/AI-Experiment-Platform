"""管理员运维日志——直读本进程组的轮转日志文件（JSON 行）。

仅具备 monitoring:view 运维权限的管理员可访问（无显式授权记录的管理员
保持默认全部权限）。读取范围严格限定在配置的 log_dir 内，杜绝路径穿越；
内容由 JsonFormatter 脱敏（凭据、源码与答案不入日志）。支持按角色来源、
时间段、级别、请求编号与任务编号筛选。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db
from app.errors import api_error
from app.models import User
from app.services.ops_permissions import require_ops_permission

logger = logging.getLogger("dai.admin_logs")

router = APIRouter(prefix="/admin/logs", tags=["管理员运维日志"])

_LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
# api 与六个 Worker 入口的实际角色文件名（不含扩展名）。
_KNOWN_SOURCES = (
    "api", "worker", "ai-worker", "kernel-worker", "lab-worker",
    "practice-worker", "account-worker", "environment-builder",
)
_MAX_READ_BYTES = 8 * 1024 * 1024


def _safe_source(source: str) -> str:
    if source not in _KNOWN_SOURCES:
        raise api_error(422, "INVALID_SOURCE", f"日志来源必须是 {'/'.join(_KNOWN_SOURCES)}")
    return source


def _resolve_file(log_dir: str, source: str, rotated: int | None) -> Path:
    """解析日志文件路径——只允许 log_dir 下的 dai-{source}.log[.N]，防路径穿越。"""
    base = Path(log_dir).resolve()
    name = f"dai-{source}.log" if rotated is None else f"dai-{source}.log.{int(rotated)}"
    path = (base / name).resolve()
    if path.parent != base:
        raise api_error(422, "INVALID_PATH", "非法日志路径")
    if rotated is not None and rotated < 1:
        raise api_error(422, "INVALID_ROTATED", "轮转序号必须 >= 1")
    return path


def _tail_json_lines(path: Path, max_bytes: int) -> list[dict]:
    """读取文件末尾 max_bytes 字节并按行解析 JSON；无法解析的行静默跳过。"""
    if not path.exists():
        return []
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        chunk = fh.read().decode("utf-8", errors="replace")
    records = []
    for line in chunk.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue  # 半行（正在写入）或非 JSON 行
        if isinstance(record, dict):
            records.append(record)
    return records


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise api_error(422, "INVALID_TIME", "时间参数必须是 ISO-8601 格式")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _record_time(record: dict) -> datetime | None:
    raw = record.get("ts")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _filter_records(
    records: list[dict], *, level: str | None, keyword: str,
    from_dt: datetime | None, to_dt: datetime | None,
    request_id: str | None, task_id: str | None,
) -> list[dict]:
    min_level = _LEVEL_ORDER.get(level) if level else None
    filtered = []
    for record in records:
        rec_level = str(record.get("level", "")).upper()
        if min_level is not None and _LEVEL_ORDER.get(rec_level, 0) < min_level:
            continue
        if keyword:
            haystack = f"{record.get('message', '')} {record.get('logger', '')} {record.get('rid', '')} {record.get('task_id', '')}".lower()
            if keyword not in haystack:
                continue
        if from_dt is not None or to_dt is not None:
            ts = _record_time(record)
            if ts is None:
                continue
            if from_dt is not None and ts < from_dt:
                continue
            if to_dt is not None and ts > to_dt:
                continue
        if request_id:
            if request_id not in (str(record.get("rid") or ""), str(record.get("client_rid") or "")):
                continue
        if task_id:
            if str(record.get("task_id") or "") != task_id:
                continue
        filtered.append(record)
    return filtered


def _query_source(
    log_dir: str, *, source: str, rotated: int | None, level: str | None,
    keyword: str, from_dt: datetime | None, to_dt: datetime | None,
    request_id: str | None, task_id: str | None, limit: int,
    newest_first: bool = True,
) -> tuple[list[dict], Path, int]:
    path = _resolve_file(log_dir, source, rotated)
    records = _tail_json_lines(path, max_bytes=_MAX_READ_BYTES)
    filtered = _filter_records(
        records, level=level, keyword=keyword, from_dt=from_dt, to_dt=to_dt,
        request_id=request_id, task_id=task_id,
    )
    if newest_first:
        filtered.reverse()
    size = path.stat().st_size if path.exists() else 0
    return filtered[:limit], path, size


def search_log_records(
    *, request_id: str | None = None, task_id: str | None = None,
    keyword: str = "", level: str | None = None, limit: int = 50,
    settings: Settings | None = None,
) -> list[dict]:
    """Search across all enabled log files (used by request trace)."""
    if settings is None:
        try:
            settings = get_settings()
        except Exception:
            return []
    log_dir = (settings.log_dir or "").strip()
    if not log_dir:
        return []
    level = level.upper() if level else None
    results: list[dict] = []
    for source in _KNOWN_SOURCES:
        try:
            items, _path, _size = _query_source(
                log_dir, source=source, rotated=None, level=level, keyword=keyword,
                from_dt=None, to_dt=None, request_id=request_id, task_id=task_id,
                limit=limit,
            )
        except Exception:
            continue
        for item in items:
            results.append({**item, "_source": source})
    results.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    return results[:limit]


@router.get("")
def list_logs(
    source: str = Query(default="api"),
    level: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    rotated: int | None = Query(default=None, ge=1, le=99),
    from_ts: str | None = Query(default=None, alias="from"),
    to_ts: str | None = Query(default=None, alias="to"),
    request_id: str | None = Query(default=None, max_length=80),
    task_id: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("monitoring:view")),
    settings: Settings = Depends(get_settings),
):
    """按来源/级别/时间/请求或任务编号查询日志，时间倒序返回。"""
    _safe_source(source)
    if level is not None and level.upper() not in _LEVEL_ORDER:
        raise api_error(422, "INVALID_LEVEL", "级别必须是 DEBUG/INFO/WARNING/ERROR/CRITICAL")
    level = level.upper() if level else None
    from_dt = _parse_time(from_ts)
    to_dt = _parse_time(to_ts)
    if from_dt and to_dt and from_dt > to_dt:
        raise api_error(422, "INVALID_TIME_RANGE", "开始时间不能晚于结束时间")
    keyword = (q or "").strip().lower()

    log_dir = (settings.log_dir or "").strip()
    if not log_dir:
        return {
            "items": [], "total": 0, "source": source, "rotated": rotated,
            "file": None, "file_size": 0,
        }
    path = _resolve_file(log_dir, source, rotated)
    records = _tail_json_lines(path, max_bytes=_MAX_READ_BYTES)
    filtered = _filter_records(
        records, level=level, keyword=keyword, from_dt=from_dt, to_dt=to_dt,
        request_id=(request_id or "").strip() or None,
        task_id=(task_id or "").strip() or None,
    )
    filtered.reverse()  # 最新在前
    return {
        "items": filtered[:limit],
        "total": len(filtered),
        "source": source,
        "rotated": rotated,
        "file": path.name,
        "file_size": path.stat().st_size if path.exists() else 0,
    }


@router.get("/files")
def list_log_files(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_ops_permission("monitoring:view")),
    settings: Settings = Depends(get_settings),
):
    """列出可用日志文件（当前 + 轮转副本），供前端切换。"""
    files = []
    log_dir = (settings.log_dir or "").strip()
    base = Path(log_dir).resolve() if log_dir else None
    if base and base.is_dir():
        for source in _KNOWN_SOURCES:
            for path in sorted(base.glob(f"dai-{source}.log*"), reverse=True):
                if path.is_file():
                    files.append({
                        "source": source,
                        "name": path.name,
                        "rotated": _rotated_index(path.name),
                        "size": path.stat().st_size,
                        "modified_at": path.stat().st_mtime,
                    })
    return {"items": files}


def _rotated_index(name: str) -> int | None:
    if name.endswith(".log"):
        return None
    suffix = name.rsplit(".", 1)[-1]
    return int(suffix) if suffix.isdigit() else None
