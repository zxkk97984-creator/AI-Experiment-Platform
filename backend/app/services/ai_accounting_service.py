"""AI governance, usage ledger, pricing, budgets and bill reconciliation (plan 07).

The ledger records one row per actual provider network attempt keyed by
(logical_call_id, attempt_no) so retries and replays never double-charge.
Writes use short isolated transactions with a bounded retry buffer; failures
keep a recoverable record that is retried before the next write.
"""
from __future__ import annotations

import contextvars
import logging
import threading
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import case, false, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    AiBillReconciliation, AiBudgetConfig, AiPricingVersion, AiUsageLedger,
    AuditEvent, CodeGrade, GradeOverride, User,
)
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.ai_accounting")

AI_MODULES = ("assignment", "exam", "lab", "practice")
FAILURE_OUTCOMES = ("timeout", "rate_limited", "error", "invalid_output", "auth_error")
BUSINESS_OUTCOMES = ("success", "evidence_failed", "not_adopted")
OUTCOME_LABELS = {
    "success": "调用成功",
    "invalid_output": "输出无效",
    "evidence_failed": "证据校验失败",
    "not_adopted": "业务未采用",
    "timeout": "超时",
    "rate_limited": "限流",
    "error": "服务错误",
    "auth_error": "认证失败",
    "blocked": "策略拦截",
}

_REQUEST_ENGINE: contextvars.ContextVar = contextvars.ContextVar("ai_accounting_engine", default=None)
_PENDING_LOCK = threading.Lock()
_PENDING: deque[dict] = deque(maxlen=1000)
_WRITE_STATS = {"written": 0, "duplicates": 0, "failed": 0, "pending_retried": 0}


def bind_accounting_engine(engine) -> None:
    """Bind the current request's DB engine so isolated ledger writes hit it."""
    if engine is not None:
        try:
            _REQUEST_ENGINE.set(engine)
        except Exception:
            pass


def reset_accounting_state() -> None:
    _REQUEST_ENGINE.set(None)
    with _PENDING_LOCK:
        _PENDING.clear()
    for key in _WRITE_STATS:
        _WRITE_STATS[key] = 0


def accounting_write_stats() -> dict:
    with _PENDING_LOCK:
        pending = len(_PENDING)
    return {**_WRITE_STATS, "pending": pending}


def _session_factory(session_factory=None):
    if session_factory is not None:
        return session_factory
    engine = None
    try:
        engine = _REQUEST_ENGINE.get()
    except Exception:
        engine = None
    if engine is not None:
        return lambda: Session(bind=engine, autoflush=False, expire_on_commit=False)
    from app.database import SessionLocal

    return SessionLocal


def provider_for(settings) -> str:
    try:
        host = urlsplit(settings.ai_base_url).hostname or ""
    except Exception:
        host = ""
    return host or "configured"


def _naive(value: datetime | None = None) -> datetime:
    return as_utc(value or utc_now()).replace(tzinfo=None)


def _resolve_pricing_values(db: Session, provider: str, model: str, at: datetime) -> AiPricingVersion | None:
    if not provider or not model:
        return None
    naive_at = _naive(at)
    return db.scalar(
        select(AiPricingVersion).where(
            AiPricingVersion.provider == provider,
            AiPricingVersion.model == model,
            AiPricingVersion.effective_from <= naive_at,
            (AiPricingVersion.effective_to.is_(None)) | (AiPricingVersion.effective_to > naive_at),
        ).order_by(AiPricingVersion.effective_from.desc(), AiPricingVersion.id.desc()).limit(1)
    )


def _resolve_pricing(db: Session, settings, at: datetime) -> AiPricingVersion | None:
    return _resolve_pricing_values(db, provider_for(settings), settings.ai_model, at)


def estimate_cost(pricing: AiPricingVersion | None, prompt_tokens: int, completion_tokens: int) -> Decimal | None:
    if pricing is None:
        return None
    divisor = Decimal(1_000_000) if pricing.unit == "per_1m_tokens" else Decimal(1_000)
    prompt = Decimal(str(pricing.prompt_price or 0)) * Decimal(int(prompt_tokens or 0)) / divisor
    completion = Decimal(str(pricing.completion_price or 0)) * Decimal(int(completion_tokens or 0)) / divisor
    return (prompt + completion).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _write_payload(payload: dict, session_factory=None) -> tuple[bool, int | None, bool]:
    """Write one ledger row. Returns (ok, id, duplicate)."""
    factory = _session_factory(session_factory)
    try:
        with factory() as db:
            existing = db.scalar(
                select(AiUsageLedger.id).where(
                    AiUsageLedger.logical_call_id == payload["logical_call_id"],
                    AiUsageLedger.attempt_no == payload["attempt_no"],
                ).limit(1)
            )
            if existing is not None:
                _WRITE_STATS["duplicates"] += 1
                return True, int(existing), True
            settings = payload.pop("_settings", None)
            at = as_utc(payload.get("created_at")) or utc_now()
            if settings is not None:
                payload["provider"] = payload.get("provider") or provider_for(settings)
                payload["model"] = payload.get("model") or settings.ai_model
            pricing = _resolve_pricing_values(
                db, str(payload.get("provider") or ""), str(payload.get("model") or ""), at,
            )
            prompt_tokens = int(payload.get("prompt_tokens") or 0)
            completion_tokens = int(payload.get("completion_tokens") or 0)
            billed_unknown = bool(payload.get("billed_unknown"))
            usage_missing = bool(payload.get("usage_missing"))
            # 未返回 usage 时不能把 0 token 当成真实 0 元费用：保持未知并进入待核对。
            cost_unknown = billed_unknown or usage_missing
            cost = (estimate_cost(pricing, prompt_tokens, completion_tokens)
                    if pricing is not None and not cost_unknown else None)
            if pricing is not None:
                payload["pricing_version_id"] = pricing.id
            if not cost_unknown and payload.get("outcome") not in ("timeout", "rate_limited", "error", "auth_error"):
                payload["estimated_cost"] = cost
            payload.setdefault("estimated_cost", None)
            payload["created_at"] = _naive(at)
            row = AiUsageLedger(**payload)
            db.add(row)
            db.commit()
            db.refresh(row)
            return True, int(row.id), False
    except IntegrityError:
        _WRITE_STATS["duplicates"] += 1
        return True, None, True
    except Exception as exc:  # noqa: BLE001
        _WRITE_STATS["failed"] += 1
        logger.warning("AI 用量台账写入失败，进入可恢复缓冲: %s", type(exc).__name__)
        return False, None, False


