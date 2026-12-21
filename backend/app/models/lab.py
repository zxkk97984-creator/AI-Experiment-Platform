"""Versioned lab configuration, durable jobs and append-only grade history."""
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.mysql import MEDIUMTEXT

from app.database import Base
from app.models import TimestampMixin


# ── 分关学习状态常量（规格 §3.2 / §5.5 / §6.2） ──────────────────────────────
# 学习进度（LabStageProgress.status）
STAGE_PROGRESS_STATUSES = (
    "locked",
    "available",
    "in_progress",
    "failed",
    "passed",
    "teacher_confirmed",
    "stale",
)
# 检查尝试（LabStageAttempt.status）
STAGE_ATTEMPT_STATUSES = ("pending", "running", "passed", "failed", "error", "superseded")
# 尝试来源：自动触发 / 学生手工重试 / 教师确认或撤销
STAGE_ATTEMPT_SOURCES = ("auto", "manual", "teacher")
# 恢复批次（LabRecovery.status）
RECOVERY_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
# 学习反馈（LabStageFeedback.status）
STAGE_FEEDBACK_STATUSES = ("queued", "running", "ready", "failed", "stale")
# 运行环境状态（LabRecord.runtime_state）：尚未创建 / 就绪 / 需要恢复 / 不可用
RUNTIME_STATES = ("none", "ready", "restore_required", "unavailable")
# LabRun.kind 新增任务类型（无需 DDL：kind 为自由字符串，评分/检查按前缀分流）
LAB_RUN_STAGE_CHECK = "stage_check"
LAB_RUN_STAGE_FEEDBACK = "stage_feedback"


