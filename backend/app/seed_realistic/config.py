# -*- coding: utf-8 -*-
"""规模配置、批次标识与目标数据库安全校验。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from urllib.parse import urlparse

CATALOG_VERSION = "realistic-1"

SCALE_PROFILES: dict[str, dict] = {
    "small": {
        "name": "small",
        "admins": 2,
        "teachers": 6,
        "students": 100,
        "majors": 3,
        "admin_classes": 4,
        "course_titles": 8,
        "offerings": 14,
        "terms": 2,
        "practice_problems": 80,
        "practice_ai_problems": 4,
        "modules": 16,
        "staged_modules": 4,
        "templates": 16,
        "assignments_target": 40,
        "exams_target": 14,
        "quizzes_target": 12,
        "makeups_target": 3,
        "announcements_target": 24,
        "materials_target": 24,
        "detail_factor": 0.35,
    },
    "standard": {
        "name": "standard",
        "admins": 3,
        "teachers": 20,
        "students": 600,
        "majors": 6,
        "admin_classes": 18,
        "course_titles": 22,
        "offerings": 48,
        "terms": 3,
        "practice_problems": 320,
        "practice_ai_problems": 8,
        "modules": 50,
        "staged_modules": 10,
        "templates": 50,
        "assignments_target": 160,
        "exams_target": 42,
        "quizzes_target": 42,
        "makeups_target": 8,
        "announcements_target": 90,
        "materials_target": 130,
        "detail_factor": 1.0,
    },
    "large": {
        "name": "large",
        "admins": 4,
        "teachers": 80,
        "students": 3600,
        "majors": 7,
        "admin_classes": 84,
        "course_titles": 22,
        "offerings": 220,
        "terms": 3,
        "practice_problems": 700,
        "practice_ai_problems": 16,
        "modules": 80,
        "staged_modules": 20,
        "templates": 80,
        "assignments_target": 720,
        "exams_target": 160,
        "quizzes_target": 160,
        "makeups_target": 28,
        "announcements_target": 220,
        "materials_target": 320,
        "detail_factor": 6.0,
    },
}


@dataclass(frozen=True)
class RealisticConfig:
    scale: str
    seed: int
    reference_date: date
    anchor: datetime
    fixed_reference: bool
    force_fixture: bool = True
    profile: dict | None = None

    @classmethod
    def build(cls, *, scale: str, seed: int, reference_date: str | None, force_fixture: bool = True) -> "RealisticConfig":
        scale = (scale or "standard").strip().lower()
        if scale not in SCALE_PROFILES:
            raise ValueError(f"未知规模档位: {scale}（可选: {', '.join(SCALE_PROFILES)}）")
        if seed is None or int(seed) <= 0:
            raise ValueError("--seed 必须是正整数")
        now = datetime.now(timezone.utc)
        if reference_date is None or str(reference_date).strip().lower() in ("now", "today"):
            ref_date = now.date()
            anchor = now
            fixed = False
        else:
            ref_date = date.fromisoformat(str(reference_date).strip())
            anchor = datetime(ref_date.year, ref_date.month, ref_date.day, 12, 0, 0, tzinfo=timezone.utc)
            fixed = True
        return cls(
            scale=scale,
            seed=int(seed),
            reference_date=ref_date,
            anchor=anchor,
            fixed_reference=fixed,
            force_fixture=force_fixture,
            profile=dict(SCALE_PROFILES[scale]),
        )

    @property
    def ref_code(self) -> str:
        return self.reference_date.isoformat()

    @property
    def batch_id(self) -> str:
        raw = f"{CATALOG_VERSION}|{self.seed}|{self.scale}|{self.ref_code}"
        return "rs-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    @property
    def config_hash(self) -> str:
        payload = {
            "catalog": CATALOG_VERSION,
            "seed": self.seed,
            "scale": self.scale,
            "reference_date": self.ref_code,
            "fixed_reference": self.fixed_reference,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def as_dict(self) -> dict:
        return asdict(self)


class SafetyError(RuntimeError):
    """目标数据库不满足隔离测试环境要求。"""


def _masked_url(database_url: str) -> str:
    try:
        from sqlalchemy.engine import make_url

        u = make_url(database_url)
        return f"{u.drivername}://{u.username or ''}@{(u.host or '')}:{u.port or ''}/{u.database or ''}"
    except Exception:
        return "数据库连接（已隐藏凭据）"


def assert_safe_target(settings) -> dict:
    """在写入前校验数据库目标；不满足隔离条件直接拒绝。只读，不连接网络。"""
    env = str(getattr(settings, "environment", "") or "").lower()
    if env == "production":
        raise SafetyError("拒绝在 production 环境执行仿真数据生成")
    database_url = str(getattr(settings, "database_url", "") or "")
    if not database_url:
        raise SafetyError("未配置数据库连接")
    allow_remote = os.environ.get("DAI_SEED_REALISTIC_ALLOW_REMOTE", "").strip() == "1"
    allow_db = os.environ.get("DAI_SEED_REALISTIC_ALLOW_DB", "").strip()
    masked = _masked_url(database_url)
    if database_url.startswith("sqlite"):
        if ":memory:" in database_url or database_url.rstrip("/").endswith("sqlite:"):
            # 测试内存库允许
            return {"environment": env, "database": "sqlite-memory", "masked": masked}
        dbname = database_url.rsplit("/", 1)[-1]
        if not re.search(r"(test|realistic|demo|tmp|temp|pytest)", dbname, re.I) and allow_db != dbname:
            raise SafetyError(
                f"SQLite 目标文件名 {dbname!r} 不像隔离测试库；如确认请设置 DAI_SEED_REALISTIC_ALLOW_DB={dbname}"
            )
        return {"environment": env, "database": dbname, "masked": masked}
    try:
        from sqlalchemy.engine import make_url

        url = make_url(database_url)
    except Exception as exc:
        raise SafetyError(f"无法解析数据库连接: {exc}") from exc
    host = (url.host or "").lower()
    dbname = url.database or ""
    local_hosts = {"localhost", "127.0.0.1", "::1", "mysql", "dai-mysql"}
    if host not in local_hosts and not allow_remote:
        raise SafetyError(
            f"数据库主机 {host!r} 不是本机地址；拒绝写入。如确认是隔离测试库请设置 DAI_SEED_REALISTIC_ALLOW_REMOTE=1"
        )
    if not dbname:
        raise SafetyError("数据库连接缺少数据库名")
    if not re.search(r"(realistic|demo|test|qa|dev|tmp)", dbname, re.I) and allow_db != dbname:
        raise SafetyError(
            f"数据库名 {dbname!r} 不像隔离演示/测试库；如确认请设置 DAI_SEED_REALISTIC_ALLOW_DB={dbname}"
        )
    if dbname in ("mysql", "information_schema", "performance_schema", "sys"):
        raise SafetyError("拒绝写入 MySQL 系统库")
    return {
        "environment": env,
        "dialect": url.get_backend_name(),
        "host": host,
        "port": url.port or 3306,
        "database": dbname,
        "user": url.username,
        "masked": masked,
    }


def resolve_reference_date(value: str | None) -> date:
    return RealisticConfig.build(scale="small", seed=1, reference_date=value).reference_date
