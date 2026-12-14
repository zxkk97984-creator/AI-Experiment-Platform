"""Makeup suggestions must not infer a failing grade from today's paper."""

from datetime import datetime, timedelta, timezone

from app.models import Course, Exam, ExamQuestion, ExamSubmission
from conftest import auth_header, create_course_db, create_user, grant_teaching_fixture, login


def test_makeup_suggests_only_confirmed_failures_and_ended_absences(client, db_session_factory):
    teacher = create_user(db_session_factory, "makeup_clock_teacher", "teacher")
    cid = create_course_db(db_session_factory, teacher_username=teacher.username, status="published")
    students = [create_user(db_session_factory, f"makeup_score_{i}", "student") for i in range(8)]
    ids = [student.id for student in students]
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        offering = grant_teaching_fixture(db, db.get(Course, cid), ids)
        exam = Exam(course_id=cid, offering_id=offering.id, title="正考", status="published",
                    start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        db.add(exam)
        db.flush()
        eid = exam.id
        db.add(ExamQuestion(exam_id=eid, question_type="single_choice", prompt="当前题目", correct_answer={}, points=100))
        # Keep the last enrollee without a submission until the deadline.
        for sid, (status, score, snapshot) in zip(ids[:-1], [
            ("graded", 23, {"1": {"points": 40}}),  # 57.5%, confirmed failure
            ("graded", 24, {"1": {"points": 40}}),  # exactly 60%
            ("graded", 35, None),  # missing historical maximum
            ("graded", 35, {}),  # empty historical maximum
            ("graded", 35, {"1": {"points": "100"}}),  # invalid in the grade report
            ("grading", None, {"1": {"points": 40}}),
            ("graded", 60, {str(i): {"points": value} for i, value in enumerate([5] * 10 + [50], 1)}),
        ], strict=True):
            db.add(ExamSubmission(exam_id=eid, student_id=sid, status=status, score=score, grading_version_map=snapshot))
        db.commit()

    token, _ = login(client, teacher.username)
    headers = auth_header(token)
    path = f"/api/v1/exams/{eid}"
    report = client.get(f"{path}/grades", params={"score": "fail"}, headers=headers).json()
    assert [row["student_id"] for row in report["items"]] == [ids[0]]

    def candidates():
        response = client.get(f"{path}/makeup-candidates", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["student_ids"]

    assert candidates() == [ids[0]]
    with db_session_factory() as db:
        db.get(Exam, eid).end_at = now - timedelta(minutes=1)
        db.commit()
    assert candidates() == [ids[0], ids[-1]]