def flush_pending_ledger(session_factory=None) -> int:
    flushed = 0
    with _PENDING_LOCK:
        items = list(_PENDING)
    for item in items:
        ok, _id, _dup = _write_payload(dict(item), session_factory)
        if not ok:
            break
        with _PENDING_LOCK:
            try:
                _PENDING.remove(item)
                flushed += 1
                _WRITE_STATS["pending_retried"] += 1
            except ValueError:
                pass
    return flushed


def record_ai_attempt(
    *,
    settings,
    logical_call_id: str,
    attempt_no: int,
    operation: str,
    outcome: str,
    module: str = "",
    purpose: str = "",
    provider_request_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int | None = None,
    failure_class: str | None = None,
    task_type: str = "",
    task_id: str = "",
    revision: int | None = None,
    billed_unknown: bool = False,
    usage_missing: bool = False,
    provider: str | None = None,
    model: str | None = None,
    session_factory=None,
    now: datetime | None = None,
) -> int | None:
    from app.services.instance_identity import get_instance_identity

    payload = {
        "instance_id": get_instance_identity(settings).instance_id,
        "logical_call_id": str(logical_call_id)[:64],
        "attempt_no": int(attempt_no),
        "provider_request_id": (str(provider_request_id)[:160] if provider_request_id else None),
        "task_type": str(task_type or "")[:40],
        "task_id": str(task_id or "")[:80],
        "revision": revision,
        "module": str(module or "")[:40],
        "purpose": str(purpose or "")[:40],
        "operation": str(operation or "")[:40],
        "provider": str(provider or provider_for(settings))[:60],
        "model": str(model or settings.ai_model)[:100],
        "prompt_tokens": max(0, int(prompt_tokens or 0)),
        "completion_tokens": max(0, int(completion_tokens or 0)),
        "latency_ms": latency_ms,
        "outcome": str(outcome or "success")[:40],
        "failure_class": (str(failure_class)[:60] if failure_class else None),
        "billed_unknown": bool(billed_unknown),
        "usage_missing": bool(usage_missing),
        "created_at": _naive(now),
        "_settings": settings,
    }
    flush_pending_ledger(session_factory)
    ok, row_id, duplicate = _write_payload(dict(payload), session_factory)
    if not ok:
        with _PENDING_LOCK:
            _PENDING.append({**payload, "_settings": None})
        return None
    if not duplicate:
        _WRITE_STATS["written"] += 1
    return row_id


