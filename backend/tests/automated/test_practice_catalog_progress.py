"""题库列表必须带出本人进度，并按 completion 语义过滤。

此前 ``problem_read`` 只在详情模式附带 ``my_status``，列表既拿不到进度
（前端永远显示「未开始」），按完成状态筛选还会触发 KeyError 500。
"""
from __future__ import annotations

import pytest

from app.models.practice import PracticeSubmission
from practice_test_support import as_admin, as_student, create_and_publish

pytestmark = pytest.mark.usefixtures("db_session_factory")


def _add_submission(db_session_factory, *, problem_id, student_id, score, request_id):
    with db_session_factory() as db:
        db.add(PracticeSubmission(
            problem_id=problem_id,
            student_id=student_id,
            code="def solution(a, b):\n    return a + b\n",
            client_request_id=request_id,
            request_digest=f"digest-{request_id}",
            grading_mode="deterministic",
            grading_status="completed",
            score=score,
            max_score=100.0,
        ))
        db.commit()


def test_completion_filter_works_without_any_submission(client, db_session_factory):
    """从未提交过的学生筛选「已通过」应得到空列表，而不是 500。"""
    _, admin = as_admin(client, db_session_factory)
    create_and_publish(client, admin, title="未开始")
    _, student_header = as_student(client, db_session_factory)
    response = client.get("/api/v1/practice/problems",
                          params={"completion": "solved"}, headers=student_header)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_catalog_reports_progress_and_completion_filters(client, db_session_factory):
    _, admin = as_admin(client, db_session_factory)
    solved, _ = create_and_publish(client, admin, title="已通过")
    attempted, _ = create_and_publish(client, admin, title="做过未通过")
    untouched, _ = create_and_publish(client, admin, title="未开始")
    student, student_header = as_student(client, db_session_factory)
    _add_submission(db_session_factory, problem_id=solved["id"],
                    student_id=student.id, score=100.0, request_id="solved-1")
    _add_submission(db_session_factory, problem_id=attempted["id"],
                    student_id=student.id, score=40.0, request_id="attempted-1")
    _add_submission(db_session_factory, problem_id=attempted["id"],
                    student_id=student.id, score=55.0, request_id="attempted-2")

    response = client.get("/api/v1/practice/problems",
                          params={"page_size": 50}, headers=student_header)
    assert response.status_code == 200, response.text
    items = {item["id"]: item for item in response.json()["items"]}

    assert items[solved["id"]]["my_status"] == "solved"
    assert items[solved["id"]]["my_best_score"] == 100.0
    assert items[solved["id"]]["attempt_count"] == 1
    assert items[solved["id"]]["latest_submission_id"] is not None
    assert items[attempted["id"]]["my_status"] == "attempted"
    assert items[attempted["id"]]["my_best_score"] == 55.0
    assert items[attempted["id"]]["attempt_count"] == 2
    assert items[untouched["id"]]["my_status"] == "not_started"
    assert items[untouched["id"]]["my_best_score"] is None
    assert items[untouched["id"]]["attempt_count"] == 0

    def filtered(completion):
        resp = client.get("/api/v1/practice/problems",
                          params={"completion": completion, "page_size": 50},
                          headers=student_header)
        assert resp.status_code == 200, resp.text
        return {item["id"] for item in resp.json()["items"]}

    assert filtered("solved") == {solved["id"]}
    assert filtered("attempted") == {attempted["id"]}
    assert filtered("unsolved") == {attempted["id"], untouched["id"]}
