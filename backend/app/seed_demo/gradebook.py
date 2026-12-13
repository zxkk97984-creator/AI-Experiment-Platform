# -*- coding: utf-8 -*-
"""成绩册场景：自动来源、缺交确认、免修、人工调分与历史发布版本。

只处理旗舰课程的教学班，且完全通过 gradebook_service 的正式校验/发布路径生成，
不直接拼装 snapshot payload。所有整数主键行登记到 demo_seed_marks；快照使用
UUID 主键，由 cleanup 按已登记 gradebook 删除。
"""
from __future__ import annotations

import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Assignment, JudgeQuestion, Submission,
    Exam,
    Gradebook,
    GradebookAdjustment,
    GradebookCategory,
    GradebookColumn,
    GradebookEntry,
    User,
)
from app.schemas.gradebook import (
    AdjustmentUpdate,
    ConfigUpdate,
    EntriesUpdate,
    EntryUpdate,
    RevisionAction,
)
from app.services import gradebook_service as grades

from .constants import FLAGSHIP_COURSE_TITLE, demo_archetype
from .marks import mark
from .rng import make_rng

logger = logging.getLogger("dai.seed_demo.gradebook")


def _manual_score(student: User, column_key: str) -> Decimal:
    rng = make_rng("gradebook_manual", student.username, column_key)
    archetype = demo_archetype(student.username)
    base = {"elite": 88, "average": 76, "struggling": 55, "new": 68}[archetype]
    return Decimal(str(min(100, max(0, base + rng.randint(-6, 7)))))


def _mark_rows(db: Session, offering_id: int) -> None:
    book = db.scalar(select(Gradebook).where(Gradebook.offering_id == offering_id))
    if book is None:
        return
    mark(db, "gradebooks", book.id)
    categories = db.scalars(select(GradebookCategory).where(
        GradebookCategory.gradebook_id == book.id)).all()
    for row in categories:
        mark(db, "gradebook_categories", row.id)
    columns = db.scalars(select(GradebookColumn).where(
        GradebookColumn.gradebook_id == book.id)).all()
    for row in columns:
        mark(db, "gradebook_columns", row.id)
    entries = db.scalars(select(GradebookEntry).where(
        GradebookEntry.column_id.in_([c.id for c in columns]))).all() if columns else []
    for row in entries:
        mark(db, "gradebook_entries", row.id)
    adjustments = db.scalars(select(GradebookAdjustment).where(
        GradebookAdjustment.gradebook_id == book.id)).all()
    for row in adjustments:
        mark(db, "gradebook_adjustments", row.id)


def add_pending_sources(db, offering_id, teacher):
    """Keep incomplete work visible in the next draft, outside official snapshots."""
    from .marks import marked_ids
    for row in db.scalars(select(Assignment).where(
        Assignment.id.in_(marked_ids(db, "assignments")),
        Assignment.offering_id == offering_id, Assignment.status == "published"
    ).order_by(Assignment.id)):
        if grades.bound_column(db, offering_id, "assignment", row.id) is None:
            grades.bind_task_column(db, offering_id, teacher.id, source_kind="assignment",
                                    source_id=row.id, title=row.title, category_key="regular")
    _mark_rows(db, offering_id)


