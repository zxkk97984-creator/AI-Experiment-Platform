"""专题 02/07：作业发布只读预检、确认式发布、修订防过期与原子绑定。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.errors import api_error
from app.models import (
    Assignment,
    AuditEvent,
    Course,
    JudgeGradingVersion,
)
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn
from app.services import gradebook_service
from app.services.grading_values import encode_value
from conftest import (
    activate_legacy_assignment_versions,
    auth_header,
    create_course_db,
    create_user,
    login,
)

API = "/api/v1"
JUDGE = "/api/v1/judge"
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
# Keep "future deadline" assertions relative to the clock so the suite does
# not start failing merely because a hard-coded calendar day has passed.
_DUE_DATE = (datetime.now(CST) + timedelta(days=3)).date()
DEFAULT_DUE_AT = datetime(_DUE_DATE.year, _DUE_DATE.month, _DUE_DATE.day, 18, 0, tzinfo=CST)
DEFAULT_DUE_UTC = DEFAULT_DUE_AT.astimezone(UTC)
DEFAULT_DUE_TEXT = DEFAULT_DUE_AT.isoformat()
STALE_DUE_AT = DEFAULT_DUE_AT.replace(hour=19)
STALE_DUE_UTC = STALE_DUE_AT.astimezone(UTC)
STALE_DUE_TEXT = STALE_DUE_AT.isoformat()
CROSS_DUE_AT = datetime(_DUE_DATE.year, _DUE_DATE.month, _DUE_DATE.day, 0, 30, tzinfo=CST)
CROSS_DUE_UTC = CROSS_DUE_AT.astimezone(UTC)
CROSS_DUE_TEXT = CROSS_DUE_AT.isoformat()


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _db_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _setup(client, factory, *, prefix: str, students=("a", "b")):
    teacher = create_user(factory, f"{prefix}_teacher", "teacher")
    ids = {
        name: create_user(factory, f"{prefix}_{name}", "student").id for name in students
    }
    token, _ = login(client, teacher.username)
    headers = auth_header(token)
    course_id = create_course_db(
        factory, teacher_username=teacher.username, title=f"{prefix} 课程",
        status="published", visibility="public",
    )
    with factory() as db:
        course = db.get(Course, course_id)
        offering = grant_offering(db, course, list(ids.values()))
        db.commit()
        offering_id = offering.id
    return {
        "headers": headers, "teacher_id": teacher.id, "course_id": course_id,
        "offering_id": offering_id, "students": ids, "token": token,
    }


def grant_offering(db, course, student_ids):
    from conftest import grant_teaching_fixture

    return grant_teaching_fixture(db, course, list(student_ids))


def _create_assignment(client, headers, ctx, *, title="发布测试作业", due_at=DEFAULT_DUE_TEXT):
    response = client.post(
        f"{API}/assignments", headers=headers,
        json={
            "course_id": ctx["course_id"], "offering_id": ctx["offering_id"],
            "title": title, "status": "draft", "due_at": due_at,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_question(client, headers, assignment_id, *, title="两数相加", function_name="add",
                  grading_mode="legacy", memory_limit_mb=256):
    response = client.post(
        f"{API}/assignments/{assignment_id}/questions", headers=headers,
        json={
            "title": title, "grading_mode": grading_mode, "function_name": function_name,
            "signature": f"def {function_name}(a, b):", "starter_code": "",
            "public_cases": [], "memory_limit_mb": memory_limit_mb, "time_limit_ms": 10000,
            "hidden_tests": f"def test_{function_name}():\n    assert {function_name}(1, 2) == 3\n",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _preflight(client, headers, assignment_id, **params):
    response = client.get(
        f"{API}/assignments/{assignment_id}/publish/preflight", headers=headers, params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _blocker(blockers, reason_code):
    return next(item for item in blockers if item.get("reason_code") == reason_code)


def _version_payload():
    return {
        "schema_version": 1, "entry_function": "add", "execution_model": "data_v1",
        "groups": [
            {"id": "F1", "name": "功能", "dimension": "F", "max_score": 60,
             "cases": [{"id": "F1-1", "input": encode_value((1, 2)),
                        "expected": encode_value(3), "compare": {"kind": "literal"}}]},
            {"id": "R1", "name": "边界", "dimension": "R", "max_score": 10,
             "cases": [{"id": "R1-1", "input": encode_value((-1, 1)),
                        "expected": encode_value(0), "compare": {"kind": "literal"}}]},
        ],
    }


def _gradebook_counts(factory):
    with factory() as db:
        return (
            db.scalar(select(func.count()).select_from(Gradebook)),
            db.scalar(select(func.count()).select_from(GradebookColumn)),
            db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "gradebook.bind")),
        )


def test_publish_preflight_is_read_only_and_reports_authoritative_contract(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_contract")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    q1 = _add_question(client, ctx["headers"], assignment["id"], title="第一题", function_name="add")
    q2 = _add_question(client, ctx["headers"], assignment["id"], title="第二题", function_name="add")
    activate_legacy_assignment_versions(db_session_factory, assignment["id"])
    with db_session_factory() as db:
        versions = {
            row.judge_question_id: row for row in db.scalars(
                select(JudgeGradingVersion).where(JudgeGradingVersion.judge_question_id.in_([q1, q2]))
            ).all()
        }
        before = db.get(Assignment, assignment["id"])
        before_updated = before.updated_at
        version_ids = {qid: row.id for qid, row in versions.items()}
        version_numbers = {qid: row.version for qid, row in versions.items()}
        assert version_ids[q1] != version_ids[q2]
        assert set(version_numbers.values()) == {1}
    assert _gradebook_counts(db_session_factory) == (0, 0, 0)

    body = _preflight(client, ctx["headers"], assignment["id"])
    assert body["ready"] is True and body["blockers"] == []
    assert body["already_published"] is False and body["status"] == "draft"
    assert body["revision"] == body["digest"] and len(body["revision"]) == 64
    assert _dt(body["effective_due_at"]) == DEFAULT_DUE_UTC
    assert body["schedule"]["has_deadline"] is True and body["schedule"]["is_past"] is False
    assert body["audience"]["mode"] == "all_enrolled"
    assert body["target_count"] == 2
    assert set(body["audience"]["target_student_ids"]) == set(ctx["students"].values())
    assert body["excluded_count"] == 0
    assert body["environment"]["environment_version_id"] is not None
    assert body["environment"]["ready"] is True
    assert body["environment"]["python_version"] == "3.12"
    assert body["question_count"] == 2
    assert body["rules_ready"] is True
    assert [rule["question_index"] for rule in body["grading_rules"]] == [1, 2]
    assert [rule["question_id"] for rule in body["grading_rules"]] == [q1, q2]
    for rule, qid in zip(body["grading_rules"], (q1, q2), strict=True):
        assert rule["ready"] is True
        assert rule["issues"] == []
        assert rule["executable_version"]["version_id"] == version_ids[qid]
        assert rule["executable_version"]["version_number"] == version_numbers[qid] == 1
        assert rule["executable_version"]["case_count"] >= 1
        assert rule["executable_version"]["spec_digest"]
    # 成绩册去向与阻塞项预检不得写库
    assert body["gradebook"]["applicable"] is True
    assert body["gradebook"]["will_bind"] is True
    assert body["gradebook"]["action"] == "bind"
    assert body["gradebook"]["category_key"] == "regular"
    assert body["gradebook"]["category_title"] == "平时成绩"
    assert _gradebook_counts(db_session_factory) == (0, 0, 0)
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.status == "draft" and row.published_at is None
        assert row.updated_at == before_updated
    # 相同状态预检修订稳定；内容变更后修订立即变化
    assert _preflight(client, ctx["headers"], assignment["id"])["revision"] == body["revision"]
    patched = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"title": "改名后的作业"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["revision"] != body["revision"]
    assert _preflight(client, ctx["headers"], assignment["id"])["revision"] == patched.json()["revision"]
    # 角色边界：学生与其他教师不可预检
    with db_session_factory() as db:
        student_token, _ = login(client, "pf_contract_a")
    denied = client.get(f"{API}/assignments/{assignment['id']}/publish/preflight",
                        headers=auth_header(student_token))
    assert denied.status_code == 403
    create_user(db_session_factory, "pf_other_teacher", "teacher")
    other_token, _ = login(client, "pf_other_teacher")
    denied = client.get(f"{API}/assignments/{assignment['id']}/publish/preflight",
                        headers=auth_header(other_token))
    # 授课范围外的教师对作业本身不可见（既有范围策略返回 404，不泄露存在性）
    assert denied.status_code == 404, denied.text
    assert denied.json()["detail"]["code"] == "ASSIGNMENT_NOT_FOUND"


def test_confirm_rejects_roster_change_since_preview(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_roster")
    assignment_id = _create_assignment(client, ctx["headers"], ctx)["id"]
    _add_question(client, ctx["headers"], assignment_id)
    activate_legacy_assignment_versions(db_session_factory, assignment_id)
    preview = _preflight(client, ctx["headers"], assignment_id)
    assert preview["ready"] and preview["target_count"] == 2
    newcomer = create_user(db_session_factory, "pf_roster_new", "student")
    with db_session_factory() as db:
        grant_offering(db, db.get(Course, ctx["course_id"]), [newcomer.id])
        db.commit()
    assert _preflight(client, ctx["headers"], assignment_id)["target_count"] == 3
    response = client.post(
        f"{API}/assignments/{assignment_id}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": preview["revision"], "expected_digest": preview["digest"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "ASSIGNMENT_PUBLISH_STALE"
    assert _preflight(client, ctx["headers"], assignment_id)["status"] == "draft"


def test_confirm_publish_binds_gradebook_atomically_and_is_idempotent(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_confirm")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    _add_question(client, ctx["headers"], assignment["id"])
    activate_legacy_assignment_versions(db_session_factory, assignment["id"])
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["ready"] is True

    confirmed = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={
            "expected_revision": pre["revision"], "expected_digest": pre["digest"],
            "gradebook_binding": {"enabled": True, "category_key": "regular"},
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    published = confirmed.json()
    assert published["status"] == "published"
    assert published["already_published"] is False
    assert published["revision"] == pre["revision"] == published["digest"]
    assert _dt(published["due_at"]) == DEFAULT_DUE_UTC
    assert published["published_at"]
    assert published["gradebook_destination"]["will_bind"] is True
    assert published["gradebook_destination"]["category_key"] == "regular"
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.status == "published" and row.published_at is not None
        assert _db_utc(row.due_at) == DEFAULT_DUE_UTC
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == ctx["offering_id"]))
        assert book is not None and book.revision >= 2
        column = db.scalar(select(GradebookColumn).where(
            GradebookColumn.gradebook_id == book.id,
            GradebookColumn.source_kind == "assignment",
            GradebookColumn.source_id == assignment["id"],
        ))
        assert column is not None and column.inactive is False
        category = db.get(GradebookCategory, column.category_id)
        assert category.key == "regular" and category.title == "平时成绩"
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.action == "gradebook.bind")) == 1
        first_published_at = _db_utc(row.published_at)
    # 学生与教师后续读取都得到与确认响应一致的截止时间
    student_headers = auth_header(login(client, "pf_confirm_a")[0])
    student_view = client.get(f"{API}/assignments/{assignment['id']}", headers=student_headers)
    assert student_view.status_code == 200, student_view.text
    assert _dt(student_view.json()["due_at"]) == _dt(published["due_at"])
    teacher_view = client.get(f"{API}/assignments/{assignment['id']}", headers=ctx["headers"])
    assert _dt(teacher_view.json()["due_at"]) == _dt(published["due_at"])
    listing = client.get(f"{API}/assignments", headers=ctx["headers"], params={"course_id": ctx["course_id"]})
    item = next(row for row in listing.json()["items"] if row["id"] == assignment["id"])
    assert _dt(item["due_at"]) == _dt(published["due_at"])

    # 重复确认（同修订）幂等：不得重复建分项或审计
    repeat = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={
            "expected_revision": pre["revision"], "expected_digest": pre["digest"],
            "gradebook_binding": {"enabled": True, "category_key": "regular"},
        },
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["already_published"] is True
    assert repeat.json()["status"] == "published"
    assert _gradebook_counts(db_session_factory) == (1, 5, 1)  # 1 册 + 4 个人工分项 + 1 自动分项
    with db_session_factory() as db:
        assert _db_utc(db.get(Assignment, assignment["id"]).published_at) == first_published_at


def test_stale_revision_cannot_publish_or_overwrite_due_at(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_stale")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    _add_question(client, ctx["headers"], assignment["id"])
    activate_legacy_assignment_versions(db_session_factory, assignment["id"])
    stale = _preflight(client, ctx["headers"], assignment["id"])
    assert stale["ready"] is True

    # 第二个页面把截止时间从 18:00 改成 19:00，并基于预检修订落库
    moved = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"due_at": STALE_DUE_TEXT, "expected_revision": stale["revision"]},
    )
    assert moved.status_code == 200, moved.text
    fresh_revision = moved.json()["revision"]
    assert fresh_revision != stale["revision"]
    assert _dt(moved.json()["due_at"]) == STALE_DUE_UTC

    # 旧页面用旧修订确认 / 走兼容发布入口 / PATCH，都必须 409 且不产生任何写入
    confirm_old = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": stale["revision"], "expected_digest": stale["digest"]},
    )
    assert confirm_old.status_code == 409, confirm_old.text
    detail = confirm_old.json()["detail"]
    assert detail["code"] == "ASSIGNMENT_PUBLISH_STALE"
    assert detail["fields"]["current_revision"] == fresh_revision
    legacy_old = client.post(
        f"{API}/assignments/{assignment['id']}/publish", headers=ctx["headers"],
        json={"expected_revision": stale["revision"]},
    )
    assert legacy_old.status_code == 409, legacy_old.text
    assert legacy_old.json()["detail"]["code"] == "ASSIGNMENT_PUBLISH_STALE"
    patch_old = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"title": "旧页面标题", "expected_revision": stale["revision"]},
    )
    assert patch_old.status_code == 409, patch_old.text
    assert patch_old.json()["detail"]["code"] == "ASSIGNMENT_REVISION_CONFLICT"
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.status == "draft" and row.published_at is None
        assert row.title == "发布测试作业"
        assert _db_utc(row.due_at) == STALE_DUE_UTC
    assert _gradebook_counts(db_session_factory) == (0, 0, 0)

    # 重新预检后确认：18:00 修改为 19:00 的权威值贯通预检/确认/数据库/师生读取
    fresh = _preflight(client, ctx["headers"], assignment["id"])
    assert fresh["revision"] == fresh_revision
    assert _dt(fresh["effective_due_at"]) == STALE_DUE_UTC
    confirmed = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": fresh_revision, "expected_digest": fresh["digest"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert _dt(confirmed.json()["due_at"]) == STALE_DUE_UTC
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.status == "published"
        assert _db_utc(row.due_at) == STALE_DUE_UTC
    student = client.get(f"{API}/assignments/{assignment['id']}",
                         headers=auth_header(login(client, "pf_stale_a")[0]))
    assert _dt(student.json()["due_at"]) == STALE_DUE_UTC
    listed = client.get(f"{API}/assignments", headers=ctx["headers"],
                        params={"course_id": ctx["course_id"]}).json()["items"]
    item = next(row for row in listed if row["id"] == assignment["id"])
    assert _dt(item["due_at"]) == STALE_DUE_UTC


def test_due_at_clear_cross_day_past_and_field_validation(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_time")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    _add_question(client, ctx["headers"], assignment["id"])
    activate_legacy_assignment_versions(db_session_factory, assignment["id"])

    # 跨日：+08:00 的 00:30 落在 UTC 前一日 16:30
    cross = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"due_at": CROSS_DUE_TEXT},
    )
    assert cross.status_code == 200, cross.text
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert _dt(pre["effective_due_at"]) == CROSS_DUE_UTC
    assert pre["schedule"]["is_past"] is False

    # 清空截止时间：权威值为 null，作业保持开放（非阻塞）
    cleared = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"], json={"due_at": None},
    )
    assert cleared.status_code == 200, cleared.text
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["effective_due_at"] is None
    assert pre["schedule"]["has_deadline"] is False and pre["schedule"]["is_past"] is False
    assert pre["ready"] is True

    # 过去时间：预检给出非阻塞警告；兼容旧行为仍可发布（学生端由截止门禁拦截提交）
    past = "2020-01-01T00:00:00+08:00"
    patched = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"], json={"due_at": past},
    )
    assert patched.status_code == 200, patched.text
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert _dt(pre["effective_due_at"]) == datetime(2019, 12, 31, 16, 0, tzinfo=UTC)
    assert pre["schedule"]["is_past"] is True
    assert pre["ready"] is True
    assert any(item["code"] == "DUE_AT_PAST" for item in pre["warnings"])
    assert pre["blockers"] == []

    # 非法时间由服务端校验并给出字段路径，旧值保持不变
    bad_time = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"due_at": "2026-13-40T99:00:00+08:00"},
    )
    assert bad_time.status_code == 422, bad_time.text
    assert bad_time.json()["detail"]["code"] == "VALIDATION_ERROR"
    assert bad_time.json()["detail"]["field_errors"][0]["path"] == "due_at"

    # 范围修改：无效教学班 / 同学生冲突均由服务端 422 拒绝，不落部分修改
    bad_class = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"audience_mode": "selected_classes", "audience_class_ids": [999999]},
    )
    assert bad_class.status_code == 422, bad_class.text
    # 授课班任务只接受本授课班范围；非法范围由既有受众校验拒绝
    assert bad_class.json()["detail"]["code"] == "AUDIENCE_SCOPE_INVALID"
    assert bad_class.json()["detail"]["field_errors"][0]["path"] == "audience"
    conflict = client.patch(
        f"{API}/assignments/{assignment['id']}", headers=ctx["headers"],
        json={"whitelist_student_ids": [ctx["students"]["a"]],
              "excluded_student_ids": [ctx["students"]["a"]]},
    )
    assert conflict.status_code == 422, conflict.text
    assert conflict.json()["detail"]["code"] == "AUDIENCE_STUDENT_CONFLICT"
    assert conflict.json()["detail"]["field_errors"][0]["path"] == "excluded_student_ids"
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.audience_mode == "all_enrolled"
        assert _db_utc(row.due_at) == datetime(2019, 12, 31, 16, 0, tzinfo=UTC)

    confirmed = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"], "expected_digest": pre["digest"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "published"
    assert _dt(confirmed.json()["due_at"]) == datetime(2019, 12, 31, 16, 0, tzinfo=UTC)


def test_grading_rule_preflight_guides_independent_confirm_and_activate_steps(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="pf_rules")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    question_id = _add_question(client, ctx["headers"], assignment["id"])

    # 无题/无版本等阻塞项都是结构化对象，确认发布返回 409 且不改变状态
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["ready"] is False
    blocker = _blocker(pre["blockers"], "GRADING_VERSION_MISSING")
    assert blocker["code"] == "GRADING_VERSION_REQUIRED"
    assert blocker["question_id"] == question_id and blocker["question_index"] == 1
    assert blocker["step"] == "grading_version" and blocker["substep"] == "save_draft"
    blocked = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"]},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "ASSIGNMENT_PUBLISH_BLOCKED"
    with db_session_factory() as db:
        assert db.get(Assignment, assignment["id"]).status == "draft"

    # 1) 保存草稿：仍缺“确认并冻结”
    created = client.post(
        f"{JUDGE}/questions/{question_id}/grading-versions", headers=ctx["headers"],
        json={"payload": _version_payload(), "entry_function": "add"},
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["status"] == "draft" and draft["version"] == 1
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["rules_ready"] is False
    blocker = _blocker(pre["blockers"], "GRADING_VERSION_DRAFT_NOT_CONFIRMED")
    assert blocker["substep"] == "confirm"
    assert blocker["question_id"] == question_id and blocker["question_index"] == 1
    assert blocker["version_id"] == draft["id"] and blocker["version_number"] == 1
    assert blocker["case_count"] == 2
    assert blocker["spec_digest"] == draft["spec_digest"]
    rule = pre["grading_rules"][0]
    assert rule["ready"] is False
    assert rule["latest_version"]["version_id"] == draft["id"]
    assert rule["latest_version"]["version_number"] == 1
    assert rule["issues"][0]["code"] == "GRADING_VERSION_DRAFT_NOT_CONFIRMED"
    assert rule["issues"][0]["substep"] == "confirm"

    # 未确认前启用/发布都不可越过服务端门禁
    early = client.post(
        f"{JUDGE}/grading-versions/{draft['id']}/activate", headers=ctx["headers"],
        json={"expected_version_id": draft["id"], "expected_spec_digest": draft["spec_digest"],
              "expected_active_version_id": None},
    )
    assert early.status_code == 409, early.text

    # 2) 确认冻结：仍缺“启用”
    confirmed = client.post(
        f"{JUDGE}/grading-versions/{draft['id']}/confirm", headers=ctx["headers"],
        json={"confirm_isolated_case_v2": True, "expected_spec_digest": draft["spec_digest"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_digest = confirmed.json()["spec_digest"]
    assert confirmed_digest != draft["spec_digest"]  # 确认冻结逐例隔离标记会重算摘要
    pre = _preflight(client, ctx["headers"], assignment["id"])
    blocker = _blocker(pre["blockers"], "GRADING_VERSION_NOT_ACTIVE")
    assert blocker["substep"] == "activate"
    assert blocker["version_id"] == draft["id"] and blocker["version_number"] == 1
    assert blocker["case_count"] == 2 and blocker["spec_digest"] == confirmed_digest
    blocked = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"]},
    )
    assert blocked.status_code == 409, blocked.text
    with db_session_factory() as db:
        assert db.get(Assignment, assignment["id"]).status == "draft"

    # 3) 启用后预检通过，确认发布成功
    activated = client.post(
        f"{JUDGE}/grading-versions/{draft['id']}/activate", headers=ctx["headers"],
        json={"expected_version_id": draft["id"], "expected_spec_digest": confirmed_digest,
              "expected_active_version_id": None},
    )
    assert activated.status_code == 200, activated.text
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["ready"] is True and pre["blockers"] == []
    assert pre["rules_ready"] is True
    rule = pre["grading_rules"][0]
    assert rule["ready"] is True
    assert rule["executable_version"]["version_id"] == draft["id"]
    assert rule["executable_version"]["version_number"] == 1
    assert rule["executable_version"]["case_count"] == 2
    assert rule["executable_version"]["spec_digest"] == confirmed_digest
    final = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"], "expected_digest": pre["digest"]},
    )
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "published"


def test_preflight_reports_memory_environment_and_ai_blockers_per_question(
    client, db_session_factory, test_settings, monkeypatch,
):
    # 夹具默认显式开启 AI；本用例验证关闭时“缺少 AI 配置”是逐题阻塞项
    monkeypatch.setattr(test_settings, "ai_enabled", False)
    ctx = _setup(client, db_session_factory, prefix="pf_env")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    question_id = _add_question(
        client, ctx["headers"], assignment["id"], title="内存过小的 AI 题",
        function_name="add", grading_mode="active", memory_limit_mb=128,
    )
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["ready"] is False
    assert pre["environment_ready"] is False, pre["blockers"]
    assert pre["rules_ready"] is False, pre["grading_rules"]
    codes = {item["code"] for item in pre["blockers"]}
    assert {"MEMORY_BELOW_ENV_MIN", "AI_NOT_READY", "GRADING_VERSION_REQUIRED"} <= codes
    memory = next(item for item in pre["blockers"] if item["code"] == "MEMORY_BELOW_ENV_MIN")
    assert memory["question_id"] == question_id and memory["question_index"] == 1
    assert memory["field"] == "memory_limit_mb"
    assert memory["fields"]["memory_limit_mb"] == 128
    assert memory["fields"]["minimum_memory_mb"] == 256
    ai = next(item for item in pre["blockers"] if item["code"] == "AI_NOT_READY")
    assert ai["question_id"] == question_id and ai["question_index"] == 1
    assert ai["step"] == "ai_rubric"
    rule = pre["grading_rules"][0]
    assert rule["rubric"]["required"] is True and rule["rubric"]["ready"] is False
    blocked = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"]},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["fields"]["blockers"]

    raised = client.patch(
        f"{API}/assignments/{assignment['id']}/questions/{question_id}", headers=ctx["headers"],
        json={"memory_limit_mb": 512},
    )
    assert raised.status_code == 200, raised.text
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert "MEMORY_BELOW_ENV_MIN" not in {item["code"] for item in pre["blockers"]}
    assert "AI_NOT_READY" in {item["code"] for item in pre["blockers"]}


def test_gradebook_binding_failure_rolls_back_published_status(client, db_session_factory, monkeypatch):
    ctx = _setup(client, db_session_factory, prefix="pf_atomic")
    assignment = _create_assignment(client, ctx["headers"], ctx)
    _add_question(client, ctx["headers"], assignment["id"])
    activate_legacy_assignment_versions(db_session_factory, assignment["id"])
    pre = _preflight(client, ctx["headers"], assignment["id"])
    assert pre["ready"] is True
    original_sync = gradebook_service.sync_binding

    def explode(*args, **kwargs):
        raise api_error(409, "GRADEBOOK_BINDING_CONFIRM", "成绩册调整需要二次确认")

    monkeypatch.setattr(gradebook_service, "sync_binding", explode)
    failed = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"]},
    )
    assert failed.status_code == 409, failed.text
    assert failed.json()["detail"]["code"] == "GRADEBOOK_BINDING_CONFIRM"
    with db_session_factory() as db:
        row = db.get(Assignment, assignment["id"])
        assert row.status == "draft", "成绩册绑定失败不得留下已发布状态"
        assert row.published_at is None
    assert _gradebook_counts(db_session_factory) == (0, 0, 0)

    # 恢复真实绑定：错误分类在预检阶段即成为结构化阻塞，不创建成绩册
    monkeypatch.setattr(gradebook_service, "sync_binding", original_sync)
    missing = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"],
              "gradebook_binding": {"enabled": True, "category_key": "no_such_category"}},
    )
    assert missing.status_code == 409, missing.text
    detail = missing.json()["detail"]
    assert detail["code"] == "ASSIGNMENT_PUBLISH_BLOCKED"
    assert any(item["code"] == "GRADEBOOK_CATEGORY_NOT_FOUND" for item in detail["fields"]["blockers"])
    with db_session_factory() as db:
        assert db.get(Assignment, assignment["id"]).status == "draft"
    assert _gradebook_counts(db_session_factory) == (0, 0, 0)

    ok = client.post(
        f"{API}/assignments/{assignment['id']}/publish/confirm", headers=ctx["headers"],
        json={"expected_revision": pre["revision"],
              "gradebook_binding": {"enabled": True, "category_key": "regular"}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "published"
    assert _gradebook_counts(db_session_factory) == (1, 5, 1)


def test_teacher_second_rule_version_uses_same_question_and_business_sequence(client, db_session_factory):
    ctx = _setup(client, db_session_factory, prefix="two_rule_versions")
    header = ctx["headers"]
    assignment = _create_assignment(client, header, ctx)
    first = _add_question(client, header, assignment["id"], title="独立题")
    focus = _add_question(client, header, assignment["id"], title="同题两版")
    url = f"{JUDGE}/questions/{focus}/grading-versions"

    def version(qid, old, number):
        payload = _version_payload()
        if number == 2:
            payload["groups"][0]["cases"][0]["input"] = encode_value((20, 22))
            payload["groups"][0]["cases"][0]["expected"] = encode_value(42)
        made = client.post(f"{JUDGE}/questions/{qid}/grading-versions", headers=header,
                           json={"payload": payload, "entry_function": "add"})
        assert made.status_code == 201, made.text
        draft = made.json()
        assert draft["version"] == number
        if qid == focus and old is None:
            pre = _preflight(client, header, assignment["id"])
            blocker = _blocker(pre["blockers"], "GRADING_VERSION_DRAFT_NOT_CONFIRMED")
            assert (blocker["question_id"], blocker["question_index"]) == (focus, 2)
            assert blocker["version_id"] == draft["id"] and blocker["version_number"] == number
        path = f"{JUDGE}/grading-versions/{draft['id']}"
        frozen = client.post(path + "/confirm", headers=header, json={
            "confirm_isolated_case_v2": True, "expected_spec_digest": draft["spec_digest"],
        })
        assert frozen.status_code == 200, frozen.text
        freeze = frozen.json()
        active = client.post(path + "/activate", headers=header, json={
            "expected_version_id": draft["id"], "expected_spec_digest": freeze["spec_digest"],
            "expected_active_version_id": old,
        })
        assert active.status_code == 200, active.text
        assert active.json()["version"] == number
        entry = client.get(path, headers=header)
        assert entry.status_code == 200 and entry.json()["version"] == number
        return draft["id"]

    version(first, None, 1)
    old = version(focus, None, 1)
    fresh = version(focus, old, 2)
    assert old != fresh and fresh != 2
    listed = client.get(url, headers=header)
    assert listed.status_code == 200, listed.text
    entries = listed.json()
    if isinstance(entries, dict):
        entries = entries["items"]
    assert {item["id"]: item["version"] for item in entries} == {old: 1, fresh: 2}
    preflight = _preflight(client, header, assignment["id"])
    assert preflight["ready"]
    row = next(r for r in preflight["grading_rules"] if r["question_id"] == focus)
    assert row["executable_version"]["version_id"] == fresh
    assert row["executable_version"]["version_number"] == 2
    closed = client.post(f"{API}/assignments/{assignment['id']}/publish/confirm", headers=header,
                         json={"expected_revision": preflight["revision"], "expected_digest": preflight["digest"]})
    assert closed.status_code == 200 and closed.json()["status"] == "published"
