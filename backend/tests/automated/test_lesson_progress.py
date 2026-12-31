"""TASK-018（F-06）：服务端学习进度。

- 幂等 start/complete/revert；打开课时只记 in_progress，不自动完成
- 完成显式操作、可撤回；跨设备（新客户端）读到同一服务端事实
- 选课鉴权；课程进度聚合（total/completed/percent/next_lesson_id）
"""
from datetime import date, timedelta

import pytest
from conftest import auth_header, create_user, grant_teaching_fixture, login
from sqlalchemy import select

from app.models import (
    AcademicTerm,
    Chapter,
    Course,
    CourseEnrollment,
    Lesson,
    LessonProgress,
    User,
)
from app.models.teaching import CourseOffering
from app.services.offering_service import enroll_student

API = "/api/v1"


def _setup_course(db_session_factory, *, teacher_name="lp-teacher", course_title="进度课"):
    teacher = create_user(db_session_factory, teacher_name, "teacher")
    with db_session_factory() as db:
        course = Course(
            title=course_title, description="d", status="published",
            visibility="public", default_score=100, teacher_id=teacher.id,
        )
        db.add(course)
        db.flush()
        lessons = []
        for i in range(3):
            chapter = Chapter(course_id=course.id, title=f"章{i}", order_index=i)
            db.add(chapter)
            db.flush()
            lesson = Lesson(
                chapter_id=chapter.id, title=f"课时{i}",
                content_type="markdown", content=f"内容 {i}", order_index=0,
                status="published",
            )
            db.add(lesson)
            db.flush()
            lessons.append(lesson)
        db.commit()
        return course.id, [lesson.id for lesson in lessons]


def _enroll(db_session_factory, course_id, student_name):
    student = create_user(db_session_factory, student_name, "student")
    with db_session_factory() as db:
        grant_teaching_fixture(db, db.get(Course, course_id), student_ids=[student.id])
        db.commit()
        return student.id


def _rows(db_session_factory, lesson_id, student_id):
    with db_session_factory() as db:
        return db.scalars(
            select(LessonProgress).where(
                LessonProgress.lesson_id == lesson_id,
                LessonProgress.student_id == student_id,
            )
        ).all()


def test_start_is_idempotent_single_row(client, db_session_factory):
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-stu")
    token, _ = login(client, "lp-stu")

    r1 = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token))
    r2 = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token))
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["status"] == "in_progress"

    with db_session_factory() as db:
        student_id = db.scalar(select(CourseEnrollment.student_id).where(CourseEnrollment.course_id == course_id))
    rows = _rows(db_session_factory, lesson_ids[0], student_id)
    assert len(rows) == 1
    assert rows[0].status == "in_progress"


def test_open_does_not_increase_completed(client, db_session_factory):
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-open")
    token, _ = login(client, "lp-open")

    for lid in lesson_ids:
        resp = client.post(f"{API}/lessons/{lid}/progress/start", headers=auth_header(token))
        assert resp.status_code == 200

    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token))
    assert progress.status_code == 200
    body = progress.json()
    assert body["completed"] == 0
    assert body["percent"] == 0
    assert body["next_lesson_id"] == lesson_ids[0]
    assert all(item["status"] == "in_progress" for item in body["items"])


def test_complete_is_explicit_and_idempotent(client, db_session_factory):
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-cpl")
    token, _ = login(client, "lp-cpl")

    r1 = client.post(f"{API}/lessons/{lesson_ids[1]}/progress/complete", headers=auth_header(token))
    r2 = client.post(f"{API}/lessons/{lesson_ids[1]}/progress/complete", headers=auth_header(token))
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["status"] == "completed"

    with db_session_factory() as db:
        student_id = db.scalar(select(CourseEnrollment.student_id).where(CourseEnrollment.course_id == course_id))
    assert len(_rows(db_session_factory, lesson_ids[1], student_id)) == 1

    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token)).json()
    assert progress["completed"] == 1
    assert progress["percent"] == 33
    assert progress["next_lesson_id"] == lesson_ids[0]  # 第一个未完成


def test_start_after_complete_keeps_completed(client, db_session_factory):
    """打开已完成的课时不会降级为 in_progress。"""
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-keep")
    token, _ = login(client, "lp-keep")

    client.post(f"{API}/lessons/{lesson_ids[0]}/progress/complete", headers=auth_header(token))
    resp = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token))
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"
    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token)).json()
    assert progress["completed"] == 1


def test_revert_completed_to_in_progress(client, db_session_factory):
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-revert")
    token, _ = login(client, "lp-revert")

    client.post(f"{API}/lessons/{lesson_ids[2]}/progress/complete", headers=auth_header(token))
    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token)).json()
    assert progress["completed"] == 1

    resp = client.post(f"{API}/lessons/{lesson_ids[2]}/progress/revert", headers=auth_header(token))
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"
    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token)).json()
    assert progress["completed"] == 0
    assert progress["percent"] == 0

    # revert 幂等：对未开始的课时 revert 也只是 in_progress
    resp = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/revert", headers=auth_header(token))
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"


