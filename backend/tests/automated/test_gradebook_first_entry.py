"""Separate instructors submit the first manual grades for their own classes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from app.models import User, AcademicTerm, TeachingClass, Course, AuditEvent
from app.models.gradebook import Gradebook, GradebookEntry, GradebookAdjustment
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.schemas.gradebook import AdjustmentUpdate, EntriesUpdate
from app.services.gradebook_service import adjust, update_entries
from conftest import SynchronousASGIClient, auth_header, login
from test_gradebook import API, case, column, edit, publish, save, single_config  # noqa: F401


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
        second = SimpleNamespace(offering=other.id, student=student)
    second.headers = auth_header(login(client, case.other.username)[0])
    return second


@pytest.mark.parametrize("kind", ["entries", "adjustment"])
@pytest.mark.parametrize("shared", [False, True], ids=["independent", "same_revision"])
def test_first_manual_marks(app, client, db_session_factory, case, shared, kind):  # noqa: F811
    engine = db_session_factory.kw["bind"]
    second = case if shared else other_class(client, db_session_factory, case)
    adjust = kind == "adjustment"
    model, action = (GradebookAdjustment, "gradebook.adjust") if adjust else (GradebookEntry, "gradebook.entry")
    revision = 3 if adjust else 1
    originals = []
    for teacher in ([case] if shared else [case, second]):
        save(client, teacher, single_config([column()]))
        if adjust:
            students = [case.student, case.second] if teacher is case else [second.student]
            edit(client, teacher, [{"student_id": student.id, "column_key": "main", "state": "scored", "score": "80"}
                                   for student in students], 1)
            official = publish(client, teacher, 2)
            assert official.status_code == 201, official.text
            originals.append((teacher, official.json()))

    start, inserting = Barrier(2, timeout=12), Barrier(2, timeout=10)

    def coordinate(conn, cursor, sql, params, ctx, many):
        # Synchronize after the initial reads only for independent InnoDB writers.
        # The same book and SQLite writers must serialize before reaching here.
        if not shared and engine.dialect.name == "mysql" and sql.lower().startswith(f"insert into {model.__tablename__} "):
            inserting.wait()

    def submit(teacher, score):
        data = {"student_id": teacher.student.id, "column_key": "main", "state": "scored", "score": str(score)}
        with SynchronousASGIClient(app) as tab:
            start.wait()
            if adjust:
                return tab.post(f"{API}/offerings/{teacher.offering}/adjustment", headers=teacher.headers,
                                json={"expected_revision": revision, "score": str(score),
                                      "student_id": teacher.student.id, "reason": "Reviewed"}).status_code
            return tab.patch(f"{API}/offerings/{teacher.offering}/entries", headers=teacher.headers,
                             json={"entries": [data], "expected_revision": 1}).status_code

    event.listen(engine, "before_cursor_execute", coordinate)
    try:
        with ThreadPoolExecutor(max_workers=2) as jobs:
            results = [jobs.submit(submit, teacher, score) for teacher, score in [(case, 87), (second, 91)]]
            codes = [f.result(timeout=20) for f in results]
    finally:
        event.remove(engine, "before_cursor_execute", coordinate)
    with db_session_factory() as db:
        entries = db.execute(select(model.student_id, model.score)).all()
        revisions = sorted(db.scalars(select(Gradebook.revision)))
        audits = db.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()
        if shared:
            assert sorted(codes) == [200, 409] and revisions == [revision + 1] and len(audits) == 1
            assert dict(entries) == {case.student.id: (87 if codes[0] == 200 else 91)}
        else:
            assert codes == [200, 200] and revisions == [revision + 1] * 2 and len(audits) == 2
            assert dict(entries) == {case.student.id: 87, second.student.id: 91}
        previous = None if adjust else {"state": None, "score": None}
        assert all(item.changes["before"] == previous for item in audits)
    for teacher, official in originals:
        stored = client.get(f"{API}/snapshots/{official['id']}", headers=teacher.headers).json()
        assert stored["payload_hash"] == official["payload_hash"]
        assert all(row["final_score"] == "80.00" for row in stored["payload"]["rows"])


def test_stale_view_uses_committed_score_for_the_audit(client, db_session_factory, case):  # noqa: F811
    save(client, case, single_config([column()]))
    initial = {"student_id": case.student.id, "column_key": "main", "state": "scored", "score": "80"}
    with db_session_factory() as db:
        # An earlier authentication read can predate the latest submitted grades.
        teacher = db.get(User, case.teacher.id)
        assert db.scalar(select(GradebookEntry)) is None
        edit(client, case, [initial], 1)
        changes = EntriesUpdate(expected_revision=2, entries=[
            {**initial, "student_id": case.second.id, "score": "65"}, {**initial, "score": "90"}])
        update_entries(db, case.offering, teacher, changes)
        db.commit()
    with db_session_factory() as db:
        rows = db.execute(select(GradebookEntry.student_id, GradebookEntry.score)).all()
        audits = db.scalars(select(AuditEvent).where(AuditEvent.action == "gradebook.entry")).all()
        assert dict(rows) == {case.student.id: 90, case.second.id: 65}
        assert len(audits) == 3
        before = {item.changes["student_id"]: item.changes["before"] for item in audits if item.changes["revision"] == 3}
        assert before == {case.student.id: {"state": "scored", "score": "80.00"},
                          case.second.id: {"state": None, "score": None}}


def test_adjustment_after_authentication_observes_existing_adjustment(client, db_session_factory, case):  # noqa: F811
    save(client, case, single_config([column()]))
    data = {"student_id": case.student.id, "score": "84", "reason": "Review", "expected_revision": 1}
    with db_session_factory() as db:
        teacher = db.get(User, case.teacher.id)
        assert db.scalar(select(GradebookAdjustment)) is None
        url = f"{API}/offerings/{case.offering}/adjustment"
        assert client.post(url, headers=case.headers, json=data).status_code == 200
        adjust(db, case.offering, teacher, AdjustmentUpdate(**{**data, "score": "93", "expected_revision": 2}))
        db.commit()
    with db_session_factory() as db:
        rows = db.scalars(select(GradebookAdjustment.score)).all()
        audits = db.scalars(select(AuditEvent).where(AuditEvent.action == "gradebook.adjust")).all()
        assert rows == [93] and len(audits) == 2
        assert {entry.changes["revision"]: entry.changes["before"] for entry in audits} == {2: None, 3: "84.00"}