def mark_ledger_outcomes(ledger_ids: list[int], outcome: str, *, session_factory=None) -> int:
    """Update attempt outcomes (evidence_failed / not_adopted) without changing usage."""
    ids = [int(x) for x in (ledger_ids or []) if x]
    if not ids:
        return 0
    try:
        factory = _session_factory(session_factory)
        with factory() as db:
            result = db.execute(
                update(AiUsageLedger).where(AiUsageLedger.id.in_(ids),
                                            AiUsageLedger.outcome == "success")
                .values(outcome=outcome)
            )
            db.commit()
            return int(result.rowcount or 0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI 台账业务结果更新失败: %s", type(exc).__name__)
        return 0


def record_policy_blocked(settings, *, module: str, operation: str, reason: str,
                          session_factory=None) -> None:
    logger.info("ai_policy_blocked", extra={"ai_module": module, "ai_operation": operation, "policy_reason": reason})
    try:
        factory = _session_factory(session_factory)
        with factory() as db:
            db.add(AuditEvent(
                actor_id=None, action="ai.policy_blocked", target_type="ai_module",
                target_id=(module or "unknown")[:80], reason=reason[:500],
                changes={"operation": operation, "reason": reason,
                         "ai_enabled": bool(getattr(settings, "ai_enabled", False)),
                         "allowed_modules": sorted(getattr(settings, "ai_allowed_module_set", set()))},
            ))
            db.commit()
    except Exception:
        pass


def module_gate(settings, module: str | None) -> tuple[bool, str]:
    if not getattr(settings, "ai_enabled", False):
        return False, "外部 AI 总开关关闭（DAI_AI_ENABLED=false）"
    key = getattr(settings, "ai_api_key", None)
    secret = key.get_secret_value() if hasattr(key, "get_secret_value") else key
    if not str(secret or "").strip():
        return False, "未配置 AI API Key"
    normalized = str(module).strip().lower() if module is not None else ""
    if not normalized:
        return False, "未指定 AI 模块（缺少模块归属，禁止外发）"
    if normalized not in AI_MODULES:
        return False, f"AI 模块 {module} 未登记"
    allowed = {
        str(item).strip().lower()
        for item in (getattr(settings, "ai_allowed_module_set", set()) or set())
        if str(item).strip()
    }
    if normalized not in allowed:
        return False, f"模块 {module} 不在允许清单中"
    return True, ""


def ai_status_for_settings(db: Session | None, settings, *, now: datetime | None = None) -> dict:
    current = as_utc(now) or utc_now()
    enabled = bool(getattr(settings, "ai_enabled", False))
    raw_key = getattr(settings, "ai_api_key", None)
    secret_key = raw_key.get_secret_value() if hasattr(raw_key, "get_secret_value") else raw_key
    key_configured = bool(secret_key and str(secret_key).strip())
    allowed = sorted(getattr(settings, "ai_allowed_module_set", set()) & set(AI_MODULES))
    # Credentials alone cannot make any feature usable without an approved module.
    ready = bool(getattr(settings, "ai_ready", False) and allowed)
    disabled = [m for m in AI_MODULES if m not in allowed]
    modules = {}
    for module in AI_MODULES:
        allowed_module = module in allowed
        reasons = []
        if not enabled:
            reasons.append("DAI_AI_ENABLED=false")
        if enabled and not key_configured:
            reasons.append("缺少服务凭据")
        if not allowed_module:
            reasons.append("模块不在允许清单中")
        modules[module] = {
            "module": module, "enabled": bool(enabled and allowed_module),
            "allowed": allowed_module, "configured_ready": bool(ready and allowed_module),
            "affected": not (enabled and allowed_module and ready), "reasons": reasons,
        }
    recent_attempts = 0
    recent_failures = 0
    recent_success = 0
    if db is not None:
        try:
            since = _naive(current - timedelta(minutes=30))
            row = db.execute(
                select(
                    func.count(AiUsageLedger.id),
                    func.coalesce(func.sum(case((AiUsageLedger.outcome.in_(FAILURE_OUTCOMES), 1), else_=0)), 0),
                    func.coalesce(func.sum(case((AiUsageLedger.outcome == "success", 1), else_=0)), 0),
                ).where(AiUsageLedger.created_at >= since)
            ).one()
            recent_attempts, recent_failures, recent_success = int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)
        except Exception:
            pass
    checks = {
        "enabled": enabled,
        "api_key_configured": key_configured,
        "configured_ready": ready,
        "model": settings.ai_model,
        "provider": provider_for(settings),
        "allowed_modules": allowed,
        "disabled_modules": disabled,
        "role": getattr(settings, "worker_role", "api") if not hasattr(settings, "worker_role") else settings.worker_role,
    }
    # 运行角色检查：正式 AI 消费者与练习 AI 队列分别核查。
    # 队列是否启用须同时满足总开关、凭据与相关模块允许清单；有数据库会话时
    # 以真实 Worker 心跳的在线副本及其消费队列为准，不再硬编码 consumer_configured=True。
    workers = None
    heartbeat_error = False
    if db is not None:
        try:
            from app.services.worker_heartbeat import latest_worker_heartbeats

            workers = latest_worker_heartbeats(db, settings)
        except Exception:
            workers = None
            heartbeat_error = True
    queue_specs = (
        ("formal_ai_queue", settings.ai_queue_name, "ai", ("assignment", "exam")),
        ("practice_ai_queue", settings.practice_ai_queue_name, "practice", ("practice",)),
        ("setup_queue", settings.ai_setup_queue_name, "ai",
         ("assignment", "exam", "practice")),
    )
    queue_checks = {}
    for key, queue_name, worker_role, queue_modules in queue_specs:
        module_list = list(queue_modules)
        enabled_modules = [m for m in module_list if m in allowed]
        module_enabled = bool(enabled_modules)
        queue_enabled = bool(enabled and key_configured and module_enabled)
        online_replicas = 0
        heartbeat_at = None
        reason = None
        if not enabled:
            reason = "DAI_AI_ENABLED=false"
        elif not key_configured:
            reason = "缺少服务凭据"
        elif not module_enabled:
            missing = [m for m in module_list if m not in allowed]
            reason = f"相关模块未启用: {', '.join(missing)}"
        if not queue_enabled:
            consumer_configured = False
        elif workers is None:
            consumer_configured = False
            reason = ("读取 Worker 心跳失败" if heartbeat_error
                      else "无法核验 Worker 心跳（未提供数据库会话）")
        else:
            role_info = workers.get(worker_role) or {}
            matching = [
                replica for replica in (role_info.get("replicas") or [])
                if replica.get("alive")
                and queue_name in (replica.get("queues") or [])
            ]
            online_replicas = len(matching)
            heartbeat_at = max(
                (str(replica.get("heartbeat_at") or "") for replica in matching),
                default="",
            ) or None
            consumer_configured = online_replicas > 0
            if not consumer_configured:
                reason = f"没有在线 {worker_role} Worker 消费队列 {queue_name}"
        queue_checks[key] = {
            "queue": queue_name,
            "worker_role": worker_role,
            "modules": module_list,
            "allowed_modules": enabled_modules,
            "module_enabled": module_enabled,
            "ai_enabled": enabled,
            "api_key_configured": key_configured,
            "enabled": queue_enabled,
            "ready": bool(ready and module_enabled),
            "consumer_configured": consumer_configured,
            "online_replicas": online_replicas,
            "heartbeat_at": heartbeat_at,
            "heartbeat_verified": bool(db is not None and workers is not None),
            "reason": reason,
        }
    return {
        "enabled": enabled,
        "ready": ready,
        "configuration_ready": ready,
        "verified_recent_success": bool(recent_success > 0),
        "allowed_modules": allowed,
        "disabled_modules": disabled,
        "model": settings.ai_model,
        "provider": provider_for(settings),
        "modules": modules,
        "checks": checks,
        "queue_checks": queue_checks,
        "recent": {"window_minutes": 30, "attempts": recent_attempts,
                   "failures": recent_failures, "successes": recent_success},
        "affected_features": [
            f"{m}: AI 评分与生成不可用" for m in AI_MODULES if modules[m]["affected"]
        ],
        "data_categories": ["程序代码", "题面与测试约束", "确定性判题结果摘要", "静态分析指标"],
        "retention": "调用台账与费用记录按运维保留策略保存；日志不含源码与答案",
    }


_FIXED_OFFSET_ZONES = {
    "asia/shanghai": timedelta(hours=8),
    "asia/chongqing": timedelta(hours=8),
    "asia/harbin": timedelta(hours=8),
    "asia/hong_kong": timedelta(hours=8),
    "asia/macau": timedelta(hours=8),
    "asia/taipei": timedelta(hours=8),
    "asia/singapore": timedelta(hours=8),
    "asia/tokyo": timedelta(hours=9),
    "asia/seoul": timedelta(hours=9),
    "asia/kolkata": timedelta(hours=5, minutes=30),
    "asia/dubai": timedelta(hours=4),
    "europe/moscow": timedelta(hours=3),
}


