"""Student inbox reflects a committed, visible assignment, not stale editor data."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import Assignment, Course, User

from tests.automated.conftest import auth_header, grant_teaching_fixture, login, make_assignment, make_student


def test_student_assignment_notice_uses_current_deadline_and_audience(client, db_session_factory):
    make_student(db_session_factory, "student")
    make_student(db_session_factory, "student2")
    aid = make_assignment(db_session_factory, title="X" * 200, status="draft")
    with db_session_factory() as db:
        task = db.get(Assignment, aid)
        student = db.scalar(select(User).where(User.username == "student"))
        grant_teaching_fixture(db, db.get(Course, task.course_id), [student.id])
        task.due_at = datetime(2027, 1, 15, 15, 59, tzinfo=timezone.utc)
        db.commit()

    def rows(name="student"):
        h = auth_header(login(client, name)[0])
        res = client.get("/api/v1/notifications", headers=h)
        assert res.status_code == 200
        return [x for x in res.json()["items"] if x["entity_kind"] == "assignment_published" and x["entity_id"] == aid]

    assert not rows()
    with db_session_factory() as db:
        task = db.get(Assignment, aid)
        task.status, task.published_at = "published", datetime.now(timezone.utc)
        task.due_at = datetime(2027, 1, 15, 10, tzinfo=timezone.utc)
        db.commit()
    notice, = rows()
    assert notice["route"] == f"/student/assignments/{aid}"
    assert "2027-01-15 18:00" in notice["content"] and "23:59" not in notice["content"]
    assert rows()[0]["id"] == notice["id"]
    assert not rows("student2")
    with db_session_factory() as db:
        db.get(Assignment, aid).due_at = None
        db.commit()
    current, = rows()
    assert current["id"] == notice["id"] and "不设截止时间" in current["content"]
    with db_session_factory() as db:
        db.get(Assignment, aid).status = "draft"
        db.commit()
    h = auth_header(login(client, "student")[0])
    assert client.post(f"/api/v1/notifications/{notice['id']}/read", headers=h).status_code == 404
    assert not rows()

