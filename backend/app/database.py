from collections import deque
from collections.abc import Generator
import re
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import QueuePool

from .config import get_settings


class Base(DeclarativeBase):
    pass


class TrackingQueuePool(QueuePool):
    """QueuePool that records checkout waits and checkout timeouts (plan 01.3)."""

    def _do_get(self):  # pragma: no cover - exercised through real pool usage
        started = time.perf_counter()
        try:
            connection = super()._do_get()
        except SATimeoutError:
            with _POOL_LOCK:
                _POOL_STATS["checkout_timeouts"] += 1
            raise
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        with _POOL_LOCK:
            _POOL_STATS["checkouts"] += 1
            _POOL_STATS["wait_ms_total"] += elapsed_ms
            if elapsed_ms > _POOL_STATS["wait_ms_max"]:
                _POOL_STATS["wait_ms_max"] = elapsed_ms
        return connection


_POOL_LOCK = threading.Lock()
_POOL_STATS = {
    "checkout_timeouts": 0,
    "checkouts": 0,
    "wait_ms_total": 0.0,
    "wait_ms_max": 0.0,
}

_SLOW_LOCK = threading.Lock()
_SLOW_QUERIES: deque[dict] = deque(maxlen=50)


def reset_database_runtime_stats() -> None:
    with _POOL_LOCK:
        _POOL_STATS.update({"checkout_timeouts": 0, "checkouts": 0, "wait_ms_total": 0.0, "wait_ms_max": 0.0})
    with _SLOW_LOCK:
        _SLOW_QUERIES.clear()


def pool_runtime_stats() -> dict:
    with _POOL_LOCK:
        stats = dict(_POOL_STATS)
    checkouts = stats["checkouts"]
    stats["wait_ms_avg"] = round(stats["wait_ms_total"] / checkouts, 2) if checkouts else None
    stats["wait_ms_total"] = round(stats["wait_ms_total"], 2)
    stats["wait_ms_max"] = round(stats["wait_ms_max"], 2)
    return stats


_SQL_LITERAL_RE = re.compile(r"'(?:''|[^'])*'")
_SQL_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_SQL_SPACE_RE = re.compile(r"\s+")


def _normalize_sql(statement: str) -> str:
    text = _SQL_LITERAL_RE.sub("?", statement or "")
    text = _SQL_NUMBER_RE.sub("?", text)
    text = _SQL_SPACE_RE.sub(" ", text).strip()
    return text[:300]


def slow_query_snapshot(limit: int = 20) -> list[dict]:
    with _SLOW_LOCK:
        return list(_SLOW_QUERIES)[-limit:][::-1]


def _slow_query_threshold_ms() -> float:
    try:
        return float(getattr(get_settings(), "monitoring_slow_query_ms", 1000) or 1000)
    except Exception:
        return 1000.0


def _install_observability(engine) -> None:
    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        context._dai_query_start = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        started = getattr(context, "_dai_query_start", None)
        if started is None:
            return
        duration_ms = (time.perf_counter() - started) * 1000.0
        if duration_ms < _slow_query_threshold_ms():
            return
        entry = {
            "duration_ms": round(duration_ms, 1),
            "sql": _normalize_sql(statement),
            "executemany": bool(executemany),
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        with _SLOW_LOCK:
            _SLOW_QUERIES.append(entry)


def create_engine_from_url(database_url: str, *, settings=None):
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    settings = settings or get_settings()
    pool_kwargs = {}
    if not database_url.startswith("sqlite"):
        # 连接池必须有界且足够大：默认 5+10 会在高并发下排队到超时（见容量验收记录）。
        pool_kwargs = {
            "poolclass": TrackingQueuePool,
            "pool_size": settings.db_pool_size,
            "max_overflow": settings.db_max_overflow,
            "pool_timeout": settings.db_pool_timeout,
            "pool_recycle": settings.db_pool_recycle,
        }
    engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True,
                           **pool_kwargs)
    if engine.dialect.name == "mysql":
        # DATETIME defaults and lease timestamps must share the application's
        # UTC clock even when the MySQL host uses local time.
        @event.listens_for(engine, "connect")
        def _mysql_utc(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("SET SESSION time_zone = '+00:00'")
            finally:
                cursor.close()

    if database_url.startswith("sqlite"):
        # SQLite 默认不强制外键（PRAGMA foreign_keys 默认 OFF），导致测试里
        # 硬编码父 ID 的用例在 SQLite 上「假绿」、到 MySQL 上才 1452 失败。
        # 每个新连接开启外键，让 SQLite 行为与 MySQL 对齐（dev 与测试均受益）。
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        # sqlite3 的旧式事务控制会延迟 BEGIN 到首条 DML。若首条写入在
        # SAVEPOINT 内，RELEASE 就会提前提交，外层 rollback 无法再撤销。
        # 只在缺少真实外层事务时补 BEGIN，不改变普通 SELECT 的锁行为。
        @event.listens_for(engine, "savepoint")
        def _ensure_sqlite_outer_transaction(connection, _name):
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN")

    _install_observability(engine)
    return engine


def sessionmaker_for_engine(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


engine = create_engine_from_url(get_settings().database_url)
SessionLocal = sessionmaker_for_engine(engine)


def get_db_session() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
