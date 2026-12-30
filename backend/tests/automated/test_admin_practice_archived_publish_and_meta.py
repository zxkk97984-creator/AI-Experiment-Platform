"""管理员练习题库 / 复核回归：归档发布守卫与列表队列 meta（BUG-06 / BUG-12）。

* 已归档题目 PATCH 已返回 409 PRACTICE_PROBLEM_ARCHIVED，但 POST /publish
  曾缺失守卫，可直接绕过归档重新上架；现在两条写路径一致拦截。
* 管理员题库与练习复核列表补齐与 /ai-preflight 同源的 ``meta.queue``，
  队列统计失败时仍可读取列表，并明确标注数据不可用。
"""
from __future__ import annotations

import pytest

from practice_test_support import as_admin, as_student, create_and_publish

pytestmark = pytest.mark.usefixtures("db_session_factory")


def test_archived_problem_cannot_bypass_archive_guard_via_publish(client, db_session_factory):
    """归档后 PATCH 与 /publish 都返回 409 PRACTICE_PROBLEM_ARCHIVED，题目保持不可见。"""
    _, admin_header = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin_header)
    problem_id = problem["id"]

    archived = client.post(f"/api/v1/admin/practice/problems/{problem_id}/archive",
                           headers=admin_header)
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "archived"

    patched = client.patch(f"/api/v1/admin/practice/problems/{problem_id}",
                           json={"title": "归档后改题"}, headers=admin_header)
    assert patched.status_code == 409
    assert patched.json()["detail"]["code"] == "PRACTICE_PROBLEM_ARCHIVED"

    published = client.post(f"/api/v1/admin/practice/problems/{problem_id}/publish",
                            headers=admin_header)
    assert published.status_code == 409, published.text
    assert published.json()["detail"]["code"] == "PRACTICE_PROBLEM_ARCHIVED"

    detail = client.get(f"/api/v1/admin/practice/problems/{problem_id}", headers=admin_header)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "archived"

    _, student_header = as_student(client, db_session_factory)
    hidden = client.get(f"/api/v1/practice/problems/{problem_id}", headers=student_header)
    assert hidden.status_code == 404


def test_problem_and_appeal_lists_return_queue_meta_from_live_queue(client, db_session_factory):
    """列表 meta.queue 与 /ai-preflight 同源：真实统计数据库中排队中的提交。"""
    _, admin_header = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin_header)
    _, student_header = as_student(client, db_session_factory)

    submitted = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": "def solution(a, b):\n    return a + b\n",
              "client_request_id": "queue-meta-1"},
        headers=student_header,
    )
    assert submitted.status_code == 202, submitted.text
    assert submitted.json()["grading_status"] == "queued"

    problems = client.get("/api/v1/admin/practice/problems", headers=admin_header)
    assert problems.status_code == 200, problems.text
    problem_queue = problems.json()["meta"]["queue"]
    assert problem_queue["queued"] == 1
    assert problem_queue["running"] == 0
    assert problem_queue["max_concurrent"] >= 1

    appeals = client.get("/api/v1/admin/practice/appeals", headers=admin_header)
    assert appeals.status_code == 200, appeals.text
    assert appeals.json()["meta"]["queue"] == problem_queue

    preflight = client.get("/api/v1/admin/practice/ai-preflight", headers=admin_header)
    assert preflight.status_code == 200, preflight.text
    assert preflight.json()["queue"] == problem_queue


def test_queue_overview_does_not_create_settings_on_read(db_session_factory):
    from app.models.practice import PracticeSettings
    from app.services.practice_service import queue_overview

    with db_session_factory() as db:
        assert db.get(PracticeSettings, 1) is None
        assert queue_overview(db) == {"queued": 0, "running": 0, "max_concurrent": 2}
        assert db.get(PracticeSettings, 1) is None
        assert not db.new


def test_list_meta_degrades_gracefully_when_queue_stats_fail(
        client, db_session_factory, monkeypatch):
    """统计失败不能误报空队列，题库与复核列表仍返回 200。"""
    from app.services import practice_queue

    _, admin_header = as_admin(client, db_session_factory)

    def broken(_db):
        raise RuntimeError("queue store unavailable")

    monkeypatch.setattr(practice_queue, "queued_count", broken)
    monkeypatch.setattr(practice_queue, "running_count", broken)

    problems = client.get("/api/v1/admin/practice/problems", headers=admin_header)
    assert problems.status_code == 200, problems.text
    assert problems.json()["meta"]["queue"] == {
        "available": False, "queued": None, "running": None, "max_concurrent": None,
    }

    appeals = client.get("/api/v1/admin/practice/appeals", headers=admin_header)
    assert appeals.status_code == 200, appeals.text
    assert appeals.json()["meta"]["queue"] == problems.json()["meta"]["queue"]
    preflight = client.get("/api/v1/admin/practice/ai-preflight", headers=admin_header)
    assert preflight.status_code == 200
    assert preflight.json()["queue"] == problems.json()["meta"]["queue"]
