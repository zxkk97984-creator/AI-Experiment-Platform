"""教师端作业进度批量汇总与名单下钻（专题 06）。

口径（与既有受众/提交模型一致）：

* 应交名单 ``eligible``：按请求时刻的实时口径——当前有效发布范围的学生
  （``effective_student_ids`` 的同一规则），并集该作业已有提交记录的学生。
  后者避免排除/退班/转班后历史提交被抹掉；发生这种情况时
  ``partial_roster=True`` 并给出 ``outside_roster_submitters``。系统不保存
  截止时点的名单快照，因此 ``roster_recoverable=False``，并在响应中给出
  ``as_of`` 说明这是实时口径，而不是伪造“截止时名单”。
* ``completed``（已交齐）：当前每道题都至少有一条提交（不要求判题通过）；
  ``partial``：已提交部分题目；``not_started``：一题未交。零题作业没有可
  提交内容，不算完成，所有应交学生计入 ``not_started``。
* 去重键是 (学生, 题目) 的最近一次提交（按 Submission.id 最大）；重交多次
  只计一次。公开样例自测（sample-run）不创建 Submission，因此不算提交。
* ``abnormal``：交叉计数，最近一次提交中任意一题 ``status`` 或
  ``grading_status`` 为 ``system_error`` 的学生；它不参与
  ``completed + partial + not_started = eligible`` 的互斥拆分。

查询按本页作业 ID 批量进行：题目、范围关系、成员、最近提交均为集合查询，
查询次数不随作业数量或学生人数线性增长。
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    Assignment,
    AssignmentAudienceClass,
    AssignmentAudienceStudent,
    JudgeQuestion,
    Submission,
    TeachingClassStudent,
    User,
)
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.time_utils import as_utc, utc_now

PROGRESS_GROUPS = ("all", "not_started", "partial", "completed", "abnormal")
ABNORMAL_STATUS = "system_error"


def _question_rows(db: Session, assignment_ids: list[int]) -> dict[int, list[tuple[int, str]]]:
    rows = db.execute(
        select(JudgeQuestion.assignment_id, JudgeQuestion.id, JudgeQuestion.title)
        .where(JudgeQuestion.assignment_id.in_(assignment_ids))
        .order_by(JudgeQuestion.assignment_id, JudgeQuestion.id)
    ).all()
    result: dict[int, list[tuple[int, str]]] = {ident: [] for ident in assignment_ids}
    for assignment_id, question_id, title in rows:
        result.setdefault(assignment_id, []).append((question_id, title))
    return result


def _latest_submission_rows(db: Session, assignment_ids: list[int]) -> dict[int, dict[int, dict[int, dict]]]:
    """assignment_id → student_id → question_id → latest submission facts."""
    pair = (
        select(
            JudgeQuestion.assignment_id.label("assignment_id"),
            Submission.student_id.label("student_id"),
            Submission.question_id.label("question_id"),
            func.max(Submission.id).label("submission_id"),
        )
        .select_from(Submission)
        .join(JudgeQuestion, JudgeQuestion.id == Submission.question_id)
        .where(JudgeQuestion.assignment_id.in_(assignment_ids))
        .group_by(JudgeQuestion.assignment_id, Submission.student_id, Submission.question_id)
        .subquery()
    )
    rows = db.execute(
        select(
            pair.c.assignment_id, pair.c.student_id, pair.c.question_id,
            Submission.id, Submission.status, Submission.grading_status,
            Submission.created_at,
        )
        .join(Submission, Submission.id == pair.c.submission_id)
    ).all()
    result: dict[int, dict[int, dict[int, dict]]] = {ident: {} for ident in assignment_ids}
    for assignment_id, student_id, question_id, submission_id, status, grading_status, created_at in rows:
        result.setdefault(assignment_id, {}).setdefault(student_id, {})[question_id] = {
            "submission_id": submission_id,
            "status": status,
            "grading_status": grading_status,
            "created_at": as_utc(created_at) if created_at is not None else None,
            "abnormal": status == ABNORMAL_STATUS or grading_status == ABNORMAL_STATUS,
        }
    return result


def _audience_maps(db: Session, assignments: list[Assignment]) -> dict[int, dict]:
    """Batch-resolve each assignment's current effective audience (same rules as service)."""
    assignment_ids = [item.id for item in assignments]
    offering_ids = {item.offering_id for item in assignments if item.offering_id is not None}
    offering_status: dict[int, str] = {}
    members_by_offering: dict[int, set[int]] = {}
    if offering_ids:
        for offering_id, status in db.execute(
            select(CourseOffering.id, CourseOffering.status).where(CourseOffering.id.in_(offering_ids))
        ).all():
            offering_status[offering_id] = status
        for offering_id, student_id in db.execute(
            select(OfferingEnrollment.offering_id, OfferingEnrollment.student_id).where(
                OfferingEnrollment.offering_id.in_(offering_ids),
                OfferingEnrollment.status == "active",
            )
        ).all():
            members_by_offering.setdefault(offering_id, set()).add(student_id)

    class_ids_by_assignment: dict[int, list[int]] = {ident: [] for ident in assignment_ids}
    for assignment_id, class_id in db.execute(
        select(AssignmentAudienceClass.assignment_id, AssignmentAudienceClass.teaching_class_id)
        .where(AssignmentAudienceClass.assignment_id.in_(assignment_ids))
    ).all():
        class_ids_by_assignment.setdefault(assignment_id, []).append(class_id)

    include_by_assignment: dict[int, set[int]] = {ident: set() for ident in assignment_ids}
    exclude_by_assignment: dict[int, set[int]] = {ident: set() for ident in assignment_ids}
    for assignment_id, student_id, kind in db.execute(
        select(AssignmentAudienceStudent.assignment_id, AssignmentAudienceStudent.student_id,
               AssignmentAudienceStudent.kind)
        .where(AssignmentAudienceStudent.assignment_id.in_(assignment_ids))
    ).all():
        if kind == "include":
            include_by_assignment.setdefault(assignment_id, set()).add(student_id)
        elif kind == "exclude":
            exclude_by_assignment.setdefault(assignment_id, set()).add(student_id)

    needed_class_ids = {
        class_id
        for item in assignments
        if (item.audience_mode or "all_enrolled") == "selected_classes"
        and item.offering_id is not None
        and offering_status.get(item.offering_id) == "active"
        for class_id in class_ids_by_assignment.get(item.id, [])
    }
    class_members: dict[int, set[int]] = {}
    if needed_class_ids:
        for class_id, student_id in db.execute(
            select(TeachingClassStudent.teaching_class_id, TeachingClassStudent.student_id).where(
                TeachingClassStudent.teaching_class_id.in_(needed_class_ids),
                TeachingClassStudent.status == "active",
            )
        ).all():
            class_members.setdefault(class_id, set()).add(student_id)

    resolved: dict[int, dict] = {}
    for item in assignments:
        mode = item.audience_mode or "all_enrolled"
        class_ids = sorted(set(class_ids_by_assignment.get(item.id, [])))
        include_ids = include_by_assignment.get(item.id, set())
        exclude_ids = exclude_by_assignment.get(item.id, set())
        if item.offering_id is None:
            basis, effective = "unassigned", set()
        elif offering_status.get(item.offering_id) != "active":
            basis, effective = "offering_inactive", set()
        else:
            basis = "live"
            members = members_by_offering.get(item.offering_id, set())
            if mode == "selected_classes":
                base: set[int] = set()
                for class_id in class_ids:
                    base |= class_members.get(class_id, set())
            elif mode == "whitelist_only":
                base = set()
            else:  # all_enrolled and any legacy/unknown value falls back to enrolled
                base = set(members)
            effective = ((base - exclude_ids) | include_ids) & members
        resolved[item.id] = {
            "mode": mode,
            "basis": basis,
            "effective": effective,
            "class_ids": class_ids,
            "include_ids": include_ids,
            "exclude_ids": exclude_ids,
        }
    return resolved


