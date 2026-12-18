"""考试时间模式语义与短窗口预检。

* ``unified``（统一收卷）：交卷时间 = min(入场时间 + 时长, end_at)，
  ``end_at`` 字段语义是「统一收卷时间」。
* ``per_student``（每人独立计时）：交卷时间 = 入场时间 + 时长，
  ``end_at`` 字段语义是「最晚入场时间」，已入场者仍享完整时长。

最早入场者在统一收卷模式下可能只剩很短时间；这里给出可计算的最早入场者
可用时长、示例与修正建议。预检只读、无副作用；是否保留短窗口由调用方显式
确认（``acknowledge_short_window``），不改变既有创建/发布默认行为。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.services.time_utils import as_utc


def _number(value: float) -> int | float:
    rounded = round(float(value), 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def _fmt(value: float) -> str:
    return str(_number(value))


def build_exam_timing_precheck(
    *,
    timing_mode: str = "unified",
    duration_minutes: int = 60,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
) -> dict:
    mode = "per_student" if timing_mode == "per_student" else "unified"
    unified = mode == "unified"
    duration = max(1, int(duration_minutes or 60))
    start = as_utc(start_at)
    end = as_utc(end_at)

    errors: list[dict] = []
    window_minutes: float | None = None
    if start is not None and end is not None:
        window_minutes = (end - start).total_seconds() / 60.0
        if window_minutes <= 0:
            errors.append(
                {
                    "code": "EXAM_WINDOW_INVALID",
                    "message": "结束时间必须晚于开始时间",
                    "fields": ["end_at"],
                }
            )
    valid = not errors

    if unified:
        field_label_end = "统一收卷时间"
        mode_label = "统一收卷"
        semantics = {
            "start_at": "开考时间；此时起可入场。",
            "end_at": "统一收卷时间；所有未交卷考生到此时间统一结束，交卷时间 = min(入场时间 + 考试时长, 统一收卷时间)。",
            "duration_minutes": "考试时长；早入场者仍可能因统一收卷时间提前结束。",
        }
        expiry_formula = "min(入场时间 + 考试时长, 统一收卷时间)"
        if start is not None:
            nominal_expiry = start + timedelta(minutes=duration)
            if end is not None and window_minutes is not None and window_minutes > 0:
                earliest_expiry = min(nominal_expiry, end)
                available = max((earliest_expiry - start).total_seconds() / 60.0, 0.0)
            elif end is not None and window_minutes is not None and window_minutes <= 0:
                earliest_expiry = end
                available = 0.0
            else:
                earliest_expiry = nominal_expiry
                available = float(duration)
            earliest_entry: datetime | None = start
        else:
            earliest_expiry = None
            available = float(duration)
            earliest_entry = None
        short_window = bool(
            valid and start is not None and end is not None and available < duration - 1e-9
        )
    else:
        field_label_end = "最晚入场时间"
        mode_label = "每人独立计时"
        semantics = {
            "start_at": "开考时间；此时起可入场。",
            "end_at": "最晚入场时间；此后不可开始考试，已入场考生交卷时间 = 入场时间 + 考试时长（仍可用完整时长）。",
            "duration_minutes": "考试时长；每位考生从入场起独立计时。",
        }
        expiry_formula = "入场时间 + 考试时长"
        earliest_entry = start
        earliest_expiry = start + timedelta(minutes=duration) if start is not None else None
        available = float(duration)
        short_window = False

    lost = max(float(duration) - available, 0.0)
    example = None
    warnings: list[dict] = []
    suggestions: dict = {"keep_duration": None, "extend_window": None, "keep_short_window": None}
    if short_window and start is not None and window_minutes is not None:
        offset = min(10.0, max(0.0, window_minutes - 1.0)) if window_minutes >= 1 else 0.0
        remaining = max(window_minutes - offset, 0.0)
        example_entry = start + timedelta(minutes=offset)
        example_expiry = min(example_entry + timedelta(minutes=duration), end)
        example = {
            "entry_at": example_entry,
            "expires_at": example_expiry,
            "remaining_minutes": _number(remaining),
            "entry_offset_minutes": _number(offset),
        }
        message = (
            f"准时入场最多 {_fmt(available)} 分钟；开考后 {_fmt(offset)} 分钟入场仅剩 "
            f"{_fmt(remaining)} 分钟，比计划时长 {duration} 分钟少 {_fmt(lost)} 分钟。"
        )
        warnings.append(
            {
                "code": "EXAM_SHORT_WINDOW",
                "message": message,
                "available_minutes": _number(available),
                "duration_minutes": duration,
                "lost_minutes": _number(lost),
            }
        )
        suggested_duration = max(1, int(available // 1))
        suggestions = {
            "keep_duration": {
                "duration_minutes": suggested_duration,
                "label": f"把考试时长改为 {suggested_duration} 分钟",
            },
            "extend_window": {
                "end_at": start + timedelta(minutes=duration),
                "label": f"把{field_label_end}延长到开考后 {duration} 分钟",
            },
            "keep_short_window": {
                "acknowledge_short_window": True,
                "label": f"保留 {_fmt(available)} 分钟短窗口",
            },
        }

    return {
        "timing_mode": mode,
        "timing_mode_label": mode_label,
        "field_labels": {
            "start_at": "开考时间",
            "duration_minutes": "考试时长",
            "end_at": field_label_end,
        },
        "field_semantics": semantics,
        "expiry_formula": expiry_formula,
        "duration_minutes": duration,
        "start_at": start,
        "end_at": end,
        "window_minutes": _number(window_minutes) if window_minutes is not None else None,
        "earliest_entrant": {
            "entry_at": earliest_entry,
            "expires_at": earliest_expiry,
            "available_minutes": _number(available),
            "nominal_duration_minutes": duration,
            "lost_minutes": _number(lost),
        },
        "available_minutes": _number(available),
        "example": example,
        "short_window": short_window,
        "requires_acknowledgement": short_window,
        "acknowledge_param": "acknowledge_short_window",
        "warnings": warnings,
        "errors": errors,
        "valid": valid,
        "suggestions": suggestions,
    }
