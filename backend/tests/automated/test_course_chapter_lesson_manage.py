"""教师端课程目录管理接口测试：章节编辑/删除、课时删除/移动/发布切换"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conftest import auth_header, create_user, login


def _create_course(client, teacher_token):
    resp = client.post(
        "/api/v1/courses",
        headers=auth_header(teacher_token),
        json={"title": "章节管理测试课程", "description": "desc"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _create_chapter(client, teacher_token, course_id, title="第一章", order_index=1):
    resp = client.post(
        f"/api/v1/courses/{course_id}/chapters",
        headers=auth_header(teacher_token),
        json={"title": title, "order_index": order_index},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _create_lesson(client, teacher_token, chapter_id, title="第一课", **fields):
    resp = client.post(
        f"/api/v1/chapters/{chapter_id}/lessons",
        headers=auth_header(teacher_token),
        json={"title": title, "content_type": "markdown", "content": "# 内容", "order_index": 1, **fields},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_lesson_create_defaults_to_draft(client, db_session_factory):
    """新建课时默认草稿，读取接口返回 status 字段"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    lesson = _create_lesson(client, teacher_token, chapter["id"])

    assert lesson["status"] == "draft"

    chapters = client.get(
        f"/api/v1/courses/{course_id}/chapters", headers=auth_header(teacher_token)
    ).json()["items"]
    assert chapters[0]["lessons"][0]["status"] == "draft"


def test_notebook_lesson_read_includes_template_id(client, db_session_factory):
    """课程目录返回 Notebook 课时的模板绑定，教师编辑页可直接进入 Studio"""
    teacher = create_user(db_session_factory, "teacher_with_template", "teacher")
    teacher_token, _ = login(client, "teacher_with_template")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    lesson = _create_lesson(client, teacher_token, chapter["id"], title="Notebook 课时")

    from app.models import Lesson, NotebookTemplate

    with db_session_factory() as db:
        template = NotebookTemplate(
            name="Notebook 课时模板",
            status="draft",
            owner_id=teacher.id,
        )
        db.add(template)
        db.flush()
        db.get(Lesson, lesson["id"]).template_id = template.id
        db.commit()

    chapters = client.get(
        f"/api/v1/courses/{course_id}/chapters", headers=auth_header(teacher_token)
    ).json()["items"]
    assert chapters[0]["lessons"][0]["template_id"] == template.id


