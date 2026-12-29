"""容量、实验上限、并发教工、成绩对账等运维脚本回归（专项 05/06）。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import compare_capacity_reports as compare_reports  # noqa: E402
import prepare_capacity_scenario as prepare_scenario  # noqa: E402
import reconcile_load_submissions as load_reconcile  # noqa: E402
import verify_exam_gradebook_reconciliation as grade_reconcile  # noqa: E402
import verify_lab_execution_limits as lab_limits  # noqa: E402
import verify_long_running_stability as stability  # noqa: E402
import verify_school_capacity as school_capacity  # noqa: E402
import verify_staff_concurrent_load as staff_load  # noqa: E402


def test_prepare_capacity_scenario_creates_valid_manifest_and_validates(db_session_factory, test_settings):
    manifest, report, errors = prepare_scenario.prepare_scenario(
        test_settings.database_url, students=4, scenario="single", seed=7,
        run_id="unitcap1", base_url="http://localhost:8000",
    )
    assert errors == [] and report["ok"] is True
    assert report["student_count"] == 4 and report["class_count"] == 1
    assert len(manifest["students"]) == 4
    assert len({s["username"] for s in manifest["students"]}) == 4
    assert len({s["record_id"] for s in manifest["students"]}) == 4
    assert manifest["allowed_offering_ids"] == [manifest["students"][0]["offering_id"]]
    for student in manifest["students"]:
        assert student["cell_id"] == "c1" and student["password"]
    # 报告中不包含凭据
    assert "password" not in json.dumps(report, ensure_ascii=False)
    # 预检：篡改 offering / record 归属必须失败
    with db_session_factory() as db:
        bad = [dict(manifest["students"][0], offering_id=999999)]
        errors_bad = prepare_scenario.validate_manifest_against_db(
            db, bad, expected_offering_ids=manifest["allowed_offering_ids"])
        assert errors_bad
        good = prepare_scenario.validate_manifest_against_db(
            db, manifest["students"], expected_offering_ids=manifest["allowed_offering_ids"])
        assert good == []
    # 安全性：无确认/不可丢弃目标被拒绝
    assert prepare_scenario._safe_target("mysql+pymysql://u:p@h/prod_db", True)[0] is False
    assert prepare_scenario._safe_target("mysql+pymysql://u:p@h/dai_disposable", False)[0] is False
    assert prepare_scenario._safe_target(
        "mysql+pymysql://u:p@h/dai_disposable", True)[0] is True


def test_school_capacity_report_includes_percentiles_and_grading_fields():
    latency = school_capacity.Latency()
    for value in (0.01, 0.02, 0.05, 0.1, 0.2):
        latency.add(value)
    data = latency.read()
    assert data["p50_ms"] is not None and data["p95_upper_ms"] is not None and data["p99_upper_ms"] is not None
    measurements = school_capacity.Measurements()
    measurements.authenticated = 200
    measurements.record("read", 0.05, 200)
    measurements.record("submit", 0.1, 201)
    measurements.latencies["submit_confirmed"] = latency
    measurements.record("execute", 0.2, 202)
    measurements.responses["execute:200"] += 1
    measurements.responses["check_enqueue:202"] += 1
    measurements.submissions_total = 2
    measurements.submissions_confirmed = 1
    measurements.submissions_pending = 1
    measurements.submissions_unknown = 1
    measurements.grading_latency.add(1.5)
    measurements.expected_rejections["submit:409"] = 1
    options = type("Options", (), {
        "users": 200, "duration": 1800, "read_weight": 80, "run_weight": 20,
        "submit_weight": 0, "allow_formal_submit": False, "max_submissions_per_user": 1,
    })()
    report = measurements.report(options, 1800)
    assert report["grading_confirmation"]["submissions_total"] == 2
    assert report["grading_confirmation"]["result_unknown"] == 1
    assert report["grading_confirmation"]["grading_latency_ms"]["count"] == 1
    assert report["expected_rejections"]["submit:409"] == 1
    assert report["formal_submit_task_breakdown"]["assignment_programming"] == 0
    assert report["latency"]["read"]["p50_ms"] is not None
    assert report["unknown_result_requests"] == 1


def test_compare_capacity_reports_comparable_and_incomparable():
    before = {
        "requested_users": 200, "requested_duration_seconds": 1800,
        "latency": {"read": {"count": 100, "p50_ms": 20, "p95_ms": 100, "p99_ms": 200},
                    "submit_confirmed": {"count": 10, "p95_ms": 500}},
        "traffic_weights": {"read": 80, "run": 20, "formal_submit": 0},
        "errors": {},
    }
    after = {
        "requested_users": 200, "requested_duration_seconds": 1800,
        "latency": {"read": {"count": 100, "p50_ms": 18, "p95_ms": 80, "p99_ms": 150},
                    "submit_confirmed": {"count": 10, "p95_ms": 450}},
        "traffic_weights": {"read": 80, "run": 20, "formal_submit": 0},
        "errors": {},
    }
    report = compare_reports.compare_reports(before, after, {"cpu": 8})
    assert report["comparable_environment"] is True
    assert report["environment_differences"] == []
    assert "read.p95_ms" in report["summary"]["latency_improved"]
    assert report["comparisons"]["read.p95_ms"]["delta"] == -20.0
    assert report["timeline"]["telemetry"] == {"cpu": 8}

    different = json.loads(json.dumps(after))
    different["requested_users"] = 100
    different["traffic_weights"]["read"] = 50
    inc = compare_reports.compare_reports(before, different)
    assert inc["comparable_environment"] is False
    fields = {d["field"] for d in inc["environment_differences"]}
    assert {"requested_users", "traffic_weights"} <= fields
    assert inc["comparisons"]["read.p95_ms"]["comparable"] is True
    assert inc["comparisons"]["read.count"]["comparable"] is False
    assert "read.p95_ms" in inc["comparable_metrics"]
    assert "read.count" in inc["non_comparable_metrics"]


def test_reconcile_load_submissions_covers_failure_conditions():
    receipts = [
        {"index": 0, "client_request_id": "r1", "record_id": 1, "offering_id": 5, "student_id": "s1"},
        {"index": 1, "client_request_id": "r2", "record_id": 2, "offering_id": 5, "student_id": "s2"},
    ]
    tasks_ok = [
        {"submission_id": 11, "record_id": 1, "client_request_id": "r1", "offering_id": 5, "student_id": "s1",
         "status": "succeeded", "score": 85, "review_revision": 2, "error_code": None},
        {"submission_id": 12, "record_id": 2, "client_request_id": "r2", "offering_id": 5, "student_id": "s2",
         "status": "graded", "score": 90, "review_revision": 1, "error_code": None},
    ]
    ok = load_reconcile.reconcile(receipts, tasks_ok, expected_students=2, mixed_load_sufficient=True)
    assert ok["ok"] is True and ok["linked_count"] == 2 and ok["conditions"] == []
    # 失联回执
    unlinked = load_reconcile.reconcile(receipts[:1], [], expected_students=2)
    assert unlinked["ok"] is False and unlinked["issue_counts"]["unlinked_receipt"] == 1
    assert "missing_students" in unlinked["conditions"]
    # 重复提交（同一 client_request_id 命中两行）
    duplicate = load_reconcile.reconcile([receipts[0]], tasks_ok + [dict(tasks_ok[0], submission_id=13)])
    assert duplicate["issue_counts"].get("duplicate_submission") == 1
    # 跨班归属冲突
    cross = load_reconcile.reconcile([dict(receipts[0], offering_id=6)], tasks_ok[:1], expected_students=1)
    assert cross["issue_counts"].get("cross_class_mismatch") == 1
    # 待人工处理 / 未知结果 / 中断
    review = load_reconcile.reconcile([receipts[0]], [dict(tasks_ok[0], status="needs_review", score=None, error_code="TIMEOUT")])
    assert review["manual_review_count"] == 1 and review["ok"] is False
    unknown = load_reconcile.reconcile([dict(receipts[0], interrupted=True)], [dict(tasks_ok[0], status="queued", score=None)])
    assert unknown["issue_counts"].get("interrupted_or_unknown") == 1
    assert "interrupted" in unknown["conditions"] and "unknown_submissions" in unknown["conditions"]
    # 零样本 / 全量失败 / 混合负载不足
    zero = load_reconcile.reconcile([], [])
    assert zero["ok"] is False and "zero_receipts" in zero["conditions"]
    all_failed = load_reconcile.reconcile(receipts, [dict(tasks_ok[0], status="failed", score=None), dict(tasks_ok[1], status="failed", score=None)])
    assert "all_failed" in all_failed["conditions"]
    insufficient = load_reconcile.reconcile(receipts, tasks_ok, mixed_load_sufficient=False)
    assert "mixed_load_insufficient" in insufficient["conditions"]


def test_lab_execution_limits_summary_and_mock_transport():
    summary = lab_limits.summarize_levels([
        {"level": 5, "failed": 0, "unexpected_errors": 0, "release_probe_ok": True, "completed": 5},
        {"level": 20, "failed": 0, "unexpected_errors": 1, "release_probe_ok": True, "completed": 20},
        {"level": 40, "failed": 0, "unexpected_errors": 0, "release_probe_ok": True, "completed": 40},
    ])
    assert summary["highest_stable_level"] == 40
    assert summary["first_degraded_level"] == 20
    assert "首次退化并发 20" in summary["conclusion"]
    summary2 = lab_limits.summarize_levels([
        {"level": 5, "failed": 0, "unexpected_errors": 0, "release_probe_ok": True, "completed": 5},
    ])
    assert summary2["reached_upper_bound"] is False and "下界" in summary2["conclusion"]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/login"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 1800})
        if "/cells/" in path and path.endswith("/execute"):
            code = json.loads(request.content).get("code", "")
            if "sleep(600)" in code:
                return httpx.Response(409, json={"detail": {"code": "KERNEL_BUSY"}})
            return httpx.Response(200, json={"outputs": [{"msg_type": "stream", "text": "ok"}]})
        return httpx.Response(404)

    students = [{"username": "s1", "password": "p", "record_id": 1, "cell_id": "c1"},
                {"username": "s2", "password": "p", "record_id": 2, "cell_id": "c1"}]
    result = asyncio.run(lab_limits.run_level(
        "http://test", students, 2, mode="execute", code="print('x')", timeout=5,
        transport=httpx.MockTransport(handler), fault_student=1,
    ))
    assert result["level"] == 2
    assert result["accepted"] == 1 and result["rejected"] == 1
    assert result["errors"].get("KERNEL_BUSY") == 1
    assert result["release_probe_ok"] is True


def test_staff_concurrent_load_pagination_and_boundary_checks():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/login"):
            body = json.loads(request.content)
            role = "admin" if body["username"] == "admin" else "teacher"
            return httpx.Response(200, json={"access_token": role, "expires_in": 1800})
        auth = request.headers.get("authorization", "")
        if path == "/api/v1/users/students":
            page = int(request.url.params.get("page", "1"))
            total = 25
            items = [{"id": i} for i in range((page - 1) * 20 + 1, min(total, page * 20) + 1)]
            return httpx.Response(200, json={"items": items, "total": total})
        if path == "/api/v1/offerings":
            return httpx.Response(200, json={"items": [{"id": 1}], "total": 1})
        if path == "/api/v1/offerings/2":
            return httpx.Response(403, json={"detail": {"code": "FORBIDDEN"}}) if "teacher" in auth else httpx.Response(200, json={"id": 2})
        if path.endswith("/snapshots"):
            return httpx.Response(200, json={"items": [{"id": "s1"}]})
        if path.startswith("/api/v1/offerings/"):
            return httpx.Response(200, json={"items": [], "total": 0, "id": 1})
        return httpx.Response(200, json={"items": [], "total": 0})

    manifest = {
        "base_url": "http://test",
        "admin": {"username": "admin", "password": "p"},
        "teachers": [{"username": "teacher", "password": "p", "offering_ids": [1],
                      "forbidden_offering_id": 2}],
        "students": [{"username": "s1", "password": "p", "record_id": 1, "offering_id": 1}],
    }
    report = asyncio.run(staff_load.run_staff_load(manifest, rounds=2, timeout=5,
                                                   transport=httpx.MockTransport(handler)))
    assert report["ok"] is True, report["failures"]
    assert report["checks"]["pagination:/api/v1/users"]["ok"] is True
    assert report["checks"]["cross_class:teacher"]["ok"] is True
    assert report["checks"]["snapshots_readable"]["ok"] is True
    assert report["checks"]["student_final_visible"]["ok"] is True

    # 分页不一致要失败
    def bad_pagination(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": 1}], "total": 5})

    async def run_pagination():
        async with httpx.AsyncClient(transport=httpx.MockTransport(bad_pagination), base_url="http://test") as client:
            return await staff_load.check_pagination(client, "t", "/api/v1/users")

    bad = asyncio.run(run_pagination())
    assert bad["ok"] is False


def test_exam_gradebook_reconciliation_detects_loss_regression_duplicates_and_export_mismatch():
    baseline = {
        "exam_id": 1,
        "students": {
            "1": {"student_id": 1, "username": "s1",
                  "submissions": [{"submission_id": 10, "status": "graded", "submission_reason": "manual", "score": 80.0}],
                  "answers": {"1": {"digest": "d1", "version": 3, "result_revision": 2, "score": 80.0}}},
            "2": {"student_id": 2, "username": "s2",
                  "submissions": [{"submission_id": 11, "status": "graded", "submission_reason": "time_expired", "score": 60.0}],
                  "answers": {"1": {"digest": "d2", "version": 2, "result_revision": 1, "score": 60.0}}},
        },
        "exam_grades": [{"student_id": 1, "username": "s1", "score": 80.0},
                        {"student_id": 2, "username": "s2", "score": 60.0}],
        "snapshots": [{"id": "snap-1", "payload_hash": "h1"}],
    }
    ok = grade_reconcile.compare_records(baseline, baseline, exports=[
        {"username": "s1", "score": 80.0}, {"username": "s2", "score": 60.0},
    ])
    assert ok["ok"] is True and ok["verified_students"] == 2 and ok["issue_counts"] == {}
    # 版本回退 + 答案丢失 + 重复计分 + 交卷原因变化
    broken = json.loads(json.dumps(baseline))
    broken["students"]["1"]["answers"]["1"]["version"] = 2
    del broken["students"]["2"]["answers"]["1"]
    broken["students"]["2"]["submissions"].append(dict(broken["students"]["2"]["submissions"][0], submission_id=12))
    broken["students"]["2"]["submissions"][0]["submission_reason"] = "manual"
    broken["snapshots"] = [{"id": "snap-1", "payload_hash": "tampered"}]
    report = grade_reconcile.compare_records(baseline, broken, exports=[
        {"username": "s1", "score": 70.0}, {"username": "s2", "score": 60.0},
    ])
    assert report["ok"] is False
    assert report["issue_counts"].get("version_regression") == 1
    assert report["issue_counts"].get("answer_lost") == 1
    assert report["issue_counts"].get("duplicate_scoring", 0) >= 1
    assert report["issue_counts"].get("receipt_reason_changed") == 1
    assert report["issue_counts"].get("snapshot_hash_mismatch") == 1
    assert report["issue_counts"].get("export_mismatch", 0) >= 1
    # 内部一致性：应交学生缺失与导出不一致
    internal = grade_reconcile.reconcile(broken, exports=[{"username": "s1", "score": 10.0}],
                                         expected_student_ids=[1, 2, 3])
    assert internal["ok"] is False
    assert any(i["type"] == "missing_student" for i in internal["issues"])
    assert any(i["type"] == "export_mismatch" for i in internal["issues"])


def test_long_running_stability_analysis():
    snaps = [
        {"round": 1, "phase": "idle", "metrics": {"api_memory_mb": 100, "containers": 1, "volumes": 0, "threads": 10}},
        {"round": 1, "phase": "load", "metrics": {"api_memory_mb": 180, "containers": 5, "volumes": 2, "threads": 30}},
        {"round": 2, "phase": "idle", "metrics": {"api_memory_mb": 102, "containers": 1, "volumes": 0, "threads": 10}},
        {"round": 2, "phase": "load", "metrics": {"api_memory_mb": 185, "containers": 5, "volumes": 2, "threads": 30}},
    ]
    report = stability.analyze_rounds(snaps)
    assert report["ok"] is True and report["rounds_analyzed"] == 2
    leaky = json.loads(json.dumps(snaps))
    leaky[-2]["metrics"]["api_memory_mb"] = 150
    leaky[-2]["metrics"]["containers"] = 4  # 空闲后容器高于本轮负载 5? 实际 4<5 不触发；改为更高
    leaky[-2]["metrics"]["containers"] = 6
    bad = stability.analyze_rounds(leaky)
    assert bad["ok"] is False
    assert any(g["field"] == "api_memory_mb" for g in bad["unbounded_growth"])
    assert any(r["field"] == "containers" for r in bad["unrecovered_resources"])
