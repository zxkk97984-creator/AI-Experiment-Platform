"""QA-005/QA-007 修复回归：师生工作台必须先授权、再按学期与教学班交集过滤。"""

from datetime import date, datetime, timedelta, timezone

from conftest import auth_header, create_user, login, seed_basic_environment

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _build_scope_graph(db_session_factory):
    """同一共享课程下两位教师、两学期、平行班、重修/归档历史与空学期。"""
    from app.models import (
        AcademicTerm, Assignment, Chapter, Course, CourseOffering, Exam,
        JudgeQuestion, Lesson, Submission, TeachingClass,
    )
    from app.services.offering_service import enroll_student

    seed_basic_environment(db_session_factory)
    teacher_a = create_user(db_session_factory, "scope-teacher-a", "teacher")
    teacher_b = create_user(db_session_factory, "scope-teacher-b", "teacher")
    student = create_user(db_session_factory, "scope-student", "student")
    learner = create_user(db_session_factory, "scope-learner", "student")
    outsider = create_user(db_session_factory, "scope-student-outsider", "student")
    peer = create_user(db_session_factory, "scope-student-parallel", "student")

    with db_session_factory() as db:
        t_active = AcademicTerm(
            code="scope-active", name="2026 秋季", start_date=date.today(),
            end_date=date.today() + timedelta(days=120), status="active",
        )
        t_history = AcademicTerm(
            code="scope-history", name="2025 春季（归档）", start_date=date(2025, 2, 1),
            end_date=date(2025, 7, 1), status="closed",
        )
        t_empty = AcademicTerm(
            code="scope-empty", name="2027 春季（暂无教学班）", start_date=date(2027, 2, 1),
            end_date=date(2027, 7, 1), status="active",
        )
        db.add_all([t_active, t_history, t_empty])
        db.flush()

        shared_course = Course(title="数据结构与算法", status="published", teacher_id=teacher_a.id)
        other_course = Course(title="独立实验课", status="published", teacher_id=teacher_b.id)
        db.add_all([shared_course, other_course])
        db.flush()

        def klass(term, code, name):
            row = TeachingClass(academic_term_id=term.id, code=code, name=name, status="active")
            db.add(row)
            db.flush()
            return row

        class_a = klass(t_active, "SCOPE-A", "一班·张老师")
        class_b = klass(t_active, "SCOPE-PAR", "平行班·陈老师")
        class_hist = klass(t_history, "SCOPE-HIST", "重修历史班")

        def offering(course, term, klass_row, teacher, code, name, status="active"):
            row = CourseOffering(
                course_id=course.id, academic_term_id=term.id, teaching_class_id=klass_row.id,
                teacher_id=teacher.id, code=code, name=name, status=status,
            )
            db.add(row)
            db.flush()
            return row

        a1 = offering(shared_course, t_active, class_a, teacher_a, "A1", "A1 目标班")
        b_parallel = offering(shared_course, t_active, class_b, teacher_b, "B1", "B1 平行班")
        a_hist = offering(shared_course, t_history, class_hist, teacher_a, "A-HIST", "A 历史重修班")
        b_other = offering(other_course, t_active, class_b, teacher_b, "B2", "B2 独立班")
        enroll_student(db, a1, student.id, origin="manual")
        db.flush()
        enroll_student(db, a1, learner.id, origin="manual")
        db.flush()
        enroll_student(db, a_hist, student.id, origin="manual")
        db.flush()
        enroll_student(db, a_hist, learner.id, origin="manual")
        db.flush()
        enroll_student(db, b_parallel, peer.id, origin="manual")
        db.flush()
        enroll_student(db, b_other, outsider.id, origin="manual")
        db.flush()

        chapter = Chapter(course_id=shared_course.id, title="第一章")
        db.add(chapter)
        db.flush()
        lesson = Lesson(chapter_id=chapter.id, title="算法基础实验")
        db.add(lesson)
        db.flush()

        def assignment(off, title, due_at):
            row = Assignment(
                course_id=off.course_id, offering_id=off.id, title=title, status="published",
                due_at=due_at, published_at=NOW - timedelta(days=5),
            )
            db.add(row)
            db.flush()
            q = JudgeQuestion(
                assignment_id=row.id, title=f"{title}题", function_name="solve",
                hidden_tests="", grading_mode="legacy",
            )
            db.add(q)
            db.flush()
            return row, q

        task_a, question_a = assignment(a1, "A1 目标作业", NOW + timedelta(days=2))
        task_b, question_b = assignment(b_parallel, "B1 平行班作业", NOW + timedelta(days=2))
        task_hist, question_hist = assignment(a_hist, "历史重修作业", NOW - timedelta(days=30))
        task_other, question_other = assignment(b_other, "B2 独立班作业", NOW + timedelta(days=2))

        # 其他班的最新提交比目标班更多、更晚；目标班自己的队列也有 9 条待评分，
        # 用于证明过滤发生在前 8 条截断之前，且计数来自完整范围。
        target_ids = []
        for index in range(9):
            row = Submission(
                question_id=question_a.id, student_id=student.id, code=f"target-{index}",
                status="queued", grading_status="pending", score=None,
                created_at=NOW - timedelta(hours=20) + timedelta(minutes=index),
            )
            db.add(row)
            db.flush()
            target_ids.append(row.id)
        parallel_ids = []
        for index in range(10):
            row = Submission(
                question_id=question_b.id, student_id=peer.id, code=f"parallel-{index}",
                status="queued", grading_status="pending", score=None,
                created_at=NOW - timedelta(minutes=10) + timedelta(minutes=index),
            )
            db.add(row)
            db.flush()
            parallel_ids.append(row.id)
        other_ids = []
        for index in range(10):
            row = Submission(
                question_id=question_other.id, student_id=outsider.id, code=f"other-{index}",
                status="queued", grading_status="pending", score=None,
                created_at=NOW - timedelta(minutes=5) + timedelta(minutes=index),
            )
            db.add(row)
            db.flush()
            other_ids.append(row.id)
        history_sub = Submission(
            question_id=question_hist.id, student_id=learner.id, code="history-answer",
            status="graded", grading_status="completed", score=87.0,
            finished_at=NOW - timedelta(days=10),
        )
        db.add(history_sub)
        db.flush()

        # 归档历史学期里的开放时间窗口考试：只读历史中不能显示为可入场。
        hist_exam = Exam(
            title="历史学期考试（仅归档）", status="published", course_id=shared_course.id,
            offering_id=a_hist.id, start_at=NOW + timedelta(days=1), end_at=NOW + timedelta(days=2),
        )
        current_exam_a = Exam(
            title="A1 当前考试", status="published", course_id=shared_course.id,
            offering_id=a1.id, start_at=NOW + timedelta(days=1), end_at=NOW + timedelta(days=2),
        )
        current_exam_b = Exam(
            title="B1 平行班考试", status="published", course_id=shared_course.id,
            offering_id=b_parallel.id, start_at=NOW + timedelta(hours=2), end_at=NOW + timedelta(days=1),
        )
        db.add_all([hist_exam, current_exam_a, current_exam_b])
        db.commit()
        ids = {
            "teacher_a": teacher_a.id, "teacher_b": teacher_b.id, "student": student.id,
            "learner": learner.id,
            "outsider": outsider.id, "peer": peer.id, "t_active": t_active.id, "t_history": t_history.id,
            "t_empty": t_empty.id, "course": shared_course.id, "other_course": other_course.id,
            "a1": a1.id, "b_parallel": b_parallel.id, "a_hist": a_hist.id, "b_other": b_other.id,
            "task_a": task_a.id, "task_b": task_b.id, "task_hist": task_hist.id, "task_other": task_other.id,
            "question_a": question_a.id, "question_b": question_b.id,
            "target_ids": target_ids, "parallel_ids": parallel_ids, "other_ids": other_ids,
            "history_sub": history_sub.id, "hist_exam": hist_exam.id,
            "current_exam_a": current_exam_a.id, "current_exam_b": current_exam_b.id,
        }
        return ids


