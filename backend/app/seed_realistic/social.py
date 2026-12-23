# -*- coding: utf-8 -*-
"""公告与已读、通知、成绩异议、人工调整、账号批次与业务审计。"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func as sa_func, select, update
from sqlalchemy.orm import Session

from app.models import (
    Announcement, AnnouncementRead, Assignment, AuditEvent, CodeGrade,
    CourseOffering, Exam, ExamAnswer, ExamGrade, ExamQuestion, ExamSubmission,
    ExperimentRecord, ExperimentSubmission, GradeAppeal, GradeOverride,
    JudgeQuestion, LabGradeRevision, LabSubmission, ManualScoreAudit,
    Notification, NotificationRead, OfferingEnrollment, PracticeProblem,
    PracticeSubmission, Submission, User, AdminBatch, AdminBatchItem,
    GradebookSnapshot, Gradebook,
)
from app.services import practice_stats_service
from app.services.appeal_service import appeal_dedupe_key

from .content_courses import COURSES
from .content_experiments import (
    APPEAL_REASONS, APPEAL_REPLIES, COURSE_ANNOUNCEMENT_TEMPLATES,
    GLOBAL_ANNOUNCEMENT_TEMPLATES, NOTIFICATION_TEMPLATES,
)
from .dbio import BulkWriter
from .rng import make_rng
from .teaching import COURSE_BY_CODE

logger = logging.getLogger("dai.seed_realistic.social")


def _as_utc(v):
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _utc(d, hour=9, minute=0):
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc)


def _fmt_dt(v: datetime) -> str:
    v = _as_utc(v)
    return v.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M") if v else ""


def _fmt_bj(v: datetime) -> str:
    v = _as_utc(v)
    return (v + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M") if v else ""


# ═══════════════════════════════════════════════════════════════════
# 公告与已读
# ═══════════════════════════════════════════════════════════════════
def create_announcements(db: Session, cfg, ctx, people: dict) -> dict:
    anchor = cfg.anchor
    profiles = people["profiles"]
    writer = BulkWriter(db)
    admin_ops = people["admins"].get("admin_ops") or next(iter(people["admins"].values()))
    admin_academic = people["admins"].get("admin_academic") or admin_ops
    target = int(cfg.profile["announcements_target"])
    cal = ctx["calendar"]
    closed_cal = cal.closed
    current_cal = cal.current
    # 候选教学班（closed/current 已发布课程）
    offerings = [off for key, off in ctx["offerings"].items()
                 if off["term_key"] in ("closed", "current") and off["course_def"]["status"] != "draft"
                 and not off["planned"]]
    rng = make_rng(cfg.seed, "announcements")
    announcements: list[dict] = []
    # 全局公告池（约 20%）
    n_global = max(3, target // 5)
    for i in range(n_global):
        title_t, content_t = GLOBAL_ANNOUNCEMENT_TEMPLATES[i % len(GLOBAL_ANNOUNCEMENT_TEMPLATES)]
        term_tag = "2026 秋季学期" if i % 3 == 0 else ("期末阶段" if i % 3 == 1 else "近期")
        title = f"{title_t}（{term_tag}）" if i >= len(GLOBAL_ANNOUNCEMENT_TEMPLATES) else title_t
        if i == 0:
            pub = _utc(current_cal.start_date, 1) - timedelta(days=3, hours=2)
            expires = _utc(current_cal.end_date, 15)
        elif i == 1:
            pub = _utc(closed_cal.start_date, 2) + timedelta(days=20)
            expires = _utc(closed_cal.start_date, 15) + timedelta(days=45)
        elif i == 2:
            # 近期发布、当前有效
            pub = anchor - timedelta(days=1, hours=rng.randint(1, 8), minutes=rng.randint(0, 50))
            expires = anchor + timedelta(days=30)
        elif i == 3:
            # 已过期
            pub = anchor - timedelta(days=70, hours=3)
            expires = anchor - timedelta(days=25)
        elif i == 4:
            # 未来定时公告
            pub = anchor + timedelta(days=3, hours=4)
            expires = anchor + timedelta(days=25)
        else:
            offset = anchor - timedelta(days=rng.randint(5, 200), hours=rng.randint(1, 10))
            pub = max(offset, _utc(closed_cal.start_date, 0))
            expires = (pub + timedelta(days=rng.randint(14, 60))) if rng.chance(0.6) else None
        announcements.append({
            "title": title, "content": content_t, "priority": rng.choice(["normal", "normal", "important", "urgent"]) if i > 1 else "important",
            "scope": "global", "course_id": None, "offering_id": None,
            "author_id": admin_ops.id if i % 2 == 0 else admin_academic.id,
            "published_at": pub, "expires_at": expires,
            "archived_at": (expires + timedelta(days=5)) if (expires and expires < anchor - timedelta(days=30) and rng.chance(0.3)) else None,
            "created_at": pub - timedelta(hours=rng.randint(1, 6)), "updated_at": pub,
        })
    # 课程/教学班公告
    n_course = target - n_global
    assignments_by_offering: dict[int, list[Assignment]] = {}
    for a in db.scalars(select(Assignment).where(Assignment.offering_id.is_not(None), Assignment.status == "published")):
        assignments_by_offering.setdefault(a.offering_id, []).append(a)
    if offerings:
        for i in range(n_course):
            off = offerings[i % len(offerings)] if i < len(offerings) else rng.choice(offerings)
            course = off["course"]
            course_def = off["course_def"]
            title_t, content_t = COURSE_ANNOUNCEMENT_TEMPLATES[i % len(COURSE_ANNOUNCEMENT_TEMPLATES)]
            term_cal = getattr(cal, off["term_key"])
            off_assignments = assignments_by_offering.get(off["offering_id"]) or []
            assignment = rng.choice(off_assignments) if off_assignments else None
            a_title = assignment.title if assignment else rng.choice(course_def["chapters"])
            due_text = _fmt_bj(assignment.due_at) if assignment else _fmt_bj(anchor + timedelta(days=5))
            chapter = rng.choice(course_def["chapters"])
            content = content_t.format(course=course.title, assignment=a_title, due=due_text, chapter=chapter)
            title = title_t.format(course=course.title, assignment=a_title, chapter=chapter, due=due_text)
            # 同一标题去重扩展
            if len(title) > 120:
                title = title[:119]
            # 时间按学期分布
            if i % 11 == 10:
                # 未来定时（尚未到展示时间）
                pub = anchor + timedelta(days=rng.randint(1, 10), hours=rng.randint(1, 6))
                expires = pub + timedelta(days=rng.randint(10, 30))
            elif off["term_key"] == "closed":
                base = _utc(term_cal.start_date, 1)
                span_days = max(10, (term_cal.end_date - term_cal.start_date).days - 5)
                pub = base + timedelta(days=rng.randint(8, span_days), hours=rng.randint(1, 10), minutes=rng.randint(0, 59))
                if pub > anchor - timedelta(days=30):
                    pub = anchor - timedelta(days=rng.randint(35, 120), hours=rng.randint(1, 8))
                expires = (pub + timedelta(days=rng.randint(20, 50))) if rng.chance(0.65) else None
            else:
                # 当前学期：最近 60 天为主，少量较早
                if i % 7 == 0:
                    pub = anchor - timedelta(days=rng.randint(35, 70), hours=rng.randint(1, 9))
                elif i % 5 == 0:
                    pub = anchor - timedelta(days=rng.randint(0, 1), hours=rng.randint(1, 6), minutes=rng.randint(0, 54))
                else:
                    pub = anchor - timedelta(days=rng.randint(2, 30), hours=rng.randint(0, 10), minutes=rng.randint(0, 59))
                if pub > anchor:
                    pub = anchor - timedelta(hours=rng.randint(1, 12))
                expires = (pub + timedelta(days=rng.randint(12, 40))) if rng.chance(0.55) else None
            if expires and expires < pub:
                expires = pub + timedelta(days=7)
            # 同一作者同标题冲突避免
            scope = "offering" if rng.chance(0.45) and off["term_key"] == "current" else "course"
            title_final = title
            existing_titles = {(a["author_id"], a["title"]) for a in announcements}
            suffix = 2
            while (off["teacher"].id, title_final) in existing_titles:
                title_final = f"{title[:112]}（{suffix}）"
                suffix += 1
            announcements.append({
                "title": title_final, "content": content,
                "priority": rng.choice(["normal", "normal", "important", "urgent"]),
                "scope": scope, "course_id": course.id,
                "offering_id": off["offering_id"] if scope == "offering" else None,
                "author_id": off["teacher"].id, "published_at": pub, "expires_at": expires,
                "archived_at": (expires + timedelta(days=3)) if (expires and expires < anchor - timedelta(days=40) and rng.chance(0.25)) else None,
                "created_at": pub - timedelta(hours=rng.randint(1, 12)), "updated_at": pub,
            })
    # 插入公告
    ann_rows = []
    for a in announcements:
        ann_rows.append(a)
    ann_ids = writer.insert("announcements", ann_rows)
    for row, ann_id in zip(ann_rows, ann_ids):
        row["id"] = ann_id
    # 计算每个教学班/课程学生可见名单
    enrolled_students = list(db.execute(
        select(OfferingEnrollment.offering_id, OfferingEnrollment.student_id)
        .where(OfferingEnrollment.status == "active")
    ).all())
    students_by_offering: dict[int, set[int]] = {}
    for oid, sid in enrolled_students:
        students_by_offering.setdefault(oid, set()).add(sid)
    active_offerings_by_course: dict[int, set[int]] = {}
    for key, off in ctx["offerings"].items():
        if off["term_key"] in ("closed", "current") and off["course"].status == "published" and off["offering"].status == "active":
            active_offerings_by_course.setdefault(off["course_id"], set()).add(off["offering_id"])
    students_by_course: dict[int, set[int]] = {}
    for cid, oids in active_offerings_by_course.items():
        s = set()
        for oid in oids:
            s |= students_by_offering.get(oid, set())
        students_by_course[cid] = s
    all_active_students = [e["user_id"] for e in people["students"] if e["status"] == "active"]
    id_to_profile = {e["user_id"]: profiles[e["username"]] for e in people["students"]}
    user_by_id = {e["user_id"]: e for e in people["students"]}
    read_rows: list[dict] = []
    next_read_id = 1
    # 读取现有 max id（空表）
    for ann in ann_rows:
        pub = _as_utc(ann["published_at"])
        expires = _as_utc(ann["expires_at"]) if ann["expires_at"] else None
        if pub > anchor:
            continue  # 未来公告没有已读
        if ann["scope"] == "global":
            audience = all_active_students
        elif ann["scope"] == "offering":
            audience = list(students_by_offering.get(ann["offering_id"], set()))
        else:
            audience = list(students_by_course.get(ann["course_id"], set()))
        # 阅读窗口
        read_deadline = min(anchor, expires - timedelta(seconds=30)) if expires else anchor
        if read_deadline <= pub:
            continue
        recency_days = max(0.0, (anchor - pub).total_seconds() / 86400)
        is_recent = recency_days < 2.0
        priority = ann["priority"]
        for uid in audience:
            profile = id_to_profile.get(uid)
            if profile is None:
                continue
            flags = profile.get("flags", ())
            if "zero_activity" in flags or "no_course" in flags:
                continue
            base = profile.get("feedback_reading", 0.6)
            if "low_activity" in flags or "low_engagement" in profile["archetype"]:
                base *= 0.35
            if "elite" == profile["archetype"]:
                base = min(0.97, base + 0.08)
            if priority in ("important", "urgent"):
                base += 0.16
            if is_recent:
                base *= 0.55 if recency_days > 0.3 else 0.3
            if "newcomer" in flags and pub < _as_utc(user_by_id[uid]["created_at"]):
                continue
            base = max(0.02, min(0.98, base))
            if rng.random() > base:
                continue
            # 已读时间
            if is_recent:
                delay = timedelta(minutes=rng.randint(5, max(6, int((read_deadline - pub).total_seconds() // 60))))
            else:
                delay = timedelta(hours=rng.randint(1, 72 if priority == "normal" else 24), minutes=rng.randint(0, 59))
            read_at = pub + delay
            if read_at > read_deadline:
                read_at = read_deadline - timedelta(seconds=rng.randint(1, 300))
            if read_at < pub:
                continue
            read_rows.append({"announcement_id": ann["id"], "user_id": uid, "read_at": read_at})
    if read_rows:
        read_ids = writer.insert("announcement_reads", read_rows)
    else:
        read_ids = []
    ctx["bulk_writer"] = writer
    logger.info("公告 %s 条，已读回执 %s 条", len(ann_rows), len(read_ids))
    return {"announcements": len(ann_rows), "announcement_reads": len(read_ids),
            "announcement_rows": ann_rows}


# ═══════════════════════════════════════════════════════════════════
# 成绩异议
# ═══════════════════════════════════════════════════════════════════
def _target_context(db: Session, target_kind: str, target_id: int) -> dict | None:
    if target_kind == "submission":
        sub = db.get(Submission, target_id)
        if sub is None:
            return None
        q = db.get(JudgeQuestion, sub.question_id)
        a = db.get(Assignment, q.assignment_id) if q else None
        cg = db.scalar(select(CodeGrade).where(CodeGrade.submission_id == sub.id))
        if cg is None or cg.mode != "active" or cg.status != "completed" or cg.needs_teacher_review:
            return None
        visible = _as_utc(cg.finished_at or sub.finished_at or sub.created_at)
        offering = db.get(CourseOffering, a.offering_id) if a and a.offering_id else None
        teacher_id = offering.teacher_id if offering else None
        return {
            "student_id": sub.student_id, "code_grade": cg, "visible_at": visible,
            "score_before": cg.final_score_100 if cg.final_score_100 is not None else sub.score,
            "score_max": 100.0, "revision": int(cg.result_revision or 0),
            "route": f"/student/submissions/{sub.id}", "title": q.title if q else "编程作业",
            "teacher_id": teacher_id, "offering_id": offering.id if offering else None,
            "submission_id": sub.id, "answer_id": None, "practice_id": None,
            "exam_id": None, "exam_submission_id": None, "points": None,
        }
    if target_kind == "exam_answer":
        ans = db.get(ExamAnswer, target_id)
        if ans is None:
            return None
        esub = db.get(ExamSubmission, ans.submission_id)
        if esub is None:
            return None
        q = db.get(ExamQuestion, ans.question_id)
        exam = db.get(Exam, q.exam_id) if q else None
        if exam is None or esub.status != "graded":
            return None
        if exam.start_at is None or _as_utc(exam.start_at) > _as_utc(exam.created_at):
            pass
        cg = db.scalar(select(CodeGrade).where(CodeGrade.exam_answer_id == ans.id))
        if cg is None or cg.mode != "active" or cg.status != "completed" or cg.needs_teacher_review:
            return None
        if not exam.show_score_after_grading:
            return None
        visible = _as_utc(cg.finished_at or ans.finished_at or esub.submitted_at or esub.created_at)
        offering = db.get(CourseOffering, exam.offering_id) if exam.offering_id else None
        from app.services.grading_version_service import frozen_points_for_question
        points = frozen_points_for_question(esub, ans.question_id)
        if points is None or points <= 0:
            return None
        return {
            "student_id": esub.student_id, "code_grade": cg, "visible_at": visible,
            "score_before": cg.scaled_score if cg.scaled_score is not None else ans.score,
            "score_max": float(points), "revision": int(cg.result_revision or 0),
            "route": f"/student/exams/{exam.id}", "title": q.prompt[:60] if q else "考试编程题",
            "teacher_id": offering.teacher_id if offering else exam.created_by_id,
            "offering_id": offering.id if offering else None, "submission_id": None,
            "answer_id": ans.id, "practice_id": None, "exam_id": exam.id,
            "exam_submission_id": esub.id, "points": float(points),
        }
    if target_kind == "practice_submission":
        ps = db.get(PracticeSubmission, target_id)
        if ps is None or ps.grading_mode != "ai":
            return None
        cg = db.scalar(select(CodeGrade).where(CodeGrade.practice_submission_id == ps.id))
        if cg is None or cg.mode != "active" or cg.status != "completed" or cg.needs_teacher_review:
            return None
        visible = _as_utc(cg.finished_at or ps.finished_at or ps.created_at)
        problem = db.get(PracticeProblem, ps.problem_id)
        return {
            "student_id": ps.student_id, "code_grade": cg, "visible_at": visible,
            "score_before": cg.final_score_100 if cg.final_score_100 is not None else ps.score,
            "score_max": 100.0, "revision": int(cg.result_revision or 0),
            "route": f"/student/practice/submissions/{ps.id}",
            "title": problem.title if problem else "自主练习", "teacher_id": None,
            "offering_id": None, "submission_id": None, "answer_id": None,
            "practice_id": ps.id, "exam_id": None, "exam_submission_id": None, "points": None,
        }
    if target_kind == "lab_submission":
        state = db.get(LabSubmission, target_id)
        if state is None:
            return None
        sub = db.get(ExperimentSubmission, target_id)
        rec = db.get(ExperimentRecord, sub.record_id) if sub is not None else None
        if rec is None:
            return None
        grade = db.get(LabGradeRevision, state.published_grade_id) if state.published_grade_id else None
        if grade is None:
            return None
        offering = db.get(CourseOffering, rec.offering_id) if rec.offering_id else None
        visible = _as_utc(grade.published_at or sub.submitted_at or sub.created_at)
        return {
            "student_id": rec.student_id, "code_grade": None, "visible_at": visible,
            "score_before": float(grade.total), "score_max": 100.0,
            "revision": int(state.published_grade_id or 0), "route": "/student/experiments",
            "title": "实验提交", "teacher_id": offering.teacher_id if offering else None,
            "offering_id": offering.id if offering else None, "submission_id": None,
            "answer_id": None, "practice_id": None, "exam_id": None,
            "exam_submission_id": None, "points": None, "experiment_submission_id": target_id,
        }
    return None


def create_appeals(db: Session, cfg, ctx, people: dict) -> dict:
    anchor = cfg.anchor
    writer = BulkWriter(db)
    profiles = people["profiles"]
    admins = people["admins"]
    admin_ops = admins.get("admin_ops") or next(iter(admins.values()))
    rng_master = make_rng(cfg.seed, "appeals")
    # 候选 CodeGrade
    sub_cgs = list(db.scalars(select(CodeGrade).join(Submission, Submission.id == CodeGrade.submission_id).where(
        CodeGrade.mode == "active", CodeGrade.status == "completed",
        CodeGrade.needs_teacher_review.is_(False), CodeGrade.final_score_100.is_not(None),
        CodeGrade.finished_at >= anchor - timedelta(days=58),
    ).order_by(CodeGrade.finished_at.desc()).limit(60)))
    exam_cgs = list(db.scalars(select(CodeGrade).join(ExamAnswer, ExamAnswer.id == CodeGrade.exam_answer_id).where(
        CodeGrade.mode == "active", CodeGrade.status == "completed",
        CodeGrade.needs_teacher_review.is_(False), CodeGrade.scaled_score.is_not(None),
        CodeGrade.finished_at >= anchor - timedelta(days=58),
    ).order_by(CodeGrade.finished_at.desc()).limit(50)))
    practice_cgs = list(db.scalars(select(CodeGrade).join(PracticeSubmission, PracticeSubmission.id == CodeGrade.practice_submission_id).where(
        CodeGrade.mode == "active", CodeGrade.status == "completed",
        CodeGrade.needs_teacher_review.is_(False), CodeGrade.final_score_100.is_not(None),
        CodeGrade.finished_at >= anchor - timedelta(days=58),
    ).order_by(CodeGrade.finished_at.desc()).limit(40)))
    lab_states = list(db.scalars(select(LabSubmission).where(LabSubmission.published_grade_id.is_not(None)).limit(20)))
    # 过滤掉已存在异议的目标版本
    existing_keys = set(db.scalars(select(GradeAppeal.dedupe_key)).all())
    # 重点成绩异议型账号：确保有一条已公开评分结果的“复核后调整分数”完整链路
    fang_entry = people["student_by_username"].get("demo_appeal_fang")
    forced_plan: list[tuple[str, object, str]] = []
    if fang_entry is not None:
        fang_id = int(fang_entry["user_id"])
        fang_cgs = list(db.scalars(select(CodeGrade).join(
            Submission, Submission.id == CodeGrade.submission_id
        ).where(
            Submission.student_id == fang_id, CodeGrade.mode == "active",
            CodeGrade.status == "completed", CodeGrade.needs_teacher_review.is_(False),
            CodeGrade.final_score_100.is_not(None),
        ).order_by(CodeGrade.finished_at.desc()).limit(30)))
        for fang_cg in fang_cgs:
            fang_ctx = _target_context(db, "submission", int(fang_cg.submission_id))
            if not fang_ctx or fang_ctx["visible_at"] is None or fang_ctx["visible_at"] > anchor:
                continue
            if float(fang_ctx["score_before"] or 0) >= float(fang_ctx["score_max"]) - 1:
                continue
            forced_plan.append(("submission", fang_cg, "adjusted"))
            break
    plan = list(forced_plan) + (
        [("submission", cg, st) for cg, st in zip(sub_cgs[:14], ["pending", "withdrawn", "upheld", "adjusted", "rejected", "pending", "upheld", "adjusted", "rejected", "withdrawn", "upheld", "pending", "adjusted", "rejected"])]
        + [("exam_answer", cg, st) for cg, st in zip(exam_cgs[:12], ["pending", "withdrawn", "upheld", "rejected", "regrading", "pending", "upheld", "rejected", "withdrawn", "upheld", "pending", "rejected"])]
        + [("practice_submission", cg, st) for cg, st in zip(practice_cgs[:10], ["pending", "adjusted", "withdrawn", "upheld", "rejected", "adjusted", "pending", "rejected", "upheld", "withdrawn"])]
        + [("lab_submission", state, st) for state, st in zip(lab_states[:6], ["pending", "upheld", "rejected", "regrading", "pending", "upheld"])]
    )
    appeal_rows: list[dict] = []
    audit_rows: list[dict] = []
    override_rows: list[dict] = []
    msa_rows: list[dict] = []
    notif_extra = []
    next_appeal_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(GradeAppeal.id), 0))) or 0) + 1
    next_audit_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0) + 1
    next_ov_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(GradeOverride.id), 0))) or 0) + 1
    next_msa_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(ManualScoreAudit.id), 0))) or 0) + 1
    practice_adjusted = False
    used_targets: set[tuple[str, int]] = set()
    idx = 0
    for target_kind, cg_or_state, desired_status in plan:
        if target_kind == "lab_submission":
            target_id = int(cg_or_state.submission_id)
        else:
            cg = cg_or_state
            if target_kind == "submission":
                target_id = int(cg.submission_id)
            elif target_kind == "exam_answer":
                target_id = int(cg.exam_answer_id)
            else:
                target_id = int(cg.practice_submission_id)
        if (target_kind, target_id) in used_targets:
            continue
        tctx = _target_context(db, target_kind, target_id)
        if tctx is None:
            continue
        visible = tctx["visible_at"]
        if visible is None:
            continue
        now = anchor
        window_days = 7
        # 开放状态必须在异议窗口内；历史已处理状态允许更早
        if desired_status in ("pending", "withdrawn", "regrading"):
            if visible < now - timedelta(days=window_days - 0.6):
                continue
        if visible > now:
            continue
        revision = tctx["revision"]
        dedupe = appeal_dedupe_key(target_kind, target_id, revision)
        if dedupe in existing_keys:
            continue
        existing_keys.add(dedupe)
        used_targets.add((target_kind, target_id))
        rng = rng_master.sub(target_kind, target_id, idx)
        idx += 1
        # 创建/处理时间
        max_create = min(now - timedelta(minutes=25), visible + timedelta(days=window_days - 0.2))
        if desired_status in ("pending", "withdrawn", "regrading"):
            latest = now - timedelta(hours=4)
            earliest = max(visible + timedelta(hours=1), now - timedelta(days=min(6.0, window_days - 0.5)))
            if earliest > latest:
                earliest = visible + timedelta(minutes=20)
                latest = max(earliest + timedelta(minutes=20), now - timedelta(minutes=10))
            if earliest >= now:
                continue
            created_at = earliest + timedelta(seconds=rng.randint(0, max(1, int((latest - earliest).total_seconds()))))
        else:
            if max_create <= visible:
                continue
            created_at = visible + timedelta(seconds=rng.randint(600, max(601, int(min(6.0 * 86400, (max_create - visible).total_seconds())))))
            if created_at > now:
                created_at = now - timedelta(hours=2)
        reason = rng.choice(APPEAL_REASONS)
        status = desired_status
        resolved_at = None
        withdrawn_at = None
        handler_comment = None
        score_after = None
        resolved_by_id = None
        cg = tctx["code_grade"]
        score_before = tctx["score_before"]
        # 若历史已处理，需要确保时间链合理
        if status in ("upheld", "rejected", "adjusted", "regrading"):
            if status == "regrading":
                handler_comment = "已发起重新评分，等待评分结果返回后关闭异议。"
                resolved_by_id = tctx["teacher_id"] or admin_ops.id
            else:
                handler_comment = rng.choice(APPEAL_REPLIES)
                resolved_by_id = tctx["teacher_id"] or admin_ops.id
                resolved_at = created_at + timedelta(hours=rng.randint(4, 70))
                if resolved_at > now:
                    resolved_at = now - timedelta(minutes=rng.randint(10, 120))
                    if resolved_at <= created_at:
                        created_at = max(visible + timedelta(minutes=30), resolved_at - timedelta(hours=3))
                if status == "adjusted":
                    if cg is None:
                        status = "upheld"
                    else:
                        delta = rng.choice([4.0, 5.0, 6.0, 8.0])
                        cap = tctx["score_max"]
                        new_score = round(min(cap, float(score_before or 0) + delta), 4)
                        if new_score <= float(score_before or 0):
                            status = "upheld"
                        else:
                            score_after = new_score
                            original_snapshot = {
                                "final_score_100": cg.final_score_100,
                                "scaled_score": cg.scaled_score,
                                "functional_score": cg.functional_score,
                                "robustness_score": cg.robustness_score,
                                "algorithm_score": cg.algorithm_score,
                                "quality_score": cg.quality_score,
                                "result_revision": cg.result_revision,
                            }
                            replacement = dict(original_snapshot)
                            replacement["final_score_100"] = new_score
                            replacement["scaled_score"] = new_score
                            replacement["result_revision"] = int(cg.result_revision or 0) + 1
                            replacement["requested_scores"] = {"final_score_100": new_score}
                            cg.final_score_100 = new_score
                            cg.scaled_score = new_score
                            cg.result_revision = int(cg.result_revision or 0) + 1
                            if target_kind == "submission":
                                sub = db.get(Submission, target_id)
                                if sub is not None:
                                    sub.score = new_score
                                    sub.result_revision = int(sub.result_revision or 0) + 1
                                    details = dict(sub.result_details or {})
                                    history = list(details.get("manual_review_history") or [])
                                    history.append({"action": "appeal_adjusted", "score_before": score_before,
                                                    "score_after": new_score, "reason": handler_comment,
                                                    "actor_id": resolved_by_id})
                                    details["manual_review_history"] = history
                                    sub.result_details = details
                                msa_rows.append({
                                    "id": next_msa_id + len(msa_rows), "target_kind": "submission",
                                    "target_id": target_id, "score": new_score,
                                    "reason": "成绩异议复核：认可等价实现，补回对应测试组分值",
                                    "actor_id": resolved_by_id, "actor_role": "teacher",
                                    "result_revision": int(cg.result_revision or 0),
                                    "previous_score": score_before, "source": "manual_score",
                                    "created_at": resolved_at, "updated_at": resolved_at,
                                })
                            elif target_kind == "practice_submission":
                                ps = db.get(PracticeSubmission, target_id)
                                if ps is not None:
                                    ps.score = new_score
                                    ps.result_revision = int(ps.result_revision or 0) + 1
                                    details = dict(ps.result_details or {})
                                    details["manual_review_history"] = [{
                                        "action": "appeal_adjusted", "score_before": score_before,
                                        "score_after": new_score, "reason": handler_comment,
                                    }]
                                    ps.result_details = details
                                practice_adjusted = True
                            override_rows.append({
                                "id": next_ov_id + len(override_rows), "code_grade_id": cg.id,
                                "original_snapshot": original_snapshot, "replacement_snapshot": replacement,
                                "reason": "成绩异议复核：学生提交等价写法，原评分标准未覆盖，经复核调整分数",
                                "reviewer_id": resolved_by_id,
                                "created_at": resolved_at, "updated_at": resolved_at,
                            })
                            if target_kind == "submission" and tctx["answer_id"] is None:
                                pass
        if status == "withdrawn":
            withdrawn_at = created_at + timedelta(hours=rng.randint(1, 36))
            if withdrawn_at > now:
                withdrawn_at = now - timedelta(minutes=5)
                if withdrawn_at <= created_at:
                    created_at = max(visible + timedelta(minutes=15), withdrawn_at - timedelta(minutes=30))
            # 撤回不释放？释放 dedupe：删除 dedupe 记录以允许重新申请（保持唯一）
            # 当前实现保留 withdrawn 记录，dedupe_key 唯一
        appeal_id = next_appeal_id + len(appeal_rows)
        row = {
            "id": appeal_id, "target_kind": target_kind, "target_id": target_id,
            "student_id": tctx["student_id"], "code_grade_id": cg.id if cg is not None else None,
            "result_revision_snapshot": revision, "score_before": score_before,
            "score_after": score_after, "score_max": tctx["score_max"],
            "regrade_run_id": None, "reason": reason,
            "student_reply": (rng.choice(["已在补充说明中提供等价实现的说明，请老师复核。", "谢谢老师，我重新检查了代码和边界条件。"]) if rng.chance(0.3) else None),
            "status": status, "handler_comment": handler_comment,
            "resolved_by_id": resolved_by_id, "route": tctx["route"],
            "visible_at": visible, "resolved_at": resolved_at, "withdrawn_at": withdrawn_at,
            "dedupe_key": dedupe, "created_at": created_at, "updated_at": resolved_at or withdrawn_at or created_at,
        }
        appeal_rows.append(row)
        audit_rows.append({
            "id": next_audit_id + len(audit_rows), "actor_id": tctx["student_id"],
            "action": "appeal.created", "target_type": "grade_appeal", "target_id": str(appeal_id),
            "batch_id": None, "request_id": f"req-appeal-{appeal_id}",
            "reason": f"学生申请成绩异议（{target_kind}#{target_id}）",
            "changes": {"target_kind": target_kind, "target_id": target_id, "result_revision": revision,
                        "score_before": score_before},
            "created_at": created_at,
        })
        if status in ("upheld", "adjusted", "rejected") and resolved_at is not None:
            notif_extra.append({
                "recipient_id": tctx["student_id"], "type": "appeal_replied",
                "title": "成绩异议已处理",
                "content": f"你对“{tctx['title']}”的成绩异议已处理：{handler_comment[:80]}",
                "entity_kind": "grade_appeal", "entity_id": appeal_id,
                "route": "/student/appeals", "priority": "important",
                "dedupe_key": f"realistic:appeal:{appeal_id}:resolved",
                "visible": True, "created_at": resolved_at, "updated_at": resolved_at,
            })
    if appeal_rows:
        writer.insert("grade_appeals", appeal_rows)
    if audit_rows:
        writer.insert("audit_events", audit_rows)
    if override_rows:
        writer.insert("grade_overrides", override_rows)
    if msa_rows:
        writer.insert("manual_score_audits", msa_rows)
    ctx["bulk_writer"] = writer
    ctx["appeal_notifications"] = notif_extra
    if practice_adjusted:
        db.flush()
        practice_stats_service.recompute_all(db, commit=False, today=cfg.reference_date)
        db.flush()
    logger.info("成绩异议 %s 条（覆盖目标类型：%s）", len(appeal_rows),
                sorted({r["target_kind"] for r in appeal_rows}))
    return {"appeals": len(appeal_rows), "by_kind": {k: sum(1 for r in appeal_rows if r["target_kind"] == k) for k in ("submission", "exam_answer", "practice_submission", "lab_submission")}}


# ═══════════════════════════════════════════════════════════════════
# 通知与已读
# ═══════════════════════════════════════════════════════════════════
def create_notifications(db: Session, cfg, ctx, people: dict) -> dict:
    """按正式通知服务的派生规则物化通知与已读回执。

    通知由平台自身的 sync_user_notifications 生成（作业发布、成绩/复核、
    异议进度、教师工作项与公告），再按用户画像生成已读/未读混合回执；
    这样真实 API 打开通知中心时不会再懒插入未登记行，演示状态也保持一致。
    """
    anchor = cfg.anchor
    rng_master = make_rng(cfg.seed, "notifications")
    profiles = people["profiles"]
    writer = BulkWriter(db)
    from app.services.notification_service import sync_user_notifications

    db.flush()
    users = list(db.scalars(select(User).order_by(User.id)))
    sync_errors = 0
    for user in users:
        try:
            with db.begin_nested():
                sync_user_notifications(db, user, now=anchor, commit=False)
        except Exception as exc:  # 单个账号派生失败不阻断整批
            sync_errors += 1
            logger.warning("通知物化失败 user=%s: %s: %s", user.id, type(exc).__name__, exc)
    db.flush()

    # 来源时间映射：让通知时间与对应业务事件一致且不晚于参考锚点
    assign_pub = dict(db.execute(select(Assignment.id, Assignment.published_at)).all())
    appeals_by_id = {a.id: a for a in db.scalars(select(GradeAppeal))}
    grades_by_id = {g.id: g for g in db.scalars(select(CodeGrade))}
    ann_by_id = {a.id: a for a in db.scalars(select(Announcement))}
    notif_rows = list(db.scalars(select(Notification).order_by(Notification.id)))

    def _base_time(row: Notification) -> datetime:
        key = row.dedupe_key or ""
        parts = key.split(":")
        try:
            if key.startswith("assignment:") and len(parts) >= 2:
                base = _as_utc(assign_pub.get(int(parts[1])))
                if base is not None:
                    jitter = int(hashlib.md5(f"{key}:{row.recipient_id}".encode()).hexdigest()[:2], 16)
                    return min(anchor - timedelta(minutes=15), base + timedelta(minutes=jitter + 1))
            if key.startswith("appeal:") and len(parts) >= 3:
                appeal = appeals_by_id.get(int(parts[1]))
                if appeal is not None:
                    base = _as_utc(appeal.resolved_at if parts[2] == "resolved" and appeal.resolved_at else appeal.created_at)
                    if base is not None:
                        return min(anchor - timedelta(minutes=15), base)
            if key.startswith("grade:") and len(parts) >= 2:
                cg = grades_by_id.get(int(parts[1]))
                if cg is not None:
                    base = _as_utc(cg.finished_at or cg.started_at or cg.created_at)
                    if base is not None:
                        return min(anchor - timedelta(minutes=15), base)
            if key.startswith("announcement:") and len(parts) >= 2:
                ann = ann_by_id.get(int(parts[1]))
                if ann is not None and ann.published_at is not None:
                    return min(anchor - timedelta(minutes=15), _as_utc(ann.published_at))
        except Exception:
            pass
        h = int(hashlib.md5(f"{key}:{row.id}".encode()).hexdigest()[:8], 16)
        return anchor - timedelta(days=1 + (h % 24), hours=(h >> 8) % 12, minutes=(h >> 16) % 60)

    for row in notif_rows:
        created = _base_time(row)
        if created > anchor:
            created = anchor - timedelta(minutes=15)
        row.created_at = created
        row.updated_at = created
    db.flush()

    user_by_id = {u.id: u for u in users}
    read_rows: list[dict] = []
    for row in notif_rows:
        user = user_by_id.get(row.recipient_id)
        if user is None:
            continue
        profile = profiles.get(user.username)
        if profile is None:
            base = 0.68
            flags: tuple = ()
            if user.role != "student":
                base = 0.72
        else:
            base = profile.get("feedback_reading", 0.6)
            flags = tuple(profile.get("flags", ()))
        if "low_activity" in flags:
            base *= 0.3
        if "zero_activity" in flags or "no_course" in flags:
            continue
        if row.priority in ("important", "urgent"):
            base += 0.12
        age_days = max(0.0, (anchor - _as_utc(row.created_at)).total_seconds() / 86400)
        if age_days < 1.0:
            base *= 0.5
        roll = rng_master.sub("notif-read", row.recipient_id, row.id).random()
        if roll > max(0.03, min(0.98, base)):
            continue
        delay = timedelta(minutes=rng_master.sub("notif-read-delay", row.id).randint(3, 1440))
        read_at = _as_utc(row.created_at) + delay
        if read_at > anchor - timedelta(minutes=5):
            read_at = anchor - timedelta(minutes=5)
        if read_at < _as_utc(row.created_at):
            continue
        read_rows.append({"notification_id": row.id, "user_id": row.recipient_id, "read_at": read_at})
    read_ids = writer.insert("notification_reads", read_rows) if read_rows else []
    ctx["bulk_writer"] = writer
    logger.info("通知 %s 条，通知已读 %s 条（物化失败账号 %s）", len(notif_rows), len(read_ids), sync_errors)
    return {"notifications": len(notif_rows), "notification_reads": len(read_ids)}


# ═══════════════════════════════════════════════════════════════════
# 账号批次与业务审计
# ═══════════════════════════════════════════════════════════════════
def create_batches_and_audits(db: Session, cfg, ctx, people: dict) -> dict:
    anchor = cfg.anchor
    writer = BulkWriter(db)
    admins = people["admins"]
    admin_ops = admins.get("admin_ops") or next(iter(admins.values()))
    admin_academic = admins.get("admin_academic") or admin_ops
    rng_master = make_rng(cfg.seed, "batches-audits")
    students = people["students"]
    # ── 账号批次 ─────────────────────────────────────────────────────
    batches = []
    items = []
    def add_batch(*, actor_id, kind, status, scope, summary, reason, created_at, finished_at,
                  expires_at, error_code=None, attempts=0, batch_items=None, when_historical=None):
        bid = str(uuid.UUID(int=int(hashlib.md5(f"rs-batch:{kind}:{len(batches)}:{created_at.isoformat()}".encode()).hexdigest()[:32], 16)))
        digest = hashlib.sha256(json.dumps({"scope": scope, "summary": summary, "n": len(batch_items or [])}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        batches.append({
            "id": bid, "actor_id": actor_id, "kind": kind, "status": status,
            "scope": scope, "summary": summary, "preview_digest": digest,
            "policy_version": 1, "password_ciphertext": None, "reason": reason,
            "expires_at": expires_at, "finished_at": finished_at, "lease_token": None,
            "lease_until": None, "attempts": attempts, "error_code": error_code,
            "created_at": created_at, "updated_at": finished_at or created_at,
        })
        for idx, item in enumerate(batch_items or []):
            items.append({
                "batch_id": bid, "row_number": idx + 1, "data": item.get("data", {}),
                "result": item.get("result", {}), "user_id": item.get("user_id"),
                "expected_version": item.get("expected_version"),
                "status": item.get("status", "succeeded"),
                "prepared_hash": hashlib.sha256(f"{bid}:{idx + 1}:{json.dumps(item.get('data', {}), sort_keys=True, ensure_ascii=False)}".encode()).hexdigest(),
            })
        return bid

    # 成功批次：2026 级新生导入（引用真实存在的学生账号，不存明文密码）
    new_students = sorted([e for e in students if e["entry_year"] == 2026 and e["status"] == "active" and not e["is_key"]],
                          key=lambda e: e["username"])
    chunk_size = 6
    success_batches = 0
    cursor = 0
    while cursor + 2 <= len(new_students) and success_batches < 4:
        group = new_students[cursor:cursor + chunk_size]
        cursor += chunk_size
        created_at = min(_as_utc(e["created_at"]) for e in group) - timedelta(hours=1)
        finished_at = created_at + timedelta(minutes=4)
        expires_at = created_at + timedelta(days=1)
        classes = {e["class_code"] for e in group}
        batch_items = [{
            "data": {"username": e["username"], "real_name": e["real_name"], "student_no": e["student_no"],
                     "class_code": e["class_code"], "role": "student"},
            "result": {"created": True, "user_id": e["user_id"]},
            "user_id": e["user_id"], "status": "succeeded",
        } for e in group]
        add_batch(actor_id=admin_academic.id, kind="student_import", status="succeeded",
                  scope={"term_code": ctx["terms"]["current"].code if "current" in ctx["terms"] else None,
                         "class_codes": sorted(classes), "source": "学籍名单导入（合成）"},
                  summary={"total": len(group), "created": len(group), "failed": 0, "skipped": 0},
                  reason="2026 级新生账号批量导入与分班", created_at=created_at,
                  finished_at=finished_at, expires_at=expires_at, attempts=1, batch_items=batch_items)
        success_batches += 1
    # 教师创建的教学班名单导入批次
    off = ctx["offerings"].get("cur-ai101-ai25")
    if off is not None:
        group = off["roster"][1:5]
        created_at = anchor - timedelta(days=45, hours=2)
        batch_items = [{
            "data": {"student_no": m["entry"]["student_no"], "real_name": m["entry"]["real_name"],
                     "offering_code": off["offering"].code},
            "result": {"added": True, "enrollment": "active"},
            "user_id": m["user_id"], "status": "succeeded",
        } for m in group]
        add_batch(actor_id=off["teacher"].id, kind="offering_roster_import", status="succeeded",
                  scope={"offering_id": off["offering_id"], "offering_code": off["offering"].code},
                  summary={"total": len(group), "added": len(group), "duplicated": 0, "invalid": 0},
                  reason="教学班名单补充导入", created_at=created_at,
                  finished_at=created_at + timedelta(minutes=3), expires_at=created_at + timedelta(days=1),
                  attempts=1, batch_items=batch_items)
    # 预览批次（尚未确认）
    preview_students = new_students[cursor:cursor + 4] or new_students[:3]
    batch_items = [{
        "data": {"username": e["username"], "real_name": e["real_name"], "student_no": e["student_no"],
                 "class_code": e["class_code"], "role": "student"},
        "result": {"preview": "ok"}, "user_id": None, "status": "preview_ok",
    } for e in preview_students]
    # 追加一行重复账号预览
    if preview_students:
        batch_items.append({
            "data": {"username": preview_students[0]["username"], "real_name": preview_students[0]["real_name"],
                     "student_no": preview_students[0]["student_no"], "class_code": preview_students[0]["class_code"],
                     "role": "student"},
            "result": {"preview": "duplicate_account"}, "user_id": None, "status": "duplicate",
        })
    add_batch(actor_id=admin_academic.id, kind="student_import", status="preview",
              scope={"class_codes": sorted({e["class_code"] for e in preview_students}), "source": "学籍名单导入预览"},
              summary={"total": len(batch_items), "creatable": len(preview_students), "duplicated": 1, "invalid": 0},
              reason="待确认的新生账号导入预览", created_at=anchor - timedelta(hours=5),
              finished_at=None, expires_at=anchor + timedelta(days=1), attempts=0, batch_items=batch_items)
    # 失败批次（无效字段，不产生任何账号）
    add_batch(actor_id=admin_ops.id, kind="student_import", status="failed",
              scope={"source": "历史失败批次（合成）"},
              summary={"total": 3, "created": 0, "failed": 3, "invalid": 3},
              reason="导入模板字段缺失（real_name 为空）", created_at=anchor - timedelta(days=65, hours=4),
              finished_at=anchor - timedelta(days=65, hours=3, minutes=50),
              expires_at=anchor - timedelta(days=64), error_code="INVALID_ROWS", attempts=1,
              batch_items=[
                  {"data": {"username": "tmp_bad_01", "real_name": "", "student_no": "2026999901"}, "result": {"error": "real_name 不能为空"}, "status": "invalid"},
                  {"data": {"username": "tmp_bad_02", "real_name": "测试姓名", "student_no": "2026"}, "result": {"error": "student_no 格式不合法"}, "status": "invalid"},
                  {"data": {"username": "tmp_bad_03", "real_name": "测试姓名", "student_no": "2026999903", "class_code": "NOT-EXIST"}, "result": {"error": "行政班不存在"}, "status": "invalid"},
              ])
    # 已过期预览批次
    add_batch(actor_id=admin_ops.id, kind="teacher_import", status="expired",
              scope={"source": "教师账号批量创建预览"},
              summary={"total": 2, "creatable": 2, "duplicated": 0, "invalid": 0},
              reason="预览超过有效期未确认", created_at=anchor - timedelta(days=9, hours=3),
              finished_at=None, expires_at=anchor - timedelta(days=8), attempts=0,
              batch_items=[
                  {"data": {"username": "new_teacher_01", "real_name": "待入职教师甲", "role": "teacher"}, "status": "preview_ok"},
                  {"data": {"username": "new_teacher_02", "real_name": "待入职教师乙", "role": "teacher"}, "status": "preview_ok"},
              ])
    # 停用账号状态变更批次（引用真实停用账号）
    disabled = [e for e in students if e["status"] == "disabled"][:2]
    if disabled:
        created_at = anchor - timedelta(days=22, hours=5)
        add_batch(actor_id=admin_ops.id, kind="account_status_update", status="succeeded",
                  scope={"source": "账号状态批量调整"},
                  summary={"total": len(disabled), "updated": len(disabled), "failed": 0},
                  reason="学籍状态变更：账号停用（保留历史学习记录）", created_at=created_at,
                  finished_at=created_at + timedelta(minutes=2), expires_at=created_at + timedelta(days=1),
                  attempts=1, batch_items=[
                      {"data": {"student_no": e["student_no"], "status": "disabled", "reason": "学籍状态变更"},
                       "result": {"status": "disabled", "session_version": 2}, "user_id": e["user_id"], "status": "succeeded"}
                      for e in disabled
                  ])
    batch_ids = writer.insert("admin_batches", batches)
    item_ids = writer.insert("admin_batch_items", items) if items else []

    # ── 业务审计事件 ────────────────────────────────────────────────
    audit: list[dict] = []
    next_audit_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0) + 1
    def add_audit(actor_id, action, target_type, target_id, when, *, reason=None, changes=None,
                  batch_id=None, request_id=None):
        audit.append({
            "id": next_audit_id + len(audit), "actor_id": actor_id, "action": action,
            "target_type": target_type, "target_id": str(target_id),
            "batch_id": batch_id, "request_id": request_id or f"req-{len(audit):05d}",
            "reason": reason, "changes": changes or {},
            "created_at": min(_as_utc(when), anchor - timedelta(minutes=10)),
        })
    # 专业创建
    for idx, (code, major) in enumerate(ctx["majors"].items()):
        add_audit(admin_academic.id, "major.create", "major", major.id,
                  anchor - timedelta(days=520 - idx * 5), reason="专业设置初始化",
                  changes={"code": code, "name": major.name})
    # 行政班创建
    for idx, cls in enumerate(people["classes"]):
        if cls["status"] == "archived":
            when = anchor - timedelta(days=500)
        else:
            when = _utc(_utc_date(cls["entry_year"], 8, 25), 2) + timedelta(hours=idx % 9)
        add_audit(admin_academic.id, "administrative_class.create", "administrative_class",
                  cls["admin_class_id"], when, reason="行政班创建与新生分班",
                  changes={"code": cls["code"], "name": cls["name"], "entry_year": cls["entry_year"], "size": cls["size"]})
    # 学期更新
    for idx, (tkey, term) in enumerate(ctx["terms"].items()):
        when = _utc_date(term.start_date.year, term.start_date.month, term.start_date.day) - timedelta(days=20)
        add_audit(admin_academic.id, "term.update", "academic_term", term.id, _utc(when, 2),
                  reason="学期起止日期与状态维护",
                  changes={"code": term.code, "status": term.status})
    # 教学班/授课安排创建（抽样）
    offering_items = list(ctx["offerings"].items())
    for idx, (key, off) in enumerate(offering_items):
        if idx % 2 == 0:
            term_cal = getattr(ctx["calendar"], off["term_key"])
            when = _utc(term_cal.start_date, 1) - timedelta(days=28 + (idx % 7), hours=idx % 8)
            if when > anchor:
                when = anchor - timedelta(days=30)
            add_audit(admin_academic.id, "offering.create", "course_offering", off["offering_id"], when,
                      reason="授课安排与教学班设置",
                      changes={"course": off["course"].title, "offering_code": off["offering"].code,
                               "teacher_id": off["teacher"].id, "classes": off["classes"]})
        if idx % 3 == 0 and off["roster"]:
            term_cal = getattr(ctx["calendar"], off["term_key"])
            when = _utc(term_cal.enrollment_start, 2) + timedelta(days=idx % 4, hours=idx % 6)
            if when > anchor:
                when = anchor - timedelta(days=25)
            add_audit(off["teacher"].id if idx % 2 else admin_academic.id, "offering.students.add",
                      "course_offering", off["offering_id"], when, reason="教学班名单批量加入",
                      changes={"count": len(off["roster"]), "origin": "class"})
    # 转班审计（重点学生）
    transfer = people["student_by_username"].get("demo_transfer_ma")
    if transfer is not None:
        when = anchor - timedelta(days=24, hours=2)
        add_audit(admin_academic.id, "administrative_class.transfer", "user", transfer["user_id"], when,
                  reason="学生申请转专业方向，行政班调整",
                  changes={"student_no": transfer["student_no"], "from_major": "CS", "to_major": transfer["major"]})
        add_audit(admin_academic.id, "offering.student.remove", "user", transfer["user_id"],
                  anchor - timedelta(days=19, hours=6), reason="转班后从原教学班移出，保留历史学习记录",
                  changes={"offering_key": "cur-dv203-se25"})
    # 用户创建/更新（抽样）
    for idx, entry in enumerate(students[:60]):
        if idx % 3 != 0:
            continue
        when = _as_utc(entry["created_at"]) + timedelta(minutes=2)
        add_audit(admin_academic.id, "user.create", "user", entry["user_id"], when,
                  reason="账号创建（批量导入 / 教务维护）",
                  changes={"username": entry["username"], "role": "student", "entry_year": entry["entry_year"]})
    for entry in disabled:
        add_audit(admin_ops.id, "user.update", "user", entry["user_id"], anchor - timedelta(days=22, hours=5),
                  reason="学籍状态变更：停用账号",
                  changes={"username": entry["username"], "status": {"before": "active", "after": "disabled"}})
    # 补录 password.change（只记录事件，不存密码）
    for idx, entry in enumerate(students[:40]):
        if not entry["password_changed_at"]:
            continue
        if idx % 5 != 0:
            continue
        add_audit(entry["user_id"], "password.change", "user", entry["user_id"],
                  _as_utc(entry["password_changed_at"]),
                  reason="首次登录修改初始密码", changes={"password_changed": True})
    if audit:
        writer.insert("audit_events", audit)
    # 防御性归一：任何合成业务审计时间不得晚于参考锚点
    db.execute(update(AuditEvent).where(AuditEvent.created_at > anchor).values(
        created_at=anchor - timedelta(minutes=5)))
    db.flush()
    ctx["bulk_writer"] = writer
    logger.info("账号批次 %s 个（条目 %s），业务审计 %s 条", len(batches), len(items), len(audit))
    return {"admin_batches": len(batches), "admin_batch_items": len(items), "audit_events": len(audit)}


def _utc_date(year, month, day):
    return date(year, month, day)
