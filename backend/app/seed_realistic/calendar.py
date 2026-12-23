# -*- coding: utf-8 -*-
"""以参考时间为锚点的多学期教学日历。

默认参考日期在当前学期内时使用自然学期日历；若参考日期落入寒暑假/学期外，
使用“模拟教学周”模式（保持真实时间连续与当前活动有效，并在批次摘要记录）。
所有存储时间均为 UTC（与应用数据库口径一致）；活动按北京时间习惯生成后换算。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def _utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def _monday_on_or_after(d: date) -> date:
    return d + timedelta(days=(7 - d.weekday()) % 7)


def _monday_on_or_before(d: date) -> date:
    return d - timedelta(days=d.weekday())


def beijing_to_utc(d: date, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """把北京时间（Asia/Shanghai, UTC+8）的某日时刻转换为 UTC naive/aware 之前的基。"""
    return datetime(d.year, d.month, d.day, hour, minute, second, tzinfo=BEIJING).astimezone(timezone.utc)


@dataclass
class TermCalendar:
    key: str
    code: str
    name: str
    start_date: date
    end_date: date
    status: str
    enrollment_start: date
    enrollment_end: date
    midterm_start: date
    midterm_end: date
    midterm_review: date
    final_start: date
    final_end: date
    grading_start: date
    grading_end: date
    makeup_start: date
    makeup_end: date
    archive_date: date
    total_weeks: int = 18
    simulated: bool = False

    def day(self, d: date, hour: int = 10, minute: int = 0) -> datetime:
        return datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc)

    def start_dt(self, hour: int = 0) -> datetime:
        return self.day(self.start_date, hour)

    def end_dt(self, hour: int = 23, minute: int = 59) -> datetime:
        return self.day(self.end_date, hour, minute)

    def current_week(self, anchor: datetime) -> int:
        """1-based 教学周；课程开始前返回 0，超过总周数返回 total_weeks。"""
        today = anchor.astimezone(BEIJING).date()
        if today < self.start_date:
            return 0
        week = (today - self.start_date).days // 7 + 1
        return max(0, min(self.total_weeks, week))

    def week_date(self, week: int, weekday: int = 0) -> date:
        return self.start_date + timedelta(days=(max(1, week) - 1) * 7 + weekday)


def _term_from_start(key: str, start: date, status: str, simulated: bool = False) -> TermCalendar:
    end = start + timedelta(days=18 * 7 - 1)  # 18 周
    midterm_week = 9
    mid_start = start + timedelta(days=(midterm_week - 1) * 7)
    final_week = 18
    final_start = start + timedelta(days=(final_week - 1) * 7)
    final_end = final_start + timedelta(days=4)
    is_spring = start.month in (2, 3)
    year = start.year if not (is_spring and start.month >= 8) else start.year
    if is_spring:
        code = f"{year - 1}-{year}-2"
        name = f"{year - 1}-{year} 学年第二学期（春季）"
    else:
        code = f"{year}-{year + 1}-1"
        name = f"{year}-{year + 1} 学年第一学期（秋季）"
    return TermCalendar(
        key=key, code=code, name=name, start_date=start, end_date=end, status=status,
        enrollment_start=start - timedelta(days=10), enrollment_end=start + timedelta(days=3),
        midterm_start=mid_start, midterm_end=mid_start + timedelta(days=4),
        midterm_review=mid_start + timedelta(days=7),
        final_start=final_start, final_end=final_end,
        grading_start=final_start + timedelta(days=2), grading_end=end + timedelta(days=5),
        makeup_start=end + timedelta(days=10), makeup_end=end + timedelta(days=13),
        archive_date=end + timedelta(days=21), total_weeks=18, simulated=simulated,
    )


def _nominal_span(anchor_date: date) -> tuple[date, date, str]:
    """返回包含 anchor 所在学年的两个自然学期候选：(秋季起点, 春季起点, 当前季节)。"""
    y = anchor_date.year
    autumn_start = _monday_on_or_after(date(y, 9, 1))
    spring_start = _monday_on_or_after(date(y, 2, 18))
    if anchor_date >= spring_start - timedelta(days=14) and anchor_date <= spring_start + timedelta(days=18 * 7):
        return date(y - 1, 9, 1), spring_start, "spring"
    if anchor_date >= autumn_start - timedelta(days=14) and anchor_date <= autumn_start + timedelta(days=18 * 7):
        return autumn_start, date(y + 1, 2, 18), "autumn"
    # 不在自然学期窗口内：按日期选择最近的秋季或春季作为“名义当前学期”
    if anchor_date.month >= 2 and anchor_date.month <= 7:
        return _monday_on_or_after(date(y, 9, 1)), spring_start, "spring"
    return autumn_start, _monday_on_or_after(date(y + 1, 2, 18)), "autumn"


@dataclass
class AcademicCalendar:
    anchor: datetime
    closed: TermCalendar
    current: TermCalendar
    future: TermCalendar | None
    simulated: bool

    @property
    def terms(self) -> list[TermCalendar]:
        out = [self.closed, self.current]
        if self.future is not None:
            out.append(self.future)
        return out

    @property
    def current_week(self) -> int:
        return self.current.current_week(self.anchor)


def build_calendar(anchor: datetime, *, term_count: int = 3) -> AcademicCalendar:
    anchor_bj = anchor.astimezone(BEIJING)
    anchor_date = anchor_bj.date()
    y = anchor_date.year
    autumn = _monday_on_or_after(date(y, 9, 1))
    spring = _monday_on_or_after(date(y, 2, 18))

    def in_window(start: date) -> bool:
        return start - timedelta(days=21) <= anchor_date <= start + timedelta(days=18 * 7 - 1)

    current_start = None
    if in_window(autumn) and (not in_window(spring) or anchor_date >= autumn):
        current_start = autumn
    elif in_window(spring):
        current_start = spring
    simulated = current_start is None
    if simulated:
        # 模拟教学周：锚点落在第 10 周周三附近，既有已结束期中也有进行中任务
        current_start = _monday_on_or_before(anchor_date - timedelta(days=9 * 7 + 2))
        current = _term_from_start("current", current_start, "active", simulated=True)
        closed_start = current_start - timedelta(days=18 * 7 + 21)
    else:
        current = _term_from_start("current", current_start, "active", simulated=False)
        closed_start = current_start - timedelta(days=18 * 7 + 28)
        if current_start == spring:
            # 上学期秋季起点取前一年 9 月
            closed_start = spring - timedelta(days=18 * 7 + 28 - 14)
    if current_start.month in (2, 3):
        closed_start = _monday_on_or_after(date(current_start.year - 1, 9, 1))
    else:
        closed_start = _monday_on_or_after(date(current_start.year, 2, 18))
    closed = _term_from_start("closed", closed_start, "closed", simulated=False)
    future = None
    if term_count >= 3:
        if current_start.month in (2, 3):
            future_start = _monday_on_or_after(date(current_start.year, 9, 1))
        else:
            future_start = _monday_on_or_after(date(current_start.year + 1, 2, 18))
        future = _term_from_start("future", future_start, "planned", simulated=False)
    return AcademicCalendar(anchor=anchor, closed=closed, current=current, future=future, simulated=simulated)
