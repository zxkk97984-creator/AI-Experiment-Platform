"""统一考试名单 / 状态快照服务。

列表、监考、成绩与跨课程统计共用本模块的同一套定义与同一个快照时刻
``now``：

* 应考名单（eligible）：当前有效发布范围（在册成员 ∩ (基础范围 - 排除 ∪ 白名单)）。
  补考沿用自身范围；转班/归档后的历史答卷不冒充当前应考人数。
* 未入场：尚未开放 ``scheduled`` + 可入场 ``ready``，可展开、可过滤。
* 作答中：``in_progress``。
* 累计已交：``submitted``（刚交卷待处理）+ ``grading`` + ``review_required`` + ``graded``。
* 缺考：到期且无答卷记录的应考学生。
* 名单外历史答卷：有答卷记录但不在当前应考名单中的去重学生，单独计数与拆分。

状态统计口径是「应考名单 ∪ 名单外有答卷者」的去重人员全集；每人恰好属于一个
状态，因此 ``scheduled + ready + in_progress + submitted + grading +
review_required + graded + missed == total_people_count`` 且
``eligible_count + out_of_roster_count == total_people_count``。
所有聚合都在 SQL 中按考试批量完成，不把答卷记录行数当人数。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, case, exists, func, select
from sqlalchemy.orm import Session

from app.errors import api_error
from app.models import Exam, ExamSubmission
from app.services.exam_statistics_query import eligible_exam_roster, expected_exam_roster
from app.services.time_utils import as_utc, utc_now

STATUS_KEYS = (
    "scheduled",
    "ready",
    "in_progress",
    "submitted",
    "grading",
    "review_required",
    "graded",
    "missed",
)
SUBMITTED_STATUSES = ("submitted", "grading", "review_required", "graded")
SUBMITTED_BREAKDOWN_KEYS = ("submitted", "grading", "review_required", "graded")
ENTRY_STATUSES = ("scheduled", "ready")
ENTERED_STATUSES = ("in_progress",) + SUBMITTED_STATUSES

STATUS_LABELS = {
    "scheduled": "尚未开放",
    "ready": "可入场",
    "in_progress": "作答中",
    "submitted": "待处理",
    "grading": "评分中",
    "review_required": "待复核",
    "graded": "已评分",
    "missed": "缺考",
}

_STATUS_FILTER_ALIASES = {
    "unentered": "not_entered",
    "pending_entry": "not_entered",
    "submitted_all": "submitted_total",
    "out_of_roster_attempts": "out_of_roster",
}
_COMPOSITE_STATUS_FILTERS = ("eligible", "not_entered", "submitted_total", "entered", "out_of_roster")


def normalize_status_filter(value: str | None, *, error_code: str = "INVALID_STATUS_FILTER") -> str | None:
    """把筛选参数规范成统一分组键或单状态；非法值返回 422。"""
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized in ("", "all"):
        return None
    normalized = _STATUS_FILTER_ALIASES.get(normalized, normalized)
    if normalized in STATUS_KEYS or normalized in _COMPOSITE_STATUS_FILTERS:
        return normalized
    raise api_error(422, error_code, "考试状态筛选值无效")


def derived_exam_status_expression(now: datetime):
    """SQL 派生状态表达式，与 :func:`classify_exam_status` 保持同一语义。

    需与 ``Exam``、``ExamSubmission`` 外连接一起使用。``started`` 记录若
    ``started_at`` 仍晚于当前时间（含 MySQL DATETIME 秒级取整的 1 秒容差），
    视为尚未真正入场 ``scheduled``。
    """
    tolerance = now + timedelta(seconds=1)
    submission_status = case(
        (
            ExamSubmission.status == "started",
            case(
                (
                    and_(
                        ExamSubmission.started_at.is_not(None),
                        ExamSubmission.started_at > tolerance,
                    ),
                    "scheduled",
                ),
                else_="in_progress",
            ),
        ),
        else_=ExamSubmission.status,
    )
    return case(
        (ExamSubmission.id.is_not(None), submission_status),
        (and_(Exam.start_at.is_not(None), Exam.start_at > now), "scheduled"),
        (and_(Exam.end_at.is_not(None), Exam.end_at <= now), "missed"),
        else_="ready",
    )


def classify_exam_status(exam: Exam, submission: ExamSubmission | None, now=None) -> str:
    """Python 侧统一状态分类，仅依赖服务器时间与原始记录。"""
    now = as_utc(now) if now is not None else utc_now()
    if submission is None:
        start_at = as_utc(exam.start_at)
        end_at = as_utc(exam.end_at)
        if start_at is not None and now < start_at:
            return "scheduled"
        if end_at is not None and now >= end_at:
            return "missed"
        return "ready"
    if submission.status == "started":
        started_at = as_utc(submission.started_at)
        if started_at is not None and now < started_at - timedelta(seconds=1):
            return "scheduled"
        return "in_progress"
    return submission.status


def status_filter_matches(status: str, in_roster: bool, normalized_filter: str | None) -> bool:
    """Python 侧判断一行是否命中统一筛选值（与 grades SQL 筛选同义）。"""
    if normalized_filter is None:
        return True
    if normalized_filter == "eligible":
        return bool(in_roster)
    if normalized_filter == "out_of_roster":
        return not in_roster
    if normalized_filter == "not_entered":
        return status in ENTRY_STATUSES
    if normalized_filter == "submitted_total":
        return status in SUBMITTED_STATUSES
    if normalized_filter == "entered":
        return status in ENTERED_STATUSES
    return status == normalized_filter


def _finalize_summary(summary: dict, now: datetime) -> dict:
    status_counts = {key: int(summary["status_counts"].get(key, 0) or 0) for key in STATUS_KEYS}
    out_counts = {
        key: int(summary["out_of_roster_status_counts"].get(key, 0) or 0) for key in STATUS_KEYS
    }
    breakdown = {key: status_counts[key] for key in SUBMITTED_BREAKDOWN_KEYS}
    submitted_total = sum(breakdown.values())
    eligible_count = int(summary["eligible_count"] or 0)
    out_of_roster_count = sum(out_counts.values())
    total_people_count = sum(status_counts.values())
    summary.update(
        {
            "as_of": now,
            "eligible_count": eligible_count,
            "expected_count": eligible_count,
            "total_people_count": total_people_count,
            "out_of_roster_count": out_of_roster_count,
            "status_counts": status_counts,
            "out_of_roster_status_counts": out_counts,
            "scheduled_count": status_counts["scheduled"],
            "ready_count": status_counts["ready"],
            "not_entered_count": status_counts["scheduled"] + status_counts["ready"],
            "in_progress_count": status_counts["in_progress"],
            "missed_count": status_counts["missed"],
            "submitted_total": submitted_total,
            "submitted_breakdown": breakdown,
            "graded_count": status_counts["graded"],
            # 旧字段兼容别名：participant_count 过去统计的是累计已交人数。
            "participant_count": submitted_total,
            "submitted_count": submitted_total,
        }
    )
    return summary


def exam_roster_summaries(
    db: Session, exam_ids: list[int], *, now: datetime | None = None
) -> dict[int, dict]:
    """批量返回每场考试的统一名单/状态快照（固定同一个 ``now``）。"""
    ids = list(dict.fromkeys(int(exam_id) for exam_id in (exam_ids or [])))
    if not ids:
        return {}
    snapshot_now = as_utc(now) if now is not None else utc_now()
    people = expected_exam_roster(ids)
    eligible = eligible_exam_roster(ids)
    in_roster = exists(
        select(eligible.c.student_id).where(
            eligible.c.exam_id == people.c.exam_id,
            eligible.c.student_id == people.c.student_id,
        )
    )
    marked = (
        select(
            people.c.exam_id.label("exam_id"),
            people.c.student_id.label("student_id"),
            derived_exam_status_expression(snapshot_now).label("status"),
            in_roster.label("in_roster"),
        )
        .select_from(people)
        .join(Exam, Exam.id == people.c.exam_id)
        .outerjoin(
            ExamSubmission,
            and_(
                ExamSubmission.exam_id == people.c.exam_id,
                ExamSubmission.student_id == people.c.student_id,
            ),
        )
        .subquery("exam_people_marked")
    )
    rows = db.execute(
        select(
            marked.c.exam_id,
            marked.c.status,
            marked.c.in_roster,
            func.count(func.distinct(marked.c.student_id)).label("people"),
        ).group_by(marked.c.exam_id, marked.c.status, marked.c.in_roster)
    ).all()
    summaries: dict[int, dict] = {
        exam_id: {
            "exam_id": exam_id,
            "eligible_count": 0,
            "status_counts": {key: 0 for key in STATUS_KEYS},
            "out_of_roster_status_counts": {key: 0 for key in STATUS_KEYS},
        }
        for exam_id in ids
    }
    for exam_id, status, roster_flag, count in rows:
        summary = summaries.get(int(exam_id))
        if summary is None:
            continue
        key = status if status in STATUS_KEYS else "submitted"
        people_count = int(count or 0)
        summary["status_counts"][key] += people_count
        if roster_flag:
            summary["eligible_count"] += people_count
        else:
            summary["out_of_roster_status_counts"][key] += people_count
    return {exam_id: _finalize_summary(summary, snapshot_now) for exam_id, summary in summaries.items()}


def exam_roster_summary(db: Session, exam_id: int, *, now: datetime | None = None) -> dict:
    return exam_roster_summaries(db, [exam_id], now=now)[int(exam_id)]


def build_status_groups(snapshot: dict) -> list[dict]:
    """分组卡片契约：键、人数、可直接回传的过滤条件与同一统计时间。"""
    as_of = snapshot["as_of"]
    status_counts = snapshot["status_counts"]
    breakdown = snapshot["submitted_breakdown"]

    def node(
        key: str,
        label: str,
        count: int,
        *,
        children: list[dict] | None = None,
        included_in_total: bool = True,
        exclusive: bool = True,
    ) -> dict:
        item = {
            "key": key,
            "label": label,
            "count": int(count or 0),
            "filter": {"status": key},
            "as_of": as_of,
            "included_in_total": included_in_total,
            "exclusive": exclusive,
        }
        if children is not None:
            item["children"] = children
        return item

    return [
        node(
            "eligible",
            "应考名单",
            snapshot["eligible_count"],
            included_in_total=False,
            exclusive=False,
        ),
        node(
            "not_entered",
            "未入场",
            snapshot["not_entered_count"],
            children=[
                node("scheduled", STATUS_LABELS["scheduled"], status_counts["scheduled"]),
                node("ready", STATUS_LABELS["ready"], status_counts["ready"]),
            ],
        ),
        node("in_progress", STATUS_LABELS["in_progress"], snapshot["in_progress_count"]),
        node(
            "submitted_total",
            "累计已交",
            snapshot["submitted_total"],
            children=[
                node(key, STATUS_LABELS[key], breakdown[key]) for key in SUBMITTED_BREAKDOWN_KEYS
            ],
        ),
        node("missed", STATUS_LABELS["missed"], snapshot["missed_count"]),
        node(
            "out_of_roster",
            "名单外历史答卷",
            snapshot["out_of_roster_count"],
            included_in_total=False,
            exclusive=False,
        ),
    ]


def roster_payload(snapshot: dict, *, include_groups: bool = True) -> dict:
    """把快照转换为可直接并入 API 响应的字段集合。"""
    payload = {key: value for key, value in snapshot.items() if key != "exam_id"}
    if include_groups:
        payload["groups"] = build_status_groups(snapshot)
    return payload
