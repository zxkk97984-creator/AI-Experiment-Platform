"""Stage 5 audit regression tests: P2-23, P2-24, P2-25, P2-26, P2-27, plus P2-33 backend filter."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import re

from sqlalchemy import event, inspect, select

from app.models import (
    AcademicTerm,
    AdministrativeClass,
    AdministrativeClassMembership,
    Assignment,
    AuditEvent,
    CodeGrade,
    Course,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    GradeOverride,
    JudgeQuestion,
    LabAssessment,
    LabGradeRevision,
    LabRecord,
    LabRun,
    LabSubmission,
    Major,
    Notification,
    NotebookTemplateVersion,
    Submission,
)
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services import dashboard_service, gradebook_service
from app.services.grading_source_service import assignment_review_contexts
from app.services.lab_leaderboard import leaderboard
from conftest import auth_header, create_user, login, make_rubric, make_submission, make_template_version
from test_gradebook import API as GB_API, case, column, edit, publish, save, scored, single_config  # noqa: F401
from test_teacher_workbench_v3 import _seed as seed_workbench


# ─────────────────────────────────────────────────────────────────
# P2-23: GET /notifications skips full dashboard rebuild & idle writes
# ─────────────────────────────────────────────────────────────────


def test_p2_23_teacher_notifications_skip_dashboard_rebuild_and_idle_writes(
    client, db_session_factory, monkeypatch
):
    seed_workbench(db_session_factory)
    token, _ = login(client, "wb-teacher")
    headers = auth_header(token)

    def forbid_full_dashboard(*args, **kwargs):
        raise AssertionError("GET /notifications must not call build_teacher_dashboard()")

    monkeypatch.setattr(dashboard_service, "build_teacher_dashboard", forbid_full_dashboard)

    # First GET materializes notifications without calling build_teacher_dashboard
    first = client.get("/api/v1/notifications", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["total"] >= 1

    # Second GET when nothing changed must emit ZERO write DML on notifications
    engine = db_session_factory.kw["bind"]
    writes: list[str] = []

    def watch_writes(conn, cursor, statement, params, context, many):
        low = statement.strip().lower()
        if low.startswith(("insert", "update", "delete")) and "notifications" in low:
            writes.append(low)

    event.listen(engine, "before_cursor_execute", watch_writes)
    try:
        second = client.get("/api/v1/notifications", headers=headers)
        assert second.status_code == 200, second.text
    finally:
        event.remove(engine, "before_cursor_execute", watch_writes)

    assert writes == [], f"Idle GET /notifications should not write to DB, got: {writes}"


# ─────────────────────────────────────────────────────────────────
# P2-33 (backend): Server-side type filtering before pagination
# ─────────────────────────────────────────────────────────────────


def test_p2_33_notifications_filter_by_type_server_side_across_pages(
    client, db_session_factory
):
    teacher = create_user(db_session_factory, "s5-notif-type-t", "teacher")
    base_time = datetime.now(timezone.utc)
    with db_session_factory() as db:
        # Seed 3 teaching notifications (newest) and 3 announcement notifications (older)
        for i in range(3):
            db.add(Notification(
                recipient_id=teacher.id,
                dedupe_key=f"work:test:{i}",
                type="work",
                title=f"教学任务 {i}",
                content="content",
                entity_kind="assignment_grading",
                entity_id=100 + i,
                route="/teacher/submissions/unified",
                priority="normal",
                visible=True,
                created_at=base_time - timedelta(minutes=i),
            ))
        for i in range(3):
            db.add(Notification(
                recipient_id=teacher.id,
                dedupe_key=f"announcement:test:{i}",
                type="announcement",
                title=f"公告 {i}",
                content="notice",
                entity_kind="announcement",
                entity_id=None,
                route="",
                priority="normal",
                visible=True,
                created_at=base_time - timedelta(hours=1, minutes=i),
            ))
        db.commit()

    # Prevent sync from hiding our synthetic notifications during this unit test
    from app.services import notification_service
    orig_sync = notification_service.sync_user_notifications
    orig_reval = notification_service.revalidate_persisted_announcement_notifications
    notification_service.sync_user_notifications = lambda *a, **k: None
    notification_service.revalidate_persisted_announcement_notifications = lambda *a, **k: 0
    try:
        token, _ = login(client, teacher.username)
        headers = auth_header(token)

        # Page 1 of announcement filter (page_size=2) must return 2 announcements, total=3, has_more=True
        ann_p1 = client.get(
            "/api/v1/notifications",
            headers=headers,
            params={"type": "announcement", "page": 1, "page_size": 2},
        )
        assert ann_p1.status_code == 200, ann_p1.text
        body1 = ann_p1.json()
        assert body1["total"] == 3
        assert body1["has_more"] is True
        assert len(body1["items"]) == 2
        assert all(item["type"] == "announcement" for item in body1["items"])
        assert body1["unread_count"] == 6

        # Teaching filter must exclude announcements
        teach = client.get(
            "/api/v1/notifications",
            headers=headers,
            params={"type": "teaching", "page": 1, "page_size": 2},
        )
        assert teach.status_code == 200, teach.text
        tbody = teach.json()
        assert tbody["total"] == 3
        assert len(tbody["items"]) == 2
        assert all(item["type"] != "announcement" for item in tbody["items"])
    finally:
        notification_service.sync_user_notifications = orig_sync
        notification_service.revalidate_persisted_announcement_notifications = orig_reval


# ─────────────────────────────────────────────────────────────────
# P2-24: Eliminate N+1 in assignment_review_contexts & admin classes, narrow wide queries
# ─────────────────────────────────────────────────────────────────


def test_p2_24_assignment_review_contexts_batched_two_queries(db_session_factory):
    from conftest import make_student, make_teacher
    make_student(db_session_factory, "s5-n1-student")
    reviewer = make_teacher(db_session_factory)
    sub_ids: list[int] = []
    for _ in range(6):
        sub_id = make_submission(
            db_session_factory,
            student_username="s5-n1-student",
            grading_status="completed",
            score=80.0,
        )
        sub_ids.append(sub_id)
        with db_session_factory() as db:
            sub = db.get(Submission, sub_id)
            q_id = sub.question_id
        rubric_id = make_rubric(db_session_factory, judge_question_id=q_id, status="locked")
        with db_session_factory() as db:
            cg = CodeGrade(
                submission_id=sub_id,
                rubric_id=rubric_id,
                mode="active",
                status="completed",
                final_score_100=80.0,
                result_revision=1,
            )
            db.add(cg)
            db.flush()
            db.add(GradeOverride(
                code_grade_id=cg.id,
                reviewer_id=reviewer.id,
                original_snapshot={"final_score_100": 70.0, "result_revision": 0},
                replacement_snapshot={"final_score_100": 80.0, "result_revision": 1},
                reason="adjust",
            ))
            db.commit()

    with db_session_factory() as db:
        pairs = db.execute(
            select(Submission, CodeGrade)
            .join(CodeGrade, CodeGrade.submission_id == Submission.id)
            .where(Submission.id.in_(sub_ids))
        ).all()

        # Attribute all six adjustments to the teacher, not the first user
        # (the student in a fresh SQLite database). Keep fixture checks
        # outside the measured operation.
        grade_ids = [grade.id for _, grade in pairs]
        reviewers = db.scalars(select(GradeOverride.reviewer_id).where(
            GradeOverride.code_grade_id.in_(grade_ids)
        )).all()
        assert reviewers == [reviewer.id] * 6

        queries: list[str] = []

        def count_sql(conn, cursor, statement, params, context, many):
            queries.append(statement.lower())

        event.listen(db.get_bind(), "before_cursor_execute", count_sql)
        try:
            ctx_map = assignment_review_contexts(db, pairs)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", count_sql)

        assert len(ctx_map) == 6
        assert all(ctx_map[sid]["teacher_review_action"] == "adjusted" for sid in sub_ids)
        # Batched: exactly 2 queries (GradeOverride IN + AuditEvent IN), NOT 2*6=12!
        assert len(queries) == 2, f"Expected 2 batched queries, got {len(queries)}: {queries}"


def test_p2_24_administrative_classes_list_is_batched(client, db_session_factory):
    admin = create_user(db_session_factory, "s5-admin-cls", "admin")
    student = create_user(db_session_factory, "s5-admin-stu", "student")
    with db_session_factory() as db:
        major = Major(code="CS-S5", name="CS S5", status="active")
        db.add(major)
        db.flush()
        first_cls = None
        for i in range(6):
            cls = AdministrativeClass(
                code=f"CLS-S5-{i}", name=f"班级{i}", entry_year=2025, major_id=major.id, status="active"
            )
            db.add(cls)
            db.flush()
            if first_cls is None:
                first_cls = cls
        db.add(AdministrativeClassMembership(
            administrative_class_id=first_cls.id,
            student_id=student.id,
            active_student_id=student.id,
            status="active",
            joined_at=datetime.now(timezone.utc),
        ))
        db.commit()

    token, _ = login(client, admin.username)
    headers = auth_header(token)
    engine = db_session_factory.kw["bind"]
    selects: list[str] = []

    def record_select(conn, cursor, statement, params, context, many):
        low = statement.strip().lower()
        if low.startswith("select") and any(t in low for t in ("majors", "administrative_class_memberships")):
            selects.append(low)

    event.listen(engine, "before_cursor_execute", record_select)
    try:
        resp = client.get("/api/v1/administrative-classes", headers=headers, params={"page": 1, "page_size": 20})
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 6
        assert items[0]["student_count"] == 1
        assert all(it["student_count"] == 0 for it in items[1:])
    finally:
        event.remove(engine, "before_cursor_execute", record_select)

    # 1 batched majors query + 1 batched GROUP BY membership count query (NOT 2*6=12)
    assert len(selects) == 2, f"Expected 2 batched queries, got {len(selects)}: {selects}"


def test_p2_24_dashboard_pending_queries_exclude_wide_columns(db_session_factory):
    data = seed_workbench(db_session_factory)
    with db_session_factory() as db:
        sqls: list[str] = []

        def capture(conn, cursor, statement, params, context, many):
            sqls.append(" ".join(statement.lower().split()))

        event.listen(db.get_bind(), "before_cursor_execute", capture)
        try:
            cid = data["offering"].course_id
            oid = data["offering"].id
            dashboard_service._teacher_pending_experiment_rows(db, [cid], [oid])
            dashboard_service._teacher_pending_ai_rows(db, [cid], [oid])
            dashboard_service._teacher_pending_assignment_rows(db, [cid], [oid])
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", capture)

    joined = "\n".join(sqls)
    assert "experiment_submissions.notebook_snapshot" not in joined
    assert "experiment_records.notebook_content" not in joined
    assert "code_grades.ai_raw_response" not in joined
    assert "submissions.code" not in joined


# ─────────────────────────────────────────────────────────────────
# P2-25: Lab leaderboard excludes LabRun.logs MEDIUMTEXT
# ─────────────────────────────────────────────────────────────────


def test_p2_25_lab_leaderboard_excludes_lab_run_logs(db_session_factory, test_settings):
    teacher = create_user(db_session_factory, "s5-lb-teacher", "teacher")
    student = create_user(db_session_factory, "s5-lb-student", "student")
    version_id = make_template_version(db_session_factory)
    with db_session_factory() as db:
        version = db.get(NotebookTemplateVersion, version_id)
        term = AcademicTerm(
            code="2026-S5", name="2026 S5", status="active",
            start_date=datetime(2026, 9, 1).date(), end_date=datetime(2027, 1, 15).date(),
        )
        db.add(term)
        db.flush()
        course = Course(title="LB Course", teacher_id=teacher.id, status="published")
        db.add(course)
        db.flush()
        offering = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teacher_id=teacher.id,
            code="LB-01", name="LB Class", status="active", leaderboard_named=True,
        )
        db.add(offering)
        db.flush()
        db.add(OfferingEnrollment(
            offering_id=offering.id, student_id=student.id, status="active",
            active_scope_key=f"{offering.id}:{student.id}",
        ))
        module = ExperimentModule(name="LB Mod", owner_id=teacher.id, status="published", template_id=version.template_id)
        db.add(module)
        db.flush()
        assessment = LabAssessment(
            entry_key=f"module:{module.id}", owner_id=teacher.id, version=1, status="published",
            config={"task_type": "tabular_classification", "metric": "accuracy"},
        )
        db.add(assessment)
        db.flush()
        rec = ExperimentRecord(
            module_id=module.id, student_id=student.id, offering_id=offering.id,
            template_version_id=version.id, environment_version_id=version.environment_version_id,
        )
        db.add(rec)
        db.flush()
        exp_sub = ExperimentSubmission(record_id=rec.id, score=92.0)
        db.add(exp_sub)
        db.flush()
        run1 = LabRun(
            kind="evaluate", owner_id=student.id, record_id=rec.id, submission_id=exp_sub.id,
            status="succeeded", result={"program_elapsed_seconds": 3.5}, logs="HUGE LOG 1" * 1000,
        )
        run2 = LabRun(
            kind="evaluate", owner_id=student.id, record_id=rec.id, submission_id=exp_sub.id,
            status="succeeded", result={"program_elapsed_seconds": 1.25}, logs="HUGE LOG 2" * 1000,
        )
        db.add_all([run1, run2])
        db.flush()
        rev1 = LabGradeRevision(
            submission_id=exp_sub.id, assessment_id=assessment.id, run_id=run1.id,
            source="automatic", total=85.0, metrics={"accuracy": 0.85},
            published_at=datetime.now(timezone.utc),
        )
        rev2 = LabGradeRevision(
            submission_id=exp_sub.id, assessment_id=assessment.id, run_id=run2.id,
            source="automatic", total=92.0, metrics={"accuracy": 0.92},
            published_at=datetime.now(timezone.utc),
        )
        db.add_all([rev1, rev2])
        db.flush()
        db.add(LabRecord(record_id=rec.id, assessment_id=assessment.id, selected_submission_id=exp_sub.id))
        db.add(LabSubmission(
            submission_id=exp_sub.id, assessment_id=assessment.id,
            current_run_id=run2.id, published_grade_id=rev2.id, submission_hash="h" * 64,
        ))
        db.commit()

        sqls: list[str] = []

        def watch(conn, cursor, statement, params, context, many):
            sqls.append(" ".join(statement.lower().split()))

        event.listen(db.get_bind(), "before_cursor_execute", watch)
        try:
            board = leaderboard(db, rec, student, test_settings)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", watch)

        assert len(board["items"]) == 1
        assert board["items"][0]["metric"] == 0.92
        assert board["items"][0]["program_elapsed_seconds"] == 1.25
        assert all("lab_runs.logs" not in s for s in sqls), f"Leaderboard must not load LabRun.logs: {sqls}"


# ─────────────────────────────────────────────────────────────────
# P2-26: Gradebook snapshot avoids full deepcopy & defers payload for student list
# ─────────────────────────────────────────────────────────────────


def test_p2_26_student_snapshot_list_defers_payload_and_avoids_full_deepcopy(
    client, db_session_factory, case, monkeypatch  # noqa: F811
):
    base = f"{GB_API}/offerings/{case.offering}"
    save(client, case, single_config([column()]))
    edit(client, case, scored(case, {"main": "88"}), 1)
    first = publish(client, case, 2)
    assert first.status_code == 201

    # Transfer student out, then publish a newer snapshot without this student
    with db_session_factory() as db:
        member = db.scalar(select(OfferingEnrollment).where(
            OfferingEnrollment.offering_id == case.offering,
            OfferingEnrollment.student_id == case.student.id,
        ))
        member.status, member.active_scope_key = "transferred", None
        db.commit()
    second = publish(client, case, 3)
    assert second.status_code == 201

    engine = db_session_factory.kw["bind"]
    snap_sqls: list[str] = []

    def watch(conn, cursor, statement, params, context, many):
        q = " ".join(statement.lower().split())
        if "from gradebook_snapshots" in q:
            snap_sqls.append(q)

    event.listen(engine, "before_cursor_execute", watch)
    try:
        resp = client.get(base + "/snapshots", headers=case.student_headers)
        assert resp.status_code == 200, resp.text
        assert [it["id"] for it in resp.json()["items"]] == [first.json()["id"]]
    finally:
        event.remove(engine, "before_cursor_execute", watch)

    # SELECT list must NOT select gradebook_snapshots.payload (only WHERE uses JSON filter)
    assert len(snap_sqls) == 1
    select_part = snap_sqls[0].split(" from ")[0]
    assert not re.search(r"\bgradebook_snapshots\.payload\b", select_part), snap_sqls[0]

    # snapshot_read for a student must NOT deepcopy the entire snapshot.payload dict
    copied_ids: list[int] = []
    real_deepcopy = copy.deepcopy

    def spy_deepcopy(obj, *args, **kwargs):
        if isinstance(obj, dict) and "rows" in obj and isinstance(obj.get("rows"), list):
            copied_ids.append(len(obj["rows"]))
        return real_deepcopy(obj, *args, **kwargs)

    monkeypatch.setattr(gradebook_service, "deepcopy", spy_deepcopy)
    book_resp = client.get(base, headers=case.student_headers)
    assert book_resp.status_code == 200, book_resp.text
    assert book_resp.json()["snapshot"]["id"] == first.json()["id"]
    assert len(book_resp.json()["snapshot"]["payload"]["rows"]) == 1
    assert copied_ids == [], f"snapshot_read should not deepcopy whole class payload: {copied_ids}"


# ─────────────────────────────────────────────────────────────────
# P2-27: Indexes exist on lab_runs.record_id / submission_id & lab_submissions.current_run_id
# ─────────────────────────────────────────────────────────────────


def test_p2_27_lab_run_and_submission_indexes_defined(db_session_factory):
    engine = db_session_factory.kw["bind"]
    insp = inspect(engine)
    run_indexes = {idx["name"]: tuple(idx["column_names"]) for idx in insp.get_indexes("lab_runs")}
    sub_indexes = {idx["name"]: tuple(idx["column_names"]) for idx in insp.get_indexes("lab_submissions")}

    assert run_indexes.get("ix_lab_runs_record_id") == ("record_id",)
    assert run_indexes.get("ix_lab_runs_submission_id") == ("submission_id",)
    assert sub_indexes.get("ix_lab_submissions_current_run_id") == ("current_run_id",)
