#!/usr/bin/env python3
"""Independent external uptime probe for the operations plan 02.2.

Runs in a separate failure domain (or on a separate host/cron) and checks the
public homepage, `/api/v1/health/ready`, plus collector/alert-evaluator
freshness through the restricted `/api/v1/health/ops` endpoint.  It keeps its
own state file and notification target, so a full main-site/database/cache
outage still delivers alerts.  `--watchdog` is the second observation path
that alerts when the probe itself stops updating its state file.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _http_get(url: str, timeout: float, headers: dict | None = None) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read(4096) if exc.fp else b""
    except Exception as exc:  # noqa: BLE001
        return 0, {}, f"{type(exc).__name__}: {exc}".encode("utf-8")


def check_targets(args) -> list[dict]:
    checks: list[dict] = []
    frontend = args.frontend_url.rstrip("/")
    api = args.api_url.rstrip("/")
    status, _headers, _body = _http_get(frontend + "/", args.timeout)
    checks.append({"name": "frontend_homepage", "ok": status == 200,
                   "detail": f"HTTP {status or 'error'}"})
    status, _headers, body = _http_get(f"{api}/api/v1/health/ready", args.timeout)
    checks.append({"name": "api_ready", "ok": status == 200,
                   "detail": f"HTTP {status or 'error'}"})
    if args.ops_token_env:
        token = os.environ.get(args.ops_token_env, "").strip()
        if not token:
            checks.append({"name": "ops_health", "ok": False,
                           "detail": f"环境变量 {args.ops_token_env} 未设置"})
        else:
            status, _headers, body = _http_get(
                f"{api}/api/v1/health/ops", args.timeout,
                headers={"X-Ops-Report-Token": token},
            )
            ok = status == 200
            detail = f"HTTP {status or 'error'}"
            if ok:
                try:
                    data = json.loads(body.decode("utf-8"))
                    ok = data.get("status") == "ok"
                    detail = json.dumps({
                        "collector": data.get("collector", {}).get("healthy"),
                        "evaluator": data.get("evaluator", {}).get("healthy"),
                    }, ensure_ascii=False)
                except ValueError:
                    ok = False
                    detail = "响应不是 JSON"
            checks.append({"name": "ops_health", "ok": ok, "detail": detail})
    else:
        checks.append({"name": "ops_health", "ok": True, "skipped": True,
                       "detail": "未配置 --ops-token-env，跳过采集/评估新鲜度检查"})
    return checks


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def send_probe_notification(payload: dict, *, url: str, secret: str, timeout: float) -> bool:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-DAI-Probe": "external-uptime"}
    if secret:
        headers["X-DAI-Signature"] = _sign(secret, body)
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except Exception:  # noqa: BLE001
        return False


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"checks": {}, "updated_at": None, "overall": "unknown"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"checks": {}, "updated_at": None, "overall": "unknown"}


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def run_probe(args) -> tuple[dict, int]:
    state_path = Path(args.state)
    previous = load_state(state_path)
    checks = check_targets(args)
    overall = "healthy" if all(c.get("ok") for c in checks if not c.get("skipped")) else "unhealthy"
    prev_checks = previous.get("checks", {})
    transitions = []
    for item in checks:
        if item.get("skipped"):
            continue
        prev = prev_checks.get(item["name"], {}).get("ok")
        if prev is not None and bool(prev) != bool(item["ok"]):
            transitions.append({"name": item["name"], "from": "ok" if prev else "failed",
                                "to": "ok" if item["ok"] else "failed"})
    state = {
        "updated_at": _now(),
        "overall": overall,
        "checks": {c["name"]: {"ok": bool(c.get("ok")), "detail": c.get("detail"),
                               "checked_at": _now()} for c in checks if not c.get("skipped")},
        "previous_overall": previous.get("overall"),
        "transitions": transitions,
        "notification_sent": False,
    }
    notify_needed = previous.get("overall") != overall or bool(transitions)
    if args.notify and notify_needed:
        url_env = args.notify_url_env or "DAI_EXTERNAL_PROBE_WEBHOOK_URL"
        secret_env = args.notify_secret_env or "DAI_EXTERNAL_PROBE_WEBHOOK_SECRET"
        url = os.environ.get(url_env, "").strip()
        if url:
            payload = {
                "source": "external-uptime-probe",
                "phase": "recovery" if overall == "healthy" else "trigger",
                "overall": overall,
                "checked_at": state["updated_at"],
                "checks": state["checks"],
                "transitions": transitions,
            }
            state["notification_sent"] = send_probe_notification(
                payload, url=url, secret=os.environ.get(secret_env, ""), timeout=args.timeout,
            )
        else:
            state["notification_error"] = f"环境变量 {url_env} 未设置"
    atomic_write_json(state_path, state)
    result = {"mode": "probe", **state}
    return result, (0 if overall == "healthy" else 1)


def run_watchdog(args) -> tuple[dict, int]:
    state_path = Path(args.state)
    if not state_path.exists():
        result = {"mode": "watchdog", "ok": False, "reason": "probe_state_missing",
                  "checked_at": _now(), "state": str(state_path)}
    else:
        age = max(0, int(time.time() - state_path.stat().st_mtime))
        ok = age <= args.watchdog_max_age
        result = {"mode": "watchdog", "ok": ok, "state_age_seconds": age,
                  "max_age_seconds": args.watchdog_max_age, "checked_at": _now(),
                  "reason": None if ok else "probe_state_stale"}
    if not result["ok"] and args.notify:
        url_env = args.watchdog_url_env or "DAI_PROBE_WATCHDOG_WEBHOOK_URL"
        secret_env = args.watchdog_secret_env or "DAI_PROBE_WATCHDOG_WEBHOOK_SECRET"
        url = os.environ.get(url_env, "").strip()
        if url:
            result["notification_sent"] = send_probe_notification(
                {"source": "external-probe-watchdog", "phase": "trigger",
                 "overall": "unhealthy", "detail": result},
                url=url, secret=os.environ.get(secret_env, ""), timeout=args.timeout,
            )
        else:
            result["notification_error"] = f"环境变量 {url_env} 未设置"
    if args.notify and result["ok"] and args.notify_recovery:
        url_env = args.watchdog_url_env or "DAI_PROBE_WATCHDOG_WEBHOOK_URL"
        url = os.environ.get(url_env, "").strip()
        if url:
            result["notification_sent"] = send_probe_notification(
                {"source": "external-probe-watchdog", "phase": "recovery",
                 "overall": "healthy", "detail": result},
                url=url, secret=os.environ.get(args.watchdog_secret_env or "DAI_PROBE_WATCHDOG_WEBHOOK_SECRET", ""),
                timeout=args.timeout,
            )
    return result, (0 if result["ok"] else 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-url", default=os.environ.get("DAI_PROBE_FRONTEND_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--api-url", default=os.environ.get("DAI_PROBE_API_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--ops-token-env", default=os.environ.get("DAI_PROBE_OPS_TOKEN_ENV", ""))
    parser.add_argument("--state", default=str(Path.home() / ".dai-external-probe" / "state.json"))
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--notify", action="store_true", help="发生状态变化时发送站外通知")
    parser.add_argument("--notify-url-env", default="DAI_EXTERNAL_PROBE_WEBHOOK_URL")
    parser.add_argument("--notify-secret-env", default="DAI_EXTERNAL_PROBE_WEBHOOK_SECRET")
    parser.add_argument("--watchdog", action="store_true", help="检查探针状态文件是否超时未更新")
    parser.add_argument("--watchdog-max-age", type=int, default=300)
    parser.add_argument("--watchdog-url-env", default="DAI_PROBE_WATCHDOG_WEBHOOK_URL")
    parser.add_argument("--watchdog-secret-env", default="DAI_PROBE_WATCHDOG_WEBHOOK_SECRET")
    parser.add_argument("--notify-recovery", action="store_true")
    args = parser.parse_args(argv)
    result, code = (run_watchdog(args) if args.watchdog else run_probe(args))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