def _resolve_timezone(name: str | None):
    text = (name or "UTC").strip() or "UTC"
    if text.upper() in ("UTC", "ETC/UTC", "GMT", "Z"):
        return timezone.utc
    try:
        return ZoneInfo(text)
    except Exception:
        pass
    # 部分 Windows/精简镜像缺少 IANA tzdata：固定偏移时区仍应可用（不含夏令时规则）。
    fixed = _FIXED_OFFSET_ZONES.get(text.lower())
    if fixed is not None:
        return timezone(fixed, name=text)
    import re

    match = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?", text, re.IGNORECASE)
    if match:
        hours = int(match.group(2))
        minutes = int(match.group(3) or 0)
        if hours <= 14 and minutes < 60:
            offset = timedelta(hours=hours, minutes=minutes)
            if match.group(1) == "-":
                offset = -offset
            return timezone(offset, name=text)
    return None


def budget_window(period: str, tz_name: str, now: datetime) -> tuple[datetime, datetime]:
    tz = _resolve_timezone(tz_name) or timezone.utc
    local = as_utc(now).astimezone(tz)
    if period == "monthly":
        start_local = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + (timedelta(days=32 if period == "monthly" else 1))
    if period == "monthly":
        start_local = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = (start_local.replace(day=28) + timedelta(days=4)).replace(day=1)
        end_local = next_month
    return as_utc(start_local), as_utc(end_local)


def _scope_condition(scope: str, model=AiUsageLedger):
    if scope == "global" or not scope:
        return None
    if scope.startswith("module:"):
        return model.module == scope.split(":", 1)[1]
    if scope.startswith("model:"):
        return model.model == scope.split(":", 1)[1]
    if scope.startswith("purpose:"):
        return model.purpose == scope.split(":", 1)[1]
    return model.module == scope


def latest_active_budgets(db: Session) -> list[AiBudgetConfig]:
    rows = db.scalars(
        select(AiBudgetConfig).where(AiBudgetConfig.active.is_(True)).order_by(AiBudgetConfig.id.desc())
    ).all()
    seen = {}
    for row in rows:
        key = (row.scope, row.currency, row.period)
        if key not in seen:
            seen[key] = row
    return list(seen.values())


def _currency(value) -> str:
    name = str(value or "").strip().upper() or "CNY"
    if len(name) > 8:
        raise api_error(422, "CURRENCY_INVALID", "币种不能超过 8 个字符")
    return name


def _fits_amount(value: Decimal, scale: int) -> bool:
    """Check against the stored DECIMAL(18, scale), including rounding overflow."""
    if not value.is_finite() or value.copy_abs() >= 10 ** (18 - scale):
        return False
    try:
        rounded = value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return False
    return rounded.copy_abs() < 10 ** (18 - scale)


def _ledger_currency(currency: str):
    # Keep unpriced attempts visible for reconciliation. They have no known
    # currency or cost, so they can never make a bill match by omission.
    return (AiUsageLedger.pricing_version_id.is_(None)
            | AiUsageLedger.pricing_version_id.in_(
                select(AiPricingVersion.id).where(func.upper(AiPricingVersion.currency) == currency)))


def budget_status(db: Session, settings, *, now: datetime | None = None) -> list[dict]:
    current = as_utc(now) or utc_now()
    items = []
    for budget in latest_active_budgets(db):
        start, end = budget_window(budget.period, budget.timezone, current)
        conditions = [
            AiUsageLedger.created_at >= _naive(start),
            AiUsageLedger.created_at < _naive(end),
            _ledger_currency(_currency(budget.currency)),
        ]
        scope_cond = _scope_condition(budget.scope)
        if scope_cond is not None:
            conditions.append(scope_cond)
        row = db.execute(
            select(
                func.coalesce(func.sum(AiUsageLedger.estimated_cost), 0),
                func.count(AiUsageLedger.id),
                func.coalesce(func.sum(case((
                    (AiUsageLedger.estimated_cost.is_(None))
                    | (AiUsageLedger.usage_missing.is_(True)), 1), else_=0)), 0),
            ).where(*conditions)
        ).one()
        used = float(row[0] or 0)
        amount = float(budget.amount or 0)
        ratio = (used / amount) if amount > 0 else None
        items.append({
            "id": budget.id, "scope": budget.scope, "currency": budget.currency,
            "period": budget.period, "timezone": budget.timezone, "amount": amount,
            "alert_ratios": list(budget.alert_ratios or [0.8, 1.0]),
            "version": int(budget.version or 1), "active": bool(budget.active),
            "used": round(used, 6), "ratio": round(ratio, 4) if ratio is not None else None,
            "window_start": start.isoformat(), "window_end": end.isoformat(),
            "requests": int(row[1] or 0), "unknown_cost_rows": int(row[2] or 0),
        })
    return items


def budget_findings(db: Session, *, settings, now: datetime | None = None) -> list[dict]:
    current = as_utc(now) or utc_now()
    findings = []
    for item in budget_status(db, settings, now=current):
        ratios = sorted(float(r) for r in (item.get("alert_ratios") or [0.8, 1.0]))
        threshold = ratios[0] if ratios else 0.8
        scope_id = f"{item['scope']}:{item['period']}"
        if _currency(item["currency"]) != "CNY":
            scope_id += f":{_currency(item['currency'])}"
        ratio = item.get("ratio")
        if ratio is None:
            continue
        if ratio >= threshold:
            reached = [r for r in ratios if ratio >= r]
            findings.append({
                "triggered": True, "scope_type": "budget", "scope_id": scope_id,
                "summary": f"AI 预算 {item['scope']}（{item['period']}）已使用 {ratio:.0%}（阈值 {threshold:.0%}），"
                           f"估算 {item['used']} / 预算 {item['amount']} {item['currency']}",
                "details": {**item, "reached_ratios": reached},
            })
        else:
            findings.append({
                "triggered": False, "scope_type": "budget", "scope_id": scope_id,
                "summary": f"AI 预算 {item['scope']} 使用率 {ratio:.0%}，回到阈值内",
                "details": {**item},
            })
    return findings


def _module_from_grade(grade: CodeGrade) -> str:
    if grade.practice_submission_id:
        return "practice"
    if grade.exam_answer_id:
        return "exam"
    return "assignment"


