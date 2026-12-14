"""过期自动交卷并发、submitted 崩溃恢复、grading 扫描真实 metrics"""
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import ExamAnswer, ExamGrade, ExamQuestion, ExamSubmission
from app.services.exam_service import scan_expired_exams, submit_exam
from conftest import create_user


def _seed_exam(db_session_factory, *, q1_type="single_choice", q2_type="code",
               q2_hidden_tests="assert True", sub_status="started", expired=False):
    """建一场考试：题1 选择题(10)、题2 代码题(20)，提交在指定状态"""
    with db_session_factory() as db:
        from app.models import Course, Exam, User
        teacher = User(username="sc_t", real_name="SCT", role="teacher", status="active",
                       password_hash="x")
        student = User(username="sc_s", real_name="SCS", role="student", status="active",
                       password_hash="x")
        db.add_all([teacher, student]); db.flush()
        course = Course(title="SCC", status="published", teacher_id=teacher.id)
        db.add(course); db.flush()
        exam = Exam(course_id=course.id, title="SCE", status="published", duration_minutes=60)
        db.add(exam); db.flush()
        q1 = ExamQuestion(exam_id=exam.id, question_type=q1_type, prompt="Q1",
                          correct_answer={"correct": ["A"]}, options={"A": "x", "B": "y"},
                          points=10, grading_mode="legacy")
        q2 = ExamQuestion(exam_id=exam.id, question_type="code", prompt="Q2",
                          correct_answer={}, points=20, hidden_tests=q2_hidden_tests,
                          grading_mode="legacy")
        db.add_all([q1, q2]); db.flush()
        now = datetime.now(timezone.utc)
        sub = ExamSubmission(exam_id=exam.id, student_id=student.id, status=sub_status,
                             started_at=now,
                             expires_at=now - timedelta(minutes=5) if expired else now + timedelta(minutes=30),
                             grading_version_map={
                                 str(q1.id): {"version_id": None, "points": 10.0},
                                 str(q2.id): {"version_id": None, "points": 20.0},
                             })
        if sub_status in ("submitted", "grading", "graded"):
            sub.submitted_at = now - timedelta(minutes=10)
        db.add(sub); db.flush()
        ans1 = ExamAnswer(submission_id=sub.id, question_id=q1.id,
                          selected_options=["A"], grading_status="pending")
        ans2 = ExamAnswer(submission_id=sub.id, question_id=q2.id,
                          code_answer="def f(): pass", grading_status="pending")
        db.add_all([ans1, ans2]); db.commit()
        return {"submission_id": sub.id, "exam_id": exam.id, "ans1_id": ans1.id, "ans2_id": ans2.id}


@pytest.mark.parametrize(("status", "metric"), [
    ("started", "auto_submitted"),
    ("submitted", "submitted_resumed"),
])
def test_scan_finalizes_choice_paper_on_first_pass(db_session_factory, status, metric):
    """离场或提交中断后，纯客观题应在认领当轮出分，不能依赖五分钟后的补偿。"""
    from tests.automated.conftest import (
        make_exam, make_exam_answer, make_exam_question, make_exam_submission,
    )

    now = datetime.now(timezone.utc)
    exam_id = make_exam(db_session_factory, duration_minutes=10)
    qid = make_exam_question(db_session_factory, exam_id=exam_id, question_type="single_choice",
                             options={"A": "1", "B": "2"}, correct_answer={"correct": ["B"]})
    sid = make_exam_submission(
        db_session_factory, exam_id=exam_id, status=status,
        started_at=now - timedelta(minutes=20), expires_at=now - timedelta(minutes=10),
        submitted_at=now - timedelta(minutes=10) if status == "submitted" else None,
        grading_version_map={str(qid): {"version_id": None, "points": 10.0}},
    )
    make_exam_answer(db_session_factory, submission_id=sid, question_id=qid,
                     code_answer=None, selected_options=["B"], grading_status="pending")

    with db_session_factory() as db:
        metrics = scan_expired_exams(db, now)
        assert metrics[metric] == 1
        assert metrics["graded"] == 1 and metrics["noop"] == 0, metrics

    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sid)
        assert sub.status == "graded" and sub.score == 10
        assert scan_expired_exams(db, now + timedelta(minutes=6))["graded"] == 0
        assert db.query(ExamGrade).filter_by(exam_id=exam_id).one().score == 10


