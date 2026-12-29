"""Exam save anomaly recording and assurance views (plan 06.2).

Failures are recorded through an isolated, bounded write path so a business
rollback cannot swallow the anomaly and monitoring failure cannot block answer
saves.  Assurance views aggregate per-exam counts without exposing answer
content; only locating identifiers and error codes are stored.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import (
    CodeGrade, Course, Exam, ExamAnswer, ExamSubmission, OpsExamSaveCounter,
    OpsExamSaveEvent, User,
)
from app.models.teaching import CourseOffering
from app.services.exam_roster_service import exam_roster_summaries
from app.services.instance_identity import get_instance_identity
from app.services.time_utils import as_utc, utc_now

logger = logging.getLogger("dai.exam_assurance")

_EXPECTED_RULE_CODES = {"EXAM_EXPIRED", "EXAM_NOT_STARTED", "MAINTENANCE_IN_PROGRESS"}
_MAX_DETAIL_LEN = 600


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return as_utc(value).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.isoformat() if normalized else None


def _bounded_detail(detail: dict | None) -> dict:
    safe: dict = {}
    for key, value in (detail or {}).items():
        if key in ("code", "password", "token", "secret", "answer", "text_answers",
                   "selected_options", "code_answer"):
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe[str(key)] = (str(value)[:_MAX_DETAIL_LEN] if isinstance(value, str) else value)
        elif isinstance(value, list) and len(value) <= 10:
            safe[str(key)] = [str(v)[:_MAX_DETAIL_LEN] for v in value if isinstance(v, (str, int, float))]
    return safe


def _write_session(db: Session):
    bind = db.get_bind()
    return Session(bind=bind, autoflush=False, expire_on_commit=False)


def record_save_events(
    db: Session,
    events: list[dict],
    *,
    attempt: dict | None = None,
    settings=None,
    now: datetime | None = None,
) -> bool:
    """Persist anomaly events and per-exam counters via an isolated session.

    Never raises: failures are logged and counted so answer saves are not
    blocked by monitoring storage.
    """
    if not events and not attempt:
        return True
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    identity = get_instance_identity(settings)
    ts = as_utc(now) or utc_now()
    try:
        session = _write_session(db)
    except Exception:
        session = None
    try:
        if session is None:
            return False
        with session:
            if attempt:
                _increment_counter(session, identity.instance_id, int(attempt["exam_id"]), ts, attempt)
            seen_seq = set()
            for index, item in enumerate(events or []):
                exam_id = int(item["exam_id"])
                submission_id = int(item["submission_id"])
                request_id = str(item.get("request_id") or "unknown")[:80]
                item_seq = int(item.get("item_seq", index))
                key = (exam_id, submission_id, request_id, item_seq)
                if key in seen_seq:
                    item_seq += 1000
                seen_seq.add(key)
                exists = session.scalar(
                    select(OpsExamSaveEvent.id).where(
                        OpsExamSaveEvent.instance_id == identity.instance_id,
                        OpsExamSaveEvent.exam_id == exam_id,
                        OpsExamSaveEvent.submission_id == submission_id,
                        OpsExamSaveEvent.request_id == request_id,
                        OpsExamSaveEvent.item_seq == item_seq,
                    ).limit(1)
                )
                if exists is not None:
                    continue
                error_code = str(item.get("error_code") or "UNKNOWN")[:64]
                outcome = item.get("outcome")
                if outcome is None:
                    outcome = "rejected_by_rule" if error_code in _EXPECTED_RULE_CODES else "pending"
                occurred = as_utc(item.get("occurred_at")) or ts
                session.add(OpsExamSaveEvent(
                    instance_id=identity.instance_id,
                    exam_id=exam_id,
                    submission_id=submission_id,
                    question_id=(int(item["question_id"]) if item.get("question_id") is not None else None),
                    request_id=request_id,
                    item_seq=item_seq,
                    entry=str(item.get("entry") or "save_answer")[:40],
                    write_generation=(int(item["write_generation"]) if item.get("write_generation") is not None else None),
                    expected_version=(int(item["expected_version"]) if item.get("expected_version") is not None else None),
                    server_version=(int(item["server_version"]) if item.get("server_version") is not None else None),
                    error_code=error_code,
                    detail=_bounded_detail(item.get("detail")),
                    occurred_at=_naive(occurred),
                    outcome=outcome,
                ))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("考试保存异常明细写入失败: %s", type(exc).__name__)
        return False


def _increment_counter(session: Session, instance_id: str, exam_id: int, ts: datetime,
                       attempt: dict) -> None:
    window = _naive(ts).replace(second=0, microsecond=0)
    row = session.scalar(
        select(OpsExamSaveCounter).where(
            OpsExamSaveCounter.instance_id == instance_id,
            OpsExamSaveCounter.exam_id == exam_id,
            OpsExamSaveCounter.window_start == window,
        ).with_for_update()
    )
    if row is None:
        row = OpsExamSaveCounter(
            instance_id=instance_id, exam_id=exam_id, window_start=window,
            requests=0, failed_requests=0, expected_rejections=0, items=0, failed_items=0,
        )
        session.add(row)
        try:
            with session.begin_nested():
                session.flush()
        except IntegrityError:
            row = session.scalar(select(OpsExamSaveCounter).where(
                OpsExamSaveCounter.instance_id == instance_id,
                OpsExamSaveCounter.exam_id == exam_id,
                OpsExamSaveCounter.window_start == window,
            ))
            if row is None:
                raise
    row.requests = int(row.requests or 0) + int(attempt.get("requests", 1) or 0)
    row.failed_requests = int(row.failed_requests or 0) + int(attempt.get("failed_requests", 0) or 0)
    row.expected_rejections = int(row.expected_rejections or 0) + int(attempt.get("expected_rejections", 0) or 0)
    row.items = int(row.items or 0) + int(attempt.get("items", 0) or 0)
    row.failed_items = int(row.failed_items or 0) + int(attempt.get("failed_items", 0) or 0)
    session.flush()


def mark_save_recovered(
    db: Session,
    *,
    exam_id: int,
    submission_id: int,
    question_id: int | None = None,
    server_version: int | None = None,
    basis: str,
    settings=None,
    now: datetime | None = None,
) -> int:
    """Mark matching pending anomalies recovered after a confirmed save."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    identity = get_instance_identity(settings)
    ts = _naive(as_utc(now) or utc_now())
    try:
        session = _write_session(db)
        if session is None:
            return 0
        with session:
            conditions = [
                OpsExamSaveEvent.instance_id == identity.instance_id,
                OpsExamSaveEvent.exam_id == exam_id,
                OpsExamSaveEvent.submission_id == submission_id,
                OpsExamSaveEvent.outcome == "pending",
            ]
            if question_id is not None:
                conditions.append(
                    (OpsExamSaveEvent.question_id == question_id)
                    | (OpsExamSaveEvent.question_id.is_(None))
                )
            rows = session.scalars(select(OpsExamSaveEvent).where(*conditions)).all()
            updated = 0
            for row in rows:
                if row.question_id is not None and question_id is None:
                    continue
                if (row.question_id is not None and server_version is not None
                        and row.server_version is not None
                        and server_version <= row.server_version):
                    continue
                row.outcome = "recovered"
                row.recovered_at = ts
                row.recovery_basis = basis[:80]
                updated += 1
            session.commit()
            return updated
    except Exception as exc:  # noqa: BLE001
        logger.warning("考试保存异常恢复标记失败: %s", type(exc).__name__)
        return 0


