"""One teacher closes an unused lesson while its other window is still saving."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import event, select

from app.models import Chapter, Course, LabAssessment, Lesson
from app.models.lab import LabWizardDraft
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case


@pytest.mark.parametrize("target", ["wizard", "assessment"])
def test_authoring_save_does_not_revive_deleted_lesson(
    client, app, db_session_factory, test_settings, target,
):
    case = make_case(db_session_factory, test_settings)
    auth = headers(case.teacher, test_settings)
    with db_session_factory() as db:
        chapter = Chapter(course_id=db.scalar(select(Course.id).where(
            Course.teacher_id == case.teacher.id)), title="Test chapter")
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title="Experiment", content_type="notebook")
        db.add(lesson)
        db.commit()
    url = f"/api/v1/labs/entries/lesson/{lesson.id}/{target}"
    payload = {"revision": 0, "state": {"mode": "auto", "step": 1, "config": {}}}
    if target == "assessment":
        payload = {"requirements": "Start here"}

    checked, resume = Event(), Event()
    engine = db_session_factory.kw["bind"]
    def pause_before_lock(conn, cursor, statement, params, context, many):
        if checked.is_set():
            return
        # SQLite does not lock the lesson at SELECT FOR UPDATE; align the
        # race at the first actual write. MySQL locks the parent earlier.
        if engine.dialect.name == "sqlite":
            lock_point = statement.startswith(("INSERT INTO lab_wizard_drafts", "INSERT INTO lab_assessments"))
        else:
            lock_point = "FROM lessons" in statement and "FOR UPDATE" in statement
        if lock_point:
            checked.set()
            assert resume.wait(15)

    def save():
        with SynchronousASGIClient(app) as window:
            return window.put(url, headers=auth, json=payload)

    event.listen(engine, "before_cursor_execute", pause_before_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(save)
            try:
                assert checked.wait(15)
                assert client.delete(f"/api/v1/lessons/{lesson.id}", headers=auth).status_code == 204
            finally:
                resume.set()
            result = pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", pause_before_lock)
    with db_session_factory() as db:
        key = f"lesson:{lesson.id}"
        assert db.get(Lesson, lesson.id) is None
        wizard = db.get(LabWizardDraft, (case.teacher.id, key))
        assessment = db.scalar(select(LabAssessment.id).where(LabAssessment.entry_key == key))
        assert (result.status_code, wizard is not None, assessment is not None) == (404, False, False)
    assert result.json()["detail"]["code"] == "LAB_ENTRY_NOT_FOUND"
