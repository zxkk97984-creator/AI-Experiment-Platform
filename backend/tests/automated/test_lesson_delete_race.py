"""Same teacher saves a version or temporary progress while removing an unused lesson."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

import pytest
from sqlalchemy import event, select

from app.models import Chapter, Course, LabAssessment, Lesson
from app.models.lab import LabWizardDraft
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case


@pytest.mark.parametrize("target", ["wizard", "assessment"])
def test_lesson_deletion_rechecks_completed_save(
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

    entered, resume = Event(), Event()
    engine = db_session_factory.kw["bind"]
    caller = get_ident()

    def pause_before_lock(conn, cursor, statement, params, context, many):
        if get_ident() == caller or entered.is_set():
            return
        # SQLite locks on DML. The first InnoDB lock may be on the
        # actor or course, both of which the concurrent save also needs.
        if engine.dialect.name == "sqlite":
            lock_point = statement.startswith("DELETE FROM lab_wizard_drafts")
        else:
            lock_point = "FOR UPDATE" in statement or "LOCK IN SHARE MODE" in statement
        if lock_point:
            entered.set()
            assert resume.wait(15)

    def remove():
        with SynchronousASGIClient(app) as window:
            return window.delete(f"/api/v1/lessons/{lesson.id}", headers=auth)

    event.listen(engine, "before_cursor_execute", pause_before_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(remove)
            try:
                assert entered.wait(15)
                saved = client.put(url, headers=auth, json=payload)
                assert saved.status_code == 200, saved.text
            finally:
                resume.set()
            result = pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", pause_before_lock)
    with db_session_factory() as db:
        key = f"lesson:{lesson.id}"
        assert db.get(LabWizardDraft, (case.teacher.id, key)) is None
        if target == "assessment":
            assert result.status_code == 409
            assert result.json()["detail"]["code"] == "LESSON_HAS_HISTORY"
            assert db.get(Lesson, lesson.id) is not None
            assert db.scalar(select(LabAssessment.id).where(LabAssessment.entry_key == key)) == saved.json()["id"]
        else:
            assert result.status_code == 204
            assert db.get(Lesson, lesson.id) is None