def _grade_module_condition(module: str | None):
    """按模块归属过滤 CodeGrade 目标列；lab 等无独立评分目标的模块永不命中。"""
    if not module:
        return None
    if module == "practice":
        return CodeGrade.practice_submission_id.isnot(None)
    if module == "exam":
        return CodeGrade.exam_answer_id.isnot(None)
    if module == "assignment":
        return CodeGrade.submission_id.isnot(None)
    return false()


def ai_overview(db: Session, *, settings, hours: int = 24, module: str | None = None,
                now: datetime | None = None) -> dict:
    current = as_utc(now) or utc_now()
    since = current - timedelta(hours=max(1, int(hours or 24)))
    conditions = [AiUsageLedger.created_at >= _naive(since)]
    if module:
        conditions.append(AiUsageLedger.module == module)
    pricing_map = {p.id: p for p in db.scalars(select(AiPricingVersion)).all()}

    rows = db.execute(
        select(
            AiUsageLedger.module, AiUsageLedger.purpose, AiUsageLedger.model,
            AiUsageLedger.pricing_version_id,
            func.count(AiUsageLedger.id),
            func.count(func.distinct(AiUsageLedger.logical_call_id)),
            func.coalesce(func.sum(AiUsageLedger.prompt_tokens), 0),
            func.coalesce(func.sum(AiUsageLedger.completion_tokens), 0),
            func.coalesce(func.sum(AiUsageLedger.estimated_cost), 0),
            func.coalesce(func.sum(case((AiUsageLedger.billed_unknown.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.usage_missing.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.outcome.in_(FAILURE_OUTCOMES), 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.outcome == "success", 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.outcome == "evidence_failed", 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.outcome == "not_adopted", 1), else_=0)), 0),
            func.coalesce(func.sum(case((AiUsageLedger.outcome.is_(None), 1), else_=0)), 0),
        ).where(*conditions)
        .group_by(AiUsageLedger.module, AiUsageLedger.purpose, AiUsageLedger.model,
                  AiUsageLedger.pricing_version_id)
    ).all()

    # Independent grading results quality per module (review / teacher override).
    # 模块筛选必须同时作用于质量汇总，不能只过滤 AiUsageLedger 台账。
    grade_conditions = [CodeGrade.created_at >= _naive(since), CodeGrade.mode == "active"]
    override_conditions = [GradeOverride.created_at >= _naive(since)]
    module_grade_condition = _grade_module_condition(module)
    if module_grade_condition is not None:
        grade_conditions.append(module_grade_condition)
        override_conditions.append(module_grade_condition)
    grade_rows = db.execute(
        select(
            CodeGrade.practice_submission_id, CodeGrade.exam_answer_id,
            CodeGrade.status, CodeGrade.needs_teacher_review,
        ).where(*grade_conditions)
    ).all()
    quality: dict[str, dict] = {m: {"eligible_results": 0, "review_required": 0} for m in AI_MODULES}
    for practice_id, exam_answer_id, status, needs_review in grade_rows:
        if status not in ("completed", "review_required"):
            continue
        mod = "practice" if practice_id else ("exam" if exam_answer_id else "assignment")
        quality.setdefault(mod, {"eligible_results": 0, "review_required": 0})
        quality[mod]["eligible_results"] += 1
        if status == "review_required" or needs_review:
            quality[mod]["review_required"] += 1
    override_rows = db.execute(
        select(CodeGrade.practice_submission_id, CodeGrade.exam_answer_id, func.count(GradeOverride.id))
        .join(GradeOverride, GradeOverride.code_grade_id == CodeGrade.id)
        .where(*override_conditions)
        .group_by(CodeGrade.practice_submission_id, CodeGrade.exam_answer_id)
    ).all()
    for practice_id, exam_answer_id, count in override_rows:
        mod = "practice" if practice_id else ("exam" if exam_answer_id else "assignment")
        quality.setdefault(mod, {"eligible_results": 0, "review_required": 0})
        quality[mod]["teacher_overrides"] = quality[mod].get("teacher_overrides", 0) + int(count or 0)

    items = []
    costs_by_currency = {}
    totals = {"attempts": 0, "logical_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
              "estimated_cost": 0.0, "billed_unknown": 0, "usage_missing": 0, "priced_missing": 0,
              "failed": 0, "success": 0, "evidence_failed": 0, "not_adopted": 0}
    for (mod, purpose, model, pricing_id, attempts, logical_calls, prompt_tokens,
         completion_tokens, estimated_cost, billed_unknown, usage_missing,
         failed, success_count, evidence_failed, not_adopted, _unknown) in rows:
        attempts = int(attempts or 0)
        priced_missing = 1 if (pricing_id is None and (int(prompt_tokens or 0) + int(completion_tokens or 0)) > 0) else 0
        if pricing_id is None:
            priced_missing = attempts
        pricing = pricing_map.get(pricing_id) if pricing_id else None
        mod_quality = quality.get(mod or "", {"eligible_results": 0, "review_required": 0})
        eligible = int(mod_quality.get("eligible_results") or 0)
        review = int(mod_quality.get("review_required") or 0)
        overrides = int(mod_quality.get("teacher_overrides") or 0)
        item = {
            "module": mod or "",
            "purpose": purpose or "",
            "model": model or "",
            "pricing_version_id": pricing_id,
            "pricing_version": pricing.version if pricing else None,
            "currency": _currency(pricing.currency) if pricing else None,
            "attempts": attempts,
            "logical_calls": int(logical_calls or 0),
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "estimated_cost": round(float(estimated_cost or 0), 6) if pricing else None,
            "billed_unknown": int(billed_unknown or 0),
            "usage_missing": int(usage_missing or 0),
            "priced_missing": priced_missing,
            "failed": int(failed or 0),
            "failure_rate": round(int(failed or 0) / attempts, 4) if attempts else None,
            "success": int(success_count or 0),
            "evidence_failed": int(evidence_failed or 0),
            "not_adopted": int(not_adopted or 0),
            "eligible_results": eligible,
            "review_required": review,
            "review_required_rate": round(review / eligible, 4) if eligible else None,
            "teacher_overrides": overrides,
            "teacher_override_rate": round(overrides / eligible, 4) if eligible else None,
        }
        items.append(item)
        totals["attempts"] += attempts
        totals["logical_calls"] += int(logical_calls or 0)
        totals["prompt_tokens"] += int(prompt_tokens or 0)
        totals["completion_tokens"] += int(completion_tokens or 0)
        if pricing:
            currency = item["currency"]
            costs_by_currency[currency] = costs_by_currency.get(currency, Decimal(0)) + Decimal(str(estimated_cost or 0))
        totals["billed_unknown"] += int(billed_unknown or 0)
        totals["usage_missing"] += int(usage_missing or 0)
        totals["priced_missing"] += priced_missing
        totals["failed"] += int(failed or 0)
        totals["success"] += int(success_count or 0)
        totals["evidence_failed"] += int(evidence_failed or 0)
        totals["not_adopted"] += int(not_adopted or 0)
    items.sort(key=lambda x: (x["module"], x["purpose"], x["model"]))
    totals["cost_by_currency"] = {unit: round(float(cost), 6) for unit, cost in sorted(costs_by_currency.items())}
    if len(costs_by_currency) > 1:
        totals["currency"] = totals["estimated_cost"] = None
    else:
        totals["currency"] = next(iter(costs_by_currency), "CNY")
        totals["estimated_cost"] = totals["cost_by_currency"].get(totals["currency"], 0.0)
    totals["failure_rate"] = round(totals["failed"] / totals["attempts"], 4) if totals["attempts"] else None
    total_eligible = sum(int(q.get("eligible_results") or 0) for q in quality.values())
    total_review = sum(int(q.get("review_required") or 0) for q in quality.values())
    total_overrides = sum(int(q.get("teacher_overrides") or 0) for q in quality.values())
    totals["eligible_results"] = total_eligible
    totals["review_required"] = total_review
    totals["review_required_rate"] = round(total_review / total_eligible, 4) if total_eligible else None
    totals["teacher_overrides"] = total_overrides
    totals["teacher_override_rate"] = round(total_overrides / total_eligible, 4) if total_eligible else None

    backlog = []
    try:
        from app.services.monitoring_service import build_queue_overview

        queues = build_queue_overview(db, None, settings, now=current)
        for item in queues.get("items", []):
            if item["workload"] in ("ai_grading", "practice_ai", "ai_setup"):
                backlog.append({
                    "workload": item["workload"], "label": item["label"], "status": item["status"],
                    "pending": item["pending"], "running": item["running"],
                    "pending_review": item["pending_review"],
                    "oldest_wait_seconds": item["oldest_wait_seconds"],
                    "online_replicas": item["worker"]["online_replicas"],
                    "recent_completed_at": item["recent_completed_at"],
                    "enabled": item["enabled"],
                })
    except Exception:
        backlog = []

    pricing_rows = db.scalars(select(AiPricingVersion).order_by(AiPricingVersion.id.desc()).limit(100)).all()
    reconciliations = db.scalars(
        select(AiBillReconciliation).order_by(AiBillReconciliation.id.desc()).limit(20)
    ).all()
    return {
        "generated_at": current.isoformat(),
        "window": {"hours": int(hours or 24), "from": since.isoformat(), "to": current.isoformat()},
        "status": ai_status_for_settings(db, settings, now=current),
        "summary": totals,
        "items": items,
        "backlog": backlog,
        "budgets": budget_status(db, settings, now=current),
        "pricing": [_pricing_public(p) for p in pricing_rows],
        "recent_reconciliations": [_reconciliation_public(r, settings) for r in reconciliations],
    }


