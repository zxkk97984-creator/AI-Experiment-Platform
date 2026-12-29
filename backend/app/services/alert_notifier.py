"""Alert notification adapters and delivery worker (plan 02.2).

Supported channels: signed generic webhook, WeCom, DingTalk, Feishu and SMTP.
Secrets are referenced as environment variable names (``*_env``) and resolved
at send time; channel configuration never stores plaintext credentials.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import smtplib
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from urllib.parse import quote_plus, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import OpsAlertEvent, OpsNotificationChannel, OpsNotificationDelivery
from app.logging_config import sanitize_log_text as sanitize_text
from app.services import alert_engine
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.alert_notifier")

CHANNEL_KINDS = ("webhook", "wecom", "dingtalk", "feishu", "smtp")
_ALLOWED_CONFIG_KEYS = {
    "webhook": {"url", "url_env", "secret_env", "headers_env", "method"},
    "wecom": {"url", "url_env"},
    "dingtalk": {"url", "url_env", "secret_env"},
    "feishu": {"url", "url_env", "secret_env"},
    "smtp": {"host", "port", "starttls", "ssl", "username", "username_env",
             "password_env", "from_addr", "to_addrs", "subject_prefix", "timeout_seconds"},
}


class NotificationConfigError(RuntimeError):
    pass


def _env_value(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise NotificationConfigError(f"环境变量 {name} 未设置")
    return value


def resolve_config(config: dict, kind: str) -> dict:
    """Resolve ``*_env`` references into effective values; never mutate stored config."""
    resolved: dict = {}
    for key, value in (config or {}).items():
        if key.endswith("_env"):
            target = key[:-4]
            if isinstance(value, str) and value.strip():
                raw = os.environ.get(value.strip(), "")
                if target == "headers":
                    resolved[target] = json.loads(raw) if raw.strip() else {}
                else:
                    resolved[target] = raw
        else:
            resolved[key] = value
    return resolved


def validate_channel_config(kind: str, config: dict) -> None:
    if kind not in CHANNEL_KINDS:
        raise api_error(422, "CHANNEL_KIND_INVALID", f"不支持的通知渠道类型: {kind}")
    if not isinstance(config, dict):
        raise api_error(422, "CHANNEL_CONFIG_INVALID", "渠道配置必须是对象")
    allowed = _ALLOWED_CONFIG_KEYS[kind]
    for key in config:
        if key not in allowed:
            raise api_error(422, "CHANNEL_CONFIG_INVALID", f"{kind} 渠道不支持配置项: {key}")
        if any(marker in key.lower() for marker in ("secret", "password", "token")) and not key.endswith("_env"):
            raise api_error(422, "CHANNEL_SECRET_INLINE", f"{key} 必须使用 *_env 引用环境变量，不能明文保存")
    if kind == "smtp":
        host = resolve_optional(config, "host")
        if not host:
            raise api_error(422, "CHANNEL_CONFIG_INVALID", "SMTP 渠道必须配置 host")
        to_addrs = config.get("to_addrs")
        if not to_addrs or not isinstance(to_addrs, (list, str)) or not str(to_addrs).strip():
            raise api_error(422, "CHANNEL_CONFIG_INVALID", "SMTP 渠道必须配置收件人 to_addrs")
        return
    url = str(resolve_optional(config, "url") or "").strip()
    if not url:
        raise api_error(422, "CHANNEL_CONFIG_INVALID", "必须配置 url 或 url_env")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise api_error(422, "CHANNEL_URL_INVALID", "通知地址必须是有效的 http/https URL")
    if parsed.username or parsed.password:
        raise api_error(422, "CHANNEL_URL_INVALID", "通知地址不能内嵌凭据")


def resolve_optional(config: dict, key: str):
    if key in config and config[key] not in (None, ""):
        return config[key]
    env_key = f"{key}_env"
    if env_key in config and config[env_key]:
        return os.environ.get(str(config[env_key]).strip(), "")
    return None


def sign_body(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _feishu_signature(secret: str, timestamp: str) -> str:
    """Feishu custom-bot signature: HMAC-SHA256 over empty message keyed by ``timestamp\\nsecret``."""
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def build_payload(event: OpsAlertEvent, phase: str) -> dict:
    """Summary-only notification payload: impact, counts, time, controlled link."""
    return {
        "event_id": event.id,
        "phase": phase,
        "rule_name": event.rule_name,
        "title": event.title,
        "severity": event.severity,
        "status": event.status,
        "scope_type": event.scope_type,
        "scope_id": event.scope_id,
        "summary": sanitize_text(event.summary or ""),
        "occurrence_count": int(event.occurrence_count or 1),
        "first_seen_at": as_utc(event.first_seen_at).isoformat() if event.first_seen_at else None,
        "last_seen_at": as_utc(event.last_seen_at).isoformat() if event.last_seen_at else None,
        "resolved_at": as_utc(event.resolved_at).isoformat() if event.resolved_at else None,
        "link": f"/admin/alerts?event={event.id}",
        "generated_at": utc_now().isoformat(),
    }


def _format_text(payload: dict) -> str:
    phase_label = {"trigger": "触发", "escalation": "升级", "recovery": "恢复"}.get(payload["phase"], payload["phase"])
    return (
        f"[DAI 告警{phase_label}][{payload['severity']}] {payload['title']}\n"
        f"范围：{payload['scope_type']}/{payload['scope_id']}\n"
        f"摘要：{payload['summary']}\n"
        f"次数：{payload['occurrence_count']}  事件编号：{payload['event_id']}\n"
        f"入口：{payload['link']}"
    )


def _post(url: str, body: dict | str, headers: dict | None, timeout: float) -> int:
    # Host proxy environment variables must not hijack internal/test alert delivery.
    with httpx.Client(trust_env=False, timeout=timeout) as client:
        if isinstance(body, str):
            response = client.post(url, content=body.encode("utf-8"), headers=headers or {})
        else:
            response = client.post(url, json=body, headers=headers or {})
    if response.status_code >= 300:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response.status_code


def send_channel_notification(channel: OpsNotificationChannel, payload: dict, settings, *,
                              http_post=None, smtp_factory=None) -> dict:
    timeout = float(getattr(settings, "alert_http_timeout_seconds", 5.0) or 5.0)
    config = resolve_config(channel.config or {}, channel.kind)
    post = http_post or _post
    if channel.kind == "webhook":
        url = str(config.get("url") or "").strip()
        if not url:
            raise NotificationConfigError("webhook url 未配置")
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        headers = {"Content-Type": "application/json", "X-DAI-Event": str(payload["event_id"]),
                   "X-DAI-Phase": str(payload["phase"])}
        extra_headers = config.get("headers") or {}
        if isinstance(extra_headers, dict):
            headers.update({str(k): str(v) for k, v in extra_headers.items()})
        secret = str(config.get("secret") or "")
        if secret:
            headers["X-DAI-Signature"] = sign_body(secret, body.encode("utf-8"))
        status = post(url, body, headers, timeout)
        return {"status_code": status}
    if channel.kind in ("wecom", "dingtalk", "feishu"):
        url = str(config.get("url") or "").strip()
        if not url:
            raise NotificationConfigError(f"{channel.kind} url 未配置")
        text = _format_text(payload)
        if channel.kind == "wecom":
            body = {"msgtype": "markdown", "markdown": {"content": text}}
        elif channel.kind == "dingtalk":
            body = {"msgtype": "text", "text": {"content": text}}
            secret = str(config.get("secret") or "")
            if secret:
                timestamp = str(round(time.time() * 1000))
                sign = quote_plus(base64.b64encode(hmac.new(
                    secret.encode("utf-8"), f"{timestamp}\n{secret}".encode("utf-8"), hashlib.sha256
                ).digest()))
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}timestamp={timestamp}&sign={sign}"
        else:
            body = {"msg_type": "text", "content": {"text": text}}
            secret = str(config.get("secret") or "")
            if secret:
                timestamp = str(int(time.time()))
                body["timestamp"] = timestamp
                body["sign"] = _feishu_signature(secret, timestamp)
        status = post(url, body, {"Content-Type": "application/json"}, timeout)
        return {"status_code": status}
    if channel.kind == "smtp":
        host = str(config.get("host") or "").strip()
        if not host:
            raise NotificationConfigError("SMTP host 未配置")
        port = int(config.get("port") or (465 if config.get("ssl") else 25))
        sender = str(config.get("from_addr") or config.get("username") or "dai-alerts@localhost")
        recipients = config.get("to_addrs")
        if isinstance(recipients, str):
            recipients = [x.strip() for x in recipients.split(",") if x.strip()]
        if not recipients:
            raise NotificationConfigError("SMTP 收件人未配置")
        prefix = str(config.get("subject_prefix") or "[DAI 告警]")
        msg = EmailMessage()
        msg["Subject"] = f"{prefix}[{payload['severity']}] {payload['title']} ({payload['phase']})"
        msg["From"] = sender
        msg["To"] = ", ".join(recipients)
        msg.set_content(_format_text(payload))
        smtp_timeout = float(config.get("timeout_seconds") or timeout)
        if smtp_factory is not None:
            server = smtp_factory(host, port, smtp_timeout)
        elif config.get("ssl"):
            server = smtplib.SMTP_SSL(host, port, timeout=smtp_timeout)
        else:
            server = smtplib.SMTP(host, port, timeout=smtp_timeout)
        try:
            if not config.get("ssl") and config.get("starttls", True):
                server.starttls()
            username = config.get("username")
            password = config.get("password")
            if username and password:
                server.login(str(username), str(password))
            server.send_message(msg)
        finally:
            try:
                server.quit()
            except Exception:
                pass
        return {"status_code": 0}
    raise NotificationConfigError(f"unsupported channel kind: {channel.kind}")


def _max_attempts(settings) -> int:
    return max(1, int(getattr(settings, "alert_notify_max_attempts", 5) or 5))


def deliver_pending_notifications(
    db: Session,
    settings,
    *,
    now: datetime | None = None,
    limit: int = 50,
    transport=None,
    smtp_factory=None,
) -> dict:
    """Deliver due notifications with retry/backoff and silent-period suppression."""
    current = as_utc(now) or utc_now()
    max_attempts = _max_attempts(settings)
    candidates = db.scalars(
        select(OpsNotificationDelivery).where(
            OpsNotificationDelivery.status.in_(("pending", "failed")),
            OpsNotificationDelivery.attempts < max_attempts,
        ).order_by(OpsNotificationDelivery.id).limit(200)
    ).all()
    stats = {"sent": 0, "failed": 0, "retried": 0, "skipped": 0, "dead": 0}
    for delivery in candidates:
        if stats["sent"] + stats["failed"] + stats["skipped"] >= limit:
            break
        due = as_utc(delivery.next_attempt_at)
        if due is not None and due > current:
            continue
        event = db.get(OpsAlertEvent, delivery.event_id)
        channel = db.get(OpsNotificationChannel, delivery.channel_id)
        if event is None or channel is None or not channel.enabled:
            delivery.status = "failed"
            delivery.last_error = "事件或渠道不存在/已禁用"
            delivery.next_attempt_at = None
            stats["skipped"] += 1
            db.commit()
            continue
        silence = alert_engine.active_silence(
            db, rule_name=event.rule_name, scope_type=event.scope_type,
            scope_id=event.scope_id, now=current,
        )
        silent_until = as_utc(event.silent_until)
        if silence is not None:
            silence_ends = as_utc(silence.ends_at)
            if silent_until is None or silence_ends > silent_until:
                silent_until = silence_ends
            event.silent_until = silent_until
            event.suppression_note = f"维护静默：{silence.reason or '无原因'}"
        if silent_until is not None and silent_until > current:
            delivery.next_attempt_at = silent_until
            stats["skipped"] += 1
            db.commit()
            continue
        payload = build_payload(event, delivery.phase)
        try:
            if transport is not None:
                transport(channel, payload)
            else:
                send_channel_notification(channel, payload, settings, smtp_factory=smtp_factory)
            delivery.status = "sent"
            delivery.sent_at = current
            delivery.attempts = int(delivery.attempts or 0) + 1
            delivery.last_error = None
            delivery.next_attempt_at = None
            stats["sent"] += 1
        except Exception as exc:  # noqa: BLE001
            delivery.attempts = int(delivery.attempts or 0) + 1
            delivery.last_error = sanitize_text(f"{type(exc).__name__}: {str(exc)[:160]}")[:255]
            if delivery.attempts >= max_attempts:
                delivery.status = "failed"
                delivery.next_attempt_at = None
                stats["dead"] += 1
            else:
                delivery.status = "pending"
                backoff = min(1800, 30 * (2 ** max(0, delivery.attempts - 1)))
                delivery.next_attempt_at = current + timedelta(seconds=backoff)
                stats["retried"] += 1
            stats["failed"] += 1
        db.commit()
    return stats


def channel_public(channel: OpsNotificationChannel, settings=None) -> dict:
    """Never expose secret values; env references stay referenced."""
    config = {}
    for key, value in (channel.config or {}).items():
        if any(marker in key.lower() for marker in ("secret", "password", "token")) and not key.endswith("_env"):
            config[key] = "***"
        else:
            config[key] = value
    status = "configured" if channel.enabled else "disabled"
    problems = []
    if channel.enabled:
        try:
            if channel.kind == "smtp":
                if not resolve_optional(channel.config or {}, "host"):
                    problems.append("缺少 host")
                resolved_password = resolve_optional(channel.config or {}, "password")
                if "password_env" in (channel.config or {}) and not resolved_password:
                    problems.append("密码环境变量未设置")
            else:
                if not resolve_optional(channel.config or {}, "url"):
                    problems.append("缺少 url 或对应环境变量未设置")
        except Exception as exc:  # noqa: BLE001
            problems.append(type(exc).__name__)
    return {
        "id": channel.id, "name": channel.name, "kind": channel.kind,
        "enabled": bool(channel.enabled), "min_severity": channel.min_severity,
        "config": config, "version": channel.version,
        "status": status, "problems": problems,
        "updated_at": as_utc(channel.updated_at).isoformat() if channel.updated_at else None,
    }
