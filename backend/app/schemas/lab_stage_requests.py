"""分关学习写接口请求契约（规格 §6.3）。

所有会改变状态的请求都携带版本与幂等键：

- ``client_request_id``：操作者维度幂等（``LabStageAttempt`` /
  ``LabRecovery`` 唯一约束兜底）；
- ``expected_record_revision``：作答版本（并发保存/执行冲突 → 409
  ``RECORD_REVISION_CONFLICT``）；
- ``expected_progression_revision``：关卡进度版本（教师决定/重试检查 →
  409 ``PROGRESSION_REVISION_CONFLICT``）。
"""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _VersionedRequest(StrictModel):
    client_request_id: UUID
    expected_record_revision: int = Field(ge=1)
    expected_progression_revision: int = Field(default=0, ge=0)


class StageCheckRetryRequest(_VersionedRequest):
    """使用当前有效证据重试本关检查（幂等）。"""


class StageDecisionRequest(_VersionedRequest):
    """教师确认或撤销确认某关（必须填写原因并绑定输入摘要）。"""

    action: Literal["confirm", "revoke"]
    reason: str = Field(min_length=1, max_length=2000)
    input_digest: str = Field(default="", max_length=64)
    student_id: int | None = Field(default=None, gt=0)


class RecoveryCreateRequest(_VersionedRequest):
    """创建前置状态恢复批次。"""

    target_stage_id: str | None = Field(default=None, max_length=64)
    # 运行环境仍标记就绪时显式重建需要 force（避免误触整份代码重跑）。
    force: bool = False


class RecoveryCancelRequest(StrictModel):
    """取消恢复批次（前端可不带请求体；带版本时做并发校验）。"""

    client_request_id: UUID | None = None
    expected_record_revision: int | None = Field(default=None, ge=1)
    expected_progression_revision: int | None = Field(default=None, ge=0)


class GenerateStageChecksRequest(StrictModel):
    """生成待教师确认的检查规则草稿（AI 未启用时返回明确禁用错误）。"""

    stage_ids: list[str] = Field(default_factory=list, max_length=30)
    requirements: str = Field(default="", max_length=12000)


class ReferenceNotebookRequest(StrictModel):
    """参考 Notebook 导入的附加选项（文件通过 multipart 上传）。"""

    apply_to_draft: bool = True


class RecoveryRead(BaseModel):
    id: int
    record_id: int
    status: str
    target_stage_id: str | None = None
    cursor: dict = Field(default_factory=dict)
    total_cell_ids: int = 0
    cancel_requested: bool = False
    error_code: str | None = None
    error_message: str | None = None
    started_at: object | None = None
    finished_at: object | None = None


__all__ = [
    "GenerateStageChecksRequest",
    "RecoveryCancelRequest",
    "RecoveryCreateRequest",
    "RecoveryRead",
    "ReferenceNotebookRequest",
    "StageCheckRetryRequest",
    "StageDecisionRequest",
    "StrictModel",
]
