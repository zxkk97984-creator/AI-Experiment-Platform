"""异步单元格执行任务——MySQL 是唯一事实源，Redis 只做唤醒。

一次单元格执行 = 一行 kernel_executions；worker 通过 lease_token/lease_until
租约认领并续期，终态转换全部走带 token 的 CAS，旧 worker 无法覆盖新结果。

分关学习扩展（规格 §5.1 / §5.2）：执行行同时保存分关上下文 ``stage_id`` 与
本次执行采集的结构化观察证据 ``evidence``（另存规范化摘要 ``evidence_digest``）。
证据只服务过程检查，不能由学生上传；正式评分仍使用冻结提交。
"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import TimestampMixin

# 非终态（可被认领/恢复）与终态（不再变更）
ACTIVE_EXECUTION_STATUSES = ("queued", "running", "recovering")
TERMINAL_EXECUTION_STATUSES = ("succeeded", "timeout", "failed", "cancelled")

# ── 分关执行证据契约（KernelExecution.evidence，规格 §5.1 / §5.2） ───────────
# 结构（backend-core 与 kernel-runtime 共用，字段变更需同步 ADR-004）：
# {
#   "schema_version": 1,
#   "cell_id": str,
#   "status": "succeeded" | "error" | "timeout" | "cancelled" | "kernel_lost",
#   "kernel_generation": int,
#   "execution_time_ms": int,
#   "truncated": bool,
#   "error_code": str | null,
#   "error_message": str | null,
#   "observations": [
#       {"id": str, "kind": str, "ok": bool,
#        "value": any,          # ok=true 时存在
#        "error": str,          # ok=false 时存在
#        "error_type": str}     # ok=false 时存在
#   ],
#   "recorded_at": "ISO-8601"
# }
# evidence_digest = sha256(canonical JSON: sort_keys + separators=(',', ':'))
# 队列侧强制每次关卡结构化证据 <= 1 MiB，文本观察 <= 32 KiB；截断时
# evidence["truncated"]=true，依赖完整数据的规则进入证据不足状态。
KERNEL_EVIDENCE_SCHEMA_VERSION = 1
KERNEL_EVIDENCE_STATUSES = ("succeeded", "error", "timeout", "cancelled", "kernel_lost")
KERNEL_EVIDENCE_MAX_BYTES = 1024 * 1024
KERNEL_EVIDENCE_TEXT_LIMIT = 32 * 1024


class KernelExecution(TimestampMixin, Base):
    __tablename__ = "kernel_executions"
    __table_args__ = (
        # 同一记录内 client_request_id 幂等：重复点击返回同一行（NULL 不参与去重）
        UniqueConstraint("record_id", "client_request_id", name="uq_kernel_execution_request"),
        Index("ix_kernel_execution_queue", "status", "created_at"),
        Index("ix_kernel_execution_record", "record_id", "status"),
        CheckConstraint(
            "status IN ('queued', 'running', 'recovering', 'succeeded',"
            " 'timeout', 'failed', 'cancelled')",
            name="ck_kernel_execution_status",
        ),
        CheckConstraint("timeout_seconds > 0", name="ck_kernel_execution_timeout"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("experiment_records.id"), index=True)
    cell_id: Mapped[str] = mapped_column(String(80))
    # 代码必须落库：worker 与 API 进程分离，不能依赖请求内存
    code: Mapped[str] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"))
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    client_request_id: Mapped[str | None] = mapped_column(String(64))
    # 准入时冻结的超时配置（模板版本发布后不可变，快照保证 worker 判定一致）
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120, server_default=text("120"))
    # 准入时的作答/授课上下文，完成时复核，运行期间变更则拒绝落结果
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    outputs: Mapped[list] = mapped_column(JSON, default=list)
    execution_time_ms: Mapped[int | None] = mapped_column(Integer)
    execution_count: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(80))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    # 内核无响应被销毁重建时为 True（内存变量与导入已丢失，必须从头重跑）
    state_lost: Mapped[bool] = mapped_column(Boolean, default=False)
    # ── 分关学习上下文与结构化证据（规格 §5.1 / §5.2 / §6.2） ──
    # 所属关卡：由服务端按触发块计算，学生端不可写
    stage_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # 本次执行采集的观察证据（结构见模块顶部契约）；非分关执行保持 NULL
    evidence: Mapped[dict | None] = mapped_column(JSON, default=dict)
    # evidence 规范化 JSON（sort_keys + 紧凑分隔符）的 sha256；用于自动检查去重
    evidence_digest: Mapped[str | None] = mapped_column(String(64))
    node_id: Mapped[str | None] = mapped_column(String(80))
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
