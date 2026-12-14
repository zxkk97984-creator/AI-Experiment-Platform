"""Normal teacher requests interleaved at the first write or current read."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import event, select

from app.models import Chapter, Course, LabAssessment, LabRecord, LabRun, Lesson
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case, record


def _interleave(app, client, engine, delayed, winning):
    reached, resume = Event(), Event()

    def before_lock(conn, cursor, sql, params, context, many):
        if reached.is_set():
            return
        # SQLite's SELECT FOR UPDATE does not serialize edits. Wait for its
        # first real write; on MySQL wait before the first authoring lock.
        if engine.dialect.name == "sqlite":
            point = sql.startswith(("UPDATE lab_assessments ", "INSERT INTO lab_assessments "))
        else:
            point = "FOR UPDATE" in sql and any(
                f"FROM {table}" in sql for table in ("experiment_modules", "lessons", "notebook_templates")
            )
        if point:
            reached.set()
            assert resume.wait(15)

    def second_window():
        with SynchronousASGIClient(app) as tab:
            return delayed(tab)

    event.listen(engine, "before_cursor_execute", before_lock)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(second_window)
            try:
                assert reached.wait(15)
                first = winning(client)
                assert first.status_code in (200, 202), first.text
            finally:
                resume.set()
            return first.json(), pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", before_lock)


@pytest.mark.parametrize("winner", ["publish", "save", "baseline"])
def test_edit_cannot_rewrite_published_or_validate_a_changed_draft(
    client, app, db_session_factory, test_settings, winner,
):
    case = make_case(db_session_factory, test_settings)
    teacher = headers(case.teacher, test_settings)
    old_record = record(client, case, test_settings)["id"]
    endpoint = f"/api/v1/labs/entries/module/{case.module_id}/assessment"
    initial = client.put(endpoint, json=case.config, headers=teacher)
    assert initial.status_code == 200, initial.text
    ident = initial.json()["id"]
    with db_session_factory() as db:
        original_hash = db.get(LabAssessment, case.assessment_id).config_hash
        draft = db.get(LabAssessment, ident)
        expected = draft.config_hash
        assert draft.config["max_submissions"] == 5
        if winner != "baseline":
            draft.validated_hash = expected
            db.commit()

    def publish(tab):
        return tab.post(endpoint + "/publish", headers=teacher, params={"expected_hash": expected})

    def save(tab):
        return tab.put(endpoint, headers=teacher, json={**case.config, "max_submissions": 7})

    def baseline(tab):
        return tab.post(endpoint + "/baseline", headers=teacher)

    first, result = _interleave(
        app, client, db_session_factory.kw["bind"], publish if winner == "save" else save,
        {"publish": publish, "save": save, "baseline": baseline}[winner],
    )
    with db_session_factory() as db:
        original = db.get(LabAssessment, case.assessment_id)
        assert original.status == "published" and original.config_hash == original_hash
        assert db.get(LabRecord, old_record).assessment_id == original.id
        current = db.get(LabAssessment, ident)
        drafts = list(db.scalars(select(LabAssessment).where(
            LabAssessment.entry_key == current.entry_key, LabAssessment.status == "draft")))
        if winner == "publish":
            assert current.status == "published" and current.config["max_submissions"] == 5
            assert current.config_hash == current.validated_hash == expected
            if result.status_code == 200:  # A new, independent draft is also safe.
                assert len(drafts) == 1 and drafts[0].id == result.json()["id"] != ident
                assert drafts[0].config["max_submissions"] == 7 and drafts[0].validated_hash is None
                return
            assert not drafts
        elif winner == "save":
            assert drafts == [current] and current.config["max_submissions"] == 7
            assert current.validated_hash is None and current.config_hash != expected
        else:
            run = db.get(LabRun, first["id"])
            assert run.snapshot["assessment_hash"] == expected and run.assessment_id == current.id
            assert drafts == [current]
            if result.status_code == 200:
                assert current.config_hash != expected and current.validation_run_id is None
                return
            assert current.config_hash == expected and current.validation_run_id == run.id
        assert result.status_code == 409 and result.json()["detail"]["code"] == "LAB_VERSION_CHANGED"


@pytest.mark.parametrize("same_lesson", [True, False])
def test_first_save_conflicts_only_with_the_same_lesson(
    app, client, db_session_factory, test_settings, same_lesson,
):
    case = make_case(db_session_factory, test_settings, published=False)
    teacher = headers(case.teacher, test_settings)
    engine = db_session_factory.kw["bind"]
    with db_session_factory() as db:
        chapter = Chapter(course_id=db.scalar(select(Course.id).where(
            Course.teacher_id == case.teacher.id)), title="Independent labs")
        db.add(chapter)
        db.flush()
        lessons = [Lesson(chapter_id=chapter.id, title=f"Lesson {i}", content_type="notebook") for i in range(2)]
        db.add_all(lessons)
        db.commit()

    def save(tab, pos=0, title="First"):
        return tab.put(f"/api/v1/labs/entries/lesson/{lessons[pos].id}/assessment",
                       headers=teacher, json={"requirements": title})

    if same_lesson:
        first, late = _interleave(app, client, engine, lambda tab: save(tab, title="Late"), save)
        assert late.status_code == 409 and late.json()["detail"]["code"] == "LAB_VERSION_CHANGED"
        with db_session_factory() as db:
            stored = db.scalars(select(LabAssessment)).one()
            assert stored.id == first["id"] and stored.config["requirements"] == "First"
        return

    # Neither request must hold the other lesson's empty index range.
    meeting = Barrier(2)

    def insert(conn, cursor, sql, params, context, many):
        if sql.startswith("INSERT INTO lab_assessments "):
            meeting.wait(15)

    event.listen(engine, "before_cursor_execute", insert)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool, SynchronousASGIClient(app) as other:
            pending = pool.submit(save, other, 1)
            assert save(client).status_code == pending.result(timeout=20).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", insert)
    with db_session_factory() as db:
        assert set(db.scalars(select(LabAssessment.entry_key))) == {f"lesson:{item.id}" for item in lessons}
