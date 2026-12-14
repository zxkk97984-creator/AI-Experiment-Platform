"""Preview cost is bounded by source type; locked calculations remain authoritative."""
from collections import Counter

import pytest
from sqlalchemy import event

from app.models import (Assignment, AssignmentAudienceClass, AssignmentAudienceStudent, Exam,
                        ExamAudienceClass, ExamAudienceStudent, ExperimentModule, TeachingClassStudent)
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn
from app.models.teaching import CourseOffering, OfferingExperiment
from app.services import gradebook_service as grades
from lab_test_support import make_case
from test_gradebook import case  # noqa: F401


def _book(db, offering, kind, tasks):
    book = Gradebook(offering_id=offering)
    db.add(book)
    db.flush()
    count = 1 if len(tasks) <= 30 else 2
    groups = [GradebookCategory(gradebook_id=book.id, key=f"g{i}", title=f"Group {i}",
                                position=i, weight=100 // count, weight_mode="equal") for i in range(count)]
    db.add_all(groups)
    db.flush()
    for i, task in enumerate(tasks):
        db.add(GradebookColumn(gradebook_id=book.id, category_id=groups[i % count].id,
                               key=f"k{i}", title=f"Task {i}", position=i // count,
                               source_kind=kind, source_id=task.id, weight=None, selection="highest"))
    db.commit()
    return book.id


def _same_as_locked(factory, book_id, *, bounded):
    counts = Counter()
    engine = factory.kw["bind"]

    def observe(conn, cursor, sql, params, ctx, many):
        if sql.lstrip().upper().startswith("SELECT "):
            counts["reads"] += 1

    event.listen(engine, "before_cursor_execute", observe)
    try:
        with factory() as db:
            preview = grades.calculate(db, db.get(Gradebook, book_id))
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    if bounded:
        assert counts["reads"] <= 30, counts
    with factory() as db:
        current = grades.calculate(db, db.get(Gradebook, book_id), lock=True)
    assert preview == current  # Includes cells, evidence, blockers and preview_hash.
    return preview["rows"]


@pytest.mark.parametrize("kind", ["assignment", "exam", "experiment"])
def test_draft_batches_sixty_whole_class_tasks(db_session_factory, test_settings, kind):
    lab = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        offering = db.get(CourseOffering, lab.offering_id)
        if kind == "experiment":
            modules = [ExperimentModule(name=f"Lab {i}", owner_id=lab.teacher.id,
                                        template_id=lab.template_id, status="published") for i in range(60)]
            db.add_all(modules)
            db.flush()
            tasks = [OfferingExperiment(offering_id=offering.id, entry_kind="module", entry_id=module.id,
                                        template_version_id=lab.version_id, status="published") for module in modules]
        else:
            model = Exam if kind == "exam" else Assignment
            tasks = [model(course_id=offering.course_id, offering_id=offering.id,
                           title=f"Task {i}", status="published") for i in range(60)]
        db.add_all(tasks)
        db.flush()
        book_id = _book(db, offering.id, kind, tasks)
    rows = _same_as_locked(db_session_factory, book_id, bounded=True)
    assert rows and all(len(row["cells"]) == 60 for row in rows)


@pytest.mark.parametrize("kind", ["assignment", "exam"])
def test_preview_keeps_task_audience_exceptions_and_unpublished_blockers(db_session_factory, case, kind):  # noqa: F811
    model, student_link, class_link = (
        (Assignment, AssignmentAudienceStudent, AssignmentAudienceClass) if kind == "assignment"
        else (Exam, ExamAudienceStudent, ExamAudienceClass))
    key = f"{kind}_id"
    with db_session_factory() as db:
        group = db.get(CourseOffering, case.offering).teaching_class_id
        modes = ["all_enrolled", "all_enrolled", "whitelist_only", "selected_classes", "all_enrolled"]
        tasks = [model(course_id=case.course, offering_id=case.offering, title=f"Task {i}",
                       status="published", audience_mode=mode) for i, mode in enumerate(modes)]
        db.add_all(tasks)
        db.flush()
        db.add_all([
            student_link(**{key: tasks[1].id}, student_id=case.student.id, kind="exclude"),
            student_link(**{key: tasks[2].id}, student_id=case.student.id, kind="include"),
            class_link(**{key: tasks[3].id}, teaching_class_id=group),
            TeachingClassStudent(teaching_class_id=group, student_id=case.second.id, status="active"),
        ])
        book_id = _book(db, case.offering, kind, tasks)
        tasks[-1].status = "draft"
        db.commit()
    rows = _same_as_locked(db_session_factory, book_id, bounded=False)
    assert {row["student_id"]: {key for key, cell in row["cells"].items() if cell["state"] == "not_assigned"}
            for row in rows} == {case.student.id: {"k1", "k3"}, case.second.id: {"k2"}}
    assert all("原成绩来源不可用" in row["cells"]["k4"]["message"] for row in rows)
