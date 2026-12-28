"""练习判题队列（批次 5）——独立于正式 ``judge:*`` 队列。

设计契约（照 ``services/judge_queue.py`` / ``services/lab_queue.py`` 范式）：

* **MySQL 是唯一事实源**：任务状态全部落 ``practice_submissions``；
  Redis 只做唤醒（rpush/blpop），Redis 故障时恢复扫描按库内状态重新推送；
* **认领栅栏**：``claim_token`` + ``grading_status='running'`` 条件 UPDATE，
  失去认领的旧运行写不进任何结果（普通判题与 AI 结果都走同一把栅栏）；
* **队列隔离**：本模块只读写 ``practice:judge:queue``，与 ``judge:queue``、
  ``judge:ai:queue`` 无交集——练习积压不占用正式判题容量。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from redis import Redis
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.practice import PracticeProblem, PracticeSubmission

logger = logging.getLogger("dai.practice_queue")

MAX_ATTEMPTS = 3
# 与正式判题一致：必须覆盖最坏 Docker 判题墙钟，只有 Worker 崩溃才会超过它。
STALE_RUNNING_SECONDS = 1800
STALE_QUEUED_SECONDS = 120

WORKER_HEARTBEATS_KEY = "practice:worker:heartbeats"
WORKER_HEARTBEAT_TTL_SECONDS = 45
WORKER_HEARTBEAT_INTERVAL_SECONDS = 10
WORKER_HEARTBEAT_RETENTION_SECONDS = 7 * 24 * 3600
BACKLOG_WARN_SECONDS = 15


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_redis():
    """获取 Redis 客户端（每次创建，避免连接跨 fork 问题；测试 monkeypatch 本函数）。"""
    import redis as _redis

    settings = get_settings()
    return _redis.Redis.from_url(
        settings.redis_url, decode_responses=False,
        socket_connect_timeout=2, socket_timeout=3,
    )


def judge_queue_name() -> str:
    return get_settings().practice_judge_queue_name


def push_submission(redis_client: Redis | None, submission_id: int, attempt: int = 0) -> bool:
    """DB 已落库后的唤醒推送；推送失败返回 False（由恢复扫描补推）。"""
    message = json.dumps({"type": "practice_judge", "id": submission_id, "attempt": attempt})
    try:
        client = redis_client if redis_client is not None else _get_redis()
        client.rpush(judge_queue_name(), message)
        return True
    except Exception:
        logger.warning("Redis 推送失败，练习提交留在 queued 等待恢复扫描: id=%s", submission_id)
        return False


def claim_submission(db: Session, submission_id: int) -> str | None:
    """条件更新 queued → running 并铸造认领 token；非 queued 返回 None（幂等）。"""
    token = secrets.token_urlsafe(32)
    result = db.execute(
        update(PracticeSubmission)
        .execution_options(synchronize_session=False)
        .where(
            PracticeSubmission.id == submission_id,
            PracticeSubmission.grading_status == "queued",
        )
        .values(
            grading_status="running",
            started_at=_utc_now(),
            claim_token=token,
            attempt_count=PracticeSubmission.attempt_count + 1,
        )
    )
    db.commit()
    if result.rowcount == 0:
        return None
    db.info.setdefault("practice_claims", {})[submission_id] = token
    return token


def current_claim_token(db: Session, submission_id: int) -> str | None:
    return (db.info.get("practice_claims") or {}).get(submission_id)


def _forget_claim(db: Session, submission_id: int) -> None:
    claims = db.info.get("practice_claims")
    if claims:
        claims.pop(submission_id, None)


def claim_guard(db: Session, submission_id: int):
    """本会话对该提交的认领栅栏条件；未认领返回 None（写入必须被拒绝）。"""
    token = current_claim_token(db, submission_id)
    if not token:
        return None
    return [
        PracticeSubmission.id == submission_id,
        PracticeSubmission.grading_status == "running",
        PracticeSubmission.claim_token == token,
    ]


def apply_guarded_update(db: Session, submission_id: int, values: dict, *,
                         release_claim: bool = True, stamp_finished: bool = True,
                         bump_revision: bool = True) -> bool:
    """受认领栅栏保护的字段写入（AI 中间态与终态都走这里，绝不裸 ORM 赋值）。"""
    guard = claim_guard(db, submission_id)
    if guard is None:
        logger.warning("拒绝无认领的练习判题写入: id=%s", submission_id)
        db.rollback()
        return False
    payload = dict(values)
    if stamp_finished:
        payload.setdefault("finished_at", _utc_now())
    if release_claim:
        payload["claim_token"] = None
    if bump_revision:
        payload["result_revision"] = PracticeSubmission.result_revision + 1
    result = db.execute(
        update(PracticeSubmission)
        .execution_options(synchronize_session=False)
        .where(*guard)
        .values(**payload)
    )
    if result.rowcount == 0:
        db.rollback()
        logger.warning("练习判题写入被栅栏拒绝（已失去认领）: id=%s", submission_id)
        return False
    # 批次 6：终态写入与激励结算**同一事务**（统计重算 + 徽章补发，见 practice_badge_service）。
    # 中间态（running）在结算函数内部直接返回，不做额外工作。
    from app.services import practice_badge_service

    practice_badge_service.settle_after_terminal_write(db, submission_id)
    db.commit()
    db.expire_all()
    if release_claim:
        _forget_claim(db, submission_id)
    return True


def finish_submission(db: Session, submission_id: int, values: dict) -> bool:
    """终态写入：只有仍持有认领的运行才能落地；结果修订号原子 +1。"""
    return apply_guarded_update(db, submission_id, values)


def heartbeat_submission(db: Session, submission_id: int, *, lease_seconds: int = 120) -> bool:
    """续租：正在判题的长任务不得被恢复扫描当成僵死任务。"""
    guard = claim_guard(db, submission_id)
    if guard is None:
        return False
    result = db.execute(
        update(PracticeSubmission)
        .execution_options(synchronize_session=False)
        .where(*guard)
        .values(lease_until=_utc_now() + timedelta(seconds=lease_seconds))
    )
    db.commit()
    return result.rowcount == 1


def fail_submission(
    db: Session, redis_client: Redis | None, submission_id: int, error: str,
    *, retryable: bool, max_attempts: int = MAX_ATTEMPTS,
) -> None:
    """失败处理：可重试→queued 并重推；否则终态 review_required 且**不写 0 分**。"""
    row = db.get(PracticeSubmission, submission_id)
    if row is None:
        return
    safe = _sanitize(error)
    now = _utc_now()
    if retryable and row.attempt_count < max_attempts:
        guard = claim_guard(db, submission_id)
        if guard is None:
            return
        result = db.execute(
            update(PracticeSubmission)
            .execution_options(synchronize_session=False)
            .where(*guard)
            .values(grading_status="queued", last_error=safe, queued_at=now, claim_token=None)
        )
        if result.rowcount == 0:
            db.rollback()
            return
        db.commit()
        db.expire_all()
        _forget_claim(db, submission_id)
        push_submission(redis_client, submission_id, attempt=row.attempt_count + 1)
        return

    guard = claim_guard(db, submission_id)
    if guard is None:
        return
    result = db.execute(
        update(PracticeSubmission)
        .execution_options(synchronize_session=False)
        .where(*guard)
        .values(
            grading_status="review_required",
            # 平台/基础设施问题绝不折算成学生 0 分：保留已完成的确定性分（可能为空）
            score=PracticeSubmission.deterministic_score,
            last_error=safe,
            claim_token=None,
            finished_at=now,
            result_revision=PracticeSubmission.result_revision + 1,
        )
    )
    if result.rowcount == 0:
        db.rollback()
        return
    # 批次 6：review_required 也是终态；若保留了确定性分则同样结算激励（空分不发徽章）
    from app.services import practice_badge_service

    practice_badge_service.settle_after_terminal_write(db, submission_id)
    db.commit()
    db.expire_all()
    _forget_claim(db, submission_id)


def recover_stale_submissions(db: Session, redis_client: Redis | None) -> dict[str, int]:
    """恢复扫描：queued 超时补推、running 超时重置为 queued（多实例 CAS 安全）。"""
    stats = {"queued_repushed": 0, "running_reset": 0}
    now = _utc_now()

    queued_deadline = now - timedelta(seconds=STALE_QUEUED_SECONDS)
    stale_queued = db.scalars(
        select(PracticeSubmission)
        .execution_options(populate_existing=True)
        .where(
            PracticeSubmission.grading_status == "queued",
            PracticeSubmission.queued_at < queued_deadline,
        )
        .limit(200)
    ).all()
    for row in stale_queued:
        if row.attempt_count >= MAX_ATTEMPTS:
            result = db.execute(
                update(PracticeSubmission)
                .execution_options(synchronize_session=False)
                .where(
                    PracticeSubmission.id == row.id,
                    PracticeSubmission.grading_status == "queued",
                    PracticeSubmission.queued_at == row.queued_at,
                    PracticeSubmission.queued_at < queued_deadline,
                    PracticeSubmission.attempt_count >= MAX_ATTEMPTS,
                )
                .values(
                    grading_status="review_required",
                    score=PracticeSubmission.deterministic_score,
                    last_error=f"超过最大重试次数（{MAX_ATTEMPTS}）：Worker 超时未响应",
                    claim_token=None,
                    finished_at=now,
                    result_revision=PracticeSubmission.result_revision + 1,
                )
            )
            if result.rowcount == 0:
                db.rollback()
                continue
            from app.services import practice_badge_service

            practice_badge_service.settle_after_terminal_write(db, row.id)
            db.commit()
            stats["max_retries_reached"] = stats.get("max_retries_reached", 0) + 1
            continue
        result = db.execute(
            update(PracticeSubmission)
            .execution_options(synchronize_session=False)
            .where(
                PracticeSubmission.id == row.id,
                PracticeSubmission.grading_status == "queued",
                PracticeSubmission.queued_at == row.queued_at,
                # A previous row can expire this object; recheck the cutoff on the current row.
                PracticeSubmission.queued_at < queued_deadline,
                PracticeSubmission.attempt_count < MAX_ATTEMPTS,
            )
            .values(queued_at=now)
        )
        if result.rowcount == 0:
            db.rollback()
            continue
        db.commit()
        push_submission(redis_client, row.id, attempt=row.attempt_count)
        stats["queued_repushed"] += 1

    running_deadline = now - timedelta(seconds=STALE_RUNNING_SECONDS)
    # A long multi-case run may still renew between selection and reset.
    # An unowned AI handoff can retain a timestamp from its former worker.
    no_live_lease = (
        PracticeSubmission.claim_token.is_(None)
        | PracticeSubmission.lease_until.is_(None)
        | (PracticeSubmission.lease_until <= now)
    )
    stale_running = db.scalars(
        select(PracticeSubmission)
        .execution_options(populate_existing=True)
        .where(
            PracticeSubmission.grading_status == "running",
            PracticeSubmission.started_at < running_deadline,
            no_live_lease,
        )
        .limit(200)
    ).all()
    for row in stale_running:
        if row.attempt_count >= MAX_ATTEMPTS:
            result = db.execute(
                update(PracticeSubmission)
                .execution_options(synchronize_session=False)
                .where(
                    PracticeSubmission.id == row.id,
                    PracticeSubmission.grading_status == "running",
                    PracticeSubmission.claim_token.is_not_distinct_from(row.claim_token),
                    PracticeSubmission.started_at < running_deadline,
                    no_live_lease,
                    PracticeSubmission.attempt_count >= MAX_ATTEMPTS,
                )
                .values(
                    grading_status="review_required",
                    score=PracticeSubmission.deterministic_score,
                    last_error=f"超过最大重试次数（{MAX_ATTEMPTS}）：Worker 超时未响应",
                    claim_token=None,
                    finished_at=now,
                    result_revision=PracticeSubmission.result_revision + 1,
                )
            )
            if result.rowcount == 0:
                db.rollback()
                continue
            from app.services import practice_badge_service

            practice_badge_service.settle_after_terminal_write(db, row.id)
            db.commit()
            stats["max_retries_reached"] = stats.get("max_retries_reached", 0) + 1
            continue
        result = db.execute(
            update(PracticeSubmission)
            .execution_options(synchronize_session=False)
            .where(
                PracticeSubmission.id == row.id,
                PracticeSubmission.grading_status == "running",
                # 以认领 token 作栅栏：token 不受 MySQL DATETIME(0) 截断影响
                PracticeSubmission.claim_token.is_not_distinct_from(row.claim_token),
                PracticeSubmission.started_at < running_deadline,
                no_live_lease,
                PracticeSubmission.attempt_count < MAX_ATTEMPTS,
            )
            .values(grading_status="queued", queued_at=now, claim_token=None,
                    last_error="Worker 超时未响应")
        )
        if result.rowcount == 0:
            db.rollback()
            continue
        db.commit()
        push_submission(redis_client, row.id, attempt=row.attempt_count)
        stats["running_reset"] += 1

    if any(stats.values()):
        logger.info("practice_recovery", extra=stats)
    return stats


def queue_depth(redis_client: Redis | None) -> int:
    """练习队列当前深度；异常返回 -1（调用方显式报告不可用）。"""
    try:
        client = redis_client if redis_client is not None else _get_redis()
        return int(client.llen(judge_queue_name()))
    except Exception:
        return -1


def running_count(db: Session) -> int:
    return int(db.scalar(
        select(func.count()).select_from(PracticeSubmission)
        .where(PracticeSubmission.grading_status == "running")
    ) or 0)


def queued_count(db: Session) -> int:
    return int(db.scalar(
        select(func.count()).select_from(PracticeSubmission)
        .where(PracticeSubmission.grading_status == "queued")
    ) or 0)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _decode_str(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _worker_heartbeats_key(queues: tuple[str, ...] | list[str] = ()) -> str:
    """同一 Redis 可挂多个开发库。只匹配同库、同队列的消费者，不存连接串或凭据。"""
    settings = get_settings()
    url = make_url(settings.database_url)
    host = (url.host or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = "localhost"
    port = url.port or (3306 if url.get_backend_name() == "mysql" else None)
    # BLPOP 轮转队列的优先级不会改变 Worker 实际监听的队列集合。
    names = queues or (settings.practice_judge_queue_name, settings.practice_ai_queue_name)
    scope = json.dumps([url.get_backend_name(), host, port, url.database, sorted(names)])
    return f"{WORKER_HEARTBEATS_KEY}:{hashlib.sha256(scope.encode()).hexdigest()[:24]}"


def publish_worker_heartbeat(
    redis_client: Redis | None,
    *,
    worker_id: str,
    active_jobs: int = 0,
    max_concurrent: int = 1,
    queues: tuple[str, ...] | list[str] = (),
    status: str = "online",
    now: datetime | None = None,
    ttl_seconds: int = WORKER_HEARTBEAT_TTL_SECONDS,
) -> bool:
    """上报练习判题 Worker 心跳到 Redis Hash（多 Worker 隔离，不阻塞主循环）。"""
    ts = _as_utc(now) or _utc_now()
    payload = json.dumps({
        "worker_id": worker_id,
        "status": status,
        "updated_at": ts.timestamp(),
        "last_heartbeat_at": ts.isoformat(),
        "ttl_seconds": max(5, int(ttl_seconds)),
        "active_jobs": max(0, int(active_jobs)),
        "max_concurrent": max(1, int(max_concurrent)),
        "queues": [str(q) for q in queues],
    }, ensure_ascii=False, separators=(",", ":"))
    try:
        client = redis_client if redis_client is not None else _get_redis()
        key = _worker_heartbeats_key(queues)
        client.hset(key, worker_id, payload)
        client.expire(key, WORKER_HEARTBEAT_RETENTION_SECONDS)
        return True
    except Exception:
        logger.warning("练习 worker 心跳写入 Redis 失败: worker=%s", worker_id)
        return False


def mark_worker_stopped(
    redis_client: Redis | None,
    *,
    worker_id: str,
    max_concurrent: int = 1,
    queues: tuple[str, ...] | list[str] = (),
    now: datetime | None = None,
) -> bool:
    """Worker 正常退出时立即标记 stopped（保留最近心跳时间戳供排障）。"""
    return publish_worker_heartbeat(
        redis_client,
        worker_id=worker_id,
        active_jobs=0,
        max_concurrent=max_concurrent,
        queues=queues,
        status="stopped",
        now=now,
    )


def worker_health_snapshot(
    redis_client: Redis | None,
    *,
    now: datetime | None = None,
    ttl_seconds: int = WORKER_HEARTBEAT_TTL_SECONDS,
) -> dict[str, Any]:
    """读取练习 Worker 心跳快照；Redis 异常时降级返回 unknown（绝不抛出）。"""
    current = _as_utc(now) or _utc_now()
    current_ts = current.timestamp()
    try:
        client = redis_client if redis_client is not None else _get_redis()
        key = _worker_heartbeats_key()
        raw_map = client.hgetall(key) or {}
    except Exception:
        return {
            "status": "unknown",
            "active_workers": 0,
            "last_heartbeat_at": None,
            "heartbeat_age_seconds": None,
            "redis_available": False,
            "workers": [],
        }

    workers: list[dict[str, Any]] = []
    stale_to_prune: list[str] = []
    latest_ts: float | None = None
    latest_iso: str | None = None

    for raw_key, raw_val in raw_map.items():
        field = _decode_str(raw_key)
        try:
            item = json.loads(_decode_str(raw_val))
        except (ValueError, TypeError):
            continue
        if not isinstance(item, dict):
            continue
        try:
            updated_at = float(item["updated_at"])
            if not math.isfinite(updated_at) or updated_at > current_ts + ttl_seconds:
                continue
            entry_ttl = max(5, int(item.get("ttl_seconds") or ttl_seconds))
            active_jobs = max(0, int(item.get("active_jobs") or 0))
            max_concurrent = max(1, int(item.get("max_concurrent") or 1))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        queues = item.get("queues", [])
        if not isinstance(queues, list) or not all(isinstance(q, str) for q in queues):
            continue
        age_seconds = max(0, int(current_ts - updated_at))
        if age_seconds > WORKER_HEARTBEAT_RETENTION_SECONDS:
            stale_to_prune.append(field)
            continue
        raw_status = str(item.get("status") or "online")
        if raw_status == "stopped":
            effective_status = "stopped"
        elif raw_status == "online" and age_seconds <= entry_ttl:
            effective_status = "online"
        else:
            effective_status = "stale"
        heartbeat_iso = datetime.fromtimestamp(updated_at, tz=timezone.utc).isoformat()
        if latest_ts is None or updated_at > latest_ts:
            latest_ts = updated_at
            latest_iso = heartbeat_iso
        workers.append({
            "worker_id": str(item.get("worker_id") or field),
            "status": effective_status,
            "last_heartbeat_at": str(heartbeat_iso),
            "age_seconds": age_seconds,
            "active_jobs": active_jobs,
            "max_concurrent": max_concurrent,
            "queues": queues,
        })

    if stale_to_prune:
        try:
            client.hdel(key, *stale_to_prune)
        except Exception:
            logger.warning("练习 Worker 历史心跳清理失败")

    order = {"online": 0, "stale": 1, "stopped": 2}
    workers.sort(key=lambda w: (order.get(w["status"], 9), w["age_seconds"]))
    active_workers = sum(1 for w in workers if w["status"] == "online")
    heartbeat_age = max(0, int(current_ts - latest_ts)) if latest_ts is not None else None
    if active_workers > 0:
        overall = "healthy"
    elif latest_iso is not None:
        overall = "stale"
    else:
        overall = "offline"
    return {
        "status": overall,
        "active_workers": active_workers,
        "last_heartbeat_at": latest_iso,
        "heartbeat_age_seconds": heartbeat_age,
        "redis_available": True,
        "workers": workers,
    }


def diagnose_queue(
    *,
    queued: int,
    running: int,
    max_concurrent: int,
    worker: dict[str, Any],
    oldest_waiting_seconds: int | None = None,
    redis_depth: int = -1,
) -> dict[str, str]:
    """根据排队数、运行数、并发上限与 Worker 心跳输出明确的运维诊断结论。"""
    redis_ok = bool(worker.get("redis_available", True))
    active_workers = int(worker.get("active_workers") or 0)
    last_hb = worker.get("last_heartbeat_at")

    if not redis_ok:
        return {
            "code": "REDIS_UNAVAILABLE",
            "severity": "danger" if queued or running else "warning",
            "title": "Redis 不可用，无法确认判题 Worker 状态",
            "message": (
                f"当前有 {queued} 项排队、{running} 项运行（上限 {max_concurrent}），"
                "但无法连接 Redis 读取队列与 Worker 心跳。"
            ),
        }

    if queued > 0:
        if active_workers == 0:
            if last_hb:
                return {
                    "code": "WORKER_HEARTBEAT_STALE",
                    "severity": "danger",
                    "title": "无活跃判题 Worker 心跳（最近心跳已超时或已停止）",
                    "message": (
                        f"队列有 {queued} 项等待、运行 {running} / 上限 {max_concurrent}，"
                        f"但当前无在线练习 Worker（最近心跳：{last_hb}）。"
                        "请检查并启动 practice_worker（DAI_WORKER_ROLE=practice）。"
                    ),
                }
            return {
                "code": "NO_ACTIVE_WORKER",
                "severity": "danger",
                "title": "无活跃判题 Worker 心跳",
                "message": (
                    f"队列有 {queued} 项等待、运行 {running} / 上限 {max_concurrent}，"
                    "未检测到与当前数据库和练习队列匹配的 Worker 心跳。"
                    "请核对 API 和 Worker 的数据库、Redis 及队列配置，再确认 practice_worker 已启动。"
                ),
            }
        if running >= max_concurrent:
            return {
                "code": "AT_CAPACITY",
                "severity": "warning",
                "title": "超过并发上限排队",
                "message": (
                    f"当前运行 {running} / 上限 {max_concurrent}，已达并发上限，"
                    f"其余 {queued} 项按提交顺序排队等待释放槽位。"
                ),
            }
        if oldest_waiting_seconds is not None and oldest_waiting_seconds >= BACKLOG_WARN_SECONDS:
            depth_text = str(redis_depth) if redis_depth >= 0 else "不可用"
            return {
                "code": "WORKER_IDLE_WITH_BACKLOG",
                "severity": "warning",
                "title": "存在空闲并发但排队任务尚未被认领",
                "message": (
                    f"检测到 {active_workers} 个在线 Worker、运行 {running} / 上限 {max_concurrent}，"
                    f"但最久排队任务已等待 {oldest_waiting_seconds} 秒（Redis 队列深度 {depth_text}），"
                    "请检查 Worker 数据库连接、目标库配置或沙箱容器状态。"
                ),
            }
        return {
            "code": "PROCESSING",
            "severity": "info",
            "title": "Worker 正在拉取排队任务",
            "message": (
                f"检测到 {active_workers} 个在线 Worker，正在拉取 {queued} 项排队任务"
                f"（运行 {running} / 上限 {max_concurrent}）。"
            ),
        }

    if running > 0:
        if active_workers == 0:
            return {
                "code": "NO_ACTIVE_WORKER",
                "severity": "danger",
                "title": "存在运行中任务但无活跃判题 Worker 心跳",
                "message": (
                    f"数据库显示 {running} 项处于运行中，但当前无在线练习 Worker 心跳，"
                    "任务可能已中断，将在 Worker 恢复后自动重试。"
                ),
            }
        return {
            "code": "PROCESSING",
            "severity": "info",
            "title": "练习判题正常运行中",
            "message": f"当前 {running} / {max_concurrent} 项判题中，{active_workers} 个练习 Worker 在线。",
        }

    if active_workers == 0:
        return {
            "code": "NO_ACTIVE_WORKER",
            "severity": "warning",
            "title": "无活跃判题 Worker 心跳（当前无积压）",
            "message": "当前队列空闲，但未检测到在线练习 Worker；新的自主练习提交会持续排队，请确认 practice_worker 已启动。",
        }
    return {
        "code": "IDLE",
        "severity": "info",
        "title": "练习判题队列与 Worker 正常",
        "message": f"当前无排队积压，{active_workers} 个练习 Worker 心跳正常。",
    }


def pending_ai_setup_jobs_count(db: Session) -> int:
    from app.models.ai_setup import AiGradingSetupJob

    return int(db.scalar(
        select(func.count()).select_from(AiGradingSetupJob).where(
            AiGradingSetupJob.question_kind == "practice_problem",
            AiGradingSetupJob.stage.in_(("queued", "generating_rubric", "generating_test_groups")),
        )
    ) or 0)


def _task_error_summary(last_error: str | None) -> str | None:
    """容器、SQL 和模型异常可能包含本地路径、连接串或代码，只展示可定位的错误类别。"""
    if not last_error:
        return None
    for category in ("Worker 超时未响应", "题目或评分版本不存在", "评分版本配置错误",
                     "Docker 判题失败", "判题结果不可验证", "AI 评分未完成"):
        if last_error.startswith(category):
            return category
    if last_error.startswith("runner 退出码 "):
        code = last_error.split(":", 1)[0].removeprefix("runner 退出码 ")
        if code.isdigit() and len(code) <= 3:
            return f"判题容器退出码 {code}"
    return "练习判题异常，请按提交 ID 检查 Worker 日志"


def queue_diagnostics(
    db: Session,
    redis_client: Redis | None,
    *,
    max_concurrent: int,
    limit: int = 20,
    now: datetime | None = None,
) -> dict[str, Any]:
    """汇总练习判题队列积压、在途任务列表、Worker 心跳与诊断结论（管理端用量页使用）。"""
    current = _as_utc(now) or _utc_now()
    queued = queued_count(db)
    running = running_count(db)
    pending_ai = pending_ai_setup_jobs_count(db)
    depth = queue_depth(redis_client)
    worker = worker_health_snapshot(redis_client, now=current)

    # 队列恢复会刷新 queued_at，学生从原始提交时刻起的等待不能因此归零。
    # 最久等待覆盖整个队列，不能只从第一页正在显示的任务里挑选。
    anchor = func.coalesce(PracticeSubmission.created_at, PracticeSubmission.queued_at)
    oldest = db.execute(
        select(PracticeSubmission.id, anchor)
        .where(PracticeSubmission.grading_status == "queued")
        .order_by(anchor, PracticeSubmission.id)
        .limit(1)
    ).first() if queued else None
    oldest_waiting_at = _as_utc(oldest[1]) if oldest else None
    oldest_waiting_seconds = (
        max(0, int((current - oldest_waiting_at).total_seconds()))
        if oldest_waiting_at is not None else None
    )

    # 仅取运维需要的字段，不加载提交代码与运行输出。给排队项保留至少一行。
    tasks = select(
        PracticeSubmission.id, PracticeSubmission.problem_id, PracticeProblem.title,
        PracticeSubmission.grading_status, PracticeSubmission.grading_mode,
        PracticeSubmission.created_at, PracticeSubmission.queued_at, PracticeSubmission.started_at,
        PracticeSubmission.attempt_count, PracticeSubmission.last_error,
    ).outerjoin(PracticeProblem, PracticeProblem.id == PracticeSubmission.problem_id)
    running_rows = db.execute(
        tasks.where(PracticeSubmission.grading_status == "running")
        .order_by(PracticeSubmission.started_at, PracticeSubmission.id)
        .limit(max(0, limit - int(bool(queued))))
    ).all()
    queued_rows = db.execute(
        tasks.where(PracticeSubmission.grading_status == "queued")
        .order_by(PracticeSubmission.id)
        .limit(max(0, limit - len(running_rows)))
    ).all()

    active_tasks: list[dict[str, Any]] = []
    for idx, sub in enumerate(running_rows + queued_rows):
        is_running = sub.grading_status == "running"
        created = _as_utc(sub.created_at)
        queued_at = _as_utc(sub.queued_at)
        started = _as_utc(sub.started_at) if is_running else None
        submitted = created or queued_at or started
        attempts = int(sub.attempt_count or 0)
        active_tasks.append({
            "submission_id": sub.id,
            "problem_id": sub.problem_id,
            "problem_title": sub.title,
            "grading_status": sub.grading_status,
            "grading_mode": sub.grading_mode,
            "queue_position": None if is_running else idx - len(running_rows) + 1,
            "created_at": created.isoformat() if created else None,
            "queued_at": queued_at.isoformat() if queued_at else None,
            "started_at": started.isoformat() if started else None,
            "wait_seconds": max(0, int((current - submitted).total_seconds())) if submitted else 0,
            "running_seconds": max(0, int((current - started).total_seconds())) if started else None,
            "attempt_count": attempts,
            "retry_count": max(0, attempts - int(is_running)),
            "last_error": _task_error_summary(sub.last_error),
        })

    diagnosis = diagnose_queue(
        queued=queued,
        running=running,
        max_concurrent=max_concurrent,
        worker=worker,
        oldest_waiting_seconds=oldest_waiting_seconds,
        redis_depth=depth,
    )
    if oldest and not any(task["submission_id"] == oldest.id for task in active_tasks):
        diagnosis["message"] += f" 最久等待的是提交 #{oldest.id}。"
    return {
        "queued": queued,
        "running": running,
        "max_concurrent": max_concurrent,
        "redis_depth": depth,
        "pending_ai_jobs": pending_ai,
        "oldest_waiting_submission_id": oldest.id if oldest else None,
        "oldest_waiting_at": oldest_waiting_at.isoformat() if oldest_waiting_at else None,
        "oldest_waiting_seconds": oldest_waiting_seconds,
        "active_tasks": active_tasks,
        "worker": worker,
        "diagnosis": diagnosis,
        "checked_at": current.isoformat(),
    }


def _sanitize(error: str) -> str:
    import re

    error = re.sub(r"Bearer\s+\S+", "Bearer ***", error)
    error = re.sub(r"sk-[a-zA-Z0-9]+", "sk-***", error)
    return error[:1000]
