"""Run ``python -m app.worker.lab_worker`` on the Docker execution node.

The database is authoritative. Redis merely wakes idle polling, so a Redis
outage does not lose work. Threads allow configured concurrent jobs, each with
its own independent DB heartbeat and fenced completion.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

import redis
from sqlalchemy import func, select, update

from app.config import get_settings
from app.database import SessionLocal
from app.models.lab import LabRun, LabRegradeBatch
from app.services.lab_queue import (
    ClaimScanState, LeaseGuard, LeaseLost, RecoveryScanState, RunCancelled,
    claim_run, finish_run, recover_runs,
)
from app.services.lab_recovery_service import scan_recoveries
from app.services.lab_runtime import stop_run_containers
from app.services.lab_stage_check_service import (StageCheckScanState, scan_runtime_state,
                                                  scan_stage_checks)

logger = logging.getLogger("dai.lab_worker")


def _process(session_factory, run_id, token, settings):
    from app.services.lab_processing import process_run

    try:
        with LeaseGuard(session_factory, run_id, token, settings) as guard:
            guard.assert_owned()
            process_run(session_factory, run_id, token, settings)
    except LeaseLost:
        logger.info("Run %s abandoned after losing its lease", run_id)
    except RunCancelled:
        if stop_run_containers(run_id, token, settings):
            with session_factory() as db:
                finish_run(db, run_id, token, "cancelled")
                db.commit()
    except Exception:
        logger.exception("Run %s interrupted; durable recovery will retry", run_id)
        # Never complete or free capacity speculatively. Recovery stops the
        # exact container before releasing or handing the work to another node.
        with session_factory() as db:
            now = db.scalar(select(func.now()))
            db.execute(update(LabRun).where(LabRun.id == run_id,
                LabRun.lease_token == token, LabRun.status == "running",
            ).values(lease_until=now))
            db.commit()


def main():
    settings = get_settings()
    logging.basicConfig(level=logging.INFO)
    if not settings.lab_enabled:
        logger.info("Lab worker is disabled")
        return
    client = redis.Redis.from_url(settings.redis_url, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=3)
    from app.services.worker_heartbeat import WorkerHeartbeat

    heartbeat = WorkerHeartbeat(
        "lab", ["lab-runs"], settings=settings,
        session_factory=SessionLocal, redis_client=client,
    )
    heartbeat.start()
    subscription = None
    futures = set()
    scan = ClaimScanState()
    recovery_scan = RecoveryScanState()
    batch_scan = RecoveryScanState()
    # 分关自动检查的数据库可恢复游标：Kernel worker 只负责写证据与终态，
    # lab worker 每轮扫描「已成功的关卡执行」补建检查任务，不依赖内联回调。
    stage_scan = StageCheckScanState()
    lost_scan = StageCheckScanState()
    pool = ThreadPoolExecutor(max_workers=settings.lab_training_concurrency + 1,
        thread_name_prefix="lab-job")
    try:
        from app.services.maintenance_service import consumption_paused

        while True:
            futures = {future for future in futures if not future.done()}
            heartbeat.sync_active(len(futures))
            if consumption_paused(settings, session_factory=SessionLocal):
                time.sleep(1)
                continue
            try:
                with SessionLocal() as db:
                    recover_runs(db, settings, recovery_scan)
                # 恢复批次推进：逐格重跑前置代码并核对终态。
                with SessionLocal() as db:
                    scan_recoveries(db, settings)
                # 自动检查兜底扫描：成功执行 → stage_check 任务（数据库去重）。
                with SessionLocal() as db:
                    scan_stage_checks(db, settings, stage_scan)
                # 内核丢失 → 运行环境标记需要恢复，学生走「一键恢复前置状态」。
                with SessionLocal() as db:
                    scan_runtime_state(db, settings, lost_scan)
                with SessionLocal() as db:
                    # A long-running first page must not hide completed batches.
                    pending = select(LabRegradeBatch.id).where(LabRegradeBatch.status == "running")
                    batches = batch_scan.page(db, pending, LabRegradeBatch.id, page_size=20)
                for batch_id, in batches:
                    from app.services.lab_grading import refresh_regrade_batch
                    with SessionLocal() as db:
                        refresh_regrade_batch(db, batch_id)
                        db.commit()
                claimed = None
                if len(futures) < settings.lab_training_concurrency + 1:
                    with SessionLocal() as db:
                        claimed = claim_run(db, settings, scan)
                if claimed:
                    futures.add(pool.submit(_process, SessionLocal, *claimed, settings))
                    heartbeat.sync_active(len(futures))
                    continue
                if subscription is None:
                    subscription = client.pubsub(ignore_subscribe_messages=True)
                    subscription.subscribe("lab-runs")
                subscription.get_message(timeout=min(2, settings.lab_queue_poll_seconds))
            except redis.exceptions.RedisError:
                if subscription is not None:
                    try:
                        subscription.close()
                    except redis.exceptions.RedisError:
                        pass
                subscription = None
                time.sleep(min(2, settings.lab_queue_poll_seconds))
            except Exception:
                logger.exception("Lab worker poll failed; jobs remain in database")
                time.sleep(min(5, settings.lab_queue_poll_seconds))
    except KeyboardInterrupt:
        logger.info("Lab worker is shutting down after current jobs")
    finally:
        heartbeat.stop()
        if subscription is not None:
            subscription.close()
        client.close()
        pool.shutdown(wait=True)


if __name__ == "__main__":
    from app.logging_config import setup_logging

    _settings = get_settings()
    setup_logging(_settings.environment, process_name="lab-worker", settings=_settings)
    main()
