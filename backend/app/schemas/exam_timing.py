"""考试时间窗口预检契约（新增模块，不改共享 schemas/__init__.py）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.time_utils import as_utc


class ExamTimingPrecheckRequest(BaseModel):
    timing_mode: Literal["unified", "per_student"] = "unified"
    duration_minutes: int = Field(default=60, ge=1)
    start_at: datetime | None = None
    end_at: datetime | None = None

    _normalize_schedule = field_validator("start_at", "end_at")(as_utc)
