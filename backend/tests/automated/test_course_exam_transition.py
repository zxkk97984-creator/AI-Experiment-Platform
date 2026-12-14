"""课程状态切换必须根据取得课程写锁后的答卷状态做决定。"""
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.courses import archive_course, update_course
from app.models import Course, ExamSubmission, User
from app.schemas import CourseUpdate
from app.services.teaching_query_policy import install_request_scope
from test_exam_integrity import _generation, _publish, _seed, _start, _submit


@pytest.mark.parametrize("action", ["draft", "archive"])
def test_course_stays_published_when_student_starts_during_request(
    client, db_session_factory, test_settings, action,
):
    ctx = _seed(client, db_session_factory, tag="course_transition")
    _publish(client, ctx)
    course_id = ctx["course_id"]
    with db_session_factory() as teacher:
        actor = teacher.get(User, teacher.get(Course, course_id).teacher_id)
        install_request_scope(teacher, actor)
        assert teacher.scalar(select(ExamSubmission.id)) is None
        _start(client, ctx, ctx["student"])
        with pytest.raises(HTTPException) as denied:
            if action == "archive":
                archive_course(course_id, db=teacher, current_user=actor)
            else:
                update_course(course_id, CourseUpdate(status="draft"), db=teacher,
                              current_user=actor, settings=test_settings)
        assert denied.value.status_code == 409
        assert denied.value.detail["code"] == "COURSE_HAS_ACTIVE_EXAMS"
    with db_session_factory() as db:
        assert db.get(Course, course_id).status == "published"


def test_teacher_can_archive_after_last_submission_during_request(client, db_session_factory):
    ctx = _seed(client, db_session_factory, tag="finish_transition")
    _publish(client, ctx)
    course_id = ctx["course_id"]
    generation = _generation(_start(client, ctx, ctx["student"]))
    with db_session_factory() as teacher:
        actor = teacher.get(User, teacher.get(Course, course_id).teacher_id)
        install_request_scope(teacher, actor)
        assert teacher.scalar(select(ExamSubmission.status)) == "started"
        submitted = _submit(client, ctx, ctx["student"], generation)
        assert submitted.status_code == 201, submitted.text
        archive_course(course_id, db=teacher, current_user=actor)
    with db_session_factory() as db:
        assert db.get(Course, course_id).status == "archived"