class TestExpiredClaimConcurrency:
    """双实例竞争：同一过期提交只有一个实例认领"""

    def test_concurrent_expired_claim_single_win(self, db_session_factory):
        ctx = _seed_exam(db_session_factory, expired=True, sub_status="started")
        results = []
        barrier = threading.Barrier(2, timeout=5)
        errors = []

        def do_scan(instance):
            try:
                with db_session_factory() as db:
                    barrier.wait()
                    m = scan_expired_exams(db, datetime.now(timezone.utc))
                    results.append((instance, m))
            except Exception as e:
                import traceback
                errors.append((instance, f"{e}\n{traceback.format_exc()}"))

        t1 = threading.Thread(target=do_scan, args=("api-1",))
        t2 = threading.Thread(target=do_scan, args=("api-2",))
        t1.start(); t2.start()
        t1.join(timeout=15); t2.join(timeout=15)

        assert len(errors) == 0, f"并发扫描出错: {errors}"
        total_claimed = sum(m["expired_claimed"] for _, m in results)
        total_auto = sum(m["auto_submitted"] for _, m in results)
        # 两个实例合计最多认领 1 次
        assert total_claimed == 1, f"同一过期提交只应被认领一次: {results}"
        assert total_auto == 1, f"自动交卷只应完成一次: {results}"

        with db_session_factory() as db:
            sub = db.get(ExamSubmission, ctx["submission_id"])
            assert sub.status in ("grading", "graded"), f"父应已自动交卷: {sub.status}"
            # 选择题已被评分
            ans1 = db.get(ExamAnswer, ctx["ans1_id"])
            assert ans1.grading_status == "completed"
            assert ans1.score == 10.0
            # 代码题已入队
            ans2 = db.get(ExamAnswer, ctx["ans2_id"])
            assert ans2.grading_status in ("queued", "pending", "completed")


class TestSubmittedRecovery:
    """submitted 崩溃恢复：准备函数幂等，只记一次真实转换"""

    def test_submitted_stale_recovery(self, db_session_factory):
        ctx = _seed_exam(db_session_factory, sub_status="submitted")

        with db_session_factory() as db:
            m = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m["submitted_resumed"] == 1, f"应恢复 1 份 submitted: {m}"
            assert m["expired_claimed"] == 0

            sub = db.get(ExamSubmission, ctx["submission_id"])
            assert sub.status in ("grading", "graded")

            ans1 = db.get(ExamAnswer, ctx["ans1_id"])
            assert ans1.grading_status == "completed"
            assert ans1.score == 10.0

        # 再次扫描：不再重复恢复
        with db_session_factory() as db:
            m2 = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m2["submitted_resumed"] == 0, f"恢复应幂等: {m2}"