def _status_in(column: str, values: tuple[str, ...]) -> str:
    """跨 SQLite/MySQL 的 IN 约束文本；常量与 DDL 共用一份定义避免漂移。"""
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class LabAssessment(TimestampMixin, Base):
    __tablename__ = "lab_assessments"
    __table_args__ = (UniqueConstraint("entry_key", "version", name="uq_lab_assessment_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_key: Mapped[str] = mapped_column(String(80), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(24), default="draft")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    template_version_id: Mapped[int | None] = mapped_column(ForeignKey("notebook_template_versions.id"))
    template_draft_revision: Mapped[int | None] = mapped_column(Integer)
    template_draft_hash: Mapped[str | None] = mapped_column(String(64))
    config_hash: Mapped[str | None] = mapped_column(String(64))
    validated_hash: Mapped[str | None] = mapped_column(String(64))
    validation_run_id: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabRecord(TimestampMixin, Base):
    __tablename__ = "lab_records"
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    generation: Mapped[int] = mapped_column(Integer, default=0)
    selected_submission_id: Mapped[int | None] = mapped_column(ForeignKey("experiment_submissions.id"))
    # ── 分关学习状态（规格 §6.2） ─────────────────────────────
    # 进度版本：关卡进度/失效在同一事务内 +1；写接口用 expected_progression_revision 做并发控制
    progression_revision: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    # 内核会话代次：证据只认同代次内核采集的观察值，内核重建后 +1
    kernel_generation: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    # 运行环境状态（§3.2）：none / ready / restore_required / unavailable
    runtime_state: Mapped[str] = mapped_column(
        String(24), default="none", server_default="none"
    )
    # 当前恢复批次：逻辑引用 lab_recoveries.id（避免与 LabRecovery.record_id 形成循环外键）
    active_recovery_id: Mapped[int | None] = mapped_column(Integer)


class LabRun(TimestampMixin, Base):
    __tablename__ = "lab_runs"
    __table_args__ = (
        UniqueConstraint("owner_id", "request_key", name="uq_lab_run_request"),
        UniqueConstraint("active_student_id", name="uq_lab_active_student"),
        Index("ix_lab_run_queue", "status", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    record_id: Mapped[int | None] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    assessment_id: Mapped[int | None] = mapped_column(ForeignKey("lab_assessments.id"))
    submission_id: Mapped[int | None] = mapped_column(ForeignKey("experiment_submissions.id"), index=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("lab_dataset_versions.id"))
    artifact_id: Mapped[int | None] = mapped_column(ForeignKey("lab_artifacts.id"))
    active_student_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    device: Mapped[str] = mapped_column(String(16), default="cpu")
    resources: Mapped[dict] = mapped_column(JSON, default=dict)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    logs: Mapped[str] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"), default="")
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabSubmission(TimestampMixin, Base):
    __tablename__ = "lab_submissions"
    submission_id: Mapped[int] = mapped_column(ForeignKey("experiment_submissions.id"), primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    artifact_id: Mapped[int | None] = mapped_column(ForeignKey("lab_artifacts.id"))
    current_run_id: Mapped[int | None] = mapped_column(Integer, index=True)
    published_grade_id: Mapped[int | None] = mapped_column(Integer)
    submission_hash: Mapped[str] = mapped_column(String(64))
    quota_charged: Mapped[bool] = mapped_column(Boolean, default=True)
    review_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str | None] = mapped_column(String(2000))


class LabGradeRevision(TimestampMixin, Base):
    __tablename__ = "lab_grade_revisions"
    __table_args__ = (
        CheckConstraint("total >= 0 AND total <= 100", name="ck_lab_grade_range"),
        UniqueConstraint("run_id", name="uq_lab_grade_revision_run"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("experiment_submissions.id"), index=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("lab_runs.id"))
    source: Mapped[str] = mapped_column(String(20))
    total: Mapped[float] = mapped_column(Float)
    items: Mapped[list] = mapped_column(JSON, default=list)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    breakdown: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    feedback: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str | None] = mapped_column(String(2000))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabRegradeBatch(TimestampMixin, Base):
    __tablename__ = "lab_regrade_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    offering_id: Mapped[int | None] = mapped_column(ForeignKey("course_offerings.id"))
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(24), default="running")
    reason: Mapped[str] = mapped_column(String(2000))
    submission_ids: Mapped[list] = mapped_column(JSON, default=list)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabResourceLease(Base):
    """Single-host resource reservations shared by kernels and lab workers."""
    __tablename__ = "lab_resource_leases"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    token: Mapped[str] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(20))
    cpus: Mapped[float] = mapped_column(Float)
    memory_mb: Mapped[int] = mapped_column(Integer)
    gpu: Mapped[str | None] = mapped_column(String(80))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ── 分关学习：进度、检查尝试、恢复批次、学习反馈（规格 §6.2） ────────────────
#
# 数据库是任务与进度的事实源；Redis 只做唤醒与互斥。四张表全部按
# 「历史追加、当前状态独立」拆分：LabStageProgress 保存当前有效状态，
# LabStageAttempt 追加保存每次检查/教师决定，LabRecovery 保存恢复批次，
# LabStageFeedback 按输入摘要缓存 AI 学习反馈。


class LabStageAttempt(TimestampMixin, Base):
    """一次关卡检查尝试（自动触发 / 学生手工重试 / 教师确认或撤销）。

    - 自动检查按 ``(execution_id, stage_id, input_digest)`` 去重（§6.2）；
      同一执行 + 关卡 + 输入摘要只产生一行，重复投递返回旧行。
    - 手工请求按 ``(actor_id, client_request_id)`` 幂等；自动行两列为 NULL，
      依赖 SQL 唯一索引对 NULL 不参与去重的语义。
    - 历史只追加：旧结果晚到、教师放行与撤销都新增行，不覆盖已通过依据。
    """

    __tablename__ = "lab_stage_attempts"
    __table_args__ = (
        UniqueConstraint(
            "execution_id", "stage_id", "input_digest", name="uq_lab_stage_attempt_auto"
        ),
        UniqueConstraint(
            "actor_id", "client_request_id", name="uq_lab_stage_attempt_request"
        ),
        Index("ix_lab_stage_attempt_record_stage", "record_id", "stage_id", "created_at"),
        Index("ix_lab_stage_attempt_status", "status", "created_at"),
        CheckConstraint(
            _status_in("status", STAGE_ATTEMPT_STATUSES),
            name="ck_lab_stage_attempt_status",
        ),
        CheckConstraint(
            _status_in("source", STAGE_ATTEMPT_SOURCES),
            name="ck_lab_stage_attempt_source",
        ),
        CheckConstraint(
            "decision IS NULL OR decision IN ('confirm', 'revoke')",
            name="ck_lab_stage_attempt_decision",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    stage_id: Mapped[str] = mapped_column(String(64))
    # 触发本次检查的单元格执行；手工重试/教师决定可为 NULL
    execution_id: Mapped[int | None] = mapped_column(ForeignKey("kernel_executions.id"))
    # 采集证据时的内核会话代次；与 LabRecord.kernel_generation 不一致即证据作废
    kernel_generation: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16), default="auto")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # 输入摘要：关卡及前置代码摘要 + 配置/依赖摘要（规范化 JSON 的 sha256）
    input_digest: Mapped[str] = mapped_column(String(64))
    # 证据引用（execution_id / kernel_generation / checks）与证据内容摘要
    evidence_digest: Mapped[str | None] = mapped_column(String(64))
    evidence_ref: Mapped[dict] = mapped_column(JSON, default=dict)
    # 每项检查结果：{"checks": [{"id", "passed", "message"}], "summary": {...}}
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    decision: Mapped[str | None] = mapped_column(String(16))
    decision_reason: Mapped[str | None] = mapped_column(String(2000))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    client_request_id: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabStageProgress(TimestampMixin, Base):
    """学生每关的当前有效学习状态；``(record_id, stage_id)`` 唯一（§6.2）。

    - ``status`` ∈ 学习进度状态（§3.2）：locked/available/in_progress/failed/
      passed/teacher_confirmed/stale。
    - ``passed_attempt_id`` 指向当前通过依据（程序通过或教师确认）；证据失效时
      状态转为 ``stale`` 并保留 attempt 历史。
    """

    __tablename__ = "lab_stage_progress"
    __table_args__ = (
        UniqueConstraint(
            "record_id", "stage_id", name="uq_lab_stage_progress_record_stage"
        ),
        Index("ix_lab_stage_progress_record_status", "record_id", "status"),
        CheckConstraint(
            _status_in("status", STAGE_PROGRESS_STATUSES),
            name="ck_lab_stage_progress_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_lab_stage_progress_attempts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    stage_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="locked")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    latest_attempt_id: Mapped[int | None] = mapped_column(ForeignKey("lab_stage_attempts.id"))
    passed_attempt_id: Mapped[int | None] = mapped_column(ForeignKey("lab_stage_attempts.id"))
    # 当前通过依据对应的输入摘要；用于判断证据是否随代码/依赖变化而失效
    input_digest: Mapped[str | None] = mapped_column(String(64))
    stale_reason: Mapped[str | None] = mapped_column(String(80))


class LabRecovery(TimestampMixin, Base):
    """一次前置状态恢复批次：独立 ID、计划、执行游标、取消标志与幂等键（§5.5）。

    - ``status`` ∈ queued/running/succeeded/failed/cancelled。
    - ``active_record_id`` 在非终态时等于 ``record_id``、终态置 NULL；唯一约束
      保证同一记录同时只有一个活动恢复批次（与 LabRun.active_student_id 同法）。
    - 恢复批次通过现有 Kernel 执行队列推进，页面刷新后按 cursor 接续。
    """

    __tablename__ = "lab_recoveries"
    __table_args__ = (
        UniqueConstraint(
            "record_id", "client_request_id", name="uq_lab_recovery_request"
        ),
        UniqueConstraint("active_record_id", name="uq_lab_recovery_active_record"),
        Index("ix_lab_recovery_status_created", "status", "created_at"),
        CheckConstraint(
            _status_in("status", RECOVERY_STATUSES), name="ck_lab_recovery_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    active_record_id: Mapped[int | None] = mapped_column(ForeignKey("experiment_records.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    # 恢复目标关（恢复到该关之前的状态）；NULL 表示整份 Notebook
    target_stage_id: Mapped[str | None] = mapped_column(String(64))
    # 待重跑计划：[{"stage_id", "cell_ids", "code_digest"}]（按执行顺序）
    plan: Mapped[list] = mapped_column(JSON, default=list)
    # 执行游标：{"step_index": 0, "stage_id": ..., "cell_id": ...}
    cursor: Mapped[dict] = mapped_column(JSON, default=dict)
    current_execution_id: Mapped[int | None] = mapped_column(ForeignKey("kernel_executions.id"))
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0")
    )
    client_request_id: Mapped[str | None] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabStageFeedback(TimestampMixin, Base):
    """AI 学习反馈：按作答/证据/量表/模型配置摘要缓存（§4.4 / §6.3）。

    - ``(record_id, stage_id, input_digest)`` 唯一：同一输入只生成一次；
      学生修改后旧反馈转 ``stale``，新输入生成新行。
    - ``is_current`` 标记每关最新一代反馈，学生端读取时直接取当前行。
    - AI 异常不阻塞程序过关：程序检查通过后关卡照常解锁，反馈行独立失败。
    """

    __tablename__ = "lab_stage_feedback"
    __table_args__ = (
        UniqueConstraint(
            "record_id", "stage_id", "input_digest", name="uq_lab_stage_feedback_digest"
        ),
        Index("ix_lab_stage_feedback_stage_created", "record_id", "stage_id", "created_at"),
        CheckConstraint(
            _status_in("status", STAGE_FEEDBACK_STATUSES),
            name="ck_lab_stage_feedback_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("lab_assessments.id"))
    stage_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("lab_runs.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    input_digest: Mapped[str] = mapped_column(String(64))
    # 模型配置摘要：换模型/换量表后旧反馈不复用
    model_digest: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), default=""
    )
    # 结构化反馈：{"items": [{"criterion_id", "comment"}], "model": {...}}
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    is_current: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0")
    )
    error_code: Mapped[str | None] = mapped_column(String(80))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabWizardDraft(Base):
    __tablename__ = "lab_wizard_drafts"
    owner_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[dict] = mapped_column(JSON, nullable=False)
