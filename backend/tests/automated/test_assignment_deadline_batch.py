"""教师截止提醒：批量名册统计必须与作业实际发布范围一致。"""
from datetime import timedelta

from sqlalchemy import event

from app.models import (
    Assignment, AssignmentAudienceClass, AssignmentAudienceStudent, Course, JudgeQuestion,
    Submission, TeachingClassStudent, User,
)
from app.services.dashboard_service import _deadline_stats_batch
from app.services.time_utils import utc_now
from conftest import grant_teaching_fixture
from lab_test_support import headers


def _course(db):
    teacher, first, second, third = [
        User(username=name, real_name=name, role=role, password_hash="test", status="active")
        for name, role in (("teacher", "teacher"), ("a", "student"), ("b", "student"), ("c", "student"))
    ]
    db.add_all([teacher, first, second, third])
    db.flush()
    course = Course(title="本周作业", teacher_id=teacher.id, status="published")
    db.add(course)
    db.flush()
    offering = grant_teaching_fixture(db, course, [first.id, second.id, third.id])
    return teacher, offering, first.id, second.id, third.id


def _task(db, offering, mode="all_enrolled"):
    task = Assignment(
        course_id=offering.course_id, offering_id=offering.id, status="published",
        audience_mode=mode, title="编程作业", due_at=utc_now() + timedelta(days=1),
    )
    db.add(task)
    db.flush()
    return task


def test_deadline_batch_preserves_inclusion_and_per_question_completion(db_session_factory):
    with db_session_factory() as db:
        _, offering, first, second, third = _course(db)
        one = _task(db, offering)
        selected = _task(db, offering, "selected_classes")
        whitelist = _task(db, offering, "whitelist_only")
        no_questions = _task(db, offering)
        db.add_all([
            AssignmentAudienceStudent(assignment_id=one.id, student_id=second, kind="exclude"),
            AssignmentAudienceClass(assignment_id=selected.id, teaching_class_id=offering.teaching_class_id),
            TeachingClassStudent(teaching_class_id=offering.teaching_class_id, student_id=first),
            TeachingClassStudent(teaching_class_id=offering.teaching_class_id, student_id=second, status="removed"),
            AssignmentAudienceStudent(assignment_id=selected.id, student_id=third, kind="include"),
            AssignmentAudienceStudent(assignment_id=whitelist.id, student_id=second, kind="include"),
        ])
        for task in (one, selected, whitelist):
            a, b = [JudgeQuestion(assignment_id=task.id, title=t, function_name="f", hidden_tests="")
                    for t in ("a", "b")]
            db.add_all([a, b])
            db.flush()
            for student, question in ((first, a), (first, a), (second, a), (second, b), (third, a), (third, b)):
                db.add(Submission(question_id=question.id, student_id=student, code="pass"))
        db.commit()
        assert _deadline_stats_batch(db, [one, selected, whitelist, no_questions]) == {
            one.id: (1, 2), selected.id: (1, 2), whitelist.id: (1, 1), no_questions.id: (0, 3),
        }
        offering.status = "archived"
        db.commit()
        assert _deadline_stats_batch(db, [one, selected]) == {one.id: (0, 0), selected.id: (0, 0)}


def test_deadline_dashboard_queries_stay_bounded_across_many_assignments(client, db_session_factory, test_settings):
    with db_session_factory() as db:
        teacher, offering, *_ = _course(db)
        engine = db.get_bind()
        _task(db, offering)
        db.commit()
        auth = headers(teacher, test_settings)

    def load(expected):
        queries = []
        def count(_conn, _cursor, sql, *_args):
            if sql.lstrip().upper().startswith("SELECT"):
                queries.append(1)

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = client.get("/api/v1/dashboard/teacher", headers=auth)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["summary"]["upcoming_deadline_count"] == expected
            assert body["work_items"][0]["detail"] == "0/3 已提交"
            return len(queries)
        finally:
            event.remove(engine, "before_cursor_execute", count)

    one = load(1)
    with db_session_factory() as db:
        for _ in range(19):
            _task(db, offering)
        db.commit()
    many = load(20)
    assert many == one, (one, many)
