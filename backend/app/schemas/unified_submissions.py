"""统一提交中心契约——实验 / 作业 / 考试提交合并列表。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas import PaginatedResponse


class UnifiedSubmissionRead(BaseModel):
    kind: str  # experiment | assignment | exam
    id: int
    student_name: str | None = None
    student_no: str | None = None
    entry_title: str | None = None
    course_id: int | None = None
    course_title: str | None = None
    status: str | None = None
    status_tone: str = "neutral"
    tests_passed: int | None = None
    tests_total: int | None = None
    ai_score: float | None = None
    score: float | None = None
    submitted_at: datetime | None = None
    route: str
    # ── 追加读模型：最终评分来源、尝试次数、班级/课程背景、绑定环境与规则 ──
    grading_source: str | None = None  # manual | ai | auto | pending | None(旧记录无法可信判定)
    grading_source_label: str | None = None
    # review_required rows: manual = awaiting the teacher's own grading; ai = covered by an active AI review.
    review_kind: str | None = None
    teacher_review_action: str | None = None
    original_ai_score: float | None = None
    attempt_number: int | None = None
    entry_id: int | None = None
    entry_type: str | None = None
    course_code: str | None = None
    offering_id: int | None = None
    offering_code: str | None = None
    offering_name: str | None = None
    class_name: str | None = None
    term_name: str | None = None
    environment_version_id: int | None = None
    environment_version_number: int | None = None
    environment_name: str | None = None
    python_version: str | None = None
    language: str | None = None
    runtime_label: str | None = None
    grading_version_id: int | None = None
    grading_version_number: int | None = None
    grading_version_status: str | None = None
    grading_rule: dict | None = None


class UnifiedSubmissionSummary(BaseModel):
    total: int = 0
    pending: int = 0
    graded: int = 0
    review: int = 0
    failed: int = 0


class UnifiedSubmissionFilterOption(BaseModel):
    id: int
    name: str
    kind: str | None = None
    code: str | None = None


class UnifiedSubmissionEntryOption(UnifiedSubmissionFilterOption):
    entry_type: Literal["lesson", "module"] | None = None
    course_id: int | None = None
    course_title: str | None = None


class UnifiedSubmissionOfferingOption(UnifiedSubmissionFilterOption):
    course_id: int | None = None
    course_title: str | None = None
    term_name: str | None = None
    status: str | None = None
    read_only: bool | None = None


class UnifiedSubmissionFilterOptions(BaseModel):
    courses: list[UnifiedSubmissionFilterOption] = Field(default_factory=list)
    entries: list[UnifiedSubmissionEntryOption] = Field(default_factory=list)
    offerings: list[UnifiedSubmissionOfferingOption] = Field(default_factory=list)


class UnifiedSubmissionListRead(PaginatedResponse):
    items: list[UnifiedSubmissionRead] = Field(default_factory=list)
    summary: UnifiedSubmissionSummary = Field(default_factory=UnifiedSubmissionSummary)


class TeacherJudgeSubmissionRead(BaseModel):
    """教师作业提交详情——包含学生、题目、作业与 AI 评分上下文。"""

    id: int
    question_id: int
    student_id: int
    student_name: str | None = None
    student_no: str | None = None
    code: str
    status: str
    grading_status: str
    score: float | None = None
    result_revision: int
    created_at: datetime | None = None
    finished_at: datetime | None = None
    tests_passed: int | None = None
    tests_total: int | None = None
    result_details: dict | None = None
    execution_time_ms: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    question_title: str | None = None
    assignment_id: int | None = None
    assignment_title: str | None = None
    course_id: int | None = None
    course_title: str | None = None
    ai_grade_id: int | None = None
    ai_score: float | None = None
    ai_needs_review: bool = False
    ai_review_reason: str | None = None
    # ── 追加：最终评分来源、实际绑定环境/语言、绑定规则信息 ──
    grading_source: str | None = None
    grading_source_label: str | None = None
    teacher_review_action: str | None = None
    original_ai_score: float | None = None
    review_history: list[dict] = Field(default_factory=list)
    language: str = "python"
    python_version: str | None = None
    runtime_label: str = "Python"
    environment_version_id: int | None = None
    environment_version_number: int | None = None
    environment_profile_id: int | None = None
    environment_slug: str | None = None
    environment_name: str | None = None
    grading_version_id: int | None = None
    grading_version_number: int | None = None
    grading_version_status: str | None = None
    grading_execution_mode: str | None = None
    grading_mode_snapshot: str | None = None
    grading_entry_function: str | None = None
    grading_rule: dict | None = None