def test_course_progress_full_completion(client, db_session_factory):
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-full")
    token, _ = login(client, "lp-full")

    for lid in lesson_ids:
        client.post(f"{API}/lessons/{lid}/progress/complete", headers=auth_header(token))
    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token)).json()
    assert progress["total"] == 3
    assert progress["completed"] == 3
    assert progress["percent"] == 100
    assert progress["next_lesson_id"] is None


def test_cross_device_consistency(client, db_session_factory):
    """显式操作后所有设备（新会话 token）读到同一服务端事实。"""
    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-cross")
    token, _ = login(client, "lp-cross")

    client.post(f"{API}/lessons/{lesson_ids[0]}/progress/complete", headers=auth_header(token))

    # 模拟另一台设备：新登录会话（新 token）查询
    token2, _ = login(client, "lp-cross")
    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token2)).json()
    assert progress["completed"] == 1
    assert progress["percent"] == 33


@pytest.mark.parametrize(("initial", "other", "action", "expected"), [
    (None, "complete", "start", "completed"),
    ("start", "complete", "revert", "in_progress"),
    ("complete", "revert", "complete", "completed"),
])
def test_cross_device_write_uses_current_progress(
    client, db_session_factory, initial, other, action, expected,
):
    """A second device commits between the initial read and the requested write."""
    from app.api import lesson_progress

    course_id, lessons = _setup_course(db_session_factory)
    student_id = _enroll(db_session_factory, course_id, "lp-sync")
    token, _ = login(client, "lp-sync")
    url = f"{API}/lessons/{lessons[0]}/progress"
    if initial:
        assert client.post(f"{url}/{initial}", headers=auth_header(token)).status_code == 200

    with db_session_factory() as db:
        student = db.get(User, student_id)
        before = db.scalar(select(LessonProgress).where(
            LessonProgress.student_id == student_id, LessonProgress.lesson_id == lessons[0],
        ))
        assert (before is None) == (initial is None)
        changed = client.post(f"{url}/{other}", headers=auth_header(token))
        assert changed.status_code == 200, changed.text
        endpoint = {
            "start": lesson_progress.start_lesson_progress,
            "complete": lesson_progress.complete_lesson_progress,
            "revert": lesson_progress.revert_lesson_progress,
        }[action]
        saved = endpoint(lessons[0], offering_id=None, db=db, current_user=student)
        assert saved.status == expected

    rows = _rows(db_session_factory, lessons[0], student_id)
    assert len(rows) == 1 and rows[0].status == expected
    assert rows[0].scope_key == f"offering:{rows[0].offering_id}"


def test_start_preserves_existing_offering_progress_with_legacy_key(client, db_session_factory):
    course_id, lessons = _setup_course(db_session_factory)
    student_id = _enroll(db_session_factory, course_id, "lp-legacy")
    with db_session_factory.begin() as db:
        offering_id = db.scalar(select(CourseOffering.id).where(CourseOffering.course_id == course_id))
        old = LessonProgress(offering_id=offering_id, lesson_id=lessons[0],
                             student_id=student_id, status="completed", scope_key="legacy")
        db.add(old)
        db.flush()
        existing_id = old.id
    token, _ = login(client, "lp-legacy")
    result = client.post(f"{API}/lessons/{lessons[0]}/progress/start", headers=auth_header(token))
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert [row.id for row in _rows(db_session_factory, lessons[0], student_id)] == [existing_id]


def test_enrollment_required(client, db_session_factory):
    """未选课学生 403；教师 403（仅学生可记录）；不存在课时 404。"""
    course_id, lesson_ids = _setup_course(db_session_factory)
    create_user(db_session_factory, "lp-outsider", "student")
    token, _ = login(client, "lp-outsider")
    resp = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token))
    assert resp.status_code == 403

    create_user(db_session_factory, "lp-teacher2", "teacher")
    ttoken, _ = login(client, "lp-teacher2")
    resp = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(ttoken))
    assert resp.status_code == 403

    _enroll(db_session_factory, course_id, "lp-404")
    stoken, _ = login(client, "lp-404")
    resp = client.post(f"{API}/lessons/999999/progress/start", headers=auth_header(stoken))
    assert resp.status_code == 404


def test_last_accessed_updates_on_open(client, db_session_factory):
    import time

    course_id, lesson_ids = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-touch")
    token, _ = login(client, "lp-touch")

    r1 = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token)).json()
    time.sleep(0.02)
    r2 = client.post(f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token)).json()
    assert r2["last_accessed_at"] >= r1["last_accessed_at"]


