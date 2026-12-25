"""教师成绩统计总览契约。

比率字段（``pass_rate`` / ``excellent_rate``）在零有效样本或全部缺满分
基线时为 ``None``；前端必须先看 ``calculable`` / ``reason``，不要把空值
格式化成 0%。``average_score`` 为原始分均分，仅在无已评分样本时为
``None``；原始分可算但百分制缺基线时仍保留原始均分。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class _ExamGradeMetrics(BaseModel):
    graded_count: int = 0
    scored_count: int = 0
    average_score: float | None = None
    average_score_calculable: bool = False
    highest_score: float | None = None
    average_percentage: float | None = None
    classified_count: int = 0
    valid_count: int = 0
    unclassified_count: int = 0
    missing_baseline_count: int = 0
    pass_count: int = 0
    excellent_count: int = 0
    pass_rate: float | None = None
    excellent_rate: float | None = None
    calculable: bool = False
    reason: str | None = None
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExamStatisticsRead(_ExamGradeMetrics):
    id: int
    title: str
    course_id: int
    course_title: str | None = None
    course_code: str | None = None
    offering_id: int | None = None
    offering_code: str | None = None
    offering_name: str | None = None
    class_name: str | None = None
    term_id: int | None = None
    term_name: str | None = None
    start_at: datetime | None = None
    status: str
    review_released: bool = False
    expected_count: int = 0
    eligible_count: int = 0
    total_people_count: int = 0
    out_of_roster_count: int = 0
    not_entered_count: int = 0
    scheduled_count: int = 0
    ready_count: int = 0
    in_progress_count: int = 0
    submitted_total: int = 0
    submitted_breakdown: dict[str, int] = Field(default_factory=dict)
    missed_count: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)
    as_of: datetime | None = None
    route: str


class TeacherGradeStatisticsRead(_ExamGradeMetrics):
    course_count: int = 0
    active_course_count: int = 0
    student_count: int = 0
    exam_count: int = 0
    as_of: datetime | None = None
    exams: list[ExamStatisticsRead] = Field(default_factory=list)
