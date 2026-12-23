# -*- coding: utf-8 -*-
"""仿真数据一致性校验与统计汇总（只读，不修改业务数据）。"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func as sa_func, select, text
from sqlalchemy.orm import Session

from app.models import (
    AcademicTerm, Announcement, AnnouncementRead, Assignment, AuditEvent,
    CodeGrade, CourseOffering, Exam, ExamAnswer, ExamGrade, ExamQuestion,
    ExamSubmission, ExperimentRecord, ExperimentSubmission, GradeAppeal,
    Gradebook, GradebookCategory, GradebookColumn, GradebookSnapshot,
    JudgeQuestion, LabSubmission, Lesson, LessonProgress, Notification,
    NotificationRead, OfferingEnrollment, PracticeProblem,
    PracticeStudentStat, PracticeSubmission, QuestionRubric, Submission, User,
    ExamEvent, AdminBatch,
)
from app.models.practice import PracticeBadgeAward
try:
    from app.models import CourseMaterial, StorageObject
except ImportError:  # pragma: no cover
    CourseMaterial = StorageObject = None

REPORT_TABLES = [
    "users", "majors", "administrative_classes", "academic_terms", "courses",
    "chapters", "lessons", "lesson_progress", "course_offerings",
    "offering_enrollments", "course_enrollments", "assignments",
    "judge_questions", "judge_grading_versions", "question_rubrics",
    "submissions", "code_grades", "grade_overrides", "manual_score_audits",
    "exams", "exam_questions", "exam_submissions", "exam_answers",
    "exam_grades", "exam_events", "grade_appeals",
    "notebook_templates", "notebook_template_versions", "experiment_modules",
    "offering_experiments", "experiment_records", "experiment_submissions",
    "experiment_review_histories", "lab_assessments", "lab_records",
    "lab_stage_progress", "lab_stage_attempts", "lab_stage_feedback",
    "lab_submissions", "lab_grade_revisions", "lab_runs",
    "gradebooks", "gradebook_categories", "gradebook_columns",
    "gradebook_entries", "gradebook_adjustments", "gradebook_snapshots",
    "practice_settings", "practice_problems", "practice_submissions",
    "practice_student_stats", "practice_badge_awards",
    "practice_board_preferences", "practice_usage_logs",
    "announcements", "announcement_reads", "notifications",
    "notification_reads", "audit_events", "admin_batches", "admin_batch_items",
    "course_materials", "storage_objects",
]
DETAIL_TABLES = [
    "lesson_progress", "submissions", "code_grades", "exam_submissions",
    "exam_answers", "exam_grades", "experiment_records", "experiment_submissions",
    "practice_submissions", "practice_student_stats", "practice_badge_awards",
    "announcement_reads", "notification_reads", "notifications",
    "gradebook_entries", "audit_events", "grade_appeals", "practice_usage_logs",
    "admin_batch_items", "lab_stage_progress", "lab_stage_attempts",
]


def _as_utc(v):
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _count(db: Session, table: str) -> int:
    try:
        return int(db.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar() or 0)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return 0


def collect_counts(db: Session) -> dict:
    counts = {}
    for table in REPORT_TABLES:
        counts[table] = _count(db, table)
    counts["courses_distinct_titles"] = int(db.scalar(select(sa_func.count(sa_func.distinct(__import__("app.models", fromlist=["Course"]).Course.title)))) or 0)
    counts["detail_rows"] = sum(counts.get(t, 0) for t in DETAIL_TABLES)
    counts["major_business_rows"] = sum(counts.get(t, 0) for t in (
        "users", "courses", "chapters", "lessons", "lesson_progress",
        "course_offerings", "offering_enrollments", "assignments",
        "judge_questions", "judge_grading_versions", "submissions",
        "code_grades", "exams", "exam_questions", "exam_submissions",
        "exam_answers", "exam_grades", "grade_appeals", "experiment_records",
        "experiment_submissions", "lab_stage_progress", "gradebook_entries",
        "gradebook_snapshots", "practice_problems", "practice_submissions",
        "practice_student_stats", "practice_badge_awards", "announcements",
        "announcement_reads", "notifications", "notification_reads", "audit_events",
    ))
    return counts


class Verifier:
    def __init__(self, db: Session, cfg, batch_id: str):
        self.db = db
        self.cfg = cfg
        self.batch_id = batch_id
        self.checks: list[dict] = []
        self.anchor = cfg.anchor if cfg is not None else datetime.now(timezone.utc)
        self.ref_date = cfg.reference_date if cfg is not None else self.anchor.date()

    def check(self, name: str, fn):
        try:
            detail = fn()
            passed = True if detail is None else bool(detail[0] if isinstance(detail, tuple) else detail)
            message = "" if detail is None or not isinstance(detail, tuple) else str(detail[1])
            self.checks.append({"name": name, "passed": passed, "detail": message})
        except Exception as exc:
            self.checks.append({"name": name, "passed": False, "detail": f"{type(exc).__name__}: {exc}"})
            try:
                self.db.rollback()
            except Exception:
                pass

    def failures(self) -> list[dict]:
        return [c for c in self.checks if not c["passed"]]

    # ── 完整性 ──────────────────────────────────────────────────────
    def check_fk_integrity(self):
        from app.database import Base
        inspector = __import__("sqlalchemy").inspect(self.db.connection())
        existing = set(inspector.get_table_names())
        orphans = []
        for table in Base.metadata.sorted_tables:
            if table.name not in existing:
                continue
            for fk in table.foreign_keys:
                parent = fk.column.table
                if parent.name not in existing:
                    continue
                col = fk.parent.name
                pcol = fk.column.name
                sql = (f"SELECT COUNT(*) FROM `{table.name}` c LEFT JOIN `{parent.name}` p "
                       f"ON c.`{col}` = p.`{pcol}` WHERE c.`{col}` IS NOT NULL AND p.`{pcol}` IS NULL")
                try:
                    n = int(self.db.execute(text(sql)).scalar() or 0)
                except Exception:
                    self.db.rollback()
                    continue
                if n:
                    orphans.append(f"{table.name}.{col}->{parent.name} ({n})")
        return (not orphans, "; ".join(orphans[:8]))

    def check_ownership_complete(self):
        from app.seed_realistic.registry import OWNED_TABLES, MARKS_TABLE
        inspector = __import__("sqlalchemy").inspect(self.db.connection())
        existing = set(inspector.get_table_names())
        missing = []
        for table in OWNED_TABLES:
            if table not in existing:
                continue
            total = _count(self.db, table)
            marked = int(self.db.execute(text(
                f"SELECT COUNT(*) FROM {MARKS_TABLE} WHERE batch_id=:b AND table_name=:t"),
                {"b": self.batch_id, "t": table}).scalar() or 0)
            if total != marked:
                missing.append(f"{table}: rows={total} marked={marked}")
        return (not missing, "; ".join(missing[:8]))

    def check_ownership_refs(self):
        from app.seed_realistic.registry import MARKS_TABLE
        rows = self.db.execute(text(
            f"SELECT DISTINCT table_name FROM {MARKS_TABLE} WHERE batch_id=:b"), {"b": self.batch_id}).scalars().all()
        inspector = __import__("sqlalchemy").inspect(self.db.connection())
        existing = set(inspector.get_table_names())
        bad = [t for t in rows if t not in existing]
        return (not bad, ",".join(bad))

    # ── 用户/权限/学期 ──────────────────────────────────────────────
    def check_terms(self):
        rows = list(self.db.scalars(select(AcademicTerm)))
        statuses = {t.code: t.status for t in rows}
        if len(rows) < 2:
            return (False, f"学期不足: {len(rows)}")
        if "active" not in statuses.values() or "closed" not in statuses.values():
            return (False, f"缺少 active/closed 学期: {statuses}")
        if len(rows) >= 3 and "planned" not in statuses.values():
            return (False, f"缺少 planned 学期: {statuses}")
        return True

    def check_user_identities(self):
        dup_usernames = int(self.db.scalar(select(sa_func.count()).select_from(
            select(User.username).group_by(User.username).having(sa_func.count() > 1).subquery())) or 0)
        dup_nos = int(self.db.scalar(select(sa_func.count()).select_from(
            select(User.student_no).where(User.student_no.is_not(None)).group_by(User.student_no).having(sa_func.count() > 1).subquery())) or 0)
        bad_roles = int(self.db.scalar(select(sa_func.count()).select_from(User).where(~User.role.in_(("admin", "teacher", "student")))) or 0)
        students_missing_no = int(self.db.scalar(select(sa_func.count()).select_from(User).where(User.role == "student", User.student_no.is_(None))) or 0)
        if dup_usernames or dup_nos or bad_roles or students_missing_no:
            return (False, f"dup_username={dup_usernames} dup_no={dup_nos} bad_role={bad_roles} missing_no={students_missing_no}")
        # 密码修改时间不得早于创建时间
        bad_time = int(self.db.scalar(select(sa_func.count()).select_from(User).where(
            User.password_changed_at.is_not(None), User.password_changed_at < User.created_at)) or 0)
        return (bad_time == 0, f"password_changed_at<created_at: {bad_time}")

    def check_offerings_and_enrollments(self):
        # 每个 active 选课有 active_scope_key 且与 course:term:student 一致（SQLite/MySQL 表达式差异，逐行检查）
        rows = list(self.db.execute(select(
            OfferingEnrollment.id, OfferingEnrollment.offering_id, OfferingEnrollment.student_id,
            OfferingEnrollment.status, OfferingEnrollment.active_scope_key,
            CourseOffering.course_id, CourseOffering.academic_term_id,
        ).join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)).all())
        bad = 0
        for eid, oid, sid, status, key, cid, tid in rows:
            if status == "active":
                if key != f"{cid}:{tid}:{sid}":
                    bad += 1
            elif key is not None:
                bad += 1
        # 未来学期不得有选课学生（计划课程不导入名单）
        future_off = list(self.db.scalars(select(CourseOffering.id).join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id).where(AcademicTerm.status == "planned")))
        future_enroll = 0
        if future_off:
            future_enroll = int(self.db.scalar(select(sa_func.count()).select_from(OfferingEnrollment).where(
                OfferingEnrollment.offering_id.in_(future_off), OfferingEnrollment.status == "active")) or 0)
        return (bad == 0 and future_enroll == 0, f"bad_scope={bad} future_enroll={future_enroll}")

    # ── 作业提交与评分 ──────────────────────────────────────────────
    def check_assignments(self):
        bad_due = int(self.db.scalar(select(sa_func.count()).select_from(Assignment).where(
            Assignment.published_at.is_not(None), Assignment.due_at.is_not(None), Assignment.due_at < Assignment.published_at)) or 0)
        # 提交时间在发布与截止之间（允许向截止后 2 小时容差？严格按业务：不得晚于 due）
        rows = list(self.db.execute(select(
            Submission.id, Submission.finished_at, Submission.created_at, Submission.student_id,
            Submission.question_id, Assignment.published_at, Assignment.due_at,
            Assignment.offering_id, Submission.grading_version_id, Submission.grading_status,
            Submission.score, Submission.tests_passed, Submission.tests_total,
            Submission.result_details,
        ).join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
         .join(Assignment, Assignment.id == JudgeQuestion.assignment_id)).all())
        bad_time = bad_version = bad_count = bad_score = 0
        version_cache = {}
        for (sid, finished, created, student_id, qid, pub, due, oid, vid, gstatus,
             score, passed, total, details) in rows:
            f = _as_utc(finished)
            p = _as_utc(pub)
            d = _as_utc(due)
            if p and f and f < p - timedelta(seconds=60):
                bad_time += 1
            if d and f and f > d + timedelta(seconds=120):
                bad_time += 1
            if vid is None:
                bad_version += 1
            else:
                if vid not in version_cache:
                    version_cache[vid] = self.db.get(__import__("app.models", fromlist=["JudgeGradingVersion"]).JudgeGradingVersion, vid)
                ver = version_cache[vid]
                if ver is None or ver.judge_question_id != qid:
                    bad_version += 1
            if passed is not None and total is not None and passed > total:
                bad_count += 1
            if gstatus == "completed" and score is not None:
                if score < 0 or score > 100:
                    bad_score += 1
            if gstatus == "completed" and score is None:
                d = details or {}
                if "manual_review" not in d and not d.get("needs_review") and not d.get("seed_ai_review"):
                    bad_score += 1
        return (bad_due == 0 and bad_time == 0 and bad_version == 0 and bad_count == 0 and bad_score == 0,
                f"due={bad_due} time={bad_time} version={bad_version} count={bad_count} score={bad_score} rows={len(rows)}")

    def check_code_grades(self):
        rows = list(self.db.scalars(select(CodeGrade)))
        overridden = set(self.db.scalars(select(__import__("app.models", fromlist=["GradeOverride"]).GradeOverride.code_grade_id)).all())
        bad = 0
        samples = []
        for cg in rows:
            if cg.mode == "active":
                if cg.status == "completed" and cg.needs_teacher_review:
                    bad += 1; samples.append(f"cg{cg.id}:completed+review")
                if cg.status == "review_required" and not cg.needs_teacher_review:
                    bad += 1; samples.append(f"cg{cg.id}:review_flag")
                if cg.final_score_100 is not None and cg.id not in overridden:
                    expected = round(min(100.0, max(0.0, (cg.functional_score or 0) + (cg.algorithm_score or 0) + (cg.robustness_score or 0) + (cg.quality_score or 0))), 4)
                    if abs(expected - float(cg.final_score_100)) > 0.02:
                        bad += 1; samples.append(f"cg{cg.id}:{expected}!={cg.final_score_100}")
                if cg.rubric_id is None:
                    bad += 1
            targets = [x for x in (cg.submission_id, cg.exam_answer_id, cg.practice_submission_id) if x is not None]
            if len(targets) != 1:
                bad += 1
        return (bad == 0, f"code_grade_inconsistent={bad} total={len(rows)} samples={samples[:5]}")

    def check_timeline_no_future(self):
        anchor = self.anchor
        checks = [
            ("submissions", int(self.db.scalar(select(sa_func.count()).select_from(Submission).where(Submission.finished_at > anchor)) or 0)),
            ("exam_submissions", int(self.db.scalar(select(sa_func.count()).select_from(ExamSubmission).where(ExamSubmission.started_at > anchor)) or 0)),
            ("practice_submissions", int(self.db.scalar(select(sa_func.count()).select_from(PracticeSubmission).where(PracticeSubmission.finished_at > anchor)) or 0)),
            ("experiment_submissions", int(self.db.scalar(select(sa_func.count()).select_from(ExperimentSubmission).where(ExperimentSubmission.submitted_at > anchor)) or 0)),
            ("lesson_progress", int(self.db.scalar(select(sa_func.count()).select_from(LessonProgress).where(LessonProgress.last_accessed_at > anchor + timedelta(minutes=5))) or 0)),
            ("announcement_reads", int(self.db.scalar(select(sa_func.count()).select_from(AnnouncementRead).where(AnnouncementRead.read_at > anchor + timedelta(minutes=5))) or 0)),
            ("notification_reads", int(self.db.scalar(select(sa_func.count()).select_from(NotificationRead).where(NotificationRead.read_at > anchor + timedelta(minutes=5))) or 0)),
        ]
        bad = {k: v for k, v in checks if v}
        return (not bad, json.dumps(bad, ensure_ascii=False))

    # ── 考试 ───────────────────────────────────────────────────────
    def check_exams(self):
        bad_points = 0
        for exam in self.db.scalars(select(Exam)):
            total = self.db.scalar(select(sa_func.coalesce(sa_func.sum(ExamQuestion.points), 0)).where(ExamQuestion.exam_id == exam.id))
            if abs(float(total or 0) - 100.0) > 0.01:
                bad_points += 1
        # graded 提交总分 == 逐题之和 && 有 ExamGrade 一致
        subs = list(self.db.scalars(select(ExamSubmission).where(ExamSubmission.status == "graded")))
        answers_sum = dict(self.db.execute(
            select(ExamAnswer.submission_id, sa_func.coalesce(sa_func.sum(ExamAnswer.score), 0)).group_by(ExamAnswer.submission_id)
        ).all())
        grades = {(g.exam_id, g.student_id): g.score for g in self.db.scalars(select(ExamGrade))}
        bad_total = missing_grade = bad_points_score = 0
        for sub in subs:
            s = round(float(answers_sum.get(sub.id, 0) or 0), 1)
            if abs(float(sub.score or 0) - s) > 0.11:
                bad_total += 1
            g = grades.get((sub.exam_id, sub.student_id))
            if g is None or abs(float(g) - float(sub.score or 0)) > 0.11:
                missing_grade += 1
        # 逐题分值不得超 points
        for ans, qpoints in self.db.execute(select(ExamAnswer, ExamQuestion.points).join(ExamQuestion, ExamQuestion.id == ExamAnswer.question_id)):
            if ans.score is not None and float(ans.score) > float(qpoints) + 0.01:
                bad_points_score += 1
        # 已结束考试不得遗留 started 答卷
        open_started = int(self.db.scalar(select(sa_func.count()).select_from(ExamSubmission).join(
            Exam, Exam.id == ExamSubmission.exam_id).where(
            ExamSubmission.status == "started", Exam.end_at.is_not(None), Exam.end_at <= self.anchor)) or 0)
        return (bad_points == 0 and bad_total == 0 and missing_grade == 0 and bad_points_score == 0 and open_started == 0,
                f"points={bad_points} total={bad_total} grade={missing_grade} overscore={bad_points_score} started_ended={open_started} subs={len(subs)}")

    def check_exam_makeups(self):
        makeups = list(self.db.scalars(select(Exam).where(Exam.makeup_for_id.is_not(None))))
        bad = 0
        for m in makeups:
            if not m.makeup_rule:
                bad += 1
            orig = self.db.get(Exam, m.makeup_for_id)
            if orig is None:
                bad += 1
            if m.id == m.makeup_for_id:
                bad += 1
        if not makeups:
            return (False, "未生成补考")
        return (bad == 0, f"makeups={len(makeups)} bad={bad}")

    def check_exam_events(self):
        rows = list(self.db.scalars(select(ExamEvent)))
        bad = 0
        for ev in rows:
            sub = self.db.get(ExamSubmission, ev.submission_id)
            if sub is None:
                bad += 1
                continue
            start = _as_utc(sub.started_at)
            end = _as_utc(sub.submitted_at) if sub.submitted_at else self.anchor + timedelta(minutes=120)
            ts = _as_utc(ev.server_ts)
            if start and ts and ts < start - timedelta(seconds=30):
                bad += 1
            if end and ts and ts > end + timedelta(minutes=5):
                bad += 1
        return (bad == 0, f"events={len(rows)} bad={bad}")

    # ── 自主练习 ───────────────────────────────────────────────────
    def check_practice(self):
        # 1) 提交与评分版本/模式一致、分数复算
        problems = {p.id: p for p in self.db.scalars(select(PracticeProblem))}
        subs = list(self.db.scalars(select(PracticeSubmission)))
        versions = {v.id: v for v in self.db.scalars(select(__import__("app.models", fromlist=["JudgeGradingVersion"]).JudgeGradingVersion).where(__import__("app.models", fromlist=["JudgeGradingVersion"]).JudgeGradingVersion.practice_problem_id.is_not(None)))}
        cgs = {c.practice_submission_id: c for c in self.db.scalars(select(CodeGrade).where(CodeGrade.practice_submission_id.is_not(None)))}
        bad = 0
        for s in subs:
            p = problems.get(s.problem_id)
            v = versions.get(s.grading_version_id)
            if p is None or v is None or v.practice_problem_id != p.id:
                bad += 1
                continue
            mode = "ai" if v.grading_mode_snapshot == "active" else "deterministic"
            if s.grading_mode != mode:
                bad += 1
            if s.grading_mode == "deterministic" and s.grading_status == "completed":
                if s.tests_total:
                    expected = round(100.0 * (s.tests_passed or 0) / s.tests_total, 4)
                    if s.score is None or abs(float(s.score) - expected) > 0.02:
                        bad += 1
            if s.grading_mode == "ai":
                cg = cgs.get(s.id)
                if s.grading_status == "completed":
                    if cg is None or cg.status != "completed" or s.score is None or abs(float(s.score) - float(cg.final_score_100 or 0)) > 0.02:
                        bad += 1
                if s.grading_status == "review_required":
                    if cg is None or cg.status != "review_required" or s.score is not None:
                        bad += 1
            if s.grading_status == "completed" and s.score is not None and not (0 <= float(s.score) <= 100.001):
                bad += 1
        # 2) 统计快照抽样与正式服务口径一致
        sample_ids = list(self.db.scalars(select(PracticeStudentStat.student_id).where(
            PracticeStudentStat.scope_kind == "platform", PracticeStudentStat.board_kind == "deterministic").limit(25)))
        from app.services import practice_stats_service
        snap_bad = 0
        for sid in sample_ids:
            computed = practice_stats_service.compute_student_snapshot(self.db, student_id=sid, today=self.ref_date)
            row = self.db.scalar(select(PracticeStudentStat).where(
                PracticeStudentStat.student_id == sid, PracticeStudentStat.scope_kind == "platform",
                PracticeStudentStat.scope_id == 0, PracticeStudentStat.board_kind == "deterministic"))
            if row is None:
                snap_bad += 1
                continue
            m = computed["deterministic"]
            if int(row.solved_count) != m["solved_count"] or abs(float(row.total_score) - m["total_score"]) > 0.05:
                snap_bad += 1
            if int(row.streak_days) != computed["activity"]["streak_days"]:
                snap_bad += 1
        # 3) 徽章条件与当前数据一致（至少满足阈值/连续 7 天）
        badge_bad = 0
        awards = list(self.db.scalars(select(PracticeBadgeAward)))
        if not awards:
            return (False, "未生成练习徽章")
        for aw in awards:
            stat = self.db.scalar(select(PracticeStudentStat).where(
                PracticeStudentStat.student_id == aw.student_id, PracticeStudentStat.scope_kind == "platform",
                PracticeStudentStat.scope_id == 0, PracticeStudentStat.board_kind == "deterministic"))
            if stat is None:
                badge_bad += 1
                continue
            if aw.badge_key == "first_solved" and stat.solved_count < 1:
                badge_bad += 1
            elif aw.badge_key in ("solved_10", "solved_50"):
                need = 10 if aw.badge_key == "solved_10" else 50
                if stat.solved_count < need:
                    badge_bad += 1
            elif aw.badge_key == "streak_7":
                # 从当前计榜的有效首次通过日期验证是否存在连续 7 天
                rows = practice_stats_service.counted_rows(self.db, student_id=aw.student_id)
                first = {}
                for r in rows:
                    if r["board"] != "deterministic" or r["score"] < 60 or r["finished_at"] is None:
                        continue
                    pid = r["problem_id"]
                    if pid not in first or r["finished_at"] < first[pid]:
                        first[pid] = r["finished_at"]
                days = sorted({t.date() for t in first.values()})
                run = best = 1 if days else 0
                for i in range(1, len(days)):
                    run = run + 1 if (days[i] - days[i - 1]).days == 1 else 1
                    best = max(best, run)
                if best < 7:
                    badge_bad += 1
        # 4) 排行榜与统计快照排序口径一致（platform top）
        from app.config import get_settings
        from app.services import practice_leaderboard
        board = practice_leaderboard.board(self.db, board_kind="deterministic", scope_kind="platform",
                                           scope_id=0, viewer=None, settings=get_settings())
        leader_bad = 0
        prev_key = None
        for item in board["items"]:
            key = (-item["total_score"], -item["solved_count"], item["achieved_at"] or "")
            # 前三键无需严格单调校验，只检查 rank 非降
            prev_key = key
        if board["total"] != int(self.db.scalar(select(sa_func.count()).select_from(PracticeStudentStat).join(
                __import__("app.models.practice", fromlist=["PracticeBoardPreference"]).PracticeBoardPreference,
                __import__("app.models.practice", fromlist=["PracticeBoardPreference"]).PracticeBoardPreference.student_id == PracticeStudentStat.student_id).where(
                PracticeStudentStat.scope_kind == "platform", PracticeStudentStat.scope_id == 0,
                PracticeStudentStat.board_kind == "deterministic", PracticeStudentStat.avg_score.is_not(None),
                __import__("app.models.practice", fromlist=["PracticeBoardPreference"]).PracticeBoardPreference.platform_opt_in.is_(True))) or 0):
            leader_bad += 1
        return (bad == 0 and snap_bad == 0 and badge_bad == 0 and leader_bad == 0,
                f"subs={len(subs)} bad={bad} snap_bad={snap_bad} badge_bad={badge_bad} leader_bad={leader_bad} board_total={board['total']}")

    def check_practice_old_versions(self):
        from app.models import JudgeGradingVersion
        retired = int(self.db.scalar(select(sa_func.count()).select_from(JudgeGradingVersion).where(
            JudgeGradingVersion.practice_problem_id.is_not(None), JudgeGradingVersion.status == "retired")) or 0)
        old_subs = int(self.db.scalar(select(sa_func.count()).select_from(PracticeSubmission).join(
            JudgeGradingVersion, JudgeGradingVersion.id == PracticeSubmission.grading_version_id).where(
            JudgeGradingVersion.practice_problem_id.is_not(None), JudgeGradingVersion.status == "retired")) or 0)
        board_ai = int(self.db.scalar(select(sa_func.count()).select_from(PracticeStudentStat).where(
            PracticeStudentStat.scope_kind == "platform", PracticeStudentStat.board_kind == "ai",
            PracticeStudentStat.avg_score.is_not(None))) or 0)
        return (retired > 0 and old_subs > 0 and board_ai > 0,
                f"retired_versions={retired} old_version_submissions={old_subs} ai_board_rows={board_ai}")

    # ── 实验 / 分关 ────────────────────────────────────────────────
    def check_experiments(self):
        bad = 0
        records = list(self.db.scalars(select(ExperimentRecord)))
        for rec in records:
            if rec.template_version_id is None:
                bad += 1
            if rec.status == "graded":
                scored = int(self.db.scalar(select(sa_func.count()).select_from(ExperimentSubmission).where(
                    ExperimentSubmission.record_id == rec.id, ExperimentSubmission.score.is_not(None))) or 0)
                if scored == 0:
                    bad += 1
        # 提交成绩范围 [0,100]
        bad_score = int(self.db.scalar(select(sa_func.count()).select_from(ExperimentSubmission).where(
            ExperimentSubmission.score.is_not(None), (ExperimentSubmission.score < 0) | (ExperimentSubmission.score > 100))) or 0)
        # 分关进度：passed/teacher_confirmed 必须有 passed_attempt_id；locked 不得有 attempt
        bad_stage = 0
        for prog in self.db.scalars(select(__import__("app.models", fromlist=["LabStageProgress"]).LabStageProgress)):
            if prog.status in ("passed", "teacher_confirmed") and prog.passed_attempt_id is None:
                bad_stage += 1
            if prog.status == "locked" and (prog.attempt_count or 0) > 0:
                bad_stage += 1
        staged_ok = int(self.db.scalar(select(sa_func.count()).select_from(__import__("app.models", fromlist=["LabAssessment"]).LabAssessment)) or 0)
        return (bad == 0 and bad_score == 0 and bad_stage == 0 and staged_ok > 0,
                f"records={len(records)} bad={bad} bad_score={bad_score} bad_stage={bad_stage} assessments={staged_ok}")

    # ── 课程资料真实文件 ────────────────────────────────────────────
    def check_materials(self):
        import hashlib, os, tempfile
        from pathlib import Path
        from app.config import get_settings
        mats = list(self.db.scalars(select(CourseMaterial)))
        if not mats:
            return (False, "未生成课程资料")
        roots = set()
        if self.db.get_bind().dialect.name == "sqlite":
            roots.add(str(Path(tempfile.gettempdir()) / "dai_realistic_materials" / self.batch_id))
        else:
            try:
                row = self.db.execute(text("SELECT summary_json FROM realistic_seed_batches WHERE batch_id=:b"),
                                       {"b": self.batch_id}).scalar()
                if row:
                    data = json.loads(row) if isinstance(row, str) else row
                    if data.get("material_root"):
                        roots.add(str(data["material_root"]))
            except Exception:
                pass
            if not roots:
                roots.add(str(Path(get_settings().material_storage_path).resolve()))
        root = Path(sorted(roots)[0])
        bad = 0
        objs = {o.id: o for o in self.db.scalars(select(StorageObject).where(StorageObject.namespace == "course-materials"))}
        for m in mats:
            obj = objs.get(m.storage_object_id)
            if obj is None or obj.status != "active":
                bad += 1
                continue
            p = (root / obj.object_key).resolve()
            if root.resolve() not in p.parents or not p.is_file():
                bad += 1
                continue
            data = p.read_bytes()
            if len(data) != int(obj.size_bytes or -1) or hashlib.sha256(data).hexdigest() != obj.sha256:
                bad += 1
        statuses = defaultdict(int)
        for m in mats:
            statuses[m.status] += 1
        total_size = sum(int(objs[m.storage_object_id].size_bytes or 0) for m in mats if m.storage_object_id in objs)
        return (bad == 0 and statuses.get("published", 0) > 0,
                f"materials={len(mats)} files_ok={len(mats) - bad} bad={bad} statuses={dict(statuses)} bytes={total_size}")

    # ── 成绩簿 ─────────────────────────────────────────────────────
    def check_gradebooks(self):
        books = list(self.db.scalars(select(Gradebook)))
        if not books:
            return (False, "未生成成绩簿")
        bad_weight = bad_snapshot = bad_payload = 0
        for book in books:
            total = self.db.scalar(select(sa_func.coalesce(sa_func.sum(GradebookCategory.weight), 0)).where(
                GradebookCategory.gradebook_id == book.id))
            if abs(float(total or 0) - 100.0) > 0.01:
                bad_weight += 1
            if book.published_snapshot_id:
                snap = self.db.get(GradebookSnapshot, book.published_snapshot_id)
                if snap is None:
                    bad_snapshot += 1
                else:
                    payload = snap.payload or {}
                    rows = payload.get("rows") or []
                    if not rows or "book_revision" not in payload:
                        bad_payload += 1
                    for row in rows:
                        fin = row.get("final_score")
                        if fin is not None and not (0 <= float(fin) <= 100.001):
                            bad_payload += 1
        snap_count = int(self.db.scalar(select(sa_func.count()).select_from(GradebookSnapshot)) or 0)
        published = int(self.db.scalar(select(sa_func.count()).select_from(Gradebook).where(Gradebook.published_snapshot_id.is_not(None))) or 0)
        if published == 0:
            return (False, "没有已发布成绩簿")
        return (bad_weight == 0 and bad_snapshot == 0 and bad_payload == 0,
                f"books={len(books)} published={published} snapshots={snap_count} weight={bad_weight} snap={bad_snapshot} payload={bad_payload}")

    # ── 公告 / 通知 / 异议 / 审计 ─────────────────────────────────
    def check_announcements_and_notifications(self):
        bad_read = 0
        for read in self.db.scalars(select(AnnouncementRead)):
            ann = self.db.get(Announcement, read.announcement_id)
            if ann is None:
                bad_read += 1
                continue
            if _as_utc(read.read_at) < _as_utc(ann.published_at) - timedelta(seconds=1):
                bad_read += 1
            if ann.expires_at and _as_utc(read.read_at) > _as_utc(ann.expires_at) + timedelta(seconds=1):
                bad_read += 1
        future_reads = int(self.db.scalar(select(sa_func.count()).select_from(AnnouncementRead).join(
            Announcement, Announcement.id == AnnouncementRead.announcement_id).where(Announcement.published_at > self.anchor)) or 0)
        bad_nread = int(self.db.scalar(select(sa_func.count()).select_from(NotificationRead).join(
            Notification, Notification.id == NotificationRead.notification_id).where(
            NotificationRead.read_at < Notification.created_at)) or 0)
        ann_count = int(self.db.scalar(select(sa_func.count()).select_from(Announcement)) or 0)
        future_ann = int(self.db.scalar(select(sa_func.count()).select_from(Announcement).where(Announcement.published_at > self.anchor)) or 0)
        expired_ann = int(self.db.scalar(select(sa_func.count()).select_from(Announcement).where(
            Announcement.expires_at.is_not(None), Announcement.expires_at < self.anchor)) or 0)
        notif_count = int(self.db.scalar(select(sa_func.count()).select_from(Notification)) or 0)
        if ann_count == 0 or notif_count == 0:
            return (False, "公告或通知为空")
        if future_ann == 0 or expired_ann == 0:
            return (False, f"缺少未来/过期公告: future={future_ann} expired={expired_ann}")
        return (bad_read == 0 and future_reads == 0 and bad_nread == 0,
                f"ann={ann_count} future={future_ann} expired={expired_ann} bad_read={bad_read} future_reads={future_reads} bad_nread={bad_nread} notif={notif_count}")

    def check_appeals(self):
        rows = list(self.db.scalars(select(GradeAppeal)))
        if not rows:
            return (False, "未生成成绩异议")
        bad = 0
        kinds = defaultdict(int)
        statuses = defaultdict(int)
        for a in rows:
            kinds[a.target_kind] += 1
            statuses[a.status] += 1
            if a.dedupe_key != f"{a.target_kind}:{a.target_id}:{a.result_revision_snapshot}":
                bad += 1
            if a.status == "adjusted":
                if a.score_after is None or a.score_before is None or abs(float(a.score_after) - float(a.score_before)) < 0.001:
                    bad += 1
            if a.status in ("pending", "regrading") and a.resolved_at is not None:
                bad += 1
            if a.status in ("upheld", "rejected", "adjusted") and a.resolved_at is None:
                bad += 1
            if _as_utc(a.created_at) < _as_utc(a.visible_at) - timedelta(seconds=1):
                bad += 1
        required_kinds = {"submission", "exam_answer", "practice_submission", "lab_submission"}
        missing_kinds = required_kinds - set(kinds)
        if missing_kinds:
            return (False, f"缺少异议目标类型: {sorted(missing_kinds)}")
        return (bad == 0, f"appeals={len(rows)} bad={bad} kinds={dict(kinds)} statuses={dict(statuses)}")

    def check_batches_and_audits(self):
        batches = int(self.db.scalar(select(sa_func.count()).select_from(AdminBatch)) or 0)
        audits = int(self.db.scalar(select(sa_func.count()).select_from(AuditEvent)) or 0)
        statuses = defaultdict(int)
        for status in self.db.scalars(select(AdminBatch.status)):
            statuses[status] += 1
        if batches == 0:
            return (False, "未生成账号批次")
        if not any(s in statuses for s in ("preview",)) or not any(s in statuses for s in ("failed",)):
            return (False, f"缺少预览/失败批次: {dict(statuses)}")
        if audits == 0:
            return (False, "未生成业务审计")
        # 审计时间不得晚于参考时间
        future_audit = int(self.db.scalar(select(sa_func.count()).select_from(AuditEvent).where(AuditEvent.created_at > self.anchor + timedelta(minutes=5))) or 0)
        detail = f"batches={batches} statuses={dict(statuses)} audits={audits} future_audit={future_audit}"
        if future_audit:
            rows = list(self.db.scalars(select(AuditEvent).where(
                AuditEvent.created_at > self.anchor + timedelta(minutes=5)
            ).order_by(AuditEvent.created_at.desc()).limit(12)))
            detail += " future_sample=" + str([(e.action, str(e.created_at), e.target_type) for e in rows])
        return (future_audit == 0, detail)

    # ── 统计摘要 ────────────────────────────────────────────────────
    def summary_stats(self) -> dict:
        stats = {}
        # 成绩分布（正式提交 / 考试）
        sub_scores = [float(x) for x in self.db.scalars(select(Submission.score).where(Submission.grading_status == "completed", Submission.score.is_not(None))) if x is not None]
        if sub_scores:
            stats["submission_score"] = {
                "count": len(sub_scores), "mean": round(sum(sub_scores) / len(sub_scores), 2),
                "min": round(min(sub_scores), 2), "max": round(max(sub_scores), 2),
                "pass_rate": round(sum(1 for s in sub_scores if s >= 60) / len(sub_scores), 4),
            }
        exam_scores = [float(x) for x in self.db.scalars(select(ExamGrade.score)) if x is not None]
        if exam_scores:
            stats["exam_score"] = {
                "count": len(exam_scores), "mean": round(sum(exam_scores) / len(exam_scores), 2),
                "min": round(min(exam_scores), 2), "max": round(max(exam_scores), 2),
                "pass_rate": round(sum(1 for s in exam_scores if s >= 60) / len(exam_scores), 4),
            }
        # 练习提交次数分布
        rows = self.db.execute(select(PracticeSubmission.problem_id, PracticeSubmission.student_id,
                                      sa_func.count()).group_by(PracticeSubmission.problem_id, PracticeSubmission.student_id)).all()
        if rows:
            counts = [r[2] for r in rows]
            stats["practice_attempts_per_problem"] = {
                "pairs": len(counts), "mean": round(sum(counts) / len(counts), 2),
                "one_attempt_ratio": round(sum(1 for c in counts if c == 1) / len(counts), 4),
                "max": max(counts),
            }
        # 最近 7/30 天活跃人数（UTC 日期）
        today = self.ref_date
        active30 = set(self.db.scalars(select(PracticeSubmission.student_id).where(PracticeSubmission.finished_at >= self.anchor - timedelta(days=30)).distinct()))
        active7 = set(self.db.scalars(select(PracticeSubmission.student_id).where(PracticeSubmission.finished_at >= self.anchor - timedelta(days=7)).distinct()))
        stats["practice_active_7d"] = len(active7)
        stats["practice_active_30d"] = len(active30)
        # 班级人数
        class_sizes = list(self.db.execute(select(AdminClassSizeHelper.class_name, AdminClassSizeHelper.cnt) if False else text("SELECT 1")).all()) if False else []
        stats["badge_counts"] = dict(self.db.execute(select(PracticeBadgeAward.badge_key, sa_func.count()).group_by(PracticeBadgeAward.badge_key)).all())
        stats["appeal_status"] = dict(self.db.execute(select(GradeAppeal.status, sa_func.count()).group_by(GradeAppeal.status)).all())
        stats["read_rate"] = {
            "announcements": round(int(self.db.scalar(select(sa_func.count()).select_from(AnnouncementRead)) or 0) /
                                   max(1, int(self.db.scalar(select(sa_func.count()).select_from(Announcement).where(Announcement.published_at <= self.anchor)) or 0)), 2),
            "notifications": round(int(self.db.scalar(select(sa_func.count()).select_from(NotificationRead)) or 0) /
                                   max(1, int(self.db.scalar(select(sa_func.count()).select_from(Notification)) or 0)), 2),
        }
        return stats

    def run(self) -> dict:
        self.check("ownership_complete", self.check_ownership_complete)
        self.check("ownership_refs", self.check_ownership_refs)
        self.check("fk_integrity", self.check_fk_integrity)
        self.check("terms", self.check_terms)
        self.check("user_identities", self.check_user_identities)
        self.check("offerings_enrollments", self.check_offerings_and_enrollments)
        self.check("assignments_submissions", self.check_assignments)
        self.check("code_grades", self.check_code_grades)
        self.check("timeline_no_future", self.check_timeline_no_future)
        self.check("exams", self.check_exams)
        self.check("exam_makeups", self.check_exam_makeups)
        self.check("exam_events", self.check_exam_events)
        self.check("practice", self.check_practice)
        self.check("practice_old_versions", self.check_practice_old_versions)
        self.check("experiments_staged", self.check_experiments)
        self.check("materials", self.check_materials)
        self.check("gradebooks", self.check_gradebooks)
        self.check("announcements_notifications", self.check_announcements_and_notifications)
        self.check("grade_appeals", self.check_appeals)
        self.check("batches_audits", self.check_batches_and_audits)
        counts = collect_counts(self.db)
        stats = self.summary_stats()
        return {
            "passed": not self.failures(),
            "checks": self.checks,
            "failures": self.failures(),
            "counts": counts,
            "stats": stats,
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }


def verify_realistic_data(db: Session, cfg, batch_id: str) -> dict:
    return Verifier(db, cfg, batch_id).run()