def test_update_lesson_title_and_status(client, db_session_factory):
    """PATCH 课时：修改标题与发布状态"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    lesson = _create_lesson(client, teacher_token, chapter["id"])

    resp = client.patch(
        f"/api/v1/lessons/{lesson['id']}",
        headers=auth_header(teacher_token),
        json={"title": "改名后的课", "status": "published"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["title"] == "改名后的课"
    assert resp.json()["status"] == "published"


def test_lesson_deadlines_preserve_instants_on_create_and_update(client, db_session_factory):
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    lesson = _create_lesson(client, teacher_token, chapter["id"], due_at="2027-01-01T12:00:00+08:00")
    assert datetime.fromisoformat(lesson["due_at"]) == datetime(2027, 1, 1, 4, tzinfo=timezone.utc)

    response = client.patch(
        f"/api/v1/lessons/{lesson['id']}",
        headers=auth_header(teacher_token),
        json={"due_at": "2027-01-02T12:00:00-05:00"},
    )
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["due_at"]) == datetime(2027, 1, 2, 17, tzinfo=timezone.utc)


def test_move_lesson_to_another_chapter(client, db_session_factory):
    """PATCH 课时传 chapter_id 移动到其他章节"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter_a = _create_chapter(client, teacher_token, course_id, "第一章", 1)
    chapter_b = _create_chapter(client, teacher_token, course_id, "第二章", 2)
    lesson = _create_lesson(client, teacher_token, chapter_a["id"])

    resp = client.patch(
        f"/api/v1/lessons/{lesson['id']}",
        headers=auth_header(teacher_token),
        json={"chapter_id": chapter_b["id"]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["chapter_id"] == chapter_b["id"]

    chapters = client.get(
        f"/api/v1/courses/{course_id}/chapters", headers=auth_header(teacher_token)
    ).json()["items"]
    assert chapters[0]["lessons"] == []
    assert chapters[1]["lessons"][0]["id"] == lesson["id"]


def test_move_lesson_rejects_cross_course_chapter(client, db_session_factory):
    """移动到其他课程的章节应被拒绝"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_a = _create_course(client, teacher_token)
    course_b = _create_course(client, teacher_token)
    chapter_a = _create_chapter(client, teacher_token, course_a)
    chapter_b = _create_chapter(client, teacher_token, course_b)
    lesson = _create_lesson(client, teacher_token, chapter_a["id"])

    resp = client.patch(
        f"/api/v1/lessons/{lesson['id']}",
        headers=auth_header(teacher_token),
        json={"chapter_id": chapter_b["id"]},
    )
    assert resp.status_code == 400, resp.text


def test_delete_lesson(client, db_session_factory):
    """DELETE 课时"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    lesson = _create_lesson(client, teacher_token, chapter["id"])

    resp = client.delete(
        f"/api/v1/lessons/{lesson['id']}", headers=auth_header(teacher_token)
    )
    assert resp.status_code == 204, resp.text

    chapters = client.get(
        f"/api/v1/courses/{course_id}/chapters", headers=auth_header(teacher_token)
    ).json()["items"]
    assert chapters[0]["lessons"] == []


def test_delete_missing_lesson_returns_404(client, db_session_factory):
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    resp = client.delete("/api/v1/lessons/99999", headers=auth_header(teacher_token))
    assert resp.status_code == 404


def test_update_chapter_title_and_order(client, db_session_factory):
    """PATCH 章节：修改标题与排序位置"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)

    resp = client.patch(
        f"/api/v1/chapters/{chapter['id']}",
        headers=auth_header(teacher_token),
        json={"title": "改名章节", "order_index": 9},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["title"] == "改名章节"
    assert resp.json()["order_index"] == 9


def test_delete_chapter_cascades_lessons(client, db_session_factory):
    """DELETE 章节：级联删除章节内全部课时"""
    create_user(db_session_factory, "teacher", "teacher")
    teacher_token, _ = login(client, "teacher")
    course_id = _create_course(client, teacher_token)
    chapter = _create_chapter(client, teacher_token, course_id)
    _create_lesson(client, teacher_token, chapter["id"])

    resp = client.delete(
        f"/api/v1/chapters/{chapter['id']}", headers=auth_header(teacher_token)
    )
    assert resp.status_code == 204, resp.text

    chapters = client.get(
        f"/api/v1/courses/{course_id}/chapters", headers=auth_header(teacher_token)
    ).json()["items"]
    assert chapters == []


def test_non_owner_teacher_cannot_manage_chapters(client, db_session_factory):
    """非课程创建者不能编辑/删除章节"""
    create_user(db_session_factory, "teacher_a", "teacher")
    create_user(db_session_factory, "teacher_b", "teacher")
    token_a, _ = login(client, "teacher_a")
    token_b, _ = login(client, "teacher_b")
    course_id = _create_course(client, token_a)
    chapter = _create_chapter(client, token_a, course_id)

    resp = client.patch(
        f"/api/v1/chapters/{chapter['id']}",
        headers=auth_header(token_b),
        json={"title": "越权改名"},
    )
    assert resp.status_code == 403

    resp = client.delete(
        f"/api/v1/chapters/{chapter['id']}", headers=auth_header(token_b)
    )
    assert resp.status_code == 403


@pytest.mark.parametrize("remove_chapter", [False, True], ids=["lesson", "chapter"])
def test_removed_lesson_does_not_reopen_wizard_progress(client, db_session_factory, remove_chapter):
    from sqlalchemy import select
    from app.models.lab import LabWizardDraft

    create_user(db_session_factory, "teacher", "teacher")
    token, _ = login(client, "teacher")
    headers = auth_header(token)
    course = _create_course(client, token)
    keep = _create_chapter(client, token, _create_course(client, token), "保留章节")
    other = _create_lesson(client, token, keep["id"], "其他实验", content_type="notebook")
    old = _create_chapter(client, token, course, "待删除章节")
    original = _create_lesson(client, token, old["id"], "旧实验", content_type="notebook")

    def wizard(lesson):
        return f"/api/v1/labs/entries/lesson/{lesson['id']}/wizard"

    for lesson in (other, original):
        state = {"mode": "auto", "step": 2, "config": {"title": lesson["title"]}}
        response = client.put(wizard(lesson), headers=headers, json={"revision": 0, "state": state})
        assert response.json() == {"revision": 1}
    target = f"chapters/{old['id']}" if remove_chapter else f"lessons/{original['id']}"
    assert client.delete(f"/api/v1/{target}", headers=headers).status_code == 204
    fresh = _create_lesson(client, token, keep["id"], "全新实验", content_type="notebook")
    progress = client.get(wizard(fresh), headers=headers).json()
    assert (progress["revision"], progress["state"]) == (0, {})
    retained = client.get(wizard(other), headers=headers).json()
    assert retained["state"]["config"]["title"] == other["title"]
    with db_session_factory() as db:
        assert db.scalars(select(LabWizardDraft.entry_key)).all() == [f"lesson:{other['id']}"]


@pytest.mark.parametrize("status", ["draft", "published"])
def test_grading_history_blocks_removal_and_preserves_wizard_progress(client, db_session_factory, status):
    from app.models import LabAssessment, Lesson

    owner = create_user(db_session_factory, "teacher", "teacher")
    token, _ = login(client, "teacher")
    headers = auth_header(token)
    chapter = _create_chapter(client, token, _create_course(client, token))
    first = _create_lesson(client, token, chapter["id"], "临时进度", content_type="notebook")
    second = _create_lesson(client, token, chapter["id"], "带评测", content_type="notebook")
    wizard = f"/api/v1/labs/entries/lesson/{first['id']}/wizard"
    state = {"mode": "manual", "step": 1, "config": {}}
    assert client.put(wizard, headers=headers, json={"revision": 0, "state": state}).status_code == 200
    with db_session_factory() as db:
        assessment = LabAssessment(entry_key=f"lesson:{second['id']}", owner_id=owner.id,
                                   version=1, status=status, config={"title": "评分标准"})
        db.add(assessment)
        db.commit()
    for target in (f"lessons/{second['id']}", f"chapters/{chapter['id']}"):
        response = client.delete(f"/api/v1/{target}", headers=headers)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LESSON_HAS_HISTORY"
    assert client.get(wizard, headers=headers).json()["state"] == state
    with db_session_factory() as db:
        assert db.get(Lesson, second["id"]) is not None
        retained = db.get(LabAssessment, assessment.id)
        assert (retained.status, retained.config) == (status, {"title": "评分标准"})


def test_lesson_removal_rolls_back_wizard_cleanup(client, db_session_factory):
    from sqlalchemy import event, select
    from app.models import Lesson
    from app.models.lab import LabWizardDraft

    create_user(db_session_factory, "teacher", "teacher")
    token, _ = login(client, "teacher")
    headers = auth_header(token)
    chapter = _create_chapter(client, token, _create_course(client, token))
    lesson = _create_lesson(client, token, chapter["id"], content_type="notebook")
    wizard = f"/api/v1/labs/entries/lesson/{lesson['id']}/wizard"
    state = {"mode": "auto", "step": 3, "config": {}}
    assert client.put(wizard, headers=headers, json={"revision": 0, "state": state}).status_code == 200

    def fail_after_cleanup(mapper, connection, target):
        assert connection.scalar(select(LabWizardDraft.revision).where(
            LabWizardDraft.entry_key == f"lesson:{target.id}")) is None
        raise RuntimeError("simulated lesson delete failure")

    event.listen(Lesson, "before_delete", fail_after_cleanup)
    try:
        with pytest.raises(RuntimeError, match="simulated lesson delete failure"):
            client.delete(f"/api/v1/lessons/{lesson['id']}", headers=headers)
    finally:
        event.remove(Lesson, "before_delete", fail_after_cleanup)
    assert client.get(wizard, headers=headers).json()["state"] == state
