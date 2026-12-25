"""教师成绩统计总览服务。

统计与名单计数共用 ``exam_roster_service`` 的同一快照；成绩比率只使用
「已评分 + 有原始分 + 冻结满分基线完整有效」的有效样本：

* 零有效样本或全部缺满分基线时，百分制均分/及格率/优秀率/比率图不可计算，
  返回 ``calculable=False``、稳定原因码、有效数与缺基线数；旧 ``pass_rate``
  等比率字段返回 ``None`` 而不是 0%。
* 真实 0 分（满分有效）仍计入有效样本；非百分制按每份答卷冻结的满分换算。
* 历史满分只读 ``grading_version_map``，绝不按当前题目分值回填；原始分均分
  与原始最高分保留。
"""

from __future__ import annotations

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models import AcademicTerm, Course, Exam, ExamSubmission, TeachingClass, User
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.schemas.statistics import ExamStatisticsRead, TeacherGradeStatisticsRead
from app.services.course_access_service import active_course_roster_predicate
from app.services.exam_roster_service import exam_roster_summaries
from app.services.exam_statistics_query import exam_score_percentage, frozen_exam_totals
from app.services.offering_service import teacher_course_condition
from app.services.time_utils import utc_now

GRADE_METRIC_KEYS = (
    "graded_count",
    "scored_count",
    "average_score",
    "average_score_calculable",
    "highest_score",
    "average_percentage",
    "classified_count",
    "valid_count",
    "unclassified_count",
    "missing_baseline_count",
    "pass_count",
    "excellent_count",
    "pass_rate",
    "excellent_rate",
    "calculable",
    "reason",
    "reasons",
    "warnings",
)


def exam_score_aggregates(db: Session, exam_ids: list[int]) -> dict[int, dict]:
    """按考试批量聚合已评分答卷的原始分与冻结满分百分制。

    仅 ``status='graded'`` 的已评分答卷进入统计；待处理/评分中/待复核的
    临时分数不进入均分或比率分母。``score`` 为 NULL 的记录不计入原始分，
    真实 0 分正常计入。满分未知的记录只计入 ``graded_count`` 而不进入
    ``classified_count``。
    """
    ids = list(dict.fromkeys(int(exam_id) for exam_id in (exam_ids or [])))
    if not ids:
        return {}
    totals = frozen_exam_totals(db, exam_ids=ids)
    percentage = exam_score_percentage(totals)
    rows = db.execute(
        select(
            ExamSubmission.exam_id,
            func.count(ExamSubmission.score).label("scored_count"),
            func.coalesce(func.sum(ExamSubmission.score), 0.0).label("score_sum"),
            func.max(ExamSubmission.score).label("highest_score"),
            func.count(percentage).label("classified_count"),
            func.coalesce(func.sum(percentage), 0.0).label("percentage_sum"),
            func.coalesce(func.sum(case((percentage >= 60, 1), else_=0)), 0).label("pass_count"),
            func.coalesce(func.sum(case((percentage >= 90, 1), else_=0)), 0).label("excellent_count"),
            func.coalesce(func.sum(case((percentage >= 90, 1), else_=0)), 0).label("distribution_90"),
            func.coalesce(
                func.sum(case((and_(percentage >= 80, percentage < 90), 1), else_=0)), 0
            ).label("distribution_80"),
            func.coalesce(
                func.sum(case((and_(percentage >= 70, percentage < 80), 1), else_=0)), 0
            ).label("distribution_70"),
            func.coalesce(
                func.sum(case((and_(percentage >= 60, percentage < 70), 1), else_=0)), 0
            ).label("distribution_60"),
            func.coalesce(
                func.sum(case((and_(percentage < 60, percentage.is_not(None)), 1), else_=0)), 0
            ).label("distribution_0"),
        )
        .outerjoin(totals, totals.c.submission_id == ExamSubmission.id)
        .where(ExamSubmission.exam_id.in_(ids), ExamSubmission.status == "graded")
        .group_by(ExamSubmission.exam_id)
    ).mappings().all()
    return {int(row["exam_id"]): dict(row) for row in rows}


def score_metrics(snapshot: dict, aggregate: dict | None) -> dict:
    """由统一名单快照与成绩聚合计算可计算标志、原因和统计字段。"""
    aggregate = aggregate or {}
    graded_count = int(snapshot.get("graded_count", 0) or 0)
    scored_count = int(aggregate.get("scored_count", 0) or 0)
    score_sum = float(aggregate.get("score_sum", 0) or 0)
    highest = aggregate.get("highest_score")
    classified_count = int(aggregate.get("classified_count", 0) or 0)
    percentage_sum = float(aggregate.get("percentage_sum", 0) or 0)
    pass_count = int(aggregate.get("pass_count", 0) or 0)
    excellent_count = int(aggregate.get("excellent_count", 0) or 0)
    unclassified_count = max(graded_count - classified_count, 0)
    calculable = classified_count > 0
    if graded_count == 0:
        reasons = ["no_graded_attempts"]
    elif scored_count == 0:
        reasons = ["missing_raw_scores"]
    elif classified_count == 0:
        reasons = ["missing_score_baseline"]
    else:
        reasons = []
    warnings = ["partial_missing_score_baseline"] if calculable and unclassified_count > 0 else []
    return {
        "graded_count": graded_count,
        "scored_count": scored_count,
        "average_score": round(score_sum / scored_count, 1) if scored_count else None,
        "average_score_calculable": scored_count > 0,
        "highest_score": float(highest) if highest is not None else None,
        "average_percentage": round(percentage_sum / classified_count, 1) if classified_count else None,
        "classified_count": classified_count,
        "valid_count": classified_count,
        "unclassified_count": unclassified_count,
        "missing_baseline_count": unclassified_count,
        "pass_count": pass_count,
        "excellent_count": excellent_count,
        "pass_rate": round(pass_count * 100 / classified_count, 1) if classified_count else None,
        "excellent_rate": round(excellent_count * 100 / classified_count, 1) if classified_count else None,
        "calculable": calculable,
        "reason": reasons[0] if reasons else None,
        "reasons": reasons,
        "warnings": warnings,
    }


