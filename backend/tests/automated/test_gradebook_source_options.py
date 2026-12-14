"""Published experiment options need one typed projection, not a query per option."""
from collections import Counter

import pytest
from sqlalchemy import event, select

from app.models import Chapter, Course, ExperimentModule, Lesson
from app.models.teaching import OfferingExperiment
from lab_test_support import make_case, headers


@pytest.mark.parametrize("size", [1, 20, 60])
def test_gradebook_experiment_titles_are_loaded_together(client, db_session_factory, test_settings, size):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        existing = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == case.offering_id))
        expected = {existing.id: ("Notebook lab", str(existing.created_at))}
        course_id = db.scalar(select(Course.id).where(Course.teacher_id == case.teacher.id))
        chapter = Chapter(course_id=course_id, title="Practical sessions")
        db.add(chapter)
        db.flush()
        entries = []
        for i in range(size - 1):
            title = f"Session {i}"
            if i % 2 == 0:
                entry = Lesson(title=title, chapter_id=chapter.id, content_type="notebook",
                               template_id=case.template_id, status="published")
                kind = "lesson"
            else:
                entry = ExperimentModule(name=title, owner_id=case.teacher.id,
                                         template_id=case.template_id, status="published")
                kind = "module"
            db.add(entry)
            entries.append((entry, kind, title))
        db.flush()
        options = []
        for entry, kind, title in entries:
            delivery = OfferingExperiment(offering_id=case.offering_id, entry_kind=kind, entry_id=entry.id,
                                          template_version_id=case.version_id, status="published")
            db.add(delivery)
            options.append((delivery, title))
        db.flush()
        for delivery, title in options:
            expected[delivery.id] = (title, str(delivery.created_at))
        db.commit()

    queries = Counter()
    engine = db_session_factory.kw["bind"]

    def count(conn, cursor, sql, params, context, many):
        query = " ".join(sql.lower().split())
        if query.startswith("select "):
            queries["total"] += 1
            for table in ("offering_experiments", "lessons", "experiment_modules"):
                if f"from {table} " in query:
                    queries[table] += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = client.get(f"/api/v1/gradebooks/offerings/{case.offering_id}",
                              headers=headers(case.teacher, test_settings))
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    options = response.json()["sources"]
    assert len(options) == len(expected) == size
    assert all(set(row) == {"id", "kind", "title", "created_at"} and row["kind"] == "experiment"
               for row in options)
    assert {row["id"]: (row["title"], row["created_at"]) for row in options} == expected
    assert queries["offering_experiments"] == 1
    assert queries["lessons"] == queries["experiment_modules"] == 0


def test_source_options_omit_unpublished_and_missing_entries(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        existing = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == case.offering_id))
        extra = ExperimentModule(name="Only a draft", owner_id=case.teacher.id, template_id=case.template_id)
        db.add(extra)
        db.flush()
        # A missing lesson must not pick up a module with the same numeric ID.
        assert db.get(Lesson, case.module_id) is None
        db.add_all([
            OfferingExperiment(offering_id=case.offering_id, entry_kind="lesson", entry_id=case.module_id,
                               template_version_id=case.version_id, status="published"),
            OfferingExperiment(offering_id=case.offering_id, entry_kind="module", entry_id=extra.id,
                               template_version_id=case.version_id, status="draft"),
        ])
        db.commit()
    url = f"/api/v1/gradebooks/offerings/{case.offering_id}"
    teacher = client.get(url, headers=headers(case.teacher, test_settings))
    assert teacher.status_code == 200
    assert teacher.json()["sources"] == [{
        "id": existing.id, "kind": "experiment", "title": "Notebook lab", "created_at": str(existing.created_at),
    }]
    student = client.get(url, headers=headers(case.student, test_settings))
    assert student.status_code == 200 and "sources" not in student.json()