class TestScanMetrics:
    """grading 扫描只记录真实转换数，不记录候选数"""

    def test_graded_metric_on_complete(self, db_session_factory):
        ctx = _seed_exam(db_session_factory, sub_status="grading")
        with db_session_factory() as db:
            ans1 = db.get(ExamAnswer, ctx["ans1_id"])
            ans1.grading_status = "completed"; ans1.score = 10.0
            ans2 = db.get(ExamAnswer, ctx["ans2_id"])
            ans2.grading_status = "completed"; ans2.score = 20.0
            db.commit()

        with db_session_factory() as db:
            m = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m["graded"] == 1, f"应记录 1 次真实 graded 转换: {m}"
            assert m["expired_claimed"] == 0

        with db_session_factory() as db:
            grades = db.query(ExamGrade).filter(ExamGrade.exam_id == ctx["exam_id"]).all()
            assert len(grades) == 1
            assert grades[0].score == 30.0

    def test_review_required_metric_on_system_error(self, db_session_factory):
        ctx = _seed_exam(db_session_factory, sub_status="grading")
        with db_session_factory() as db:
            ans1 = db.get(ExamAnswer, ctx["ans1_id"])
            ans1.grading_status = "completed"; ans1.score = 10.0
            ans2 = db.get(ExamAnswer, ctx["ans2_id"])
            ans2.grading_status = "system_error"; ans2.score = None
            db.commit()

        with db_session_factory() as db:
            m = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m["review_required"] == 1, f"应记录 1 次 review_required 转换: {m}"

        with db_session_factory() as db:
            sub = db.get(ExamSubmission, ctx["submission_id"])
            assert sub.status == "review_required"

        # 再次扫描：已是终态，无重复转换
        with db_session_factory() as db:
            m2 = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m2["review_required"] == 0, f"终态后不应重复计数: {m2}"

    def test_waiting_metric_no_transition(self, db_session_factory):
        """代码题仍在 pending：waiting 计数，父保持 grading，不误报自动交卷"""
        ctx = _seed_exam(db_session_factory, sub_status="grading")
        with db_session_factory() as db:
            ans1 = db.get(ExamAnswer, ctx["ans1_id"])
            ans1.grading_status = "completed"; ans1.score = 10.0
            db.commit()

        with db_session_factory() as db:
            m = scan_expired_exams(db, datetime.now(timezone.utc))
            assert m["waiting"] == 1, f"应记录 waiting: {m}"
            assert m["graded"] == 0
            sub = db.get(ExamSubmission, ctx["submission_id"])
            assert sub.status == "grading"

    def test_no_candidates_all_zero(self, db_session_factory):
        _seed_exam(db_session_factory, sub_status="started", expired=False)
        with db_session_factory() as db:
            m = scan_expired_exams(db, datetime.now(timezone.utc))
            assert all(v == 0 for v in m.values()), f"无候选应全 0: {m}"


class TestSubmitExamIdempotent:
    """手动交卷幂等：review_required 不自动重试，直接返回"""

    def test_submit_review_required_idempotent(self, db_session_factory):
        from app.models import Exam, User
        ctx = _seed_exam(db_session_factory, sub_status="review_required")

        with db_session_factory() as db:
            sub = db.get(ExamSubmission, ctx["submission_id"])
            exam = db.get(Exam, ctx["exam_id"])
            student = db.get(User, sub.student_id)

            returned = submit_exam(exam, student, db, expected_write_generation=1)
            assert returned.status == "review_required", "review_required 应幂等返回，不自动重试"


