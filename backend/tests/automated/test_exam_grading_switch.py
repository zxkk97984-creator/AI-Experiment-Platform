"""A newly opened exam takes a current version; an already open paper keeps its frozen one."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from conftest import (
    SynchronousASGIClient,
    auth_header,
    grant_teaching_fixture,
    login,
    make_exam,
    make_exam_submission,
    make_student,
)
from sqlalchemy import event, select
from test_assignment_grading_switch import _post_while_paused
from test_grading_conversion_and_editor import EXAM_API, _exam_question_with_scope
from test_grading_version_service import _confirm_version, _draft

from app.api import exams
from app.models import (
    Course,
    Exam,
    ExamAnswer,
    ExamQuestion,
    ExamSubmission,
    JudgeGradingVersion,
)
from app.services import grading_version_service as versions


def _context(client, factory):
    question, _, exam_id = _exam_question_with_scope(factory, grading_mode="legacy")
    second = make_student(factory, username="second-student")
    first = make_student(factory)
    with factory() as db:
        exam = db.get(Exam, exam_id)
        grant_teaching_fixture(db, db.get(Course, exam.course_id), [second.id])
        db.commit()
    teacher = auth_header(login(client, "teacher")[0])
    student1 = auth_header(login(client, first.username)[0])
    student2 = auth_header(login(client, second.username)[0])
    candidates = [
        _draft(factory, question_kind="exam", question_id=question)[0] for _ in range(3)
    ]
    with factory() as db:
        for vid in candidates[:2]:
            _confirm_version(db, db.get(JudgeGradingVersion, vid))
        db.commit()
    return (
        teacher,
        (student1, first.id),
        (student2, second.id),
        exam_id,
        question,
        candidates,
    )


def _start(ui, student, exam_id):
    response = ui.post(f"{EXAM_API}/{exam_id}/start", headers=student)
    assert response.status_code == 201, response.text


def _activate(ui, teacher, vid):
    response = ui.post(f"{EXAM_API}/grading-versions/{vid}/activate", headers=teacher)
    assert response.status_code == 200, response.text


def _frozen(factory, user_id, exam_id, qid):
    with factory() as db:
        sub = db.scalar(
            select(ExamSubmission).where(
                ExamSubmission.exam_id == exam_id, ExamSubmission.student_id == user_id
            )
        )
        assert sub.status == "started"
        return sub.id, sub.grading_version_map[str(qid)]


def _save_old(ui, student, exam_id, qid, factory, old, expected):
    headers, user_id = student
    response = ui.put(
        f"{EXAM_API}/{exam_id}/answers/{qid}",
        headers=headers,
        json={"expected_write_generation": 1, "code_answer": "def solve(x): return x"},
    )
    assert response.status_code == 201, response.text
    assert _frozen(factory, user_id, exam_id, qid) == old
    with factory() as db:
        answer = db.scalar(
            select(ExamAnswer).where(
                ExamAnswer.submission_id == old[0], ExamAnswer.question_id == qid
            )
        )
        assert answer.grading_version_id == expected


@pytest.mark.parametrize("action", ["restore", "retire", "confirm"])
def test_exam_config_race_keeps_prior_exam(app, client, db_session_factory, action):
    f = db_session_factory
    teacher, original, following, eid, qid, (a, b, c) = _context(client, f)
    _activate(client, teacher, a)
    _activate(client, teacher, b)
    _start(client, original[0], eid)
    old = _frozen(f, original[1], eid, qid)
    assert old[1] == {"version_id": b, "points": 20.0}
    with f() as db:
        digest = db.get(JudgeGradingVersion, c).spec_digest
    payload = {"confirm_isolated_case_v2": True, "expected_spec_digest": digest}
    prefix = f"{EXAM_API}/grading-versions"
    url = {
        "restore": f"{prefix}/{a}/activate",
        "retire": f"{prefix}/{b}/retire",
        "confirm": f"{prefix}/{c}/confirm",
    }[action]

    def confirm():
        r = client.post(f"{prefix}/{c}/confirm", headers=teacher, json=payload)
        assert r.status_code == 200, r.text

    if action != "confirm":
        confirm()

    def switch():
        if action == "confirm":
            confirm()
        _activate(client, teacher, c)

    result = _post_while_paused(
        app, f, teacher, url, switch, payload=payload if action == "confirm" else None
    )
    if action != "restore":
        assert result.json()["detail"]["code"] == "GRADING_VERSION_CONFLICT"
    _save_old(client, original, eid, qid, f, old, b)
    with SynchronousASGIClient(app) as new_ui:
        _start(new_ui, following[0], eid)
    new = _frozen(f, following[1], eid, qid)
    with f() as db:
        active = db.scalars(
            select(JudgeGradingVersion.id).where(
                JudgeGradingVersion.exam_question_id == qid,
                JudgeGradingVersion.status == "active",
            )
        ).all()
        current = db.get(ExamQuestion, qid).current_grading_version_id
    expected = a if action == "restore" else c
    assert (current, active, new[1]) == (
        expected,
        [expected],
        {"version_id": expected, "points": 20.0},
    )
    assert result.status_code == (200 if action == "restore" else 409)


def test_start_after_config_switch(app, client, db_session_factory, monkeypatch):
    f = db_session_factory
    teacher, original, following, eid, qid, (a, b, _) = _context(client, f)
    _activate(client, teacher, a)
    _start(client, original[0], eid)
    old = _frozen(f, original[1], eid, qid)
    entered, resume = Event(), Event()
    start = exams.svc_start_exam

    def pause(*args, **kwargs):
        entered.set()
        assert resume.wait(15)
        return start(*args, **kwargs)

    monkeypatch.setattr(exams, "svc_start_exam", pause)

    def delayed():
        with SynchronousASGIClient(app) as ui:
            _start(ui, following[0], eid)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(delayed)
        try:
            assert entered.wait(15)
            _activate(client, teacher, b)
        finally:
            resume.set()
        pending.result(timeout=15)
    _start(client, original[0], eid)
    _save_old(client, original, eid, qid, f, old, a)
    new = _frozen(f, following[1], eid, qid)
    assert new[1] == {"version_id": b, "points": 20.0}


def test_exam_map_preserves_mixed_question_points_in_one_read(db_session_factory):
    factory = db_session_factory
    eid = make_exam(factory)
    with factory() as db:
        questions = [
            ExamQuestion(
                exam_id=eid,
                prompt=f"Q{i}",
                question_type="code" if i % 2 else "single_choice",
                points=i / 2,
                correct_answer={},
            )
            for i in range(64)
        ]
        db.add_all(questions)
        db.commit()
        expected = {
            str(q.id): {"version_id": None, "points": q.points} for q in questions
        }
    vid, _ = _draft(factory, question_kind="exam", question_id=questions[1].id)
    sid = make_exam_submission(factory, exam_id=eid, status="started")
    with factory() as db:
        version = db.get(JudgeGradingVersion, vid)
        _confirm_version(db, version)
        versions.activate_version(db, version)
        db.commit()
        sub = db.get(ExamSubmission, sid)
        expected[str(questions[1].id)]["version_id"] = vid
        reads = []
        engine = factory.kw["bind"]

        def record(conn, cursor, statement, params, context, many):
            if statement.lstrip().upper().startswith("SELECT"):
                reads.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            assert versions.freeze_exam_versions(db, sub) == expected
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert len(reads) == 1
        if engine.dialect.name == "mysql":
            assert "LOCK IN SHARE MODE" in reads[0] or "FOR SHARE" in reads[0]