def _student_status(question_ids: list[int], submitted: dict[int, dict]) -> tuple[str, list[int]]:
    if not question_ids:
        return "not_started", []
    missing = [qid for qid in question_ids if qid not in submitted]
    if not submitted or len(missing) == len(question_ids):
        return "not_started", missing
    if not missing:
        return "completed", []
    return "partial", missing


def build_progress_batch(db: Session, assignments: Iterable[Assignment], *,
                         now: datetime | None = None) -> dict[int, dict]:
    """Compute the teacher list ``progress`` summary for a page of assignments."""
    assignments = list(assignments)
    if not assignments:
        return {}
    now = as_utc(now) if now is not None else utc_now()
    assignment_ids = [item.id for item in assignments]
    questions = _question_rows(db, assignment_ids)
    audiences = _audience_maps(db, assignments)
    latest = _latest_submission_rows(db, assignment_ids)
    result: dict[int, dict] = {}
    for item in assignments:
        by_student = latest.get(item.id, {})
        question_ids = [qid for qid, _ in questions.get(item.id, [])]
        # Pass the true question IDs so status reflects distinct current questions.
        counts = {"completed": 0, "partial": 0, "not_started": 0}
        eligible = set(audiences[item.id]["effective"]) | set(by_student)
        abnormal = 0
        for student_id in eligible:
            submitted = by_student.get(student_id, {})
            status, _ = _student_status(question_ids, submitted)
            counts[status] += 1
            if any(entry["abnormal"] for entry in submitted.values()):
                abnormal += 1
        outside = set(by_student) - set(audiences[item.id]["effective"])
        result[item.id] = {
            "eligible": len(eligible),
            "completed": counts["completed"],
            "partial": counts["partial"],
            "not_started": counts["not_started"],
            "abnormal": abnormal,
            "as_of": now,
            "question_count": len(question_ids),
            "roster_basis": audiences[item.id]["basis"],
            "roster_recoverable": False,
            "partial_roster": bool(outside),
            "outside_roster_submitters": len(outside),
            "available": True,
        }
    return result


