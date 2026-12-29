#!/usr/bin/env python3
"""Verify HTTPS gateway, trusted proxy chain and internal access boundaries (plan 03.2).

Static checks validate the manifest, nginx trust template and security header
policy.  Active checks (with --base-url) probe the real public entry: TLS
certificate validity, security headers, API build/instance identity headers,
unauthenticated internal endpoints, and optional internal port reachability.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import ssl
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

REQUIRED_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "SAMEORIGIN",
}
INTERNAL_BLOCKED_PATHS = (
    "/api/v1/metrics",
    "/api/v1/metrics/prometheus",
    "/api/v1/admin/monitoring/overview",
    "/api/v1/admin/logs",
)


def check_nginx_template(template_path: Path, nginx_conf_path: Path) -> list[dict]:
    results = []
    conf = nginx_conf_path.read_text(encoding="utf-8", errors="replace") if nginx_conf_path.exists() else ""
    template = template_path.read_text(encoding="utf-8", errors="replace") if template_path.exists() else ""
    results.append({
        "name": "nginx_trust_headers",
        "ok": "proxy_set_header X-Forwarded-For $remote_addr" in conf
        and "proxy_set_header X-Forwarded-For $remote_addr" in template,
        "detail": "内层 Nginx 覆盖客户端来源字段，仅透传真实 peer / real_ip 还原后的地址",
    })
    results.append({
        "name": "nginx_no_hsts_inner_layer",
        "ok": "Strict-Transport-Security" not in conf.replace("不设置 HSTS", "").replace("绝不在此设置 HSTS", ""),
        "detail": "内层 HTTP 配置不设置 HSTS（由 HTTPS 终止层负责）",
    })
    results.append({
        "name": "nginx_trust_placeholder",
        "ok": "__DAI_GATEWAY_REAL_IP__" in template,
        "detail": "模板仅由登记网关 CIDR 渲染 real_ip；未配置时保留默认直连行为",
    })
    results.append({
        "name": "nginx_upload_and_long_task_timeouts",
        "ok": "client_max_body_size" in conf and "proxy_read_timeout 600s" in conf,
        "detail": "上传大小限制与长任务读取超时在入口生效",
    })
    return results


def check_manifest_network(manifest: dict) -> list[dict]:
    network = (manifest or {}).get("network") or {}
    results = []
    trusted = str(network.get("trusted_proxy_cidrs") or "")
    results.append({
        "name": "trusted_proxy_cidrs",
        "ok": bool(trusted.strip()) and "0.0.0.0/0" not in trusted and "::/0" not in trusted,
        "detail": f"可信代理范围: {trusted or '未配置'}",
    })
    internal = set(network.get("internal_only_services") or [])
    results.append({
        "name": "mysql_redis_internal_only",
        "ok": {"mysql", "redis"} <= internal,
        "detail": "MySQL 与 Redis 仅位于内部网络",
    })
    cors = str(network.get("cors_origins") or "")
    results.append({
        "name": "cors_no_wildcard",
        "ok": bool(cors) and "*" not in cors and "localhost" not in cors,
        "detail": "CORS 仅允许真实前端域名",
    })
    termination = str(network.get("https_termination") or "")
    results.append({
        "name": "https_termination_declared",
        "ok": termination in ("school-gateway", "container-proxy"),
        "detail": f"HTTPS 终止方式: {termination or '未声明'}",
    })
    return results


def check_tls_certificate(host: str, port: int = 443, timeout: float = 5.0) -> dict:
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
                not_after = ssl.cert_time_to_seconds(cert["notAfter"])
                days_left = (not_after - dt.datetime.now(dt.timezone.utc).timestamp()) / 86400
                issuer = {k: v for item in cert.get("issuer", ()) for k, v in item}
                subject = {k: v for item in cert.get("subject", ()) for k, v in item}
                san = [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"]
                return {
                    "name": "tls_certificate",
                    "ok": days_left > 0,
                    "detail": f"证书有效，剩余 {days_left:.1f} 天",
                    "days_left": round(days_left, 2),
                    "issuer": issuer.get("commonName"),
                    "subject": subject.get("commonName"),
                    "san": san,
                    "warning": days_left < 14,
                }
    except Exception as exc:  # noqa: BLE001
        return {"name": "tls_certificate", "ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def check_security_headers(headers: dict, *, https: bool) -> list[dict]:
    lowered = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    results = []
    for name, expected in REQUIRED_HEADERS.items():
        value = lowered.get(name, "")
        results.append({"name": f"header_{name}", "ok": value.lower() == expected.lower(),
                        "detail": f"{name}={value or '<missing>'}"})
    csp = lowered.get("content-security-policy-report-only", "")
    results.append({"name": "header_csp_report_only", "ok": "default-src" in csp,
                    "detail": "CSP report-only 存在且不启用强制阻断"})
    results.append({"name": "header_referrer_policy", "ok": "strict-origin" in lowered.get("referrer-policy", ""),
                    "detail": f"Referrer-Policy={lowered.get('referrer-policy', '<missing>')}"})
    if https:
        hsts = lowered.get("strict-transport-security", "")
        results.append({"name": "header_hsts_external", "ok": bool(hsts), "detail": f"HSTS={hsts or '<missing>'}（由 HTTPS 终止层设置）"})
    return results


def probe_boundary(client: httpx.Client, *, base_url: str, expected_version: str | None = None,
                   expected_instance: str | None = None, https: bool = False) -> list[dict]:
    results = []
    try:
        home = client.get(f"{base_url}/")
        results.append({"name": "frontend_homepage", "ok": home.status_code == 200,
                        "detail": f"GET / -> {home.status_code}"})
        results.extend(check_security_headers(dict(home.headers), https=https))
    except Exception as exc:  # noqa: BLE001
        results.append({"name": "frontend_homepage", "ok": False, "detail": f"{type(exc).__name__}: {exc}"})
        return results

    for path, expect in (("/api/v1/health/live", 200), ("/api/v1/health/ready", 200)):
        try:
            resp = client.get(f"{base_url}{path}")
            ok = resp.status_code == expect
            detail = f"GET {path} -> {resp.status_code}"
            if ok:
                version = resp.headers.get("x-api-version")
                instance = resp.headers.get("x-instance-id")
                if expected_version and version != expected_version:
                    ok = False
                    detail += f"（版本不一致: {version} != {expected_version}）"
                if expected_instance and instance != expected_instance:
                    ok = False
                    detail += f"（实例不一致: {instance} != {expected_instance}）"
            results.append({"name": f"health{path}", "ok": ok, "detail": detail})
        except Exception as exc:  # noqa: BLE001
            results.append({"name": f"health{path}", "ok": False, "detail": f"{type(exc).__name__}: {exc}"})

    for path in INTERNAL_BLOCKED_PATHS:
        try:
            resp = client.get(f"{base_url}{path}")
            ok = resp.status_code in (401, 403, 404)
            results.append({"name": f"boundary{path}", "ok": ok,
                            "detail": f"匿名访问 {path} -> {resp.status_code}（必须拒绝）"})
        except Exception as exc:  # noqa: BLE001
            results.append({"name": f"boundary{path}", "ok": False, "detail": f"{type(exc).__name__}: {exc}"})

    # 伪造来源头不得改变拒绝边界或泄露内部地址
    try:
        resp = client.post(f"{base_url}/api/v1/auth/login", json={"username": "__probe__", "password": "invalid"},
                           headers={"X-Forwarded-For": "203.0.113.250, 127.0.0.1", "X-Real-IP": "127.0.0.1"})
        body = json.dumps(resp.json(), ensure_ascii=False) if resp.content else ""
        ok = resp.status_code in (401, 422, 429) and "127.0.0.1" not in body and "mysql" not in body.lower()
        results.append({"name": "spoofed_forward_headers", "ok": ok,
                        "detail": f"伪造 XFF 登录探测 -> {resp.status_code}"})
    except Exception as exc:  # noqa: BLE001
        results.append({"name": "spoofed_forward_headers", "ok": False, "detail": f"{type(exc).__name__}: {exc}"})
    return results


def probe_internal_ports(host: str, ports: list[int], timeout: float = 1.5) -> list[dict]:
    results = []
    for port in ports:
        reachable = False
        try:
            with socket.create_connection((host, port), timeout=timeout):
                reachable = True
        except OSError:
            reachable = False
        results.append({
            "name": f"internal_port_{port}",
            "ok": not reachable,
            "detail": f"{host}:{port} {'可达（应仅内部网络）' if reachable else '不可达（符合边界）'}",
        })
    return results


def build_report(args) -> dict:
    checks: list[dict] = []
    root = Path(__file__).resolve().parents[1]
    checks.extend(check_nginx_template(root / "frontend" / "nginx.conf.template", root / "frontend" / "nginx.conf"))
    if args.manifest:
        if yaml is None:
            checks.append({"name": "manifest", "ok": False, "detail": "缺少 PyYAML"})
        else:
            manifest = yaml.safe_load(Path(args.manifest).read_text(encoding="utf-8")) or {}
            checks.extend(check_manifest_network(manifest))
    base_url = (args.base_url or "").rstrip("/")
    if base_url:
        parsed = urlsplit(base_url)
        https = parsed.scheme == "https"
        if https and parsed.hostname:
            checks.append(check_tls_certificate(parsed.hostname, parsed.port or 443))
        elif not args.allow_http_internal:
            checks.append({"name": "public_entry_https", "ok": False,
                           "detail": "公网入口必须为 HTTPS；本地内层演练请显式传入 --allow-http-internal"})
        timeout = httpx.Timeout(10.0)
        with httpx.Client(timeout=timeout, follow_redirects=False, verify=True, trust_env=False) as client:
            checks.extend(probe_boundary(
                client, base_url=base_url, expected_version=args.expected_version,
                expected_instance=args.expected_instance, https=https,
            ))
    if args.internal_host and args.internal_ports:
        checks.extend(probe_internal_ports(args.internal_host, args.internal_ports))
    if not args.skip_rate_limit_note:
        checks.append({
            "name": "login_rate_limit_group", "ok": True, "skipped": True,
            "detail": "登录限流分组由 API 服务端实现（login_rate_limit_*），现场验收按受限网络实测，本探针不主动锁定账号",
        })
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "base_url": base_url or None,
        "ok": all(c.get("ok") for c in checks if not c.get("skipped")),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="", help="外部入口地址（生产必须 https）")
    parser.add_argument("--manifest", default=None, help="部署清单路径（静态网络/代理检查）")
    parser.add_argument("--expected-version", default=None)
    parser.add_argument("--expected-instance", default=None)
    parser.add_argument("--internal-host", default=None)
    parser.add_argument("--internal-ports", type=int, nargs="*", default=[])
    parser.add_argument("--allow-http-internal", action="store_true")
    parser.add_argument("--skip-rate-limit-note", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = build_report(args)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