# ── Governance CRUD ─────────────────────────────────────────────────────────


def _pricing_public(row: AiPricingVersion) -> dict:
    return {
        "id": row.id, "provider": row.provider, "model": row.model, "currency": row.currency,
        "unit": row.unit, "prompt_price": float(row.prompt_price or 0),
        "completion_price": float(row.completion_price or 0), "version": row.version,
        "effective_from": as_utc(row.effective_from).isoformat() if row.effective_from else None,
        "effective_to": as_utc(row.effective_to).isoformat() if row.effective_to else None,
        "note": row.note,
    }


def _reconciliation_public(row: AiBillReconciliation, settings=None) -> dict:
    usage = row.provider_usage or {}
    provider_amount = usage.get("amount")
    platform = float(row.platform_estimated or 0)
    adjustment = float(row.adjustment or 0)
    difference = None
    if provider_amount is not None:
        try:
            difference = round(float(provider_amount) - platform - adjustment, 6)
        except (TypeError, ValueError):
            difference = None
    return {
        "id": row.id,
        "period_start": as_utc(row.period_start).isoformat() if row.period_start else None,
        "period_end": as_utc(row.period_end).isoformat() if row.period_end else None,
        "provider": row.provider, "model": row.model,
        "provider_usage": usage,
        "currency": usage.get("currency"),
        "platform_estimated": platform,
        "missing_usage_count": int(row.missing_usage_count or 0),
        "pending_items": row.pending_items or [],
        "adjustment": adjustment, "adjustment_reason": row.adjustment_reason,
        "difference": difference,
        "status": row.status,
        "reconciled_by_id": row.reconciled_by_id,
        "created_at": as_utc(row.created_at).isoformat() if row.created_at else None,
    }


def list_pricing(db: Session) -> list[dict]:
    return [_pricing_public(p) for p in db.scalars(select(AiPricingVersion).order_by(AiPricingVersion.id)).all()]