def assignment_progress_detail(db: Session, assignment: Assignment, *,
                               group: str = "all", query: str | None = None,
                               page: int = 1, page_size: int = 20,
                               now: datetime | None = None) -> dict:
    """Teacher drill-down: student rows with missing questions + last submission."""
    if group not in PROGRESS_GROUPS:
        raise api_error(422, "INVALID_PROGRESS_GROUP", "group 必须是 all/not_started/partial/completed/abnormal")
    now = as_utc(now) if now is not None else utc_now()
    questions = _question_rows(db, [assignment.id]).get(assignment.id, [])
    question_ids = [qid for qid, _ in questions]
    audiences = _audience_maps(db, [assignment])
    audience = audiences[assignment.id]
    effective = audience["effective"]
    by_student = _latest_submission_rows(db, [assignment.id]).get(assignment.id, {})
    submitters = set(by_student)
    eligible = set(effective) | submitters
    users = list(db.scalars(select(User).where(User.id.in_(eligible))).all()) if eligible else []
    question_index = {qid: index for index, (qid, _) in enumerate(questions, 1)}
    question_title = {qid: title for qid, title in questions}

    records: list[dict] = []
    for user in users:
        submitted = by_student.get(user.id, {})
        status, missing = _student_status(question_ids, submitted)
        abnormal_questions = [
            {
                "question_id": qid, "question_index": question_index[qid],
                "title": question_title[qid],
                "submission_id": entry["submission_id"],
                "status": entry["status"], "grading_status": entry["grading_status"],
            }
            for qid, entry in sorted(submitted.items(), key=lambda pair: question_index.get(pair[0], 0))
            if entry["abnormal"]
        ]
        last_at = None
        for entry in submitted.values():
            if entry["created_at"] is not None and (last_at is None or entry["created_at"] > last_at):
                last_at = entry["created_at"]
        records.append({
            "student_id": user.id,
            "username": user.username,
            "real_name": user.real_name,
            "student_no": user.student_no,
            "status": status,
            "submitted_count": len(submitted),
            "question_count": len(questions),
            "missing_questions": [
                {"question_id": qid, "question_index": question_index[qid], "title": question_title[qid]}
                for qid in missing
            ],
            "abnormal": bool(abnormal_questions),
            "abnormal_count": len(abnormal_questions),
            "abnormal_questions": abnormal_questions,
            "last_submission_at": last_at,
            "in_current_roster": user.id in effective,
        })

    # Summary always describes the whole eligible roster, before group/search slicing.
    counts = {"completed": 0, "partial": 0, "not_started": 0}
    abnormal_count = 0
    for record in records:
        counts[record["status"]] += 1
        if record["abnormal"]:
            abnormal_count += 1
    outside = submitters - effective
    summary = {
        "eligible": len(eligible),
        "completed": counts["completed"],
        "partial": counts["partial"],
        "not_started": counts["not_started"],
        "abnormal": abnormal_count,
        "as_of": now,
        "question_count": len(questions),
        "roster_basis": audience["basis"],
        "roster_recoverable": False,
        "partial_roster": bool(outside),
        "outside_roster_submitters": len(outside),
        "available": True,
    }

    def matches_group(record: dict) -> bool:
        if group == "all":
            return True
        if group == "abnormal":
            return record["abnormal"]
        return record["status"] == group

    search = (query or "").strip().casefold()
    filtered: list[dict] = []
    for record in records:
        if not matches_group(record):
            continue
        if search:
            haystack = " ".join(
                str(value or "") for value in (record["real_name"], record["student_no"], record["username"])
            ).casefold()
            if search not in haystack:
                continue
        filtered.append(record)
    filtered.sort(key=lambda row: (
        str(row["student_no"] or ""), str(row["real_name"] or ""),
        str(row["username"] or ""), row["student_id"],
    ))
    total = len(filtered)
    start = max(page - 1, 0) * page_size
    items = filtered[start:start + page_size]
    return {
        "assignment_id": assignment.id,
        "group": group,
        "page": page,
        "page_size": page_size,
        "total": total,
        "as_of": now,
        "question_count": len(questions),
        "zero_questions": not questions,
        "summary": summary,
        "roster_basis": audience["basis"],
        "roster_recoverable": False,
        "partial_roster": bool(outside),
        "outside_roster_submitters": len(outside),
        "items": items,
    }