def create_flagship_gradebook(db: Session, users: dict, courses: dict, offerings: dict, exams: dict, *, reference_at) -> dict:
    offering = offerings.get(FLAGSHIP_COURSE_TITLE)
    if offering is None:
        logger.warning("[跳过] 旗舰课程没有授课实例，无法生成成绩册")
        return {}
    existing = db.scalar(select(Gradebook).where(Gradebook.offering_id == offering.id))
    if existing is not None:
        _mark_rows(db, offering.id)
        logger.info("[跳过] 旗舰课程成绩册已存在")
        return {"created": False, "published": False}

    teacher: User = users["teacher_zhang"]
    # 本次阶段成绩仅采用已截止且全部提交评分完成的作业。
    from app.services.time_utils import utc_now
    from sqlalchemy import exists, or_
    unfinished = exists(select(Submission.id).join(
        JudgeQuestion, JudgeQuestion.id == Submission.question_id
    ).where(JudgeQuestion.assignment_id == Assignment.id, or_(
        Submission.score.is_(None), Submission.grading_status != 'completed')))
    assignments = list(db.scalars(select(Assignment).where(
        Assignment.offering_id == offering.id,
        Assignment.status == "published", Assignment.due_at <= min(reference_at, utc_now()), ~unfinished,
    ).order_by(Assignment.id)).all())
    midterm = exams.get("midterm")
    if midterm is None:
        logger.warning("[跳过] 缺少期中考试，无法生成成绩册")
        return {}

    assignment_columns = [
        {"key": f"assignment-{row.id}", "title": row.title, "source_kind": "assignment",
         "source_id": row.id, "selection": "highest"}
        for row in assignments
    ]
    categories = [
        {
            "key": "regular", "title": "平时成绩", "weight": Decimal("40"), "weight_mode": "equal",
            "columns": assignment_columns + [
                {"key": "participation", "title": "课堂参与", "source_kind": "manual"},
            ],
        },
        {
            "key": "midterm", "title": "期中成绩", "weight": Decimal("30"), "weight_mode": "equal",
            "columns": [
                {"key": f"exam-{midterm.id}", "title": midterm.title,
                 "source_kind": "exam", "source_id": midterm.id, "selection": "highest"},
            ],
        },
        {
            "key": "labs", "title": "实验成绩", "weight": Decimal("30"), "weight_mode": "equal",
            "columns": [
                {"key": "lab-report", "title": "实验报告", "source_kind": "manual"},
            ],
        },
    ]
    config = ConfigUpdate.model_validate({"expected_revision": 0, "categories": categories})
    book = grades.save_config(db, offering.id, teacher, config)
    db.flush()

    roster = [member for member in grades.roster(db, offering.id) if member.role == "student"]
    if not roster:
        logger.warning("[跳过] 教学班没有学生")
        return {}

    entries: list[EntryUpdate] = []
    for student in roster:
        if student.username == "demo_student_new":
            entries.append(EntryUpdate(student_id=student.id, column_key="participation",
                                       state="exempt", reason="经课程负责人批准的免修"))
        else:
            entries.append(EntryUpdate(student_id=student.id, column_key="participation",
                                       state="scored", score=_manual_score(student, "participation"),
                                       reason="课堂参与与提问记录"))
        lab_score = _manual_score(student, "lab-report")
        if student.username == "demo_student_struggling":
            # 有效 0 分也是已评分，而不是漏评。
            lab_score = Decimal("0")
        entries.append(EntryUpdate(student_id=student.id, column_key="lab-report",
                                   state="scored", score=lab_score,
                                   reason="实验报告评分"))
    book = grades.update_entries(
        db, offering.id, teacher,
        EntriesUpdate(expected_revision=book.revision, entries=entries),
    )
    db.flush()

    # 仅确认已截止的缺交项，未评分的提交留待教师处理。
    draft = grades.calculate(db, book)
    followups: dict[tuple[int, str], EntryUpdate] = {}
    for row in draft["rows"]:
        for key, cell in row["cells"].items():
            if cell["state"] == "missing_pending":
                sid = row["student_id"]
                followups[sid, key] = EntryUpdate(
                    student_id=sid, column_key=key, state="missing",
                    reason="演示数据：已截止任务，确认未提交部分缺交")
    if followups:
        book = grades.update_entries(
            db, offering.id, teacher,
            EntriesUpdate(expected_revision=book.revision, entries=list(followups.values())),
        )
        db.flush()

    draft = grades.calculate(db, book)
    if draft.get("blockers"):
        logger.warning("[保留草稿] 成绩册仍有 %s 个发布阻塞项", len(draft["blockers"]))
        _mark_rows(db, offering.id)
        return {"created": True, "published": False, "blockers": len(draft["blockers"])}

    first = grades.publish(db, offering.id, teacher, RevisionAction(
        expected_revision=book.revision,
        expected_preview_hash=draft["preview_hash"],
        reason="2026 秋季学期期中阶段成绩发布",
    ))
    db.flush()
    logger.info("[发布] 成绩册首个正式版本 %s", first.id)
    book = grades.book_for(db, offering.id) or book

    # 人工调整后再次发布，验证历史快照独立且调整有原因。
    target = next((student for student in roster if student.username == "demo_student_average"), roster[0])
    book = grades.adjust(db, offering.id, teacher, AdjustmentUpdate(
        expected_revision=book.revision,
        student_id=target.id,
        score=Decimal("92"),
        reason="演示调分：按课堂表现复核总评",
    ))
    db.flush()
    draft2 = grades.calculate(db, book)
    second = None
    if not draft2.get("blockers"):
        second = grades.publish(db, offering.id, teacher, RevisionAction(
            expected_revision=book.revision,
            expected_preview_hash=draft2["preview_hash"],
            reason="人工调分后重新发布正式成绩",
        ))
        db.flush()
        logger.info("[发布] 成绩册第二个正式版本 %s", second.id)

    add_pending_sources(db, offering.id, teacher)
    return {
        "created": True,
        "published": second is not None,
        "students": len(roster),
        "assignment_columns": len(assignment_columns),
        "snapshots": 2 if second is not None else 1,
    }
