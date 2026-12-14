"""Published experiment options need one typed projection, not a query per option."""
from collections import Counter

import pytest
from sqlalchemy import event, select

from app.models import Chapter, Course, ExperimentModule, Lesson
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn
from app.models.teaching import OfferingExperiment
from lab_test_support import make_case, headers


def read_counted(client, db_session_factory, url, profile):
    queries = Counter()
    engine = db_session_factory.kw["bind"]

    def count(conn, cursor, sql, params, context, many):
        query = " ".join(sql.lower().split())
        if query.startswith("select "):
            queries["total"] += 1
            for table in ("offering_experiments", "lessons", "experiment_modules", "gradebook_categories"):
                if f"from {table} " in query:
                    queries[table] += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = client.get(url, headers=profile)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    return response.json(), queries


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

    url = f"/api/v1/gradebooks/offerings/{case.offering_id}"
    payload, queries = read_counted(client, db_session_factory, url, headers(case.teacher, test_settings))
    options = payload["sources"]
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


@pytest.mark.parametrize("size", [1, 20, 60])
def test_binding_options_load_labs_and_categories_together(client, db_session_factory, test_settings, size):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        book = Gradebook(offering_id=case.offering_id)
        db.add(book)
        db.flush()
        groups = [GradebookCategory(gradebook_id=book.id, key=f"labs{i}", title=f"Labs {i}",
                                    position=i, weight=50) for i in range(2)]
        modules = [ExperimentModule(name=f"Lab {i}", owner_id=case.teacher.id,
                                    template_id=case.template_id, status="published") for i in range(size - 1)]
        db.add_all([*groups, *modules])
        db.flush()
        deliveries = [db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == case.offering_id))]
        for module in modules:
            delivery = OfferingExperiment(offering_id=case.offering_id, entry_kind="module", entry_id=module.id,
                                          template_version_id=case.version_id, status="published")
            db.add(delivery)
            deliveries.append(delivery)
        db.flush()
        expected = {}
        for index, delivery in enumerate(deliveries):
            group = groups[index % 2]
            inactive = index % 7 == 5
            db.add(GradebookColumn(gradebook_id=book.id, category_id=group.id, key=f"K{index}", title=f"Lab {index}",
                                   position=index // 2, source_kind="experiment", source_id=delivery.id,
                                   inactive=inactive, weight=None))
            expected[delivery.id] = {"kind": "experiment", "id": delivery.id, "entry": f"module:{delivery.entry_id}",
                                     "enabled": not inactive, "category_key": group.key}
        db.commit()
    url = f"/api/v1/gradebooks/offerings/{case.offering_id}/binding-options"
    payload, queries = read_counted(client, db_session_factory, url, headers(case.teacher, test_settings))
    assert not payload["exams"] and payload["book_revision"] == 1
    assert {row["id"]: row for row in payload["bindings"]} == expected
    assert [item["key"] for item in payload["categories"]] == ["labs0", "labs1"]
    assert queries["offering_experiments"] == 1
    assert queries["gradebook_categories"] == 1
