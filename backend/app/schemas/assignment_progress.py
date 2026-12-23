from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AssignmentQuestionProgress(BaseModel):
    question_id: int
    latest_submission_id: int | None
    status: str | None
    # Historical contract: at least one submission ever reached accepted/graded.
    completed: bool
    # Whether a submission has actually passed (accepted or graded with a positive score).
    passed: bool = False
    attempts_used: int = 0
    max_attempts: int | None = None
    # Server-computed from published state, remaining attempts and assignment deadline.
    can_submit: bool = True


class AssignmentProgressRead(BaseModel):
    items: list[AssignmentQuestionProgress]


# ── 教师端批量进度与名单下钻（专题 06） ─────────────────────────────


class TeacherAssignmentProgressRead(BaseModel):
    """教师作业列表的只读进度。

    ``completed`` 表示已交齐当前全部题目（不要求判题通过）；``abnormal``
    是交叉计数（存在判题系统异常的已交学生），不参与
    ``completed + partial + not_started == eligible`` 的拆分。

    名单按请求时刻的实时口径计算：当前有效发布范围与在册学生，并集已有
    提交记录的学生（避免排除/退班后抹掉历史提交）。默认无法恢复历史截止
    时点名单，因此 ``roster_recoverable`` 恒为 False，并给出 ``as_of``。
    """

    eligible: int = 0
    completed: int = 0
    partial: int = 0
    not_started: int = 0
    abnormal: int = 0
    as_of: datetime
    question_count: int = 0
    roster_basis: Literal["live", "offering_inactive", "unassigned"] = "live"
    roster_recoverable: bool = False
    partial_roster: bool = False
    outside_roster_submitters: int = 0
    available: bool = True


class AssignmentProgressQuestionRef(BaseModel):
    question_id: int
    question_index: int
    title: str


class AssignmentProgressAbnormalQuestion(AssignmentProgressQuestionRef):
    submission_id: int
    status: str | None = None
    grading_status: str | None = None


class AssignmentProgressStudentRow(BaseModel):
    student_id: int
    username: str | None = None
    real_name: str | None = None
    student_no: str | None = None
    status: Literal["not_started", "partial", "completed"]
    submitted_count: int
    question_count: int
    missing_questions: list[AssignmentProgressQuestionRef] = Field(default_factory=list)
    abnormal: bool = False
    abnormal_count: int = 0
    abnormal_questions: list[AssignmentProgressAbnormalQuestion] = Field(default_factory=list)
    last_submission_at: datetime | None = None
    in_current_roster: bool = True


class AssignmentProgressGroupRead(BaseModel):
    assignment_id: int
    group: Literal["all", "not_started", "partial", "completed", "abnormal"]
    page: int
    page_size: int
    total: int
    as_of: datetime
    question_count: int
    zero_questions: bool = False
    summary: TeacherAssignmentProgressRead
    roster_basis: Literal["live", "offering_inactive", "unassigned"] = "live"
    roster_recoverable: bool = False
    partial_roster: bool = False
    outside_roster_submitters: int = 0
    items: list[AssignmentProgressStudentRow] = Field(default_factory=list)