def create_pricing_version(db: Session, *, actor: User | None, payload: dict) -> dict:
    provider = str(payload.get("provider") or "").strip()
    model = str(payload.get("model") or "").strip()
    version = str(payload.get("version") or "").strip()
    if not provider or not model or not version:
        raise api_error(422, "PRICING_FIELDS_REQUIRED", "供应方、模型与版本必填")
    if len(provider) > 60 or len(model) > 100 or len(version) > 40:
        raise api_error(422, "PRICING_FIELDS_INVALID", "供应方、模型或版本名称过长")
    currency = _currency(payload.get("currency"))
    unit = str(payload.get("unit") or "per_1k_tokens")
    if unit not in ("per_1k_tokens", "per_1m_tokens"):
        raise api_error(422, "PRICING_UNIT_INVALID", "计价单位必须是 per_1k_tokens 或 per_1m_tokens")
    try:
        prompt_price = Decimal(str(payload.get("prompt_price", 0)))
        completion_price = Decimal(str(payload.get("completion_price", 0)))
        if not _fits_amount(prompt_price, 8) or not _fits_amount(completion_price, 8):
            raise ValueError("non-finite")
    except Exception:
        raise api_error(422, "PRICING_VALUE_INVALID", "单价必须是数字")
    if prompt_price < 0 or completion_price < 0:
        raise api_error(422, "PRICING_VALUE_INVALID", "单价不能为负数")
    if db.scalar(select(AiPricingVersion.id).where(
        AiPricingVersion.provider == provider, AiPricingVersion.model == model,
        AiPricingVersion.version == version,
    )):
        raise api_error(409, "PRICING_VERSION_EXISTS", "该供应方与模型的计价版本已存在")
    effective_from = payload.get("effective_from")
    if effective_from:
        try:
            effective_from_dt = _naive(datetime.fromisoformat(str(effective_from).replace("Z", "+00:00")))
        except ValueError:
            raise api_error(422, "PRICING_TIME_INVALID", "生效时间格式无效")
    else:
        effective_from_dt = _naive(utc_now())
    # MySQL DATETIME rounds fractional seconds; truncate so a version created
    # now is immediately effective for attempts in the same second.
    effective_from_dt = effective_from_dt.replace(microsecond=0)
    # Close previous open-ended version for the same provider+model without changing its prices.
    previous = db.scalar(
        select(AiPricingVersion).where(
            AiPricingVersion.provider == provider, AiPricingVersion.model == model,
            AiPricingVersion.effective_to.is_(None),
        ).order_by(AiPricingVersion.effective_from.desc())
    )
    if previous is not None and previous.effective_from and effective_from_dt >= previous.effective_from:
        # Equal timestamps (same second after MySQL-safe truncation) still supersede
        # the previous version immediately; resolution orders by id desc.
        previous.effective_to = effective_from_dt
    row = AiPricingVersion(
        provider=provider, model=model, currency=currency, unit=unit,
        prompt_price=prompt_price, completion_price=completion_price,
        effective_from=effective_from_dt, effective_to=None, version=version,
        note=str(payload.get("note") or "")[:255],
    )
    db.add(row)
    db.flush()
    db.add(AuditEvent(
        actor_id=actor.id if actor else None, action="ai.pricing.create",
        target_type="ai_pricing_version", target_id=str(row.id),
        reason="新增计价版本",
        changes={"provider": provider, "model": model, "version": version,
                 "prompt_price": str(prompt_price), "completion_price": str(completion_price)},
    ))
    db.commit()
    db.refresh(row)
    return _pricing_public(row)


def list_budgets(db: Session, *, settings=None, now: datetime | None = None) -> list[dict]:
    statuses = budget_status(db, settings, now=now)
    rows = db.scalars(select(AiBudgetConfig).order_by(AiBudgetConfig.id.desc())).all()
    out = []
    status_by_key = {(s["scope"], s["currency"], s["period"]): s for s in statuses}
    for row in rows:
        status = status_by_key.get((row.scope, row.currency, row.period), {}) if row.active else {}
        out.append({
            "id": row.id, "scope": row.scope, "currency": row.currency, "period": row.period,
            "timezone": row.timezone, "amount": float(row.amount or 0),
            "alert_ratios": list(row.alert_ratios or []), "version": int(row.version or 1),
            "active": bool(row.active),
            "used": status.get("used"), "ratio": status.get("ratio"),
        })
    return out


def upsert_budget_config(db: Session, *, actor: User | None, payload: dict) -> dict:
    scope = str(payload.get("scope") or "global").strip()[:80] or "global"
    currency = _currency(payload.get("currency"))
    period = str(payload.get("period") or "monthly")
    if period not in ("daily", "monthly"):
        raise api_error(422, "BUDGET_PERIOD_INVALID", "预算周期必须是 daily 或 monthly")
    try:
        amount = Decimal(str(payload.get("amount")))
        if not _fits_amount(amount, 4):
            raise ValueError("non-finite")
    except Exception:
        raise api_error(422, "BUDGET_AMOUNT_INVALID", "预算金额必须是数字")
    if amount < 0:
        raise api_error(422, "BUDGET_AMOUNT_INVALID", "预算金额不能为负数")
    tz_name = str(payload.get("timezone") or "UTC").strip()[:60] or "UTC"
    if _resolve_timezone(tz_name) is None:
        raise api_error(422, "BUDGET_TIMEZONE_INVALID", "时区无效")
    ratios = payload.get("alert_ratios") or [0.8, 1.0]
    if not isinstance(ratios, list):
        raise api_error(422, "BUDGET_RATIOS_INVALID", "提醒比例必须是数组")
    cleaned = []
    for value in ratios:
        try:
            ratio = float(value)
        except (TypeError, ValueError):
            continue
        if 0 < ratio <= 10 and ratio not in cleaned:
            cleaned.append(ratio)
    if not cleaned:
        raise api_error(422, "BUDGET_RATIOS_INVALID", "提醒比例无效")
    current_versions = [
        int(v or 0) for v in db.scalars(
            select(AiBudgetConfig.version).where(
                AiBudgetConfig.scope == scope, AiBudgetConfig.currency == currency,
                AiBudgetConfig.period == period,
            )
        ).all()
    ]
    next_version = max(current_versions, default=0) + 1
    for row in db.scalars(select(AiBudgetConfig).where(
        AiBudgetConfig.scope == scope, AiBudgetConfig.currency == currency,
        AiBudgetConfig.period == period, AiBudgetConfig.active.is_(True),
    )).all():
        row.active = False
    row = AiBudgetConfig(
        scope=scope, currency=currency, timezone=tz_name, period=period,
        amount=amount, alert_ratios=sorted(cleaned), version=next_version,
        active=True, updated_by_id=actor.id if actor else None,
    )
    db.add(row)
    db.flush()
    db.add(AuditEvent(
        actor_id=actor.id if actor else None, action="ai.budget.update",
        target_type="ai_budget", target_id=f"{scope}:{period}",
        reason="更新 AI 预算配置",
        changes={"amount": str(amount), "currency": currency, "period": period,
                 "version": next_version, "alert_ratios": sorted(cleaned)},
    ))
    db.commit()
    db.refresh(row)
    return {
        "id": row.id, "scope": row.scope, "currency": row.currency, "period": row.period,
        "timezone": row.timezone, "amount": float(row.amount or 0),
        "alert_ratios": list(row.alert_ratios or []), "version": row.version, "active": True,
    }


