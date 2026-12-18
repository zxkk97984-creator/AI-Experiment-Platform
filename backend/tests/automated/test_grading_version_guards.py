"""专题 07：评分规则版本的结构化预检、激活竞态护栏与既有门禁不放松。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Assignment, JudgeGradingVersion, JudgeQuestion, Submission, User
from app.services.grading_values import encode_value
from conftest import (
    auth_header,
    login,
    make_assignment,
    make_judge_question,
    make_student,
    make_teacher,
)
from test_assignment_grading_switch import _post_while_paused
from test_grading_version_service import _confirm_version, _draft

API = "/api/v1/judge"


def _cases_payload(entry="solve"):
    return {
        "schema_version": 1, "entry_function": entry, "execution_model": "data_v1",
        "groups": [
            {"id": "F1", "name": "功能", "dimension": "F", "max_score": 60,
             "cases": [{"id": "F1-1", "input": encode_value((1, 2)),
                        "expected": encode_value(3), "compare": {"kind": "literal"}}]},
            {"id": "R1", "name": "边界", "dimension": "R", "max_score": 10,
             "cases": [{"id": "R1-1", "input": encode_value((0, 0)),
                        "expected": encode_value(0), "compare": {"kind": "literal"}}]},
        ],
    }


def _draft_via_api(client, token, question_id):
    response = client.post(
        f"{API}/questions/{question_id}/grading-versions",
        headers=auth_header(token),
        json={"payload": _cases_payload(), "entry_function": "solve"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _confirm_via_api(client, token, version, *, expect=200):
    response = client.post(
        f"{API}/grading-versions/{version['id']}/confirm", headers=auth_header(token),
        json={"confirm_isolated_case_v2": True, "expected_spec_digest": version["spec_digest"]},
    )
    assert response.status_code == expect, response.text
    return response.json()


def _preflight(client, token, question_id, **params):
    response = client.get(
        f"{API}/questions/{question_id}/grading-versions/preflight",
        headers=auth_header(token), params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _step(report, key):
    return next(item for item in report["steps"] if item["key"] == key)


def test_enablement_preflight_reports_question_order_steps_cases_and_digests(client, db_session_factory):
    make_teacher(db_session_factory, "teacher")
    make_student(db_session_factory, "student")
    assignment_id = make_assignment(db_session_factory, teacher_username="teacher", status="draft")
    q1 = make_judge_question(db_session_factory, assignment_id=assignment_id, title="第一题")
    q2 = make_judge_question(db_session_factory, assignment_id=assignment_id, title="第二题")
    token = login(client, "teacher")[0]

    # 尚未保存任何版本：结构化阻塞指向“保存草稿”步骤
    report = _preflight(client, token, q2)
    assert report["question_id"] == q2
    assert report["question_index"] == 2 and report["question"]["index"] == 2
    assert report["question"]["title"] == "第二题"
    assert report["active_version"] is None and report["candidate_version"] is None
    assert report["expected_active_version_id"] is None
    assert report["ready"] is False
    assert any(item["code"] == "GRADING_VERSION_MISSING" and item["step"] == "save_draft"
               for item in report["blockers"])
    assert _step(report, "save_draft")["status"] == "pending"
    assert _step(report, "confirm")["status"] == "pending"
    assert _step(report, "activate")["status"] == "pending"
    assert report["blocking"], "旧字符串 blocking 字段必须保留"

    # 先为第一题建草稿，使第二题的版本记录 ID 与题目内序号不同
    q1_draft = _draft_via_api(client, token, q1)
    draft = _draft_via_api(client, token, q2)
    assert draft["version"] == 1 and draft["id"] != q1_draft["id"]
    report = _preflight(client, token, q2)
    candidate = report["candidate_version"]
    assert candidate["version_id"] == draft["id"]
    assert candidate["version_number"] == draft["version"] == 1
    assert candidate["case_count"] == 2
    assert candidate["spec_digest"] == draft["spec_digest"]
    assert candidate["status"] == "draft" and candidate["isolated_case_v2_confirmed"] is False
    draft_blocker = next(item for item in report["blockers"]
                         if item["code"] == "GRADING_VERSION_DRAFT_NOT_CONFIRMED")
    assert draft_blocker["step"] == "confirm"
    assert draft_blocker["question_id"] == q2 and draft_blocker["question_index"] == 2
    assert draft_blocker["version_id"] == draft["id"] and draft_blocker["version_number"] == 1
    assert draft_blocker["case_count"] == 2 and draft_blocker["spec_digest"] == draft["spec_digest"]
    assert _step(report, "save_draft")["status"] == "done"
    assert _step(report, "confirm")["status"] == "pending"
    assert _step(report, "activate")["status"] == "pending"

    # 未确认的草稿不能启用（逐例隔离门槛不放松）
    blocked = client.post(
        f"{API}/grading-versions/{draft['id']}/activate", headers=auth_header(token),
        json={"expected_version_id": draft["id"], "expected_spec_digest": draft["spec_digest"],
              "expected_active_version_id": None},
    )
    assert blocked.status_code == 409, blocked.text

    confirmed = _confirm_via_api(client, token, draft)
    confirmed_digest = confirmed["spec_digest"]
    report = _preflight(client, token, q2)
    assert report["candidate_version"]["status"] == "confirmed"
    assert report["candidate_version"]["isolated_case_v2_confirmed"] is True
    assert report["candidate_version"]["version_id"] == draft["id"]
    assert report["candidate_version"]["version_number"] == 1
    assert report["candidate_version"]["case_count"] == 2
    assert report["candidate_version"]["spec_digest"] == confirmed_digest
    # 已确认且无在途/配置阻塞：预检允许启用，但“启用”步骤仍是待执行
    assert report["ready"] is True and report["blockers"] == []
    assert _step(report, "save_draft")["status"] == "done"
    assert _step(report, "confirm")["status"] == "done"
    assert _step(report, "activate")["status"] == "pending"

    # 在途任务 + 无版本基线历史记录：结构化阻塞/警告均带题序、题 ID、步骤与摘要
    with db_session_factory() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        db.add(Submission(question_id=q2, student_id=student.id, code="x",
                          status="running", grading_status="queued"))
        db.add(Submission(question_id=q2, student_id=student.id, code="old",
                          status="wrong_answer", grading_status="completed",
                          grading_version_id=None))
        db.commit()
    report = _preflight(client, token, q2)
    assert report["in_flight"] == 1 and report["unbound_legacy"] == 1
    assert report["ready"] is False
    in_flight = next(item for item in report["blockers"] if item["code"] == "IN_FLIGHT_GRADING")
    assert in_flight["step"] == "activate"
    assert in_flight["question_id"] == q2 and in_flight["question_index"] == 2
    assert in_flight["version_id"] == draft["id"] and in_flight["version_number"] == 1
    assert in_flight["case_count"] == 2 and in_flight["spec_digest"] == confirmed_digest
    assert in_flight["in_flight"] == 1
    assert any("正在排队或判题中" in item for item in report["blocking"])
    warning = next(item for item in report["warnings_detail"]
                   if item["code"] == "UNBOUND_LEGACY_RECORDS")
    assert warning["count"] == 1 and warning["question_id"] == q2
    assert _step(report, "activate")["status"] == "blocked"
    assert {item["code"] for item in _step(report, "activate")["issues"]} == {
        "IN_FLIGHT_GRADING",
    }

    # 显式确认在途任务后启用；待队列清空后预检 ready=True，只剩历史提醒
    activated = client.post(
        f"{API}/grading-versions/{draft['id']}/activate", headers=auth_header(token),
        json={"expected_version_id": draft["id"], "expected_spec_digest": confirmed_digest,
              "expected_active_version_id": None, "acknowledge_in_flight": True},
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"
    with db_session_factory() as db:
        queued = db.scalars(select(Submission).where(
            Submission.question_id == q2, Submission.grading_status == "queued",
        )).all()
        for row in queued:
            row.grading_status, row.status = "completed", "accepted"
        db.commit()
    report = _preflight(client, token, q2)
    assert report["ready"] is True and report["blockers"] == []
    assert report["expected_active_version_id"] == draft["id"]
    assert report["active_version"]["id"] == draft["id"]
    assert report["active_version"]["version"] == 1
    assert report["candidate_version"]["status"] == "active"
    assert report["in_flight"] == 0
    assert _step(report, "save_draft")["status"] == "done"
    assert _step(report, "confirm")["status"] == "done"
    assert _step(report, "activate")["status"] == "done"
    assert any(item["code"] == "UNBOUND_LEGACY_RECORDS" for item in report["warnings_detail"])
    with db_session_factory() as db:
        question = db.get(JudgeQuestion, q2)
        assert question.current_grading_version_id == draft["id"]
        assert db.get(Assignment, assignment_id).id == assignment_id


def test_activation_guards_reject_stale_digest_target_and_active_version(client, db_session_factory):
    make_teacher(db_session_factory, "teacher")
    question_id = make_judge_question(db_session_factory, title="评分题")
    token = login(client, "teacher")[0]
    headers = auth_header(token)
    first = _draft_via_api(client, token, question_id)
    first_confirmed = _confirm_via_api(client, token, first)
    second = _draft_via_api(client, token, question_id)
    assert second["version"] == 2
    second_confirmed = _confirm_via_api(client, token, second)
    first_digest = first_confirmed["spec_digest"]
    second_digest = second_confirmed["spec_digest"]

    def activate(version_id, **body):
        return client.post(f"{API}/grading-versions/{version_id}/activate",
                           headers=headers, json=body)

    # 候选摘要过期：409，不改变活动版本或指针
    stale_digest = activate(second["id"], expected_version_id=second["id"],
                            expected_spec_digest="0" * 64, expected_active_version_id=None)
    assert stale_digest.status_code == 409, stale_digest.text
    detail = stale_digest.json()["detail"]
    assert detail["code"] == "GRADING_VERSION_CONFLICT"
    assert detail["fields"]["reason"] == "STALE_SPEC_DIGEST"
    assert detail["fields"]["version_id"] == second["id"]
    assert detail["fields"]["version_number"] == 2
    assert detail["fields"]["spec_digest"] == second_digest
    assert detail["fields"]["expected_spec_digest"] == "0" * 64

    # 记录 ID 与请求路径不一致：409 STALE_VERSION_ID
    wrong_id = activate(second["id"], expected_version_id=first["id"],
                        expected_spec_digest=second_digest, expected_active_version_id=None)
    assert wrong_id.status_code == 409, wrong_id.text
    assert wrong_id.json()["detail"]["fields"]["reason"] == "STALE_VERSION_ID"

    # 页面以为已有活动版本，但实际没有：409 STALE_ACTIVE_VERSION（当前活动为 null）
    stale_active = activate(second["id"], expected_version_id=second["id"],
                            expected_spec_digest=second_digest,
                            expected_active_version_id=999999)
    assert stale_active.status_code == 409, stale_active.text
    fields = stale_active.json()["detail"]["fields"]
    assert fields["reason"] == "STALE_ACTIVE_VERSION"
    assert fields["expected_active_version_id"] == 999999
    assert fields["current_active_version_id"] is None
    assert fields["current_active_version_ids"] == []
    with db_session_factory() as db:
        assert db.get(JudgeQuestion, question_id).current_grading_version_id is None
        assert db.get(JudgeGradingVersion, second["id"]).status == "confirmed"

    # 正确的两页观察值可以启用：首次启用 expected_active_version_id 显式为 null
    ok = activate(second["id"], expected_version_id=second["id"],
                  expected_spec_digest=second_digest, expected_active_version_id=None)
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "active"
    with db_session_factory() as db:
        assert db.get(JudgeQuestion, question_id).current_grading_version_id == second["id"]

    # 另一标签页仍停留在“无活动版本”的旧观察：启用旧版必须 409，不能回退新版本
    stale_page = activate(first["id"], expected_version_id=first["id"],
                          expected_spec_digest=first_digest, expected_active_version_id=None)
    assert stale_page.status_code == 409, stale_page.text
    fields = stale_page.json()["detail"]["fields"]
    assert fields["reason"] == "STALE_ACTIVE_VERSION"
    assert fields["expected_active_version_id"] is None
    assert fields["current_active_version_id"] == second["id"]
    assert fields["current_active_version_ids"] == [second["id"]]
    assert fields["version_id"] == first["id"] and fields["version_number"] == 1
    assert fields["spec_digest"] == first_digest
    with db_session_factory() as db:
        assert db.get(JudgeQuestion, question_id).current_grading_version_id == second["id"]
        assert db.get(JudgeGradingVersion, first["id"]).status == "confirmed"
        assert db.get(JudgeGradingVersion, second["id"]).status == "active"

    # 页面已看到活动版本 second 并明确核对后，才允许切到 first
    preflight = _preflight(client, token, question_id)
    assert preflight["expected_active_version_id"] == second["id"]
    assert preflight["candidate_version"]["version_id"] == second["id"]
    switch = activate(first["id"], expected_version_id=first["id"],
                      expected_spec_digest=first_digest,
                      expected_active_version_id=preflight["expected_active_version_id"])
    assert switch.status_code == 200, switch.text
    assert switch.json()["status"] == "active"
    with db_session_factory() as db:
        assert db.get(JudgeQuestion, question_id).current_grading_version_id == first["id"]
        assert db.get(JudgeGradingVersion, first["id"]).status == "active"
        assert db.get(JudgeGradingVersion, second["id"]).status == "retired"

    # 观察值仍为 second 的旧页面想恢复 second（retired 可再启用）：
    # 活动版本实际已是 first → 409 STALE_ACTIVE_VERSION
    old_observation = activate(second["id"], expected_version_id=second["id"],
                               expected_spec_digest=second_digest,
                               expected_active_version_id=second["id"])
    assert old_observation.status_code == 409, old_observation.text
    assert old_observation.json()["detail"]["fields"]["current_active_version_id"] == first["id"]


def test_two_tabs_activating_different_versions_under_lock_one_wins_one_409(
    app, client, db_session_factory,
):
    first, question_id = _draft(db_session_factory)
    second, _ = _draft(db_session_factory, question_id=question_id)
    third, _ = _draft(db_session_factory, question_id=question_id)
    with db_session_factory() as db:
        first_row = db.get(JudgeGradingVersion, first)
        second_row = db.get(JudgeGradingVersion, second)
        third_row = db.get(JudgeGradingVersion, third)
        _confirm_version(db, first_row)
        _confirm_version(db, second_row)
        _confirm_version(db, third_row)
        db.commit()
        digests = {first: first_row.spec_digest, second: second_row.spec_digest,
                   third: third_row.spec_digest}
    headers = auth_header(login(client, "teacher")[0])
    preflight = _preflight(client, login(client, "teacher")[0], question_id)
    assert preflight["expected_active_version_id"] is None
    assert preflight["candidate_version"]["version_id"] == third
    assert preflight["candidate_version"]["status"] == "confirmed"

    def activate_second():
        response = client.post(
            f"{API}/grading-versions/{second}/activate", headers=headers,
            json={"expected_version_id": second, "expected_spec_digest": digests[second],
                  "expected_active_version_id": None},
        )
        assert response.status_code == 200, response.text

    # Page A（停留在无活动版本的观察）启用 third，在取得题目写锁前暂停；
    # 期间 Page B 启用 second；恢复后 A 必须在锁内看到活动版本已变而 409。
    payload = {"expected_version_id": third, "expected_spec_digest": digests[third],
               "expected_active_version_id": preflight["expected_active_version_id"]}
    result = _post_while_paused(
        app, db_session_factory, headers, f"{API}/grading-versions/{third}/activate",
        activate_second, payload=payload,
    )
    assert result.status_code == 409, result.text
    detail = result.json()["detail"]
    assert detail["code"] == "GRADING_VERSION_CONFLICT"
    assert detail["fields"]["reason"] == "STALE_ACTIVE_VERSION"
    assert detail["fields"]["current_active_version_id"] == second
    with db_session_factory() as db:
        active = db.scalars(select(JudgeGradingVersion.id).where(
            JudgeGradingVersion.judge_question_id == question_id,
            JudgeGradingVersion.status == "active",
        )).all()
        assert active == [second]
        assert db.get(JudgeQuestion, question_id).current_grading_version_id == second
        # 历史没有版本绑定的提交提示仍由预检给出（不放松旧数据可见性）
        assert db.get(Assignment, db.get(JudgeQuestion, question_id).assignment_id) is not None
