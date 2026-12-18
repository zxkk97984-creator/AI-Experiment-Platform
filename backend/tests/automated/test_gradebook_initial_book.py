"""Unrelated offerings must be able to initialize gradebooks concurrently."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select

from app.models import AcademicTerm, Course, Exam, TeachingClass, User
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.schemas.gradebook import ConfigUpdate
from app.services.gradebook_service import default_config, save_config
from conftest import SynchronousASGIClient, auth_header, login
from test_gradebook import API, case, column, edit, publish, save, scored, single_config  # noqa: F401
from test_gradebook_templates import create_exam


def other_class(client, db_session_factory, case):  # noqa: F811
    with db_session_factory() as db:
        later = AcademicTerm(code="next-term", name="Next", start_date=date(2027, 2, 1),
                             end_date=date(2027, 7, 1), status="active")
        student = User(username="new-student", real_name="New", password_hash="synthetic",
                       role="student", status="active")
        db.add_all([later, student])
        db.flush()
        subject = Course(title="Programming", teacher_id=case.other.id, status="published",
                         academic_term_id=later.id)
        group = TeachingClass(academic_term_id=later.id, code="next-a", name="Next A", status="active")
        db.add_all([subject, group])
        db.flush()
        other = CourseOffering(course_id=subject.id, academic_term_id=later.id, teaching_class_id=group.id,
                               teacher_id=case.other.id, status="active")
        db.add(other)
        db.flush()
        db.add(OfferingEnrollment(student_id=student.id, offering_id=other.id, status="active"))
        db.commit()
        second = SimpleNamespace(offering=other.id, student=student, course=subject.id)
    second.headers = auth_header(login(client, case.other.username)[0])
    return second


@pytest.mark.parametrize("mode", ["manual", "default", "exam"])
def test_initialize_independent_gradebooks(app, client, db_session_factory, case, mode):  # noqa: F811
    second = other_class(client, db_session_factory, case)
    teachers = (case, second)
    if mode == "exam":
        for teacher in teachers:
            teacher.exam = create_exam(client, teacher, exam_kind="midterm", title="Midterm")

    engine = db_session_factory.kw["bind"]
    start = Barrier(2, timeout=15)
    inserting = Barrier(2, timeout=15)
    column_locks = []

    def coordinate(conn, cursor, sql, params, ctx, many):
        # Reproduce overlapping first inserts. SQLite has a single writer, so
        # wait only at request start there, not while holding its write lock.
        if engine.dialect.name == "mysql":
            statement = sql.lower()
            if statement.startswith("insert into gradebooks "):
                inserting.wait()
            if (mode == "exam" and "gradebook_columns" in statement
                    and any(lock in statement for lock in ("for update", "lock in share mode", "for share"))):
                column_locks.append(statement)

    def submit(teacher):
        with SynchronousASGIClient(app) as tab:
            start.wait()
            if mode == "exam":
                return tab.patch(f"/api/v1/exams/{teacher.exam}", headers=teacher.headers,
                                 json={"status": "published"})
            config = default_config() if mode == "default" else single_config([column()])
            return tab.put(f"{API}/offerings/{teacher.offering}/config", headers=teacher.headers,
                           json={"expected_revision": 0, "categories": config})

    event.listen(engine, "before_cursor_execute", coordinate)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(submit, teachers, timeout=35))
    finally:
        event.remove(engine, "before_cursor_execute", coordinate)
    for reply in replies:
        assert reply.status_code == 200, reply.text

    # A scheduling difference can hide a deadlock. Check the actual MySQL
    # statements as well as both responses for the two freshly created books.
    assert not column_locks
    with db_session_factory() as db:
        books = db.scalars(select(Gradebook)).all()
        assert {book.offering_id for book in books} == {teacher.offering for teacher in teachers}
        for teacher in teachers:
            book, = [row for row in books if row.offering_id == teacher.offering]
            assert book.revision == (2 if mode == "exam" else 1)
            categories = db.scalars(select(GradebookCategory).where(GradebookCategory.gradebook_id == book.id)).all()
            cols = db.scalars(select(GradebookColumn).where(GradebookColumn.gradebook_id == book.id)).all()
            assert len(categories) == (1 if mode == "manual" else 4)
            assert len(cols) == {"manual": 1, "default": 4, "exam": 5}[mode]
            if mode == "exam":
                assert [col.source_id for col in cols if col.source_kind == "exam"] == [teacher.exam]
                auto, = [col for col in cols if col.auto_bound]
                assert (auto.source_id, auto.position, auto.allocation_status) == (teacher.exam, 1, "allocated")


@pytest.mark.parametrize("enabled, expected", [(False, 200), (True, 422)])
def test_only_successful_bindings_create_books(client, db_session_factory, case, enabled, expected):  # noqa: F811
    ident = create_exam(client, case, exam_kind="midterm", title="Midterm")
    body = {"status": "published", "gradebook_binding": {"enabled": enabled, "category_key": "unknown"}}
    response = client.patch(f"/api/v1/exams/{ident}", headers=case.headers, json=body)
    assert response.status_code == expected, response.text
    with db_session_factory() as db:
        assert db.get(Exam, ident).status == ("draft" if enabled else "published")
        assert db.scalar(select(Gradebook.id)) is None
        assert db.scalar(select(GradebookColumn.id)) is None


def test_revision_zero_does_not_overwrite_existing_book(client, db_session_factory, case):  # noqa: F811
    with db_session_factory() as db:
        actor = db.get(User, case.teacher.id)
        assert db.scalar(select(Gradebook.id)) is None
        save(client, case, single_config([column()]))
        with pytest.raises(HTTPException) as error:
            save_config(db, case.offering, actor, ConfigUpdate(expected_revision=0, categories=default_config()))
        assert error.value.status_code == 409 and error.value.detail["code"] == "GRADEBOOK_REVISION_CONFLICT"
        db.rollback()

    with db_session_factory() as db:
        assert db.scalars(select(Gradebook.revision)).all() == [1]
        assert db.scalars(select(GradebookColumn.key)).all() == ["main"]


def test_retiring_categories_keeps_moved_scores_and_published_snapshot(client, case):  # noqa: F811
    config = [dict(single_config([column(key)])[0], key=key, weight="50") for key in ("main", "extra")]
    save(client, case, config)
    edit(client, case, scored(case, {"main": "90", "extra": "70"}), 1)
    official = publish(client, case, 2)
    assert official.status_code == 201, official.text

    # Move the kept column before retiring both old categories.
    proposed = single_config([column()])
    preflight = client.post(f"{API}/offerings/{case.offering}/config/preflight",
                            headers=case.headers,
                            json={"expected_revision": 3, "categories": proposed})
    assert preflight.status_code == 200, preflight.text
    plan = preflight.json()
    assert plan["requires_confirmation"] is True
    assert plan["affected_entries_total"] == 2
    assert [row["column_key"] for row in plan["affected_entries"]] == ["extra", "extra"]
    prompt = client.put(f"{API}/offerings/{case.offering}/config", headers=case.headers,
                        json={"expected_revision": 3, "categories": proposed})
    assert prompt.status_code == 409
    assert prompt.json()["detail"]["code"] == "GRADEBOOK_CONFIG_CONFIRM"
    response = client.put(f"{API}/offerings/{case.offering}/config", headers=case.headers,
                          json={"expected_revision": 3, "categories": proposed,
                                "confirmation": plan["confirmation_token"]})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert [item["key"] for item in updated["config"]] == ["regular"]
    assert [student["final_score"] for student in updated["draft"]["rows"]] == ["90.00", "90.00"]
    frozen = client.get(f"{API}/snapshots/{official.json()['id']}", headers=case.headers).json()
    assert frozen["payload_hash"] == official.json()["payload_hash"]
    assert [student["final_score"] for student in frozen["payload"]["rows"]] == ["80.00", "80.00"]