def mark_save_recovered_batch(
    db: Session,
    *,
    exam_id: int,
    submission_id: int,
    items: list[dict],
    basis: str,
    mark_submission_level: bool = True,
    settings=None,
    now: datetime | None = None,
) -> int:
    """Batch version of mark_save_recovered: one isolated transaction for all items."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    identity = get_instance_identity(settings)
    ts = _naive(as_utc(now) or utc_now())
    try:
        session = _write_session(db)
        if session is None:
            return 0
        with session:
            rows = session.scalars(
                select(OpsExamSaveEvent).where(
                    OpsExamSaveEvent.instance_id == identity.instance_id,
                    OpsExamSaveEvent.exam_id == exam_id,
                    OpsExamSaveEvent.submission_id == submission_id,
                    OpsExamSaveEvent.outcome == "pending",
                )
            ).all()
            if not rows:
                return 0
            by_question = {int(item["question_id"]): item.get("version") for item in items
                           if item.get("question_id") is not None}
            updated = 0
            for row in rows:
                if row.question_id is None:
                    if not mark_submission_level:
                        continue
                    new_basis = basis
                else:
                    if row.question_id not in by_question:
                        continue
                    version = by_question[row.question_id]
                    if (version is not None and row.server_version is not None
                            and int(version) <= int(row.server_version)):
                        continue
                    new_basis = f"batch_save_v{version}"
                row.outcome = "recovered"
                row.recovered_at = ts
                row.recovery_basis = new_basis[:80]
                updated += 1
            session.commit()
            return updated
    except Exception as exc:  # noqa: BLE001
        logger.warning("考试保存异常批量恢复标记失败: %s", type(exc).__name__)
        return 0


def _teacher_exam_ids(db: Session, actor: User) -> set[int] | None:
    if actor is None or actor.role == "admin":
        return None
    owned_courses = select(Course.id).where(Course.teacher_id == actor.id)
    owned_offerings = select(CourseOffering.id).where(CourseOffering.teacher_id == actor.id)
    rows = db.scalars(
        select(Exam.id).where(
            (Exam.course_id.in_(owned_courses)) | (Exam.offering_id.in_(owned_offerings))
        )
    ).all()
    return {int(x) for x in rows}


def _exam_save_stats(db: Session, exam_ids: list[int]) -> dict[int, dict]:
    if not exam_ids:
        return {}
    counters = db.execute(
        select(
            OpsExamSaveCounter.exam_id,
            func.coalesce(func.sum(OpsExamSaveCounter.requests), 0),
            func.coalesce(func.sum(OpsExamSaveCounter.failed_requests), 0),
            func.coalesce(func.sum(OpsExamSaveCounter.expected_rejections), 0),
            func.coalesce(func.sum(OpsExamSaveCounter.items), 0),
            func.coalesce(func.sum(OpsExamSaveCounter.failed_items), 0),
        ).where(OpsExamSaveCounter.exam_id.in_(exam_ids)).group_by(OpsExamSaveCounter.exam_id)
    ).all()
    stats: dict[int, dict] = {
        eid: {"requests": 0, "failed_requests": 0, "expected_rejections": 0,
              "items": 0, "failed_items": 0,
              "events_pending": 0, "events_recovered": 0, "events_rejected": 0,
              "abnormal_submissions": 0, "pending_submissions": 0, "recovered_submissions": 0}
        for eid in exam_ids
    }
    for exam_id, requests, failed_requests, expected, items, failed_items in counters:
        stats[int(exam_id)].update({
            "requests": int(requests or 0), "failed_requests": int(failed_requests or 0),
            "expected_rejections": int(expected or 0),
            "items": int(items or 0), "failed_items": int(failed_items or 0),
        })
    event_rows = db.execute(
        select(OpsExamSaveEvent.exam_id, OpsExamSaveEvent.outcome,
               func.count(OpsExamSaveEvent.id),
               func.count(func.distinct(OpsExamSaveEvent.submission_id)))
        .where(OpsExamSaveEvent.exam_id.in_(exam_ids))
        .group_by(OpsExamSaveEvent.exam_id, OpsExamSaveEvent.outcome)
    ).all()
    abnormal_subs: dict[int, set] = {}
    for exam_id, outcome, count, distinct_subs in event_rows:
        entry = stats[int(exam_id)]
        if outcome == "pending":
            entry["events_pending"] += int(count or 0)
            entry["pending_submissions"] += int(distinct_subs or 0)
            abnormal_subs.setdefault(int(exam_id), set())
        elif outcome == "recovered":
            entry["events_recovered"] += int(count or 0)
            entry["recovered_submissions"] += int(distinct_subs or 0)
        elif outcome == "rejected_by_rule":
            entry["events_rejected"] += int(count or 0)
    pending_sub_ids = db.execute(
        select(OpsExamSaveEvent.exam_id, func.count(func.distinct(OpsExamSaveEvent.submission_id)))
        .where(OpsExamSaveEvent.exam_id.in_(exam_ids), OpsExamSaveEvent.outcome == "pending")
        .group_by(OpsExamSaveEvent.exam_id)
    ).all()
    for exam_id, distinct_subs in pending_sub_ids:
        stats[int(exam_id)]["abnormal_submissions"] = int(distinct_subs or 0)
    return stats


def _assurance_item(db: Session, exam: Exam, *, now: datetime, roster: dict | None,
                    save_stats: dict, pending_grading: int, timeout_pending: int,
                    no_change: int, started_total: int) -> dict:
    started = int(started_total or 0)
    requests = int(save_stats.get("requests") or 0)
    failed_requests = int(save_stats.get("failed_requests") or 0)
    items = int(save_stats.get("items") or 0)
    failed_items = int(save_stats.get("failed_items") or 0)
    abnormal_subs = int(save_stats.get("abnormal_submissions") or 0)
    has_save_denominator = requests > 0
    has_item_denominator = items > 0
    return {
        "exam_id": exam.id,
        "title": exam.title,
        "course_id": exam.course_id,
        "offering_id": exam.offering_id,
        "status": exam.status,
        "start_at": _iso(exam.start_at),
        "end_at": _iso(exam.end_at),
        "timing_mode": exam.timing_mode or "unified",
        "duration_minutes": exam.duration_minutes,
        "counts": {
            "expected": int((roster or {}).get("eligible_count") or 0),
            "out_of_roster": int((roster or {}).get("out_of_roster_count") or 0),
            "started": started,
            "in_progress": int((roster or {}).get("status_counts", {}).get("in_progress", 0)),
            "submitted": int((roster or {}).get("status_counts", {}).get("submitted", 0)),
            # grading 是名单状态分布（每人恰好属于一个状态）；pending_grading
            # 是仍在判题/AI 在途的答卷数，两者独立统计，不能相加。
            "grading": int((roster or {}).get("status_counts", {}).get("grading", 0)),
            "graded": int((roster or {}).get("status_counts", {}).get("graded", 0)),
            "review_required": int((roster or {}).get("status_counts", {}).get("review_required", 0)),
            "save_abnormal": abnormal_subs,
            "save_recovered": int(save_stats.get("recovered_submissions") or 0),
            "no_change": int(no_change or 0),
            "timeout_pending": int(timeout_pending or 0),
            "pending_grading": int(pending_grading or 0),
            "pending_review": int((roster or {}).get("status_counts", {}).get("review_required", 0)),
        },
        "rates": {
            "save_request_failure_rate": (
                round(failed_requests / requests, 4) if has_save_denominator else None
            ),
            "item_failure_rate": round(failed_items / items, 4) if has_item_denominator else None,
            "affected_ratio": round(abnormal_subs / started, 4) if started else None,
            "denominator_status": {
                "save_requests": "value" if has_save_denominator else "no_denominator",
                "items": "value" if has_item_denominator else "no_denominator",
                "started": "value" if started else "no_denominator",
            },
        },
        "save_stats": {
            "requests": requests,
            "failed_requests": failed_requests,
            "expected_rejections": int(save_stats.get("expected_rejections") or 0),
            "items": items,
            "failed_items": failed_items,
            "events_pending": int(save_stats.get("events_pending") or 0),
            "events_recovered": int(save_stats.get("events_recovered") or 0),
            "events_rejected": int(save_stats.get("events_rejected") or 0),
            "pending_submissions": int(save_stats.get("pending_submissions") or 0),
        },
        "alerts": {
            "has_pending_anomaly": abnormal_subs > 0,
            "has_timeout_pending": int(timeout_pending or 0) > 0,
        },
        "links": {"proctor": f"/teacher/exams/{exam.id}/proctor"},
    }


def _exam_submission_metrics(db: Session, exam_ids: list[int], now: datetime) -> dict[int, dict]:
    result: dict[int, dict] = {eid: {"started_total": 0, "no_change": 0, "timeout_pending": 0,
                                     "pending_grading": 0} for eid in exam_ids}
    if not exam_ids:
        return result
    rows = db.execute(
        select(
            ExamSubmission.exam_id,
            func.count(ExamSubmission.id),
            func.coalesce(func.sum(case(
                (ExamSubmission.last_saved_at.is_(None), 1), else_=0)), 0),
            func.coalesce(func.sum(case(
                ((ExamSubmission.status == "started") & (ExamSubmission.expires_at <= _naive(now)), 1),
                else_=0)), 0),
        )
        .where(ExamSubmission.exam_id.in_(exam_ids), ExamSubmission.started_at.is_not(None))
        .group_by(ExamSubmission.exam_id)
    ).all()
    for exam_id, total, no_change, timeout_pending in rows:
        result[int(exam_id)].update({
            "started_total": int(total or 0),
            "no_change": int(no_change or 0),
            "timeout_pending": int(timeout_pending or 0),
        })
    # pending grading: distinct submissions in submitted/grading that have at
    # least one unfinished answer OR an active AI grade in progress (union, not sum).
    pending_sets: dict[int, set[int]] = {eid: set() for eid in exam_ids}
    unfinished_answers = db.execute(
        select(ExamSubmission.exam_id, ExamSubmission.id)
        .join(ExamAnswer, ExamAnswer.submission_id == ExamSubmission.id)
        .where(ExamSubmission.exam_id.in_(exam_ids),
               ExamSubmission.status.in_(("submitted", "grading")),
               ExamAnswer.grading_status.in_(("pending", "queued", "running")))
    ).all()
    for exam_id, submission_id in unfinished_answers:
        pending_sets[int(exam_id)].add(int(submission_id))
    ai_waiting = db.execute(
        select(ExamSubmission.exam_id, ExamSubmission.id)
        .join(ExamAnswer, ExamAnswer.submission_id == ExamSubmission.id)
        .join(CodeGrade, CodeGrade.exam_answer_id == ExamAnswer.id)
        .where(ExamSubmission.exam_id.in_(exam_ids),
               ExamSubmission.status.in_(("submitted", "grading")),
               CodeGrade.mode == "active",
               CodeGrade.status.in_(("pending", "queued", "running")))
    ).all()
    for exam_id, submission_id in ai_waiting:
        pending_sets[int(exam_id)].add(int(submission_id))
    for exam_id, submission_ids in pending_sets.items():
        result[exam_id]["pending_grading"] = len(submission_ids)
    return result


def list_exam_assurance(db: Session, *, actor: User, offering_id: int | None = None,
                        status: str | None = None, now: datetime | None = None) -> dict:
    current = as_utc(now) or utc_now()
    query = select(Exam).order_by(Exam.id)
    allowed = _teacher_exam_ids(db, actor)
    if allowed is not None:
        if not allowed:
            return {"generated_at": current.isoformat(), "items": []}
        query = query.where(Exam.id.in_(allowed))
    if offering_id is not None:
        query = query.where(Exam.offering_id == offering_id)
    if status:
        query = query.where(Exam.status == status)
    exams = db.scalars(query.limit(200)).all()
    exam_ids = [int(e.id) for e in exams]
    rosters = exam_roster_summaries(db, exam_ids, now=current)
    save_stats = _exam_save_stats(db, exam_ids)
    submission_metrics = _exam_submission_metrics(db, exam_ids, current)
    items = []
    for exam in exams:
        metrics = submission_metrics[int(exam.id)]
        items.append(_assurance_item(
            db, exam, now=current, roster=rosters.get(int(exam.id)),
            save_stats=save_stats.get(int(exam.id), {}),
            pending_grading=metrics["pending_grading"],
            timeout_pending=metrics["timeout_pending"],
            no_change=metrics["no_change"], started_total=metrics["started_total"],
        ))
    return {
        "generated_at": current.isoformat(),
        "items": items,
        "summary": {
            "exams": len(items),
            "with_pending_anomaly": sum(1 for i in items if i["alerts"]["has_pending_anomaly"]),
            "with_timeout_pending": sum(1 for i in items if i["alerts"]["has_timeout_pending"]),
        },
    }


def _event_public(event: OpsExamSaveEvent) -> dict:
    return {
        "id": event.id, "exam_id": event.exam_id, "submission_id": event.submission_id,
        "question_id": event.question_id, "request_id": event.request_id,
        "item_seq": event.item_seq, "entry": event.entry,
        "write_generation": event.write_generation,
        "expected_version": event.expected_version,
        "server_version": event.server_version,
        "error_code": event.error_code, "outcome": event.outcome,
        "occurred_at": _iso(event.occurred_at),
        "recovered_at": _iso(event.recovered_at),
        "recovery_basis": event.recovery_basis,
        "detail": event.detail or {},
    }


def exam_assurance_detail(db: Session, *, actor: User, exam_id: int,
                          now: datetime | None = None, event_limit: int = 200) -> dict:
    current = as_utc(now) or utc_now()
    allowed = _teacher_exam_ids(db, actor)
    if allowed is not None and int(exam_id) not in allowed:
        raise api_error(403, "FORBIDDEN", "无权查看该考试保障视图")
    exam = db.get(Exam, exam_id)
    if exam is None:
        raise api_error(404, "EXAM_NOT_FOUND", "考试不存在")
    roster = exam_roster_summaries(db, [exam_id], now=current).get(int(exam_id))
    save_stats = _exam_save_stats(db, [exam_id]).get(int(exam_id), {})
    metrics = _exam_submission_metrics(db, [exam_id], current)[int(exam_id)]
    item = _assurance_item(
        db, exam, now=current, roster=roster, save_stats=save_stats,
        pending_grading=metrics["pending_grading"], timeout_pending=metrics["timeout_pending"],
        no_change=metrics["no_change"], started_total=metrics["started_total"],
    )
    pending_by_sub = {
        int(sid): int(cnt) for sid, cnt in db.execute(
            select(OpsExamSaveEvent.submission_id, func.count(OpsExamSaveEvent.id))
            .where(OpsExamSaveEvent.exam_id == exam_id, OpsExamSaveEvent.outcome == "pending",
                   OpsExamSaveEvent.question_id.is_not(None))
            .group_by(OpsExamSaveEvent.submission_id)
        ).all()
    }
    answer_agg = {
        int(sid): (max_ver, last_upd) for sid, max_ver, last_upd in db.execute(
            select(ExamAnswer.submission_id, func.max(ExamAnswer.version), func.max(ExamAnswer.updated_at))
            .join(ExamSubmission, ExamSubmission.id == ExamAnswer.submission_id)
            .where(ExamSubmission.exam_id == exam_id)
            .group_by(ExamAnswer.submission_id)
        ).all()
    }
    submissions = db.execute(
        select(ExamSubmission, User)
        .join(User, User.id == ExamSubmission.student_id)
        .where(ExamSubmission.exam_id == exam_id)
        .order_by(ExamSubmission.id)
        .limit(500)
    ).all()
    people = []
    for sub, user in submissions:
        max_ver, last_upd = answer_agg.get(int(sub.id), (None, None))
        people.append({
            "submission_id": sub.id,
            "student_id": sub.student_id,
            "student_no": user.student_no or user.username,
            "name": user.real_name,
            "status": sub.status,
            "submission_reason": sub.submission_reason,
            "started_at": _iso(sub.started_at),
            "expires_at": _iso(sub.expires_at),
            "last_saved_at": _iso(sub.last_saved_at),
            "submitted_at": _iso(sub.submitted_at),
            "graded_at": _iso(sub.graded_at),
            "write_generation": int(sub.write_generation or 1),
            "max_answer_version": int(max_ver) if max_ver is not None else None,
            "last_answer_change_at": _iso(last_upd),
            "save_anomaly_questions": pending_by_sub.get(int(sub.id), 0),
            "score": sub.score,
            "pending": bool(sub.status == "started" and sub.expires_at
                            and as_utc(sub.expires_at) <= current),
        })
    events = db.scalars(
        select(OpsExamSaveEvent).where(OpsExamSaveEvent.exam_id == exam_id)
        .order_by(OpsExamSaveEvent.id.desc()).limit(event_limit)
    ).all()
    return {
        **item,
        "generated_at": current.isoformat(),
        "students": people,
        "events": [_event_public(e) for e in events],
        "roster_summary": {
            "status_counts": (roster or {}).get("status_counts", {}),
            "submitted_breakdown": (roster or {}).get("submitted_breakdown", {}),
            "out_of_roster_count": (roster or {}).get("out_of_roster_count", 0),
        },
    }


__all__ = [
    "record_save_events", "mark_save_recovered", "list_exam_assurance",
    "exam_assurance_detail",
]
