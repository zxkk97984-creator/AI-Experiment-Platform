"""实验提交列表：班级范围必须贯穿筛选、提交行和实验评测状态。"""
from uuid import uuid4

from sqlalchemy import event

from app.models import ExperimentRecord, ExperimentSubmission, Lesson
from app.models.lab import LabAssessment, LabRun, LabSubmission
from conftest import auth_header, create_course_db, create_user, login, make_chapter, make_lesson
from teaching_test_support import grant_experiment
from test_experiment_reviews import _setup_submission

URL = "/api/v1/experiments/submissions"


def test_teacher_filters_and_submission_receipts_share_the_selected_offering(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        first = record.offering_id
        lesson = db.get(Lesson, record.lesson_id)
        template_id, lesson_id = lesson.template_id, lesson.id
    second_course = create_course_db(
        db_session_factory, teacher_username="erv_t", title="另一门课程", status="published",
    )
    chapter = make_chapter(db_session_factory, course_id=second_course)
    lesson = make_lesson(
        db_session_factory, chapter_id=chapter, title="另一个实验",
        content_type="notebook", template_id=template_id,
    )
    second = grant_experiment(db_session_factory, "lesson", lesson, ["erv_s"])
    student = auth_header(ctx["s_tok"])
    teacher = auth_header(ctx["t_tok"])
    create = client.post(f"/api/v1/experiments/records/ensure-for-lesson/{lesson}", headers=student)
    assert create.status_code in (200, 201), create.text
    submit = f"/api/v1/experiments/records/{create.json()['id']}/submit"
    payload = {"client_request_id": str(uuid4())}
    receipt = client.post(submit, json=payload, headers=student)
    assert receipt.status_code == 201, receipt.text

    listing = client.get(URL, params={"offering_id": first}, headers=teacher)
    assert listing.status_code == 200, listing.text
    scoped = listing.json()
    assert scoped["filter_options"] == {
        "courses": [{"id": ctx["cid"], "name": "RVC"}],
        "entries": [{"id": lesson_id, "name": "L1"}],
    }
    assert scoped["summary"]["total"] == scoped["total"] == 1
    assert scoped["items"][0]["offering_id"] == first
    global_items = client.get(URL, headers=teacher).json()["items"]
    assert {item["offering_id"] for item in global_items} == {first, second}

    assert receipt.json()["offering_id"] == second
    replay = client.post(submit, json=payload, headers=student)
    assert replay.json()["offering_id"] == second
    detail_url = f"{URL}/{receipt.json()['id']}"
    assert client.get(detail_url, headers=teacher).json()["offering_id"] == second
    review = client.patch(f"{detail_url}/review", headers=teacher, json={"score": 87})
    assert review.status_code == 200, review.text
    assert review.json()["offering_id"] == second


def test_admin_can_distinguish_an_unassigned_legacy_record(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    create_user(db_session_factory, "scope_admin", "admin")
    admin, _ = login(client, "scope_admin")
    with db_session_factory() as db:
        record = db.get(ExperimentRecord, ctx["rid"])
        record.offering_id, record.scope_key = None, "legacy"
        db.commit()
    response = client.get(URL, headers=auth_header(admin))
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["offering_id"] is None


def test_lab_summaries_keep_review_priority_with_constant_queries(client, db_session_factory):
    ctx = _setup_submission(client, db_session_factory)
    with db_session_factory() as db:
        engine = db.get_bind()
        record = db.get(ExperimentRecord, ctx["rid"])
        assessment = LabAssessment(
            entry_key=f"lesson:{record.lesson_id}", owner_id=record.template_version.published_by_id,
            template_version_id=record.template_version_id, status="published",
        )
        db.add(assessment)
        db.flush()
        for attempt in range(2, 10):
            row = ExperimentSubmission(record_id=record.id, attempt_number=attempt, client_request_id=str(uuid4()))
            if attempt == 3:
                review_key = row.client_request_id
            db.add(row)
            db.flush()
            run = LabRun(
                kind="evaluate", status="succeeded", owner_id=record.student_id,
                submission_id=row.id, record_id=record.id, assessment_id=assessment.id,
            )
            db.add(run)
            db.flush()
            db.add(LabSubmission(
                submission_id=row.id, assessment_id=assessment.id, submission_hash="a" * 64,
                current_run_id=run.id if attempt != 2 else None, review_requested=attempt == 3,
            ))
        db.commit()

    def load(size):
        queries = []
        def count(_conn, _cur, sql, *_args):
            if sql.lstrip().upper().startswith("SELECT"):
                queries.append(1)

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = client.get(URL, headers=auth_header(ctx["t_tok"]), params={"page_size": size})
            assert response.status_code == 200, response.text
            return len(queries), response.json()["items"]
        finally:
            event.remove(engine, "before_cursor_execute", count)

    one, _ = load(1)
    many, items = load(9)
    states = {s["attempt_number"]: (s["lab_enabled"], s["lab_status"]) for s in items}
    assert len(states) == 9
    assert states[1] == (False, None)
    assert states[2] == (True, None)
    assert states[3] == (True, "needs_review")
    assert states[9] == (True, "succeeded")
    assert many == one, (one, many)

    replay = client.post(
        f"/api/v1/experiments/records/{ctx['rid']}/submit",
        json={"client_request_id": review_key}, headers=auth_header(ctx["s_tok"]),
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["lab_status"] == states[3][1]