def test_teacher_dashboard_and_counts_isolate_shared_course_offerings(client, db_session_factory):
    g = _build_scope_graph(db_session_factory)
    token, _ = login(client, "scope-teacher-a")
    headers = auth_header(token)
    params = f"offering_id={g['a1']}&academic_term_id={g['t_active']}"

    resp = client.get(f"/api/v1/dashboard/teacher?{params}", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    recent_ids = [row["id"] for row in body["recent_submissions"]]
    # 其他班有 20 条更新的提交，不得挤占目标班 8 条名额，也不能出现其 ID。
    assert len(recent_ids) == 8
    assert set(recent_ids) <= set(g["target_ids"])
    assert not set(recent_ids) & (set(g["parallel_ids"]) | set(g["other_ids"]))
    assert recent_ids == sorted(g["target_ids"], reverse=True)[:8]
    assert body["summary"]["pending_grading_count"] == 9
    assert body["summary"]["pending_total_count"] == 9
    assert body["managed_courses"] == [{"id": g["course"], "title": "数据结构与算法"}]
    assert all(row["offering_id"] == g["a1"] for row in body["recent_submissions"])
    assert all(row["offering_id"] == g["a1"] for row in body["work_items"] if row["kind"] == "assignment_grading")
    # 同一任务的 9 份待办聚合成一个工作项；总数和分项按完整份数计，不受预览影响。
    assert body["work_items_total"] == len(body["work_items"]) == 2
    assert body["work_items_truncated"] is False
    pending_group = next(
        row for row in body["work_items"] if row["kind"] == "assignment_grading"
    )
    assert pending_group["count"] == pending_group["total"] == 9

    counts = client.get(f"/api/v1/dashboard/teacher/counts?{params}", headers=headers)
    assert counts.status_code == 200, counts.text
    assert counts.json()["pending_grading_count"] == 9
    assert counts.json()["pending_total_count"] == 9
    assert counts.json()["pending_breakdown"] == body["pending_breakdown"]

    # 即使不传范围，也不能把同一课程下其他教师的班算入当前教师。
    default_body = client.get("/api/v1/dashboard/teacher", headers=headers).json()
    default_recent = {row["id"] for row in default_body["recent_submissions"]}
    assert not default_recent & set(g["parallel_ids"] + g["other_ids"])
    assert default_body["summary"]["pending_grading_count"] == 9


def test_teacher_dashboard_explicit_scope_rejects_unauthorized_or_invalid(client, db_session_factory):
    g = _build_scope_graph(db_session_factory)
    token, _ = login(client, "scope-teacher-a")
    headers = auth_header(token)

    outside = client.get(f"/api/v1/dashboard/teacher?offering_id={g['b_parallel']}", headers=headers)
    assert outside.status_code == 403
    missing = client.get("/api/v1/dashboard/teacher?offering_id=999999", headers=headers)
    assert missing.status_code == 404
    mismatch = client.get(
        f"/api/v1/dashboard/teacher?offering_id={g['a1']}&academic_term_id={g['t_empty']}",
        headers=headers,
    )
    assert mismatch.status_code == 422
    course_mismatch = client.get(
        f"/api/v1/dashboard/teacher?offering_id={g['a1']}&course_id={g['other_course']}",
        headers=headers,
    )
    assert course_mismatch.status_code == 422

    empty = client.get(
        f"/api/v1/dashboard/teacher?academic_term_id={g['t_empty']}", headers=headers,
    )
    assert empty.status_code == 200, empty.text
    empty_body = empty.json()
    assert empty_body["work_items"] == []
    assert empty_body["recent_submissions"] == []
    assert empty_body["managed_courses"] == []
    assert empty_body["summary"]["pending_total_count"] == 0
    assert empty_body["summary"]["student_count"] == 0
    counts = client.get(
        f"/api/v1/dashboard/teacher/counts?academic_term_id={g['t_empty']}", headers=headers,
    )
    assert counts.status_code == 200
    assert counts.json()["pending_total_count"] == 0


def test_student_dashboard_term_and_offering_intersection_are_authoritative(client, db_session_factory):
    g = _build_scope_graph(db_session_factory)
    token, _ = login(client, "scope-learner")
    headers = auth_header(token)

    active = client.get(f"/api/v1/dashboard/student?academic_term_id={g['t_active']}", headers=headers)
    assert active.status_code == 200, active.text
    body = active.json()
    assert body["summary"]["course_count"] == 1
    assert {o["id"] for c in body["courses"] for o in c["course_offerings"]} == {g["a1"]}
    assert {item["id"] for item in body["priority_items"] if item["kind"] == "assignment"} == {g["task_a"]}
    assert {item["id"] for item in body["priority_items"] if item["kind"] == "exam"} == {g["current_exam_a"]}
    # 同课平行班 B1、独立班 B2 均不在本学生的授权交集内，即使其记录更新更多。
    forbidden = {("assignment", g["task_b"]), ("assignment", g["task_other"]),
                 ("exam", g["current_exam_b"]), ("exam", g["hist_exam"])}
    assert all((item["kind"], item["id"]) not in forbidden for item in body["priority_items"])

    only_a = client.get(
        f"/api/v1/dashboard/student?academic_term_id={g['t_active']}&offering_id={g['a1']}",
        headers=headers,
    )
    assert only_a.status_code == 200, only_a.text
    only = only_a.json()
    assert only["summary"]["pending_assignment_count"] == 1
    assert only["summary"]["upcoming_exam_count"] == 1
    assert {o["id"] for c in only["courses"] for o in c["course_offerings"]} == {g["a1"]}
    assert [item["id"] for item in only["priority_items"] if item["kind"] == "exam"] == [g["current_exam_a"]]
    assert [item["id"] for item in only["priority_items"] if item["kind"] == "assignment"] == [g["task_a"]]

    history = client.get(f"/api/v1/dashboard/student?academic_term_id={g['t_history']}", headers=headers)
    assert history.status_code == 200, history.text
    hist = history.json()
    assert hist["summary"]["course_count"] == 1
    assert {o["id"] for c in hist["courses"] for o in c["course_offerings"]} == {g["a_hist"]}
    assert hist["summary"]["pending_assignment_count"] == 0
    assert hist["summary"]["upcoming_exam_count"] == 0
    assert hist["priority_items"] == []
    assert hist["continue_learning"] is None
    assert [row["id"] for row in hist["recent_feedback"] if row["kind"] == "assignment"] == [g["history_sub"]]
    hist_feedback = next(row for row in hist["recent_feedback"] if row["kind"] == "assignment")
    assert hist_feedback["route"].startswith("/student/history/assignment/")

    empty = client.get(f"/api/v1/dashboard/student?academic_term_id={g['t_empty']}", headers=headers)
    assert empty.status_code == 200, empty.text
    empty_body = empty.json()
    assert empty_body["summary"]["course_count"] == 0
    assert empty_body["summary"]["pending_assignment_count"] == 0
    assert empty_body["summary"]["upcoming_exam_count"] == 0
    assert empty_body["courses"] == []
    assert empty_body["priority_items"] == []
    assert empty_body["recent_feedback"] == []
    assert empty_body["continue_learning"] is None

    outsider = client.get(
        f"/api/v1/dashboard/student?offering_id={g['b_other']}", headers=headers,
    )
    assert outsider.status_code == 403
    missing = client.get("/api/v1/dashboard/student?academic_term_id=999999", headers=headers)
    assert missing.status_code == 404
    mismatch = client.get(
        f"/api/v1/dashboard/student?offering_id={g['a1']}&academic_term_id={g['t_history']}",
        headers=headers,
    )
    assert mismatch.status_code == 422


def test_student_task_lists_accept_the_same_term_and_offering_scope(client, db_session_factory):
    g = _build_scope_graph(db_session_factory)
    token, _ = login(client, "scope-learner")
    headers = auth_header(token)

    assignments = client.get(
        f"/api/v1/assignments?academic_term_id={g['t_active']}", headers=headers,
    )
    assert assignments.status_code == 200, assignments.text
    assert {row["id"] for row in assignments.json()["items"]} == {g["task_a"]}
    history_assignments = client.get(
        f"/api/v1/assignments?academic_term_id={g['t_history']}", headers=headers,
    )
    assert {row["id"] for row in history_assignments.json()["items"]} == {g["task_hist"]}
    exact_assignments = client.get(
        f"/api/v1/assignments?academic_term_id={g['t_active']}&offering_id={g['a1']}",
        headers=headers,
    )
    assert {row["id"] for row in exact_assignments.json()["items"]} == {g["task_a"]}

    exams = client.get(
        f"/api/v1/exams?academic_term_id={g['t_active']}", headers=headers,
    )
    assert exams.status_code == 200, exams.text
    assert {row["id"] for row in exams.json()["items"]} == {g["current_exam_a"]}
    history_exams = client.get(
        f"/api/v1/exams?academic_term_id={g['t_history']}", headers=headers,
    )
    assert {row["id"] for row in history_exams.json()["items"]} == {g["hist_exam"]}

    empty = client.get(
        f"/api/v1/assignments?academic_term_id={g['t_empty']}", headers=headers,
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0
    empty_exams = client.get(
        f"/api/v1/exams?academic_term_id={g['t_empty']}", headers=headers,
    )
    assert empty_exams.status_code == 200
    assert empty_exams.json()["items"] == []


def test_student_experiment_catalog_and_records_follow_term_scope(client, db_session_factory):
    from app.models import (
        ExperimentModule, ExperimentRecord, NotebookTemplate, NotebookTemplateVersion,
        User,
    )
    from app.models.teaching import OfferingExperiment

    g = _build_scope_graph(db_session_factory)
    with db_session_factory() as db:
        owner = db.get(User, g["teacher_a"])
        template = NotebookTemplate(name="学期范围实验模板", status="published", owner_id=owner.id)
        db.add(template)
        db.flush()
        version = NotebookTemplateVersion(
            template_id=template.id, version_number=1, sha256="q" * 64,
            cells=[], cell_order=[], notebook_metadata={}, published_by_id=owner.id,
        )
        db.add(version)
        db.flush()
        active_module = ExperimentModule(
            name="本学期实验", status="published", owner_id=owner.id,
        )
        history_module = ExperimentModule(
            name="历史学期实验", status="published", owner_id=owner.id,
        )
        db.add_all([active_module, history_module])
        db.flush()
        db.add_all([
            OfferingExperiment(
                offering_id=g["a1"], entry_kind="module", entry_id=active_module.id,
                template_version_id=version.id, status="published",
            ),
            OfferingExperiment(
                offering_id=g["a_hist"], entry_kind="module", entry_id=history_module.id,
                template_version_id=version.id, status="published",
            ),
        ])
        active_record = ExperimentRecord(
            offering_id=g["a1"], module_id=active_module.id,
            template_version_id=version.id, student_id=g["learner"], status="started",
        )
        history_record = ExperimentRecord(
            offering_id=g["a_hist"], module_id=history_module.id,
            template_version_id=version.id, student_id=g["learner"], status="submitted",
        )
        db.add_all([active_record, history_record])
        db.commit()
        ids = {
            "active_module": active_module.id, "history_module": history_module.id,
            "active_record": active_record.id, "history_record": history_record.id,
        }

    token, _ = login(client, "scope-learner")
    headers = auth_header(token)
    catalog = client.get(
        f"/api/v1/experiments/modules/student-catalog?academic_term_id={g['t_active']}",
        headers=headers,
    )
    assert catalog.status_code == 200, catalog.text
    assert {(row["id"], row["offering_id"]) for row in catalog.json()["items"]} == {
        (ids["active_module"], g["a1"]),
    }
    history_catalog = client.get(
        f"/api/v1/experiments/modules/student-catalog?academic_term_id={g['t_history']}",
        headers=headers,
    )
    assert {(row["id"], row["offering_id"]) for row in history_catalog.json()["items"]} == {
        (ids["history_module"], g["a_hist"]),
    }
    records = client.get(
        f"/api/v1/experiments/records?academic_term_id={g['t_active']}", headers=headers,
    )
    assert records.status_code == 200, records.text
    assert {row["id"] for row in records.json()["items"]} == {ids["active_record"]}

    empty = client.get(
        f"/api/v1/experiments/modules/student-catalog?academic_term_id={g['t_empty']}",
        headers=headers,
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []


def test_manual_assignment_review_is_complete_paginated_and_never_missing(client, db_session_factory):
    from urllib.parse import parse_qs, urlparse

    from app.models import CodeGrade, QuestionRubric, Submission

    g = _build_scope_graph(db_session_factory)
    with db_session_factory() as db:
        rubric = QuestionRubric(
            judge_question_id=g["question_a"], version=1, status="published",
            source_hash="m" * 64, source_snapshot={}, rubric_json={}, model_name="test",
        )
        db.add(rubric)
        db.flush()
        ai_review = Submission(
            question_id=g["question_a"], student_id=g["peer"], code="ai-review",
            status="review_required", grading_status="completed", score=None,
            created_at=NOW + timedelta(seconds=10),
        )
        db.add(ai_review)
        db.flush()
        db.add(CodeGrade(
            submission_id=ai_review.id, rubric_id=rubric.id, mode="active",
            status="review_required", needs_teacher_review=True,
            review_reason="低置信度", final_score_100=44.5533,
        ))
        db.add(Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="manual-final-zero",
            status="graded", grading_status="completed", score=0.0,
            result_details={"manual_review": {"score": 0.0, "reason": "人工确认零分", "actor_id": g["teacher_a"]}},
            created_at=NOW + timedelta(seconds=20),
        ))
        db.add(Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="manual-final-with-stale-ai",
            status="graded", grading_status="completed", score=90.0,
            result_details={"manual_review": {"score": 90.0, "reason": "教师人工最终分", "actor_id": g["teacher_a"]}},
            created_at=NOW + timedelta(seconds=30),
        ))
        db.add(Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="ordinary-auto",
            status="graded", grading_status="completed", score=88.0,
            created_at=NOW + timedelta(seconds=40),
        ))
        db.add(Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="system-error",
            status="system_error", grading_status="system_error", score=None,
            created_at=NOW + timedelta(seconds=50),
        ))
        db.add(Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="normal-queued",
            status="queued", grading_status="queued", score=None,
            created_at=NOW + timedelta(seconds=60),
        ))
        db.commit()
        ai_review_id = ai_review.id

    token, _ = login(client, "scope-teacher-a")
    headers = auth_header(token)
    query = f"offering_id={g['a1']}&academic_term_id={g['t_active']}"
    before = client.get(f"/api/v1/dashboard/teacher?{query}", headers=headers).json()
    before_counts = client.get(f"/api/v1/dashboard/teacher/counts?{query}", headers=headers).json()
    before_breakdown = {item["key"]: item for item in before["pending_breakdown"]}
    assert before_counts["pending_grading_count"] == before["summary"]["pending_grading_count"] == 10
    assert before_breakdown["assignment_ai_review"]["count"] == 1
    assert before_breakdown["assignment_manual_review"]["count"] == 0
    assert before["summary"]["pending_review_count"] == before_counts["pending_review_count"] == 1
    assert before["summary"]["pending_total_count"] == before_counts["pending_total_count"] == 11
    assert before["summary"]["pending_overlap_count"] == 0
    # 0 分人工终分仍是已评；普通自动、系统错误、排队不冒充人工待评定。
    before_unified = client.get(
        f"/api/v1/submissions/unified?{query}&kind=assignment&status=graded&page_size=50",
        headers=headers,
    ).json()
    final_codes = {row["score"] for row in before_unified["items"]}
    assert {0.0, 90.0, 88.0} <= final_codes

    with db_session_factory() as db:
        manual = Submission(
            question_id=g["question_a"], student_id=g["outsider"], code="new-manual-pending",
            status="review_required", grading_status="completed", score=None,
            result_details={
                "manual_review": {"required": True, "reason": "缺可信评分版本"},
                "diagnostic": {"code": "MISSING_GRADING_BASELINE", "module": "", "message": "转人工"},
            },
            created_at=NOW + timedelta(seconds=70),
        )
        db.add(manual)
        db.commit()
        manual_id = manual.id

    after = client.get(f"/api/v1/dashboard/teacher?{query}", headers=headers).json()
    after_counts = client.get(f"/api/v1/dashboard/teacher/counts?{query}", headers=headers).json()
    after_breakdown = {item["key"]: item for item in after["pending_breakdown"]}
    assert after["summary"]["pending_grading_count"] == 10
    assert after["summary"]["pending_review_count"] == 2
    assert after["summary"]["pending_total_count"] == 12
    assert after["summary"]["pending_overlap_count"] == before["summary"]["pending_overlap_count"]
    assert after_breakdown["assignment_manual_review"]["count"] == 1
    assert after_breakdown["assignment_manual_review"]["label"] == "作业待人工评定"
    assert after_breakdown["assignment_ai_review"]["count"] == 1
    assert after_counts["pending_review_count"] == 2
    assert after_counts["pending_breakdown"] == after["pending_breakdown"]

    manual_breakdown = after_breakdown["assignment_manual_review"]
    route = urlparse(manual_breakdown["route"])
    route_query = parse_qs(route.query)
    assert route.path == "/teacher/submissions/unified"
    assert route_query["kind"] == ["assignment"]
    assert route_query["status"] == ["review_required"]
    assert route_query["review_kind"] == ["manual"]
    assert route_query["offering_id"] == [str(g["a1"])]

    manual_item = next(
        item for item in after["work_items"] if item["kind"] == "assignment_manual_review"
    )
    assert manual_item["task_type"] == "assignment"
    assert manual_item["status_group"] == "review_required"
    assert manual_item["count"] == manual_item["total"] == 1
    assert manual_item["offering_id"] == g["a1"]
    assert manual_item["filter"]["kind"] == "assignment"
    assert manual_item["filter"]["status"] == "review_required"
    assert manual_item["filter"]["review_kind"] == "manual"
    assert manual_item["filter"]["entry_id"] == g["task_a"]
    assert manual_item["filter"]["offering_id"] == g["a1"]
    assert "review_kind=manual" in manual_item["route"]

    listed = client.get(f"/api/v1{submissions_route(manual_item['route'])}", headers=headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    assert [row["id"] for row in body["items"]] == [manual_id]
    row = body["items"][0]
    assert row["status"] == "review_required"
    assert row["review_kind"] == "manual"
    assert row["route"] == f"/teacher/judge-submissions/{manual_id}"
    assert row["grading_source"] == "pending"
    assert row["grading_source_label"] != "AI 评分完成"

    mixed = client.get(
        f"/api/v1/submissions/unified?{query}&kind=assignment&status=review_required&page_size=50",
        headers=headers,
    ).json()
    assert mixed["total"] == mixed["summary"]["review"] == 2
    assert {row["review_kind"] for row in mixed["items"]} == {"manual", "ai"}
    assert {row["id"] for row in mixed["items"]} == {manual_id, ai_review_id}
    ai_only = client.get(
        f"/api/v1/submissions/unified?{query}&status=review_required&review_kind=ai&page_size=50",
        headers=headers,
    ).json()
    assert [row["id"] for row in ai_only["items"]] == [ai_review_id]
    assert ai_only["items"][0]["review_kind"] == "ai"
    manual_page = client.get(
        f"/api/v1/submissions/unified?{query}&kind=assignment&status=review_required"
        "&review_kind=manual&page=2&page_size=1",
        headers=headers,
    ).json()
    assert manual_page["total"] == 1
    assert manual_page["items"] == []
    manual_first = client.get(
        f"/api/v1/submissions/unified?{query}&kind=assignment&status=review_required"
        "&review_kind=manual&page=1&page_size=1",
        headers=headers,
    ).json()
    assert manual_first["total"] == 1
    assert manual_first["items"][0]["id"] == manual_id

    # 模拟教师保存 90 分的人工终分（真实 API/浏览器流程另验）：人工待办消失且历史保留。
    with db_session_factory() as db:
        saved = db.get(Submission, manual_id)
        saved.score = 90.0
        saved.status = "graded"
        saved.grading_status = "completed"
        saved.result_revision = (saved.result_revision or 0) + 1
        saved.result_details = {
            **(saved.result_details or {}),
            "manual_review": {"score": 90.0, "reason": "人工评定", "actor_id": g["teacher_a"]},
            "manual_review_history": [{"score": 90.0, "reason": "人工评定", "actor_id": g["teacher_a"]}],
        }
        db.commit()

    resolved = client.get(f"/api/v1/dashboard/teacher?{query}", headers=headers).json()
    assert resolved["summary"]["pending_review_count"] == 1
    assert resolved["summary"]["pending_total_count"] == 11
    resolved_breakdown = {item["key"]: item for item in resolved["pending_breakdown"]}
    assert resolved_breakdown["assignment_manual_review"]["count"] == 0
    assert not any(item["kind"] == "assignment_manual_review" for item in resolved["work_items"])
    history = client.get(
        f"/api/v1/submissions/unified?{query}&kind=assignment&status=graded&page_size=50",
        headers=headers,
    ).json()
    preserved = next(row for row in history["items"] if row["id"] == manual_id)
    assert preserved["score"] == 90.0
    assert preserved["status"] == "graded"
    assert preserved["review_kind"] is None


def submissions_route(route: str) -> str:
    """Convert a browser workbench route into the /api/v1 URL for API verification."""
    path, _, query = route.partition("?")
    assert path.startswith("/teacher/")
    return path.replace("/teacher/", "/", 1) + (f"?{query}" if query else "")
