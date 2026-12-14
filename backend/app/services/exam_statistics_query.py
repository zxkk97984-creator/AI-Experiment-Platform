"""SQL aggregates for exam rosters and frozen grading maxima.

A partial, empty or malformed snapshot is unknown.  In particular, current
questions are never a source of historical full marks.
"""

from sqlalchemy import Float, Integer, and_, bindparam, case, exists, func, or_, select, text
from sqlalchemy.orm import Session

from app.models import Exam, ExamAudienceClass, ExamAudienceStudent, ExamSubmission, TeachingClassStudent
from app.models.teaching import CourseOffering, OfferingEnrollment

# IEEE-754's largest finite double. Scaling each point down by a power of two
# before summation prevents MySQL from overflowing while rejecting bad totals.
_MAX_FLOAT = "1.7976931348623157e308"


def frozen_exam_totals(db: Session, *, exam_ids: list[int] | None = None):
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        safe_map = "CASE WHEN json_valid(s.grading_version_map) THEN CASE WHEN json_type(s.grading_version_map) = 'object' THEN s.grading_version_map ELSE '{}' END ELSE '{}' END"
        entry = "CASE WHEN e.type = 'object' THEN e.value ELSE '{}' END"
        point = f"json_extract({entry}, '$.points')"
        point_type = f"json_type({entry}, '$.points')"
        # SQLite can sum floating-point values directly and filter an infinite
        # result below. Scaling by the question count introduces rounding at
        # exact grade boundaries (e.g. ten 5s and a 50 no longer sum to 100).
        entries = f"""
            SELECT s.id AS submission_id,
                   1 AS sum_scale,
                   CASE WHEN {point_type} IN ('integer', 'real')
                             AND {point} > 0 AND {point} <= {_MAX_FLOAT}
                        THEN 1 ELSE 0 END AS valid_point,
                   CASE WHEN {point_type} IN ('integer', 'real')
                             AND {point} > 0 AND {point} <= {_MAX_FLOAT}
                        THEN {point} ELSE NULL END AS points
            FROM exam_submissions AS s JOIN json_each({safe_map}) AS e ON 1=1
        """
    elif dialect == "mysql":
        # Choose a power of two >= the number of points so even huge totals
        # can be checked without overflowing. Unlike dividing by the exact
        # count (e.g. 7 / 10), this scale preserves binary significands.
        safe_map = "CASE WHEN JSON_TYPE(s.grading_version_map) = 'OBJECT' THEN s.grading_version_map ELSE JSON_OBJECT() END"
        entries = f"""
            SELECT s.id AS submission_id,
                   POW(2, CEIL(LOG2(GREATEST(1, JSON_LENGTH({safe_map}))))) AS sum_scale,
                   CASE WHEN JSON_TYPE(e.point_json) IN ('INTEGER', 'DOUBLE', 'DECIMAL')
                             AND e.points > 0 AND e.points <= {_MAX_FLOAT}
                        THEN 1 ELSE 0 END AS valid_point,
                   CASE WHEN JSON_TYPE(e.point_json) IN ('INTEGER', 'DOUBLE', 'DECIMAL')
                             AND e.points > 0 AND e.points <= {_MAX_FLOAT}
                        THEN e.points ELSE NULL END AS points
            FROM exam_submissions AS s JOIN JSON_TABLE({safe_map}, '$.*' COLUMNS (
                point_json JSON PATH '$.points' NULL ON EMPTY NULL ON ERROR,
                points DOUBLE PATH '$.points' NULL ON EMPTY NULL ON ERROR
            )) AS e ON 1=1
        """
    else:
        raise ValueError(f"Unsupported exam statistics dialect: {dialect}")
    if exam_ids is not None:
        entries += " WHERE s.exam_id IN :frozen_exam_ids"
    statement = text(f"""
        SELECT submission_id,
               CASE WHEN COUNT(*) = SUM(valid_point)
                         AND SUM((points * 1.0) / sum_scale) > 0
                         AND SUM((points * 1.0) / sum_scale) <= {_MAX_FLOAT} / MAX(sum_scale)
                    THEN SUM((points * 1.0) / sum_scale) * MAX(sum_scale)
                    ELSE NULL END AS max_score
        FROM ({entries}) AS frozen_entries
        GROUP BY submission_id
    """).columns(submission_id=Integer, max_score=Float)
    if exam_ids is not None:
        statement = statement.bindparams(bindparam("frozen_exam_ids", value=exam_ids, expanding=True))
    return statement.subquery("frozen_exam_totals")


def exam_score_percentage(totals):
    """NULL excludes ungraded attempts and unknown maxima from classification."""
    return case(
        (totals.c.max_score > 0, (ExamSubmission.score / totals.c.max_score) * 100.0),
        else_=None,
    )


def expected_exam_roster(exam_ids: list[int]):
    """应考名单 = 当前有效发布范围与已有答卷学生的去重并集（仅用于统计）。"""

    student_id = OfferingEnrollment.student_id
    in_class = exists(
        select(ExamAudienceClass.id)
        .join(TeachingClassStudent, TeachingClassStudent.teaching_class_id == ExamAudienceClass.teaching_class_id)
        .where(ExamAudienceClass.exam_id == Exam.id, TeachingClassStudent.student_id == student_id,
               TeachingClassStudent.status == "active")
    )
    # 只有本班在册成员能进入当前名单；显式加入优先于排除。
    current = (
        select(Exam.id.label("exam_id"), student_id.label("student_id"))
        .select_from(Exam)
        .join(CourseOffering, CourseOffering.id == Exam.offering_id)
        .join(OfferingEnrollment, OfferingEnrollment.offering_id == CourseOffering.id)
        .outerjoin(ExamAudienceStudent, and_(
            ExamAudienceStudent.exam_id == Exam.id, ExamAudienceStudent.student_id == student_id,
        ))
        .where(
            Exam.id.in_(exam_ids), CourseOffering.status == "active", OfferingEnrollment.status == "active",
            or_(
                ExamAudienceStudent.kind == "include",
                and_(ExamAudienceStudent.id.is_(None), or_(
                    Exam.audience_mode == "all_enrolled",
                    and_(Exam.audience_mode == "selected_classes", in_class),
                )),
            ),
        )
    )
    # 转班后原班仍保留答卷；仅取两个集合的较大人数会遗漏部分已转出学生。
    attempts = select(ExamSubmission.exam_id, ExamSubmission.student_id).where(
        ExamSubmission.exam_id.in_(exam_ids)
    )
    return current.union(attempts).subquery()


def expected_exam_counts(db: Session, exam_ids: list[int]) -> dict[int, int]:
    if not exam_ids:
        return {}
    roster = expected_exam_roster(exam_ids)
    return dict(db.execute(
        select(roster.c.exam_id, func.count()).group_by(roster.c.exam_id)
    ).all())