def list_reconciliations(db: Session) -> list[dict]:
    rows = db.scalars(select(AiBillReconciliation).order_by(AiBillReconciliation.id.desc()).limit(100)).all()
    return [_reconciliation_public(r) for r in rows]


def reconcile_bill(db: Session, *, actor: User | None, payload: dict) -> dict:
    try:
        start = as_utc(datetime.fromisoformat(str(payload.get("period_start")).replace("Z", "+00:00")))
        end = as_utc(datetime.fromisoformat(str(payload.get("period_end")).replace("Z", "+00:00")))
    except Exception:
        raise api_error(422, "RECONCILE_PERIOD_INVALID", "结算区间必须是 ISO-8601 时间")
    if end <= start:
        raise api_error(422, "RECONCILE_PERIOD_INVALID", "结算结束时间必须晚于开始时间")
    provider = str(payload.get("provider") or "")[:60]
    model = str(payload.get("model") or "")[:100]
    provider_usage = payload.get("provider_usage") or {}
    if not isinstance(provider_usage, dict):
        raise api_error(422, "RECONCILE_USAGE_INVALID", "供应方账单记录必须是对象")
    try:
        adjustment = Decimal(str(payload.get("adjustment") or 0))
        if not _fits_amount(adjustment, 6):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise api_error(422, "RECONCILE_ADJUSTMENT_INVALID", "调整金额无效或超出范围")
    if provider_usage.get("amount") is not None:
        try:
            if not _fits_amount(Decimal(str(provider_usage["amount"])), 6):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise api_error(422, "RECONCILE_USAGE_INVALID", "供应方账单金额无效或超出范围")
    conditions = [
        AiUsageLedger.created_at >= _naive(start),
        AiUsageLedger.created_at < _naive(end),
    ]
    if provider:
        conditions.append(AiUsageLedger.provider == provider)
    if model:
        conditions.append(AiUsageLedger.model == model)
    currency = str(payload.get("currency") or provider_usage.get("currency") or "").strip()
    if not currency:
        currencies = db.scalars(
            select(func.upper(AiPricingVersion.currency)).join(
                AiUsageLedger, AiUsageLedger.pricing_version_id == AiPricingVersion.id
            ).where(*conditions).distinct().limit(2)
        ).all()
        if len(currencies) > 1:
            raise api_error(422, "RECONCILE_CURRENCY_REQUIRED", "该区间包含多个币种，请指定账单币种分别核对")
        currency = currencies[0] if currencies else "CNY"
    currency = _currency(currency)
    conditions.append(_ledger_currency(currency))
    provider_usage = {**provider_usage, "currency": currency}
    estimated = float(db.scalar(
        select(func.coalesce(func.sum(AiUsageLedger.estimated_cost), 0)).where(*conditions)
    ) or 0)
    missing_condition = (
        (AiUsageLedger.usage_missing.is_(True)) | (AiUsageLedger.estimated_cost.is_(None))
    )
    missing_usage_count = int(db.scalar(
        select(func.count(AiUsageLedger.id)).where(*conditions, missing_condition)
    ) or 0)
    missing_rows = db.scalars(
        select(AiUsageLedger).where(
            *conditions,
            missing_condition,
        ).order_by(AiUsageLedger.id.desc()).limit(200)
    ).all()
    pending_items = [{
        "logical_call_id": row.logical_call_id, "attempt_no": row.attempt_no,
        "module": row.module, "purpose": row.purpose, "model": row.model,
        "outcome": row.outcome, "usage_missing": bool(row.usage_missing),
        "billed_unknown": bool(row.billed_unknown),
        "estimated_cost": float(row.estimated_cost) if row.estimated_cost is not None else None,
        "reason": "计量缺失" if row.estimated_cost is None else "未知费用",
    } for row in missing_rows[:50]]
    difference = None
    if provider_usage.get("amount") is not None:
        try:
            difference = round(float(provider_usage["amount"]) - estimated - float(adjustment), 6)
        except (TypeError, ValueError):
            difference = None
    status = "matched" if difference is not None and abs(difference) < 0.01 and not pending_items else "pending"
    row = AiBillReconciliation(
        period_start=_naive(start), period_end=_naive(end), provider=provider, model=model,
        provider_usage=provider_usage, platform_estimated=estimated,
        missing_usage_count=missing_usage_count, pending_items=pending_items,
        adjustment=adjustment, adjustment_reason=str(payload.get("adjustment_reason") or "")[:500],
        status=status, reconciled_by_id=actor.id if actor else None,
    )
    db.add(row)
    db.flush()
    db.add(AuditEvent(
        actor_id=actor.id if actor else None, action="ai.bill.reconcile",
        target_type="ai_bill_reconciliation", target_id=str(row.id),
        reason=str(payload.get("adjustment_reason") or "账单核对")[:500],
        changes={"status": status, "platform_estimated": estimated,
                 "adjustment": str(adjustment), "difference": difference,
                 "missing_usage_count": missing_usage_count},
    ))
    db.commit()
    db.refresh(row)
    return _reconciliation_public(row)


__all__ = [
    "AI_MODULES", "FAILURE_OUTCOMES", "bind_accounting_engine", "reset_accounting_state",
    "record_ai_attempt", "flush_pending_ledger", "mark_ledger_outcomes",
    "record_policy_blocked", "module_gate", "ai_status_for_settings",
    "budget_status", "budget_findings", "ai_overview",
    "list_pricing", "create_pricing_version", "list_budgets",
    "upsert_budget_config", "list_reconciliations", "reconcile_bill",
    "estimate_cost", "provider_for",
]