def _aggregate_totals(metrics_list: list[tuple[dict, dict]]) -> dict:
    """汇总多场成绩：按有效样本加权，不把不可算场次当作 0。"""
    total_graded = total_scored = total_classified = total_pass = total_excellent = 0
    score_sum = percentage_sum = 0.0
    highest_score = None
    for metrics, aggregate in metrics_list:
        total_graded += int(metrics["graded_count"] or 0)
        total_scored += int(aggregate.get("scored_count", 0) or 0)
        score_sum += float(aggregate.get("score_sum", 0) or 0)
        total_classified += int(aggregate.get("classified_count", 0) or 0)
        percentage_sum += float(aggregate.get("percentage_sum", 0) or 0)
        total_pass += int(aggregate.get("pass_count", 0) or 0)
        total_excellent += int(aggregate.get("excellent_count", 0) or 0)
        candidate = aggregate.get("highest_score")
        if candidate is not None and (highest_score is None or float(candidate) > highest_score):
            highest_score = float(candidate)
    return score_metrics(
        {"graded_count": total_graded},
        {
            "scored_count": total_scored,
            "score_sum": score_sum,
            "highest_score": highest_score,
            "classified_count": total_classified,
            "percentage_sum": percentage_sum,
            "pass_count": total_pass,
            "excellent_count": total_excellent,
        },
    )


def build_teacher_grade_statistics(db: Session, user: User) -> TeacherGradeStatisticsRead:
    now = utc_now()
    courses = db.scalars(
        select(Course).where(teacher_course_condition(user.id)).order_by(Course.title)
    ).all()
    course_ids = [course.id for course in courses]
    result = TeacherGradeStatisticsRead(
        course_count=len(courses),
        active_course_count=sum(1 for course in courses if course.status == "published"),
        as_of=now,
    )
    if not course_ids:
        result.reasons = ["no_graded_attempts"]
        result.reason = result.reasons[0]
        return result

    result.student_count = (
        db.scalar(
            select(func.count(func.distinct(OfferingEnrollment.student_id)))
            .join(CourseOffering, CourseOffering.id == OfferingEnrollment.offering_id)
            .where(CourseOffering.course_id.in_(course_ids), active_course_roster_predicate(user))
        )
        or 0
    )

    exam_rows = db.execute(
        select(
            Exam,
            Course.title,
            Course.code,
            CourseOffering.code,
            CourseOffering.name,
            TeachingClass.name,
            AcademicTerm.id,
            AcademicTerm.name,
        )
        .join(Course, Course.id == Exam.course_id)
        .outerjoin(CourseOffering, CourseOffering.id == Exam.offering_id)
        .outerjoin(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .where(Exam.course_id.in_(course_ids))
        .order_by(Exam.start_at.desc(), Exam.id.desc())
    ).all()
    result.exam_count = len(exam_rows)
    exam_ids = [row[0].id for row in exam_rows]
    snapshots = exam_roster_summaries(db, exam_ids, now=now)
    aggregates = exam_score_aggregates(db, exam_ids)
    metric_pairs: list[tuple[dict, dict]] = []
    for (
        exam,
        course_title,
        course_code,
        offering_code,
        offering_name,
        teaching_class_name,
        term_id,
        term_name,
    ) in exam_rows:
        snapshot = snapshots[exam.id]
        aggregate = aggregates.get(exam.id, {})
        metrics = score_metrics(snapshot, aggregate)
        metric_pairs.append((metrics, aggregate))
        result.exams.append(
            ExamStatisticsRead(
                id=exam.id,
                title=exam.title,
                course_id=exam.course_id,
                course_title=course_title,
                course_code=course_code,
                offering_id=exam.offering_id,
                offering_code=offering_code,
                offering_name=offering_name,
                class_name=offering_name or teaching_class_name,
                term_id=term_id,
                term_name=term_name,
                start_at=exam.start_at,
                status=exam.status,
                review_released=exam.review_released_at is not None,
                expected_count=snapshot["eligible_count"],
                eligible_count=snapshot["eligible_count"],
                total_people_count=snapshot["total_people_count"],
                out_of_roster_count=snapshot["out_of_roster_count"],
                not_entered_count=snapshot["not_entered_count"],
                scheduled_count=snapshot["scheduled_count"],
                ready_count=snapshot["ready_count"],
                in_progress_count=snapshot["in_progress_count"],
                submitted_total=snapshot["submitted_total"],
                submitted_breakdown=snapshot["submitted_breakdown"],
                missed_count=snapshot["missed_count"],
                status_counts=snapshot["status_counts"],
                as_of=snapshot["as_of"],
                route=f"/teacher/exams/{exam.id}/grades",
                **{key: metrics[key] for key in GRADE_METRIC_KEYS},
            )
        )
    totals = _aggregate_totals(metric_pairs)
    for key in GRADE_METRIC_KEYS:
        setattr(result, key, totals[key])
    result.as_of = now
    return result
