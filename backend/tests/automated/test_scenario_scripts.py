"""验收场景脚本离线评估回归（01.7 / 02.5 / 02.6 / 03.6）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_clean_deployment as clean_deploy  # noqa: E402
import verify_degradation_recovery as degradation  # noqa: E402
import verify_grading_interruption_recovery as grading_recovery  # noqa: E402
import verify_judge_backlog_scenario as backlog  # noqa: E402


def test_judge_backlog_scenario_evaluation():
    before = {"items": [{"workload": "assignment_judge", "pending": 0, "oldest_wait_seconds": None}]}
    during = {"items": [{
        "workload": "assignment_judge", "pending": 4, "status": "stalled", "oldest_wait_seconds": 130,
        "worker": {"online_replicas": 0, "replicas": [{"role": "judge", "state": "offline"}]},
        "extra": {"offering_ids": [10, 11], "affected_offering_count": 2},
    }]}
    after = {"items": [{
        "workload": "assignment_judge", "pending": 0, "oldest_wait_seconds": None,
        "recent_completed_at": "2026-12-29T10:00:00+00:00",
        "worker": {"online_replicas": 1, "replicas": [{"role": "judge", "state": "idle"}]},
    }]}
    tasks = [{"id": 1, "grading_status": "completed", "status": "graded"},
             {"id": 2, "grading_status": "completed", "status": "graded"}]
    results = [{"student": "s1", "expected_score": 80, "visible_score": 80},
               {"student": "s2", "expected_score": 60, "visible_score": 60}]
    ok = backlog.evaluate_backlog(before, during, after, expected_backlog=4,
                                  affected_offering_ids=[10, 11], task_rows=tasks,
                                  student_results=results, logs=[{"message": "x"}])
    assert ok["ok"] is True, ok["errors"]
    bad_during = json.loads(json.dumps(during))
    bad_during["items"][0]["worker"]["online_replicas"] = 1
    bad_during["items"][0]["status"] = "working"
    bad_during["items"][0]["extra"]["offering_ids"] = [10]
    bad_results = [{"student": "s1", "expected_score": 80, "visible_score": 70}]
    bad = backlog.evaluate_backlog(before, bad_during, after, expected_backlog=4,
                                   affected_offering_ids=[10, 11], task_rows=tasks,
                                   student_results=bad_results)
    assert bad["ok"] is False
    failed = {c["name"] for c in bad["checks"] if not c["ok"]}
    assert {"offline_or_stalled_worker_visible", "affected_classes_attributed",
            "student_results_match_tasks"} <= failed


def test_degradation_matrix_requires_all_faults_and_evidence():
    def record(fault, **overrides):
        base = {
            "fault": fault,
            "affected_receipts": [f"receipt-{fault}"],
            "recovery_action": "recovered",
            "reset": {"ok": True},
            "alerts": [{"phase": "trigger", "delivered": True}],
            "during": {"teaching": {}},
            "after": {"teaching": {}, "post": {}, "alerts": {}},
        }
        for key in ("during", "after"):
            if key in overrides:
                base[key] = {**base[key], **overrides.pop(key)}
        base.update(overrides)
        return base

    observations = [
        record("database_unavailable",
               during={"teaching": {"save_failure_hint": True, "pending_content_retained": True}},
               after={"teaching": {"confirmed_content_preserved": True},
                      "post": {"version_recheck_ok": True}}),
        record("redis_interruption_duplicate_wakeup",
               during={"teaching": {"auth_unavailable_message": True}},
               after={"post": {"login_restored": True, "revocation_restored": True, "task_counted_once": True}}),
        record("worker_restart_stuck_old_version",
               during={"teaching": {"waiting_reason_visible": True}},
               after={"post": {"progress_generation_verified": True, "late_result_rejected": True,
                               "resource_released": True}}),
        record("object_missing_disk_full_container_exit",
               during={"teaching": {"actionable_failure_reason": True}},
               after={"post": {"existing_results_readable": True, "independent_tasks_survived": True,
                               "manual_scores_preserved": True}}),
        record("monitoring_and_offsite_channel_down",
               during={"teaching": {"path_unaffected": True}},
               after={"alerts": {"offsite_probe_and_backup_delivered": True},
                      "post": {"gap_queryable": True}}),
    ]
    report = degradation.evaluate_observations(observations)
    assert report["ok"] is True, report["errors"]
    # 缺少故障组
    missing = degradation.evaluate_observations(observations[:-1])
    assert missing["ok"] is False and missing["missing_faults"] == ["monitoring_and_offsite_channel_down"]
    # 预期为假/缺证据
    broken = json.loads(json.dumps(observations))
    broken[0]["during"]["teaching"]["pending_content_retained"] = False
    broken[1]["alerts"] = []
    broken[2]["reset"] = {"ok": False}
    bad = degradation.evaluate_observations(broken)
    assert bad["ok"] is False
    assert any("pending_content_retained" in e for e in bad["errors"])
    assert any("未记录告警链" in e for e in bad["errors"])
    assert any("环境复位未完成" in e for e in bad["errors"])


def test_grading_interruption_recovery_evaluation():
    good = {
        "interrupted_task": {"task_type": "lab_run", "task_id": 7},
        "alerts": [{"phase": "trigger", "delivered": True}, {"phase": "recovery", "delivered": True}],
        "permission_checks": {"teacher_denied": True, "admin_allowed": True},
        "recovery": {"action": "requeue", "result": "succeeded", "late_result_rejected": True},
        "resources": {"released": True, "container_gone": True},
        "manual_sample": {"score_before": 88, "score_after": 88},
        "final": {"student_visible_score": 76, "teacher_result_score": 76, "task_score": 76,
                  "single_effective_scoring": True},
        "audit": {"actor_id": 1, "reason": "worker 崩溃", "before_state": {"x": 1}, "after_state": {"x": 2}},
    }
    report = grading_recovery.evaluate_scenario(good)
    assert report["ok"] is True, report["errors"]
    bad = json.loads(json.dumps(good))
    bad["manual_sample"]["score_after"] = 50
    bad["alerts"] = [{"phase": "trigger", "delivered": False}]
    bad["final"]["student_visible_score"] = 99
    broken = grading_recovery.evaluate_scenario(bad)
    assert broken["ok"] is False
    failed = {c["name"] for c in broken["checks"] if not c["ok"]}
    assert {"manual_final_score_preserved", "alert_trigger_delivered",
            "alert_recovery_delivered", "student_teacher_task_consistent"} <= failed


def test_clean_deployment_runner_detects_drift():
    config = {
        "base_url": "http://clean",
        "expected": {"version": "1.0.0", "instance_id": "inst-clean"},
        "admin": {"username": "admin", "password": "p"},
        "teacher": {"username": "teacher", "password": "p", "offering_id": 1},
        "student": {"username": "student", "password": "p", "offering_id": 1,
                    "record_id": 4, "cell_id": "c1"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        headers = {"X-API-Version": "1.0.0", "X-Instance-Id": "inst-clean"}
        if path == "/api/v1/health/live":
            return httpx.Response(200, headers=headers, json={"status": "ok"})
        if path == "/api/v1/health/ready":
            return httpx.Response(200, headers=headers, json={"status": "ready"})
        if path == "/api/v1/auth/login":
            body = json.loads(request.content)
            return httpx.Response(200, json={"access_token": f"tok-{body['username']}", "expires_in": 1800})
        if path == "/api/v1/admin/monitoring/overview":
            return httpx.Response(200, json={"identity": {"app_version": "1.0.0"}})
        if path == "/api/v1/admin/logs":
            return httpx.Response(200, json={"items": []})
        if path == "/api/v1/offerings/1":
            return httpx.Response(200, json={"id": 1, "status": "active"})
        if path == "/api/v1/offerings/1/experiments":
            return httpx.Response(200, json={"items": [{"id": 2}]})
        if path.endswith("/snapshots"):
            return httpx.Response(200, json={"items": []})
        if path == "/api/v1/experiments/records/4":
            return httpx.Response(200, json={"id": 4, "record_revision": 1, "cells": [{"id": "c1"}]})
        if path.endswith("/execute"):
            return httpx.Response(200, json={"outputs": [{"msg_type": "stream", "text": "ok"}]})
        if path.endswith("/submit"):
            return httpx.Response(201, json={"id": 99})
        if path == "/api/v1/labs/submissions/99":
            return httpx.Response(200, json={"id": 99, "status": "submitted", "run": {"status": "running"}})
        return httpx.Response(404)

    report = clean_deploy.run_clean_deployment(config, transport=httpx.MockTransport(handler))
    assert report["ok"] is True, report["errors"]
    assert report["evidence"]["submission"]["id"] == 99
    # 版本或实例不一致必须被识别为漂移
    drifted = json.loads(json.dumps(config))
    drifted["expected"]["version"] = "2.0.0"
    drifted["expected"]["instance_id"] = "inst-other"
    bad = clean_deploy.run_clean_deployment(drifted, transport=httpx.MockTransport(handler))
    assert bad["ok"] is False
    failed = {c["name"] for c in bad["checks"] if not c["ok"]}
    assert {"observed_version_matches", "observed_instance_matches", "monitoring_identity_version"} <= failed
    # 数据集摘要必须与期望值一致
    wrong_digest = json.loads(json.dumps(config))
    wrong_digest["expected"]["dataset_digest"] = "0" * 64
    digest_bad = clean_deploy.run_clean_deployment(wrong_digest, transport=httpx.MockTransport(handler))
    assert digest_bad["ok"] is False
    assert any(c["name"] == "dataset_digest_matches_expected" and not c["ok"]
               for c in digest_bad["checks"])