def test_closed_term_progress_is_readable_but_writes_remain_read_only(client, db_session_factory):
    course_id, lesson_ids = _setup_course(
        db_session_factory, teacher_name="lp-closed-teacher", course_title="关闭学期进度课")
    student_id = _enroll(db_session_factory, course_id, "lp-closed-term")
    token, _ = login(client, "lp-closed-term")

    completed = client.post(
        f"{API}/lessons/{lesson_ids[1]}/progress/complete", headers=auth_header(token))
    assert completed.status_code == 200

    with db_session_factory() as db:
        offering = db.scalar(select(CourseOffering).where(CourseOffering.course_id == course_id))
        db.get(AcademicTerm, offering.academic_term_id).status = "closed"
        historical_id = offering.id
        db.commit()

    progress = client.get(f"{API}/courses/{course_id}/progress", headers=auth_header(token))
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["completed"] == 1
    assert body["percent"] == 33
    assert body["next_lesson_id"] == lesson_ids[0]

    blocked = client.post(
        f"{API}/lessons/{lesson_ids[0]}/progress/start", headers=auth_header(token))
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "OFFERING_READ_ONLY"

    with db_session_factory() as db:
        term = AcademicTerm(code="lp-retake", name="重修学期", start_date=date.today(),
                            end_date=date.today() + timedelta(days=90), status="active")
        db.add(term)
        db.flush()
        course = db.get(Course, course_id)
        new_offering = CourseOffering(course_id=course_id, academic_term_id=term.id,
                                      teacher_id=course.teacher_id, status="active")
        db.add(new_offering)
        db.flush()
        enroll_student(db, new_offering, student_id, origin="manual")
        current_id = new_offering.id
        db.commit()

    headers = auth_header(token)
    base_url = f"{API}/courses/{course_id}/progress"
    current = client.get(base_url, headers=headers)
    assert current.status_code == 200 and current.json()["completed"] == 0
    historical = client.get(base_url, headers=headers, params={"offering_id": historical_id})
    assert historical.status_code == 200 and historical.json()["completed"] == 1

    lesson_url = f"{API}/lessons/{lesson_ids[0]}/progress"
    for action in ("start", "complete", "revert"):
        rejected = client.post(f"{lesson_url}/{action}", headers=headers, params={"offering_id": historical_id})
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["code"] == "OFFERING_READ_ONLY"
    saved = client.post(f"{lesson_url}/complete", headers=headers, params={"offering_id": current_id})
    assert saved.status_code == 200, saved.text
    assert {row.offering_id for row in _rows(db_session_factory, lesson_ids[0], student_id)} == {current_id}


@pytest.mark.parametrize("catalog", [True, False], ids=["catalog", "detail"])
def test_student_lesson_count_tracks_only_published_lessons(client, db_session_factory, catalog):
    course_id, lessons = _setup_course(db_session_factory)
    _enroll(db_session_factory, course_id, "lp-count")
    student = auth_header(login(client, "lp-count")[0])
    teacher = auth_header(login(client, "lp-teacher")[0])
    with db_session_factory.begin() as db:
        db.get(Lesson, lessons[1]).status = "draft"
        db.get(Lesson, lessons[2]).status = "pending"

    def count(headers):
        path = f"{API}/courses" if catalog else f"{API}/courses/{course_id}"
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if catalog:
            body = next(row for row in body["items"] if row["id"] == course_id)
        return body["lesson_count"]

    def published_total():
        progress = client.get(f"{API}/courses/{course_id}/progress", headers=student)
        chapters = client.get(f"{API}/courses/{course_id}/chapters", headers=student)
        assert progress.status_code == 200, progress.text
        assert chapters.status_code == 200, chapters.text
        visible = sum(len(chapter["lessons"]) for chapter in chapters.json()["items"])
        assert visible == progress.json()["total"]
        return visible

    assert count(teacher) == 3
    assert count(student) == published_total() == 1
    unpublished = client.patch(
        f"{API}/lessons/{lessons[0]}", headers=teacher, json={"status": "draft"}
    )
    assert unpublished.status_code == 200, unpublished.text
    assert count(student) == published_total() == 0
    assert count(teacher) == 3


def test_progress_percentage_reserves_endpoints_for_actual_start_and_completion(client, db_session_factory):
    course_id, lessons = _setup_course(db_session_factory)
    student_id = _enroll(db_session_factory, course_id, "lp-long")
    headers = auth_header(login(client, "lp-long")[0])
    with db_session_factory.begin() as db:
        chapter = db.get(Lesson, lessons[-1]).chapter_id
        db.add_all(Lesson(chapter_id=chapter, title=f"扩展阅读 {i}", status="published",
                          order_index=i + 1) for i in range(198))
        db.flush()
        ids = list(db.scalars(select(Lesson.id).join(Chapter).where(Chapter.course_id == course_id)
                              .order_by(Chapter.order_index, Chapter.id, Lesson.order_index, Lesson.id)))
        offering = db.scalar(select(CourseOffering.id).where(CourseOffering.course_id == course_id))
    assert len(ids) == 201

    def state():
        response = client.get(f"{API}/courses/{course_id}/progress", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        return body["completed"], body["percent"], body["next_lesson_id"]

    def complete(lesson_ids):
        with db_session_factory.begin() as db:
            db.add_all(LessonProgress(lesson_id=lid, student_id=student_id, offering_id=offering,
                                      scope_key=f"offering:{offering}", status="completed")
                       for lid in lesson_ids)

    assert state() == (0, 0, ids[0])
    complete(ids[:1])
    first = state()
    complete(ids[1:-1])
    almost = state()
    complete(ids[-1:])
    assert state() == (201, 100, None)
    assert (first, almost) == ((1, 1, ids[1]), (200, 99, ids[-1]))
