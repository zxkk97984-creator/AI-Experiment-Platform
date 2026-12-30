"""生产环境、网关、镜像供应、数据库升级与站外探测工具回归（专项 02/03）。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import external_uptime_probe as probe  # noqa: E402
import verify_deployment_manifest as manifest_tool  # noqa: E402
import verify_gateway_boundary as gateway  # noqa: E402
import verify_image_supply as image_supply  # noqa: E402

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


def _valid_env():
    return {
        "DAI_INSTANCE_ID": "inst-prod-1",
        "DAI_APP_VERSION": "1.2.0",
        "DAI_GIT_SHA": "abc123def456",
        "DAI_BUILD_TIME": "2026-12-29T00:00:00Z",
        "DAI_TRUSTED_PROXY_CIDRS": "10.0.0.0/8",
        "DAI_CORS_ORIGINS": "https://dai.school.edu.cn",
        "DAI_BACKEND_IMAGE": f"registry.school.edu.cn/dai/backend@{DIGEST_A}",
        "DAI_FRONTEND_IMAGE": f"registry.school.edu.cn/dai/frontend@{DIGEST_A}",
        "DAI_JUDGE_IMAGE": f"registry.school.edu.cn/dai/judge@{DIGEST_A}",
        "DAI_KERNEL_IMAGE": f"registry.school.edu.cn/dai/kernel@{DIGEST_A}",
        "DAI_MYSQL_IMAGE": f"mysql@{DIGEST_A}",
        "DAI_REDIS_IMAGE": f"redis@{DIGEST_A}",
        "DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST": DIGEST_B,
        "DAI_BACKUP_DESTINATION": "s3://backup.example.invalid/dai-prod",
        "DAI_BACKUP_KEY_REF": "vault:dai-backup/2026-12",
    }


def test_manifest_template_and_strict_validation(tmp_path, monkeypatch):
    template = ROOT / "deploy" / "deployment-manifest.template.yaml"
    # Test the unexpanded template even when the runner exports local Docker
    # images, CORS origins or another deployment's environment variables.
    for match in manifest_tool.ENV_REF_RE.finditer(template.read_text(encoding="utf-8")):
        monkeypatch.delenv(match.group(1), raising=False)
    data, unresolved = manifest_tool.load_manifest(template, {})
    assert unresolved  # 模板含待填充占位符
    relaxed = manifest_tool.validate_manifest(
        data, strict=False, unresolved=unresolved, arch="linux/amd64",
    )
    assert relaxed["ok"] is True, relaxed["errors"]
    strict = manifest_tool.validate_manifest(data, strict=True, unresolved=unresolved, arch="linux/amd64")
    assert strict["ok"] is False and strict["errors"]
    staging_errors = manifest_tool.verify_compose_staging(
        ROOT / "docker-compose.staging.yml", base_project="dai-platform")
    assert staging_errors == []

    env = _valid_env()
    loaded, unresolved2 = manifest_tool.load_manifest(template, env)
    assert unresolved2 == set()
    report = manifest_tool.validate_manifest(loaded, strict=True, unresolved=unresolved2, arch="linux/amd64")
    assert report["ok"] is True, report["errors"]
    assert report["effective"]["instance_id"] == "inst-prod-1"
    assert report["effective"]["images"]["backend"].endswith(DIGEST_A)


def test_manifest_rejects_placeholders_wrong_arch_budget_conflicts(tmp_path):
    template = ROOT / "deploy" / "deployment-manifest.template.yaml"
    base, _ = manifest_tool.load_manifest(template, _valid_env())

    def validate(mutate):
        data = json.loads(json.dumps(base))
        mutate(data)
        return manifest_tool.validate_manifest(data, strict=True, arch="linux/amd64")

    assert validate(lambda d: d["images"].__setitem__("backend", "dai-backend:latest"))["ok"] is False
    assert validate(lambda d: d["images"].__setitem__("judge", "judge@sha256:" + "0" * 64))["ok"] is False
    wrong_arch = validate(lambda d: d["identity"].__setitem__("architecture", "linux/arm64"))
    assert wrong_arch["ok"] is False and any("架构" in e for e in wrong_arch["errors"])
    budget = validate(lambda d: d["resources"].__setitem__("host_cpus", 2))
    assert budget["ok"] is False and any("CPU 预算" in e for e in budget["errors"])
    conflict = validate(lambda d: d["storage"]["volumes"].__setitem__("videos", d["storage"]["volumes"]["studio"]))
    assert conflict["ok"] is False and any("路径冲突" in e for e in conflict["errors"])
    ai = validate(lambda d: d["services"].__setitem__("ai_enabled", True))  # ai-worker 未启用
    assert ai["ok"] is False and any("ai-worker" in e for e in ai["errors"])
    # 其它实例重叠
    other = json.loads(json.dumps(base))
    other["identity"]["instance_id"] = "inst-prod-2"
    other["storage"]["compose_project"] = "dai-other"
    overlap = manifest_tool.validate_manifest(base, strict=True, arch="linux/amd64", other_manifest=other)
    assert overlap["ok"] is False and any("冲突" in e for e in overlap["errors"])
    # staging 与生产同名项目被拒绝
    bad = tmp_path / "staging.yml"
    bad.write_text("name: dai-platform\nservices: {}\n", encoding="utf-8")
    assert manifest_tool.verify_compose_staging(bad, base_project="dai-platform")


def test_staging_compose_isolates_object_prefix_and_logs():
    """staging 覆盖所有会写对象的 Worker 前缀，并使用独立日志卷。"""
    compose = yaml.safe_load(
        (ROOT / "docker-compose.staging.yml").read_text(encoding="utf-8")
    )
    services = compose["services"]
    for name in ("api", "worker", "kernel-worker", "lab-worker",
                 "practice-worker", "account-worker"):
        environment = services[name].get("environment") or {}
        assert environment.get("DAI_STORAGE_S3_KEY_PREFIX") == (
            "${DAI_STORAGE_S3_KEY_PREFIX:-staging/}"
        ), name
    for name in ("api", "worker", "ai-worker", "kernel-worker", "lab-worker",
                 "practice-worker", "account-worker", "environment-builder"):
        volumes = services[name].get("volumes") or []
        log_volumes = [v for v in volumes if str(v).endswith(":/app/logs")]
        assert log_volumes == ["staging_app_logs:/app/logs"], name
    assert manifest_tool.verify_compose_staging(
        ROOT / "docker-compose.staging.yml", base_project="dai-platform"
    ) == []


def test_gateway_boundary_static_checks():
    checks = gateway.check_nginx_template(ROOT / "frontend" / "nginx.conf.template",
                                          ROOT / "frontend" / "nginx.conf")
    assert all(c["ok"] for c in checks), checks
    network_checks = gateway.check_manifest_network({
        "network": {
            "trusted_proxy_cidrs": "10.0.0.0/8",
            "internal_only_services": ["mysql", "redis", "api"],
            "cors_origins": "https://dai.school.edu.cn",
            "https_termination": "school-gateway",
        }
    })
    assert all(c["ok"] for c in network_checks)
    bad = gateway.check_manifest_network({
        "network": {"trusted_proxy_cidrs": "0.0.0.0/0", "internal_only_services": [],
                    "cors_origins": "*", "https_termination": ""}
    })
    assert not any(c["ok"] for c in bad)
    headers_ok = gateway.check_security_headers({
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Content-Security-Policy-Report-Only": "default-src 'self'",
    }, https=False)
    assert all(c["ok"] for c in headers_ok)
    headers_missing = gateway.check_security_headers({}, https=True)
    assert any(c["name"] == "header_hsts_external" and not c["ok"] for c in headers_missing)


def test_gateway_boundary_probe_accepts_and_flags_violations():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        headers = {
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Content-Security-Policy-Report-Only": "default-src 'self'",
            "X-API-Version": "1.2.0", "X-Instance-Id": "inst-prod-1",
            "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        }
        if path == "/":
            return httpx.Response(200, headers=headers, text="<html></html>")
        if path in ("/api/v1/health/live", "/api/v1/health/ready"):
            return httpx.Response(200, headers=headers, json={"status": "ok"})
        if path == "/api/v1/auth/login":
            return httpx.Response(401, json={"detail": {"code": "INVALID_CREDENTIALS"}})
        if path.startswith("/api/v1/metrics") or path.startswith("/api/v1/admin"):
            return httpx.Response(401, json={"detail": {"code": "UNAUTHORIZED"}})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, base_url="https://dai.school.edu.cn") as client:
        checks = gateway.probe_boundary(client, base_url="https://dai.school.edu.cn",
                                        expected_version="1.2.0", expected_instance="inst-prod-1", https=True)
    by_name = {c["name"]: c for c in checks}
    assert all(c["ok"] for c in checks), checks
    # 版本不一致或内部端点暴露都要失败
    def leaky(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/metrics":
            return httpx.Response(200, json={"metrics": {}})
        if request.url.path == "/":
            return httpx.Response(200, headers={"X-API-Version": "9.9.9"}, text="ok")
        if request.url.path in ("/api/v1/health/live", "/api/v1/health/ready"):
            base = handler(request)
            return httpx.Response(base.status_code, headers={**base.headers, "X-API-Version": "9.9.9"},
                                  json={"status": "ok"})
        return handler(request)

    with httpx.Client(transport=httpx.MockTransport(leaky), base_url="https://dai.school.edu.cn") as client:
        bad_checks = gateway.probe_boundary(client, base_url="https://dai.school.edu.cn",
                                            expected_version="1.2.0", https=True)
    bad_by = {c["name"]: c for c in bad_checks}
    assert bad_by["header_x-content-type-options"]["ok"] is False  # 缺少安全头
    assert bad_by["boundary/api/v1/metrics"]["ok"] is False
    assert bad_by["health/api/v1/health/live"]["ok"] is False


def test_image_supply_evaluation_and_environment_digests():
    base_manifest = {
        "identity": {"architecture": "linux/amd64"},
        "images": {
            "backend": f"registry/a@{DIGEST_A}", "frontend": f"registry/b@{DIGEST_A}",
            "judge": f"registry/c@{DIGEST_A}", "kernel": f"registry/d@{DIGEST_A}",
            "mysql": f"mysql@{DIGEST_A}", "redis": f"redis@{DIGEST_A}",
            "basic_environment_digest": DIGEST_B,
        },
    }
    good_inspections = {role: {"available": True, "platform": "linux/amd64", "id": "sha256:" + "c" * 64,
                               "repo_digests": [f"registry/{role}@{DIGEST_A}"]}
                        for role in ("backend", "frontend", "judge", "kernel", "mysql", "redis")}
    good_inspections["basic_registry"] = {"digest": DIGEST_B}
    report = image_supply.evaluate_supply(base_manifest, good_inspections)
    assert report["ok"] is True, report["errors"]
    assert report["basic_environment"]["ok"] is True
    # 缺镜像
    missing = dict(good_inspections)
    missing["judge"] = {"available": False, "error": "pull failed: manifest unknown"}
    r = image_supply.evaluate_supply(base_manifest, missing)
    assert r["ok"] is False and any("repository_unavailable" in e for e in r["errors"])
    # 架构不符
    wrong = json.loads(json.dumps(good_inspections))
    wrong["backend"]["platform"] = "linux/arm64"
    r = image_supply.evaluate_supply(base_manifest, wrong)
    assert r["ok"] is False and any("平台架构不符" in e for e in r["errors"])
    # 摘要不符
    wrong_digest = json.loads(json.dumps(good_inspections))
    wrong_digest["frontend"]["repo_digests"] = [f"registry/frontend@{DIGEST_B}"]
    r = image_supply.evaluate_supply(base_manifest, wrong_digest)
    assert r["ok"] is False and any("摘要不匹配" in e for e in r["errors"])
    # 回切上一版本不可用
    r = image_supply.evaluate_supply(base_manifest, good_inspections,
                                     previous_refs={"backend": f"registry/a@{DIGEST_B}"},
                                     previous_available={"backend": False})
    assert r["ok"] is False and any("上一可用版本" in e for e in r["errors"])
    # 占位/可变引用
    bad = json.loads(json.dumps(base_manifest))
    bad["images"]["backend"] = "dai-backend:latest"
    assert image_supply.parse_ref(bad["images"]["backend"])["valid"] is False
    assert image_supply.parse_ref("repo@sha256:" + "1" * 64)["valid"] is False

    env_versions = [
        {"profile_slug": "basic", "version_number": 1, "image_digest": "sha256:" + "e" * 64, "build_mode": "legacy"},
        {"profile_slug": "data-science", "version_number": 2, "image_digest": f"registry/env@{DIGEST_A}", "build_mode": "v2"},
    ]
    ok = image_supply.check_environment_versions(env_versions, local_basic_id="sha256:" + "e" * 64)
    assert ok["ok"] is True, ok["errors"]
    mismatch_local = image_supply.check_environment_versions(env_versions, local_basic_id="sha256:" + "f" * 64)
    assert mismatch_local["ok"] is False
    mismatch_registry = image_supply.check_environment_versions(
        env_versions, registry_digests={"data-science": DIGEST_B})
    assert mismatch_registry["ok"] is False


def test_external_uptime_probe_state_transitions_and_watchdog(tmp_path, monkeypatch):
    state_path = tmp_path / "probe-state.json"
    checks_fail = [{"name": "api_ready", "ok": False, "detail": "HTTP 503"}]
    checks_ok = [{"name": "api_ready", "ok": True, "detail": "HTTP 200"}]
    monkeypatch.setattr(probe, "check_targets", lambda args: checks_fail)
    notifications = []
    monkeypatch.setattr(probe, "send_probe_notification",
                        lambda payload, **kw: notifications.append(payload) or True)
    monkeypatch.setenv("DAI_EXTERNAL_PROBE_WEBHOOK_URL", "https://probe-hook.invalid/alert")
    args = type("Args", (), {
        "frontend_url": "http://x", "api_url": "http://x", "ops_token_env": "",
        "timeout": 2.0, "state": str(state_path), "notify": True,
        "notify_url_env": "DAI_EXTERNAL_PROBE_WEBHOOK_URL",
        "notify_secret_env": "DAI_EXTERNAL_PROBE_WEBHOOK_SECRET",
    })()
    result, code = probe.run_probe(args)
    assert code == 1 and result["overall"] == "unhealthy"
    assert state_path.exists()
    assert notifications and notifications[-1]["phase"] == "trigger"
    # 相同失败不重复发送
    result2, code2 = probe.run_probe(args)
    assert code2 == 1 and len(notifications) == 1
    # 恢复后发送恢复通知；结果未知的检查项不参与判定
    monkeypatch.setattr(probe, "check_targets", lambda args: checks_ok + [{"name": "ops", "ok": True, "skipped": True}])
    result3, code3 = probe.run_probe(args)
    assert code3 == 0 and result3["overall"] == "healthy"
    assert len(notifications) == 2 and notifications[-1]["phase"] == "recovery"
    # watchdog：状态文件过旧时告警；新鲜时通过
    monkeypatch.setenv("DAI_PROBE_WATCHDOG_WEBHOOK_URL", "https://watchdog.invalid/alert")
    watchdog_args = type("WArgs", (), {
        "state": str(state_path), "timeout": 2.0, "notify": True, "notify_recovery": False,
        "watchdog_max_age": 300, "watchdog_url_env": "DAI_PROBE_WATCHDOG_WEBHOOK_URL",
        "watchdog_secret_env": "DAI_PROBE_WATCHDOG_WEBHOOK_SECRET",
    })()
    ok_result, code_ok = probe.run_watchdog(watchdog_args)
    assert code_ok == 0 and ok_result["ok"] is True
    old = __import__("time").time() - 600
    os.utime(state_path, (old, old))
    stale_result, code_stale = probe.run_watchdog(watchdog_args)
    assert code_stale == 1 and stale_result["reason"] == "probe_state_stale"
    assert notifications[-1]["source"] == "external-probe-watchdog"
    missing_args = type("MArgs", (), {
        "state": str(tmp_path / "missing.json"), "timeout": 2.0, "notify": False,
        "notify_recovery": False, "watchdog_max_age": 300,
        "watchdog_url_env": "DAI_PROBE_WATCHDOG_WEBHOOK_URL",
        "watchdog_secret_env": "DAI_PROBE_WATCHDOG_WEBHOOK_SECRET",
    })()
    missing_result, code_missing = probe.run_watchdog(missing_args)
    assert code_missing == 1 and missing_result["reason"] == "probe_state_missing"


def test_db_verify_script_safety_and_helpers():
    import verify_db_init_and_upgrade as db_tool

    assert db_tool._is_safe_target("sqlite:///tmp/x.db", False)[0] is True
    assert db_tool._is_safe_target("mysql+pymysql://u:p@h/prod", True)[0] is False
    assert db_tool._is_safe_target("mysql+pymysql://u:p@h/dai_disposable", False)[0] is False
    assert db_tool._is_safe_target("mysql+pymysql://u:p@h/dai_disposable", True)[0] is True
    # 迁移链公共头唯一且包含本次新增运维迁移
    script = ROOT / "backend" / "alembic" / "versions"
    revisions = []
    down_revs = set()
    import re
    for path in script.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        rev = re.search(r'^revision(?::\s*str)?\s*=\s*["\']([^"\']+)', text, re.M)
        down = re.search(r'^down_revision(?::[^=]+)?\s*=\s*["\']([^"\']+)', text, re.M)
        if rev:
            revisions.append(rev.group(1))
        if down:
            down_revs.add(down.group(1))
    heads = sorted(set(revisions) - down_revs)
    assert len(heads) == 1
    for expected in ("20261229_0001", "20261229_0002", "20261229_0003"):
        assert expected in revisions