class TestBoundedScan:
    """扫描按 id 键集分页：单轮有界、truncated 标记、下一轮继续"""

    def test_scan_batches_and_continues_next_round(self, monkeypatch, db_session_factory):
        from app.models import Course, Exam, User
        from app.services import exam_service

        monkeypatch.setattr(exam_service, "EXPIRY_SCAN_BATCH", 2)
        monkeypatch.setattr(exam_service, "EXPIRY_SCAN_MAX_BATCHES", 2)

        now = datetime.now(timezone.utc)
        with db_session_factory() as db:
            teacher = User(username="bounded_t", real_name="BT", role="teacher",
                           status="active", password_hash="x")
            db.add(teacher); db.flush()
            course = Course(title="Bounded", status="published", teacher_id=teacher.id)
            db.add(course); db.flush()
            exam = Exam(course_id=course.id, title="Bounded", status="published",
                        duration_minutes=60)
            db.add(exam); db.flush()
            question = ExamQuestion(
                exam_id=exam.id, question_type="single_choice", prompt="Q",
                correct_answer={"correct": ["A"]}, options={"A": "x", "B": "y"},
                points=10, grading_mode="legacy")
            db.add(question); db.flush()
            for index in range(5):
                student = User(username=f"bounded_s{index}", real_name="BS", role="student",
                               status="active", password_hash="x")
                db.add(student); db.flush()
                db.add(ExamSubmission(
                    exam_id=exam.id, student_id=student.id, status="started",
                    started_at=now, expires_at=now - timedelta(minutes=5),
                    grading_version_map={
                        str(question.id): {"version_id": None, "points": 10.0}}))
            db.commit()

        with db_session_factory() as db:
            first = scan_expired_exams(db, now)
            assert first["expired_claimed"] == 4, f"单轮应只认领 2 批: {first}"
            assert first["truncated"] is True, f"仍有剩余应标记 truncated: {first}"
            remaining = db.query(ExamSubmission).filter(
                ExamSubmission.status == "started").count()
            assert remaining == 1

        with db_session_factory() as db:
            second = scan_expired_exams(db, datetime.now(timezone.utc))
            assert second["expired_claimed"] == 1, f"下一轮应继续认领: {second}"
            assert second["truncated"] is False
            assert db.query(ExamSubmission).filter(
                ExamSubmission.status == "started").count() == 0


class TestScanCursorRotation:
    """游标持久化：卡在 grading 的行超过单轮窗口时轮转扫描，不会被永久饿死"""

    def test_stuck_grading_rows_rotate_across_rounds(self, monkeypatch, db_session_factory):
        from app.models import Course, Exam, User
        from app.services import exam_grading, exam_service

        monkeypatch.setattr(exam_service, "EXPIRY_SCAN_BATCH", 2)
        monkeypatch.setattr(exam_service, "EXPIRY_SCAN_MAX_BATCHES", 1)

        now = datetime.now(timezone.utc)
        with db_session_factory() as db:
            teacher = User(username="cursor_t", real_name="CT", role="teacher",
                           status="active", password_hash="x")
            db.add(teacher); db.flush()
            course = Course(title="Cursor", status="published", teacher_id=teacher.id)
            db.add(course); db.flush()
            exam = Exam(course_id=course.id, title="Cursor", status="published",
                        duration_minutes=60)
            db.add(exam); db.flush()
            submission_ids = []
            for index in range(5):
                student = User(username=f"cursor_s{index}", real_name="CS", role="student",
                               status="active", password_hash="x")
                db.add(student); db.flush()
                submission = ExamSubmission(
                    exam_id=exam.id, student_id=student.id, status="grading",
                    started_at=now - timedelta(minutes=30),
                    submitted_at=now - timedelta(minutes=10),
                    expires_at=now - timedelta(minutes=20),
                    grading_version_map={},
                )
                db.add(submission); db.flush()
                submission_ids.append(submission.id)
            db.commit()

        seen = []

        def fake_finalize(submission_id, db):
            seen.append(submission_id)
            return SimpleNamespace(outcome=SimpleNamespace(value="waiting"))

        monkeypatch.setattr(exam_grading, "finalize_if_ready", fake_finalize)

        rounds = []
        for _ in range(4):
            with db_session_factory() as db:
                rounds.append(scan_expired_exams(db, now))

        first_id, second_id, third_id, fourth_id, fifth_id = submission_ids
        # 每轮只扫 2 行；最后一轮不足一批时游标归零，下一轮从头轮转
        assert seen == [first_id, second_id, third_id, fourth_id,
                        fifth_id, first_id, second_id], f"扫描应轮转而非重复首批: {seen}"
        assert [m["waiting"] for m in rounds] == [2, 2, 1, 2], f"每轮计数错误: {rounds}"
        assert [m["truncated"] for m in rounds] == [True, True, False, True], \
            f"truncated 应反映游标是否绕回: {rounds}"
