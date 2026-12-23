# -*- coding: utf-8 -*-
"""通过正式成绩簿服务生成课程成绩簿、发布快照、人工调整与草稿修改。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func as sa_func, select, update
from sqlalchemy.orm import Session

from app.models import (
    AcademicTerm, Assignment, AuditEvent, CourseOffering, Exam, ExamSubmission,
    Gradebook, GradebookSnapshot, GradebookAdjustment, JudgeQuestion,
    ManualScoreAudit, Submission, User,
)
from app.models.gradebook import GradebookColumn, GradebookEntry
from app.schemas.gradebook import (
    AdjustmentUpdate, ConfigUpdate, EntriesUpdate, EntryUpdate, RevisionAction,
)
from app.services import gradebook_service as grades

from .rng import make_rng

logger = logging.getLogger("dai.seed_realistic.gradebook")

CLOSED_GRADEBOOK_KEYS = ("closed-ai101-24", "closed-st302-24", "closed-ml301-23",
                         "closed-al301-23", "closed-py101-25", "closed-dv203-25",
                         "closed-st201-25")
CURRENT_GRADEBOOK_KEYS = ("cur-ai101-ai25", "cur-ai101-ds25", "cur-ml301-ai25")


def _as_utc(v):
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _assignment_clean(db: Session, assignment: Assignment) -> bool:
    """绑定前检查该作业是否存在未完成/待复核提交（避免不可解决的发布阻塞）。"""
    qids = select(JudgeQuestion.id).where(JudgeQuestion.assignment_id == assignment.id)
    total = int(db.scalar(select(sa_func.count()).select_from(Submission).where(
        Submission.question_id.in_(qids))) or 0)
    if total == 0:
        return False
    bad = int(db.scalar(select(sa_func.count()).select_from(Submission).where(
        Submission.question_id.in_(qids), Submission.grading_status != "completed")) or 0)
    return bad == 0


def _exam_clean(db: Session, exam: Exam) -> bool:
    bad = int(db.scalar(select(sa_func.count()).select_from(ExamSubmission).where(
        ExamSubmission.exam_id == exam.id, ExamSubmission.status != "graded")) or 0)
    return bad == 0


def _manual_score(rng, profile: dict, base: float) -> Decimal:
    ability = profile["ability"]
    score = base * (0.75 + 0.45 * ability) + rng.uniform(-8, 8)
    return Decimal(str(round(max(0.0, min(100.0, score)), 2)))


def _backdate_audits(db: Session, since_id: int, when: datetime) -> None:
    db.flush()
    db.execute(update(AuditEvent).where(AuditEvent.id > since_id).values(created_at=when))


def _setup_offering_gradebook(db: Session, cfg, ctx, people, off: dict, *, term_key: str,
                              warm: bool) -> dict:
    offering = off["offering"]
    teacher = off["teacher"]
    profiles = people["profiles"]
    rng = make_rng(cfg.seed, "gradebook", off["key"])
    anchor = cfg.anchor
    offering_id = offering.id
    # 收集可绑定的作业与考试
    assignments = list(db.scalars(select(Assignment).where(
        Assignment.offering_id == offering_id, Assignment.status == "published",
        Assignment.published_at.is_not(None),
    ).order_by(Assignment.id)).all())
    usable_assignments = []
    for a in assignments:
        due = _as_utc(a.due_at)
        if due is None or due > anchor:
            continue
        if _assignment_clean(db, a):
            usable_assignments.append(a)
    exams = list(db.scalars(select(Exam).where(
        Exam.offering_id == offering_id, Exam.status == "published",
        Exam.makeup_for_id.is_(None),
    ).order_by(Exam.id)).all())
    usable_exams = []
    for exam in exams:
        if exam.start_at is None or _as_utc(exam.end_at) > anchor:
            continue
        if _exam_clean(db, exam):
            usable_exams.append(exam)
    if not usable_assignments and not usable_exams:
        return {"skipped": "no_clean_sources"}
    # 选择最多 3 个作业列与 1 个考试列；闭学期总评优先绑定正考期末考试，
    # 使已关联的补考按成绩簿服务规则自动合并（capped/replace）。
    usable_assignments = usable_assignments[:3]
    midterm = next((e for e in usable_exams if e.exam_kind == "midterm"), None)
    quiz = next((e for e in usable_exams if e.exam_kind == "quiz"), None)
    final_exam = next((e for e in usable_exams if e.exam_kind == "final"), None)
    if term_key == "closed" and final_exam is not None:
        chosen_exam = final_exam
    else:
        chosen_exam = midterm or quiz or (usable_exams[0] if usable_exams else None)
    # 栏目与权重（不同课程有不同比例）
    style = "A" if off["key"] == "closed-ai101-24" else rng.choice(["A", "B", "C", "D"])
    exam_label = ("期末成绩" if chosen_exam is not None and chosen_exam.exam_kind == "final"
                  else ("期中成绩" if chosen_exam is not None and chosen_exam.exam_kind == "midterm"
                        else "阶段考试"))
    exam_category = {
        "key": "exam", "title": exam_label,
        "weight": Decimal("30" if style == "A" else ("20" if style == "D" else ("25" if style == "B" else "40"))),
        "weight_mode": "equal",
        "columns": ([{"key": f"exam-{chosen_exam.id}", "title": chosen_exam.title,
                      "source_kind": "exam", "source_id": chosen_exam.id, "selection": "highest"}]
                    if chosen_exam is not None else []),
    }
    if chosen_exam is not None and style in ("A", "D", "B"):
        regular_weight = Decimal("40" if style == "A" else ("25" if style == "D" else "50"))
        exam_weight = exam_category["weight"]
        lab_weight = Decimal("100") - regular_weight - exam_weight
        exam_category["weight"] = exam_weight
        categories = [
            {"key": "regular", "title": "平时成绩", "weight": regular_weight, "weight_mode": "equal",
             "columns": [{"key": f"assignment-{a.id}", "title": a.title, "source_kind": "assignment",
                          "source_id": a.id, "selection": "highest"} for a in usable_assignments]
                        + [{"key": "participation", "title": "课堂参与", "source_kind": "manual"}]},
            exam_category,
            {"key": "labs", "title": "实验成绩", "weight": lab_weight, "weight_mode": "equal",
             "columns": [{"key": "lab-report", "title": "实验报告", "source_kind": "manual"}]},
        ]
    elif chosen_exam is not None and style == "C":
        regular_weight = Decimal("20")
        exam_weight = Decimal("40")
        categories = [
            {"key": "regular", "title": "阶段测验与作业", "weight": regular_weight, "weight_mode": "equal",
             "columns": [{"key": "participation", "title": "课堂参与", "source_kind": "manual"},
                         {"key": "project", "title": "课程项目", "source_kind": "manual"}]},
            exam_category,
            {"key": "labs", "title": "综合实验", "weight": Decimal("40"), "weight_mode": "equal",
             "columns": [{"key": "lab-report", "title": "实验报告", "source_kind": "manual"}]},
        ]
    else:
        regular_weight = Decimal("60")
        categories = [
            {"key": "regular", "title": "平时成绩", "weight": regular_weight, "weight_mode": "equal",
             "columns": [{"key": f"assignment-{a.id}", "title": a.title, "source_kind": "assignment",
                          "source_id": a.id, "selection": "highest"} for a in usable_assignments]
                        + [{"key": "participation", "title": "课堂参与", "source_kind": "manual"}]},
            {"key": "labs", "title": "实验成绩", "weight": Decimal("100") - regular_weight, "weight_mode": "equal",
             "columns": [{"key": "lab-report", "title": "实验报告", "source_kind": "manual"}]},
        ]
    config = ConfigUpdate.model_validate({"expected_revision": 0, "categories": categories})
    audit_before = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0)
    book = grades.save_config(db, offering_id, teacher, config)
    db.flush()
    roster = [m for m in grades.roster(db, offering_id) if m.role == "student"]
    if not roster:
        return {"skipped": "empty_roster"}
    # 手动成绩（课堂参与/实验报告/课程项目）
    entries: list[EntryUpdate] = []
    manual_keys = []
    for cat in categories:
        for col in cat["columns"]:
            if col["source_kind"] == "manual":
                manual_keys.append(col["key"])
    for student in roster:
        profile = profiles.get(student.username, {"ability": 0.65, "archetype": "steady"})
        flags = tuple(profile.get("flags", ()))
        for mk in manual_keys:
            if mk == "participation":
                if "newcomer" in flags or rng.chance(0.03):
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="exempt",
                                               reason="经批准免修课堂参与分项"))
                elif "low_activity" in flags:
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="missing",
                                               reason="多次课堂签到缺失，按缺交确认"))
                else:
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="scored",
                                               score=_manual_score(rng, profile, 82), reason="课堂参与与提问记录"))
            elif mk == "lab-report":
                if "struggling" in flags or "low_activity" in flags:
                    score = Decimal("0") if "struggling" in flags else _manual_score(rng, profile, 40)
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="scored",
                                               score=score, reason="实验报告已提交但关键分析缺失" if "struggling" in flags else "实验报告不完整"))
                elif "newcomer" in flags:
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="missing",
                                               reason="入班时间较晚，实验报告尚未提交"))
                else:
                    base = 92 if "hands_strong" in flags else 80
                    entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="scored",
                                               score=_manual_score(rng, profile, base), reason="实验报告评分"))
            elif mk == "project":
                entries.append(EntryUpdate(student_id=student.id, column_key=mk, state="scored",
                                           score=_manual_score(rng, profile, 85), reason="课程项目阶段检查评分"))
    book = grades.update_entries(db, offering_id, teacher, EntriesUpdate(
        expected_revision=book.revision, entries=entries))
    db.flush()
    draft = grades.calculate(db, book)
    # 确认缺交（所有 missing_pending → missing）
    followups = {}
    for row in draft["rows"]:
        for ckey, cell in row["cells"].items():
            if cell["state"] == "missing_pending":
                followups[(row["student_id"], ckey)] = EntryUpdate(
                    student_id=row["student_id"], column_key=ckey, state="missing",
                    reason="已截止任务未提交或缺考，按缺交确认（不自动记零）")
    if followups:
        book = grades.update_entries(db, offering_id, teacher, EntriesUpdate(
            expected_revision=book.revision, entries=list(followups.values())))
        db.flush()
        draft = grades.calculate(db, book)
    if draft.get("blockers"):
        draft_time = _as_utc(draft.get("generated_at")) if isinstance(draft.get("generated_at"), datetime) else anchor
        if draft_time is None or draft_time > anchor - timedelta(hours=1):
            draft_time = anchor - timedelta(hours=1)
        _backdate_audits(db, audit_before, draft_time)
        book_obj = grades.book_for(db, offering_id)
        if book_obj is not None:
            book_obj.created_at = anchor - timedelta(days=30)
        return {"created": True, "published": False, "blockers": len(draft["blockers"])}
    # 发布时间：闭学期在归档前，当前学期在最近
    if term_key == "closed":
        term_cal = ctx["calendar"].closed
        publish_time = datetime(term_cal.grading_start.year, term_cal.grading_start.month, term_cal.grading_start.day, 6, 0, tzinfo=timezone.utc) + timedelta(days=rng.randint(0, 8), hours=rng.randint(0, 6))
        if publish_time > anchor:
            publish_time = anchor - timedelta(days=10)
    else:
        publish_time = anchor - timedelta(days=rng.randint(8, 20), hours=rng.randint(0, 5))
    first = grades.publish(db, offering_id, teacher, RevisionAction(
        expected_revision=book.revision, expected_preview_hash=draft["preview_hash"],
        reason="期中阶段成绩发布（含作业、实验与考试分项）" if term_key == "current" else "学期总评成绩发布",
    ))
    db.flush()
    first.created_at = publish_time
    _backdate_audits(db, audit_before, publish_time)
    snapshots = 1
    book = grades.book_for(db, offering_id) or book
    # 当前学期旗舰班：发布后继续调整并生成草稿（不发布）
    if term_key == "current":
        target = next((s for s in roster if s.username in ("demo_average_zhou", "demo_progress_li")), roster[0])
        audit_draft = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0)
        # 调整一位学生总分（草稿变更）
        try:
            grades.adjust(db, offering_id, teacher, AdjustmentUpdate(
                expected_revision=book.revision, student_id=target.id, score=Decimal("88.5"),
                reason="复核课堂参与与项目表现后调整总评（待再次发布）",
            ))
            db.flush()
        except Exception:
            pass
        book_obj = grades.book_for(db, offering_id)
        if book_obj is not None:
            book_obj.updated_at = publish_time + timedelta(days=3)
        # 绑定一个新的作业/任务作为未发布草稿来源
        candidate = None
        for a in list(db.scalars(select(Assignment).where(Assignment.offering_id == offering_id, Assignment.status == "published").order_by(Assignment.id))):
            if a.id in {x.id for x in usable_assignments}:
                continue
            candidate = a
            break
        if candidate is not None:
            try:
                grades.bind_task_column(db, offering_id, teacher.id, source_kind="assignment",
                                        source_id=candidate.id, title=candidate.title, category_key="regular")
                db.flush()
            except Exception:
                pass
        draft_audit_time = min(anchor - timedelta(hours=1), publish_time + timedelta(days=3, hours=2))
        _backdate_audits(db, audit_draft, draft_audit_time)
        return {"created": True, "published": True, "snapshots": snapshots, "draft": True,
                "publish_time": publish_time.isoformat()}
    # 闭学期：部分教学班发布第二版（人工调分后重新发布），部分归档
    if off["key"] in ("closed-ai101-24", "closed-dv203-25", "closed-py101-25") and len(roster) > 2:
        target = next((s for s in roster if s.username == "demo_average_zhou"), roster[min(1, len(roster) - 1)])
        if target.id not in {m.id for m in roster}:
            target = roster[0]
        second_time = publish_time + timedelta(days=4, hours=2)
        if second_time > anchor:
            second_time = anchor - timedelta(days=3)
        try:
            book = grades.book_for(db, offering_id) or book
            audit_adjust = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0)
            grades.adjust(db, offering_id, teacher, AdjustmentUpdate(
                expected_revision=book.revision, student_id=target.id, score=Decimal("91.0"),
                reason="复核后认可等价实现与课堂表现，调整总评成绩",
            ))
            db.flush()
            _backdate_audits(db, audit_adjust, second_time - timedelta(hours=4))
            book = grades.book_for(db, offering_id)
            draft2 = grades.calculate(db, book)
            if not draft2.get("blockers"):
                audit2 = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0)
                second = grades.publish(db, offering_id, teacher, RevisionAction(
                    expected_revision=book.revision, expected_preview_hash=draft2["preview_hash"],
                    reason="复核调整后重新发布正式成绩",
                ))
                db.flush()
                second.created_at = second_time
                _backdate_audits(db, audit2, second_time)
                snapshots += 1
                # 归档（在第二版之后）
                if off["key"] == "closed-ai101-24" and second_time + timedelta(days=1) <= anchor:
                    try:
                        book = grades.book_for(db, offering_id)
                        audit_archive = int(db.scalar(select(sa_func.coalesce(sa_func.max(AuditEvent.id), 0))) or 0)
                        archive = grades.archive(db, offering_id, teacher, RevisionAction(
                            expected_revision=book.revision,
                            expected_preview_hash=draft2["preview_hash"],
                            reason="学期结束，官方成绩版本归档",
                        ))
                        db.flush()
                        archive_time = second_time + timedelta(days=1)
                        archive.created_at = archive_time
                        _backdate_audits(db, audit_archive, archive_time)
                        snapshots += 1
                    except Exception as exc:
                        logger.warning("归档成绩快照失败 %s: %s", off["key"], exc)
        except Exception as exc:
            logger.warning("成绩簿二次发布失败 %s: %s", off["key"], exc)
    return {"created": True, "published": True, "snapshots": snapshots, "publish_time": publish_time.isoformat()}


def create_gradebooks(db: Session, cfg, ctx, people: dict) -> dict:
    """生成成绩簿；闭学期调用服务前临时放开学期写权限，全部完成后恢复 closed。"""
    targets = []
    for key in CLOSED_GRADEBOOK_KEYS:
        if key in ctx["offerings"]:
            targets.append((key, "closed"))
    for key in CURRENT_GRADEBOOK_KEYS:
        if key in ctx["offerings"]:
            targets.append((key, "current"))
    if cfg.scale == "small":
        # small：仅选择当前/关闭学期各若干教学班
        targets = [(k, t) for k, t in targets if k in ctx["offerings"]]
        for key, off in ctx["offerings"].items():
            if off["term_key"] == "current" and off["code"] in ("AI101", "ML301") and key not in {k for k, _ in targets}:
                targets.append((key, "current"))
                if sum(1 for _, t in targets if t == "current") >= 2:
                    break
        targets = targets[:6]
    closed_term = ctx["terms"].get("closed")
    previous_status = closed_term.status if closed_term is not None else None
    results = {}
    if any(t == "closed" for _, t in targets) and closed_term is not None:
        closed_term.status = "active"
        db.flush()
    try:
        for key, term_key in targets:
            off = ctx["offerings"].get(key)
            if off is None:
                continue
            # 每门教学班独立 savepoint，避免单个异常影响整批事务
            try:
                with db.begin_nested():
                    res = _setup_offering_gradebook(db, cfg, ctx, people, off, term_key=term_key, warm=False)
                results[key] = res
            except Exception as exc:
                logger.warning("成绩簿生成失败 %s: %s: %s", key, type(exc).__name__, exc)
                results[key] = {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        if closed_term is not None and previous_status is not None:
            closed_term.status = previous_status
            db.flush()
    # 防御性归一：成绩簿服务内部审计均不得晚于参考锚点（历史 Fixture 事件）
    db.execute(update(AuditEvent).where(AuditEvent.created_at > cfg.anchor).values(
        created_at=cfg.anchor - timedelta(minutes=15)))
    db.flush()
    published = sum(1 for r in results.values() if isinstance(r, dict) and r.get("published"))
    snapshots = int(db.scalar(select(sa_func.count()).select_from(GradebookSnapshot)) or 0)
    books = int(db.scalar(select(sa_func.count()).select_from(Gradebook)) or 0)
    logger.info("成绩簿 %s 本，已发布 %s 本，快照 %s 个", books, published, snapshots)
    ctx["gradebook_results"] = results
    return {"gradebooks": books, "published": published, "snapshots": snapshots, "results": results}
