"""角色首页聚合响应模型——路由一律为服务端生成的相对路径"""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.announcements import AnnouncementRead


# ── 学生首页 ───────────────────────────────────────────────────


class StudentSummary(BaseModel):
    course_count: int = 0
    pending_assignment_count: int = 0
    upcoming_exam_count: int = 0
    unread_announcement_count: int = 0


class PriorityItem(BaseModel):
    in_progress: bool = False
    course_id: int | None = None
    offering_id: int | None = None
    kind: str
    id: int
    title: str
    course_title: str | None = None
    time_at: datetime | None = None
    urgency: str = "normal"
    route: str


class ContinueLearning(BaseModel):
    kind: str
    title: str
    subtitle: str | None = None
    updated_at: datetime | None = None
    route: str


class CourseSnapshot(BaseModel):
    id: int
    title: str
    academic_term: str | None = None
    # Legacy names remain for compatibility; current navigation uses course_offerings.
    teaching_classes: list[str] = Field(default_factory=list)
    course_offerings: list[dict] = Field(default_factory=list)
    pending_assignment_count: int = 0
    upcoming_exam_count: int = 0
    last_activity_at: datetime | None = None
    route: str


class RecentFeedback(BaseModel):
    percentage: float | None = None
    max_score: float | None = None
    course_id: int | None = None
    offering_id: int | None = None
    kind: str
    id: int
    title: str
    question_title: str | None = None
    attempt_count: int | None = None
    course_title: str | None = None
    score: float | None = None
    feedback: str | None = None
    graded_at: datetime | None = None
    route: str
    grading_source: str | None = None
    grading_source_label: str | None = None
    teacher_review_action: str | None = None
    original_ai_score: float | None = None


class StudentDashboardRead(BaseModel):
    student_no: str | None = None
    teaching_classes: list[str] = Field(default_factory=list)
    summary: StudentSummary = Field(default_factory=StudentSummary)
    schedule_items: list[PriorityItem] = Field(default_factory=list)
    priority_items: list[PriorityItem] = Field(default_factory=list)
    continue_learning: ContinueLearning | None = None
    courses: list[CourseSnapshot] = Field(default_factory=list)
    recent_feedback: list[RecentFeedback] = Field(default_factory=list)
    announcements: list[AnnouncementRead] = Field(default_factory=list)


# ── 教师首页 ───────────────────────────────────────────────────


class TeacherSummary(BaseModel):
    course_count: int = 0
    active_course_count: int = 0
    student_count: int = 0
    pending_grading_count: int = 0
    pending_review_count: int = 0
    # 待评分 ∪ 待复核按业务记录去重后的真实总数；overlap 为同时落入两类的记录数
    pending_total_count: int = 0
    pending_overlap_count: int = 0
    upcoming_deadline_count: int = 0
    pending_release_count: int = 0
    unread_announcement_count: int = 0


class PendingBreakdownItem(BaseModel):
    """待办分组的真实计数与同一过滤范围的列表入口。"""

    key: str
    label: str
    kind: str | None = None
    status: str | None = None
    course_id: int | None = None
    entry_id: int | None = None
    entry_type: str | None = None
    offering_id: int | None = None
    count: int = 0
    total: int = 0
    route: str


class WorkItem(BaseModel):
    due_at: datetime | None = None
    kind: str
    id: int
    title: str
    course_id: int | None = None
    course_title: str | None = None
    detail: str | None = None
    count: int | None = None
    status: str | None = None
    time_at: datetime | None = None
    urgency: str = "normal"
    route: str
    # 工作台到统一提交/AI 队列的结构化过滤范围与真实总数（追加字段）
    task_type: str | None = None
    status_group: str | None = None
    total: int | None = None
    pending_text: str | None = None
    filter: dict | None = None
    offering_id: int | None = None
    offering_title: str | None = None


class CourseHealth(BaseModel):
    course_id: int
    title: str
    student_count: int = 0
    pending_review_count: int = 0
    upcoming_deadline_count: int = 0
    at_risk_submitted_count: int | None = None
    at_risk_expected_count: int | None = None
    route: str


class TeacherActivity(BaseModel):
    kind: str
    id: int
    title: str
    course_title: str | None = None
    actor_name: str | None = None
    happened_at: datetime | None = None
    route: str


class RecentSubmission(BaseModel):
    kind: str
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
    # 统一最终评分来源与提交绑定的环境/规则（追加字段）
    grading_source: str | None = None
    grading_source_label: str | None = None
    teacher_review_action: str | None = None
    original_ai_score: float | None = None
    attempt_number: int | None = None
    offering_id: int | None = None
    offering_name: str | None = None
    offering_code: str | None = None
    class_name: str | None = None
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


class ManagedCourse(BaseModel):
    id: int
    title: str


class TeacherDashboardCounts(BaseModel):
    pending_grading_count: int = 0
    pending_review_count: int = 0
    pending_total_count: int = 0
    pending_overlap_count: int = 0
    upcoming_deadline_count: int = 0
    pending_release_count: int = 0
    unread_announcement_count: int = 0
    pending_breakdown: list[PendingBreakdownItem] = Field(default_factory=list)


class TeacherDashboardRead(BaseModel):
    summary: TeacherSummary = Field(default_factory=TeacherSummary)
    work_items: list[WorkItem] = Field(default_factory=list)
    counts: TeacherDashboardCounts = Field(default_factory=TeacherDashboardCounts)
    pending_breakdown: list[PendingBreakdownItem] = Field(default_factory=list)
    work_items_total: int = 0
    work_items_truncated: bool = False
    course_health: list[CourseHealth] = Field(default_factory=list)
    recent_activity: list[TeacherActivity] = Field(default_factory=list)
    recent_submissions: list[RecentSubmission] = Field(default_factory=list)
    managed_courses: list[ManagedCourse] = Field(default_factory=list)
    announcements: list[AnnouncementRead] = Field(default_factory=list)
