"""异议处理请求的扩展契约：保留原动作枚举，新增结果修订与十进制定点校验。"""
from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from app.schemas.appeals import AppealHandle


class AppealActionRequest(AppealHandle):
    """教师处理异议。

    ``expected_result_revision`` 对 AI 目标改分为必填（服务层校验，避免破坏
    旧实验/练习目标的调用）；其他动作可选。所有新调整分数均为最多四位小数。
    """

    expected_result_revision: int | None = Field(default=None, ge=0)
    score: Decimal | None = Field(default=None, ge=0, decimal_places=4)
    functional_score: Decimal | None = Field(default=None, ge=0, le=60, decimal_places=4)
    robustness_score: Decimal | None = Field(default=None, ge=0, le=10, decimal_places=4)
    algorithm_score: Decimal | None = Field(default=None, ge=0, le=20, decimal_places=4)
    quality_score: Decimal | None = Field(default=None, ge=0, le=10, decimal_places=4)
    final_score_100: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=4)
