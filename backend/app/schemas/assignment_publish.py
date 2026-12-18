"""作业发布预检 / 确认式发布 / 保存防过期的请求响应契约。

不修改共享 ``schemas/__init__.py``：在已有 ``AssignmentRead`` / ``AssignmentUpdate`` /
``TaskPublishRequest`` 之上继承或组合，旧字段与旧读取路径保持不变。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas import AssignmentRead, AssignmentUpdate
from app.schemas.gradebook import TaskPublishRequest


class AssignmentPublishIssue(BaseModel):
    """发布预检的一条阻塞/提示。记录 ID 与版本序号分别放在独立字段。"""

    code: str
    message: str
    step: str
    field: str | None = None
    reason: str | None = None
    reason_code: str | None = None
    substep: str | None = None
    question_id: int | None = None
    question_index: int | None = None
    question_title: str | None = None
    version_id: int | None = None
    version_number: int | None = None
    case_count: int | None = None
    spec_digest: str | None = None
    source_digest: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)


class AssignmentPublishVersionRead(BaseModel):
    """评分版本摘要：``version_id`` 是记录主键，``version_number`` 是题目内序号。"""

    version_id: int
    version_number: int
    status: str
    execution_mode: str | None = None
    grading_mode_snapshot: str | None = None
    entry_function: str | None = None
    case_count: int = 0
    binary_case_count: int = 0
    group_count: int = 0
    schema_version: int | None = None
    execution_model: str | None = None
    functional_total: float | None = None
    robustness_total: float | None = None
    spec_digest: str | None = None
    source_digest: str | None = None
    rubric_id: int | None = None
    confirmed_at: datetime | None = None
    activated_at: datetime | None = None
    isolated_case_v2_confirmed: bool = False


class AssignmentPublishRubricRead(BaseModel):
    required: bool
    ready: bool
    locked_rubric_id: int | None = None
    locked_version: int | None = None
    will_generate: bool = False


class AssignmentPublishRuleRead(BaseModel):
    question_id: int
    question_index: int
    title: str
    grading_mode: str | None = None
    ready: bool
    current_grading_version_id: int | None = None
    active_version: AssignmentPublishVersionRead | None = None
    executable_version: AssignmentPublishVersionRead | None = None
    latest_version: AssignmentPublishVersionRead | None = None
    issues: list[AssignmentPublishIssue] = Field(default_factory=list)
    rubric: AssignmentPublishRubricRead | None = None


class AssignmentPublishStepRead(BaseModel):
    key: str
    label: str
    status: Literal["ok", "warning", "blocked"]
    blocker_count: int = 0
    warning_count: int = 0


class AssignmentPublishAudienceClassRead(BaseModel):
    id: int
    code: str | None = None
    name: str | None = None


class AssignmentPublishAudienceRead(BaseModel):
    mode: str
    class_ids: list[int] = Field(default_factory=list)
    classes: list[AssignmentPublishAudienceClassRead] = Field(default_factory=list)
    whitelist_student_ids: list[int] = Field(default_factory=list)
    excluded_student_ids: list[int] = Field(default_factory=list)
    excluded_count: int = 0
    target_count: int = 0
    target_student_ids: list[int] = Field(default_factory=list)


class AssignmentPublishEnvironmentRead(BaseModel):
    environment_version_id: int | None = None
    profile_slug: str | None = None
    version_number: int | None = None
    python_version: str | None = None
    status: str | None = None
    minimum_memory_mb: int | None = None
    ready: bool = True


class AssignmentPublishGradebookRead(BaseModel):
    applicable: bool
    offering_id: int | None = None
    will_bind: bool
    action: str
    category_key: str | None = None
    category_title: str | None = None
    category_id: int | None = None
    already_bound: bool = False
    column_id: int | None = None
    column_inactive: bool | None = None
    requires_confirmation: bool = False
    message: str = ""


class AssignmentPublishScheduleRead(BaseModel):
    due_at: datetime | None = None
    has_deadline: bool
    is_past: bool
    server_now: datetime
    timezone: str = "UTC"


class AssignmentPublishPreflightRead(BaseModel):
    assignment_id: int
    title: str
    status: str
    course_id: int
    offering_id: int | None = None
    already_published: bool = False
    ready: bool
    revision: str
    digest: str
    server_now: datetime
    question_count: int
    effective_due_at: datetime | None = None
    schedule: AssignmentPublishScheduleRead
    audience: AssignmentPublishAudienceRead
    target_count: int
    excluded_count: int
    environment: AssignmentPublishEnvironmentRead
    environment_ready: bool
    grading_rules: list[AssignmentPublishRuleRead] = Field(default_factory=list)
    rules_ready: bool
    gradebook: AssignmentPublishGradebookRead
    blockers: list[AssignmentPublishIssue] = Field(default_factory=list)
    warnings: list[AssignmentPublishIssue] = Field(default_factory=list)
    steps: list[AssignmentPublishStepRead] = Field(default_factory=list)


class AssignmentPublishConfirmRequest(TaskPublishRequest):
    """确认发布：必须带预检时的修订号；可选摘要二次核对。"""

    expected_revision: str = Field(min_length=1, max_length=128)
    expected_digest: str | None = Field(default=None, min_length=1, max_length=128)


class AssignmentPublishCompatRequest(TaskPublishRequest):
    """兼容旧 ``POST /publish``：不传修订号保持旧行为；传了就必须是最新。"""

    expected_revision: str | None = Field(default=None, min_length=1, max_length=128)
    expected_digest: str | None = Field(default=None, min_length=1, max_length=128)


class AssignmentPatchRequest(AssignmentUpdate):
    """保存作业：可选修订前提；携带旧修订时拒绝静默覆盖。"""

    expected_revision: str | None = Field(default=None, min_length=1, max_length=128)
    expected_digest: str | None = Field(default=None, min_length=1, max_length=128)


class AssignmentRevisionRead(AssignmentRead):
    revision: str
    digest: str


class AssignmentPublishRead(AssignmentRevisionRead):
    already_published: bool = False
    gradebook_destination: AssignmentPublishGradebookRead | None = None
