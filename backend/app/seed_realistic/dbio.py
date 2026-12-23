# -*- coding: utf-8 -*-
"""批量写入与内存分页/活动时间辅助。"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import Base

BEIJING = timezone(timedelta(hours=8))


class BulkWriter:
    """为高明细表预分配主键并批量 INSERT；仅用于已确认空库的本批次表。"""

    def __init__(self, db: Session, chunk: int = 800):
        self.db = db
        self.chunk = chunk
        self._next: dict[str, int] = {}

    def _start(self, table):
        if table.name not in self._next:
            pk = list(table.primary_key.columns)
            if len(pk) != 1:
                raise ValueError(f"复合主键表不支持 BulkWriter: {table.name}")
            current = self.db.scalar(select(func.coalesce(func.max(pk[0]), 0)))
            self._next[table.name] = int(current or 0) + 1
        value = self._next[table.name]
        return value

    def insert(self, table_name: str, rows: list[dict]) -> list[int]:
        if not rows:
            return []
        table = Base.metadata.tables[table_name]
        pk_cols = list(table.primary_key.columns)
        if len(pk_cols) != 1:
            raise ValueError(f"复合主键表不支持 BulkWriter: {table_name}")
        pk_name = pk_cols[0].name
        pk_type = pk_cols[0].type
        if pk_type.python_type is str:
            payload = [dict(row) for row in rows]
            for start_idx in range(0, len(payload), self.chunk):
                batch = payload[start_idx:start_idx + self.chunk]
                self.db.execute(table.insert(), batch)
            return [row.get(pk_name) for row in payload]
        start = self._start(table)
        ids = list(range(start, start + len(rows)))
        self._next[table_name] = start + len(rows)
        payload = []
        for rid, row in zip(ids, rows):
            if pk_name in row and row[pk_name] is None:
                item = dict(row)
                item[pk_name] = rid
            elif pk_name not in row:
                item = {pk_name: rid, **row}
            else:
                item = row
            payload.append(item)
        for start_idx in range(0, len(payload), self.chunk):
            batch = payload[start_idx:start_idx + self.chunk]
            self.db.execute(table.insert(), batch)
        return ids


def activity_hour(rng, profile: dict) -> int:
    """按高校学生作息生成北京时间小时（0-23），结合个人偏好与自然分钟秒。"""
    base_buckets = [
        (3, 0, 5), (4, 6, 7), (22, 8, 11), (8, 12, 13), (25, 14, 17),
        (29, 18, 21), (9, 22, 23),
    ]
    pref = profile.get("hour_pref", "evening") if profile else "evening"
    weights = []
    for weight, lo, hi in base_buckets:
        bonus = 1.0
        if pref == "morning" and 8 <= lo <= 12:
            bonus = 1.5
        elif pref == "afternoon" and 14 <= lo <= 17:
            bonus = 1.5
        elif pref == "evening" and 18 <= lo <= 21:
            bonus = 1.55
        elif pref == "night" and (lo >= 22 or hi <= 0):
            bonus = 1.6
        weights.append((weight * bonus, (lo, hi)))
    total = sum(w for w, _ in weights)
    roll = rng.random() * total
    acc = 0.0
    chosen = (18, 21)
    for weight, bucket in weights:
        acc += weight
        if roll <= acc:
            chosen = bucket
            break
    return rng.randint(chosen[0], chosen[1])


def sample_beijing_datetime(rng, profile, start_utc: datetime, end_utc: datetime,
                            *, prefer_weekend: bool = False) -> datetime:
    """在 [start_utc, end_utc] 内按亚洲/上海作息采样一个 UTC 时间点。"""
    if end_utc <= start_utc:
        return start_utc
    span_days = max(1, int((end_utc - start_utc).total_seconds() // 86400))
    weekend_bias = profile.get("weekend_bias", 1.0) if profile else 1.0
    if prefer_weekend:
        weekend_bias *= 1.4
    # 拒绝采样：按星期权重选日，再按小时分布选时刻
    start_bj = start_utc.astimezone(BEIJING)
    end_bj = end_utc.astimezone(BEIJING)
    for _ in range(24):
        day_offset = rng.randint(0, span_days)
        day = (start_bj.date() + timedelta(days=day_offset))
        is_weekend = day.weekday() >= 5
        weight = weekend_bias if is_weekend else (1.2 - 0.15 * weekend_bias + 0.15)
        if rng.random() > min(1.0, max(0.15, weight * 0.72)):
            continue
        hour = activity_hour(rng, profile)
        minute = rng.randint(0, 59)
        second = rng.randint(0, 59)
        local = datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=BEIJING)
        utc = local.astimezone(timezone.utc)
        if start_utc <= utc <= end_utc:
            return utc
    # 兜底：窗口内随机秒
    total = int((end_utc - start_utc).total_seconds())
    return start_utc + timedelta(seconds=rng.randint(0, max(0, total)))


def utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value
