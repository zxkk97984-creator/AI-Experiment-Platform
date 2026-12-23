# -*- coding: utf-8 -*-
"""组织架构、用户账号与学生个体画像。"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AdministrativeClass,
    AdministrativeClassMembership,
    Major,
    User,
)
from app.security import hash_password

from .content_courses import (
    ADMIN_DEFS, COURSES, MAJORS, TEACHER_DEFS, SURNAMES, COMPOUND_SURNAMES,
    GIVEN_CHARS, NICKNAME_CN, NICKNAME_EN,
)
from .content_people import ARCHETYPES, KEY_PERSONAS, KPI_NICK_BY_ARCHETYPE
from .rng import make_rng

logger = logging.getLogger("dai.seed_realistic.people")

STANDARD_CLASSES = [
    ("AI-2023-01", "AI", 2023, 34), ("CS-2023-01", "CS", 2023, 32),
    ("DS-2023-01", "DS", 2023, 36), ("SE-2023-01", "SE", 2023, 30),
    ("AI-2024-01", "AI", 2024, 36), ("CS-2024-01", "CS", 2024, 34),
    ("DS-2024-01", "DS", 2024, 36), ("SE-2024-01", "SE", 2024, 32),
    ("IS-2024-01", "IS", 2024, 32),
    ("AI-2025-01", "AI", 2025, 28), ("AI-2025-02", "AI", 2025, 24),
    ("CS-2025-01", "CS", 2025, 30), ("DS-2025-01", "DS", 2025, 32),
    ("SE-2025-01", "SE", 2025, 28), ("IS-2025-01", "IS", 2025, 26),
    ("AI-2026-01", "AI", 2026, 32), ("AI-2026-02", "AI", 2026, 24),
    ("CS-2026-01", "CS", 2026, 20), ("DS-2026-01", "DS", 2026, 34),
    ("IOT-2026-01", "IOT", 2026, 20),
]

SMALL_CLASSES = [
    ("AI-2024-01", "AI", 2024, 23), ("CS-2024-01", "CS", 2024, 22),
    ("AI-2025-01", "AI", 2025, 22), ("DS-2025-01", "DS", 2025, 18),
    ("DS-2026-01", "DS", 2026, 15),
]

MAJOR_BY_CODE = {m["code"]: m for m in MAJORS}
MAJOR_INDEX = {m["code"]: idx + 1 for idx, m in enumerate(MAJORS)}
ARCHETYPE_ORDER = list(ARCHETYPES.keys())


def plan_classes(cfg) -> list[dict]:
    profile = cfg.profile
    major_codes = [m["code"] for m in MAJORS[: profile["majors"]]]
    if cfg.scale == "small":
        raw = [item for item in SMALL_CLASSES if item[1] in major_codes]
    elif cfg.scale == "standard":
        raw = list(STANDARD_CLASSES)
    else:
        # large：全部专业 × 4 个年级 × 3 个平行班，共 84 个行政班
        majors = major_codes[:7]
        years = (2023, 2024, 2025, 2026)
        combos = [(m, y, p) for y in years for m in majors for p in (1, 2, 3)]
        raw = []
        total = int(profile["students"])
        base = total // len(combos)
        remainder = total - base * len(combos)
        for idx, (m, y, p) in enumerate(combos):
            code = f"{m}-{y}-{p:02d}"
            raw.append((code, m, y, base + (1 if idx < remainder else 0)))
    classes: list[dict] = []
    for code, major_code, year, size in raw:
        major = MAJOR_BY_CODE[major_code]
        parallel = int(code.rsplit("-", 1)[-1])
        classes.append({
            "code": code, "name": f"{major['name']} {year} 级 {parallel} 班",
            "major": major_code, "entry_year": year, "size": size,
            "status": "active", "key_personas": [],
        })
    # 归档历史班级（学生不足/无在读）
    if cfg.scale != "small":
        first = classes[0]
        classes.append({
            "code": f"{first['major']}-2022-01", "name": f"{MAJOR_BY_CODE[first['major']]['name']} 2022 级 1 班",
            "major": first["major"], "entry_year": 2022, "size": 0, "status": "archived", "key_personas": [],
        })
    return classes


def _make_name(rng, used: set[str], allow_duplicate: bool = False) -> str:
    for _ in range(80):
        if rng.chance(0.04):
            surname = rng.choice(COMPOUND_SURNAMES)
        else:
            surname = rng.choice(SURNAMES)
        length = 1 if rng.chance(0.38) else 2
        given = "".join(rng.choice(GIVEN_CHARS) for _ in range(length))
        name = surname + given
        if allow_duplicate or name not in used:
            used.add(name)
            return name
    # 兜底：追加一个不常用但合法的汉字
    return surname + "".join(rng.choice(GIVEN_CHARS) for _ in range(2)) + "安"


def _profile_for(cfg, username: str, archetype: str, persona: dict | None, major_code: str) -> dict:
    base = dict(ARCHETYPES[archetype])
    rng = make_rng(cfg.seed, "profile", username)
    for key in ("ability", "start_ability", "growth", "discipline", "procrastination", "initiative",
                "persistence", "practice", "theory_bias", "exam_stability", "exam_anxiety",
                "missing_rate", "retry", "burst", "early_finish", "feedback_reading",
                "appeal_tendency", "weekday_pref"):
        value = base.get(key, 0.5)
        jitter = rng.uniform(-0.05, 0.05)
        base[key] = max(0.01, min(0.99, value + jitter))
    base["archetype"] = archetype
    base["label"] = ARCHETYPES[archetype]["label"]
    base["username"] = username
    base["major"] = major_code
    flags = tuple(persona.get("flags", ())) if persona else ()
    base["flags"] = flags
    base["practice_attempted"] = int(persona.get("practice_attempted", -1)) if persona else -1
    base["practice_solved"] = int(persona.get("practice_solved", -1)) if persona else -1
    base["opt_in"] = bool(persona.get("opt_in")) if persona else rng.chance(0.34)
    base["streak_target"] = int(persona.get("streak_target", 0)) if persona else 0
    base["joined_days_ago"] = int(persona.get("joined_days_ago", 0)) if persona else 0
    # 个体化偏好
    base["hour_pref"] = rng.weighted([("morning", 0.24), ("afternoon", 0.27), ("evening", 0.38), ("night", 0.11)])
    base["weekend_bias"] = rng.uniform(0.65, 1.25)
    base["carelessness"] = rng.uniform(0.05, 0.35) * (1.0 if "theory_strong" not in flags else 1.3)
    if "theory_strong" in flags:
        base["theory_bias"] = 0.55
        base["hands_on_bias"] = -0.45
    elif "hands_strong" in flags:
        base["theory_bias"] = -0.45
        base["hands_on_bias"] = 0.5
    else:
        base["theory_bias"] = rng.uniform(-0.15, 0.15)
        base["hands_on_bias"] = rng.uniform(-0.12, 0.18)
    base["course_interest"] = {}
    for course in COURSES:
        interest = 0.78 + rng.uniform(-0.22, 0.28)
        if major_code in course.get("majors", []):
            interest += 0.12
        base["course_interest"][course["code"]] = round(max(0.35, min(1.3, interest)), 3)
    return base


def create_people(db: Session, cfg, ctx, classes: list[dict]) -> dict:
    """创建管理员、教师、学生、行政班成员，并返回内存索引。"""
    rng_master = make_rng(cfg.seed, "people")
    password_plain = ctx["password"]
    admin_hash = hash_password(password_plain)
    teacher_hash = hash_password(password_plain)
    student_hash = hash_password(password_plain)

    admins: dict[str, User] = {}
    for username, real_name, focus in ADMIN_DEFS[: cfg.profile["admins"]]:
        created_at = cfg.anchor - timedelta(days=rng_master.randint(520, 760), hours=rng_master.randint(1, 8))
        user = User(
            username=username, real_name=real_name, role="admin", status="active",
            department="教务处" if "academic" in username else "信息中心",
            password_hash=admin_hash, must_change_password=False,
            created_at=created_at, updated_at=created_at,
            password_changed_at=created_at + timedelta(days=rng_master.randint(1, 5)),
        )
        db.add(user)
        db.flush()
        admins[username] = user
        user.__dict__["_focus"] = focus

    teachers: dict[str, User] = {}
    for idx, (username, real_name, style, department, focus, main_major) in enumerate(TEACHER_DEFS[: cfg.profile["teachers"]]):
        created_at = cfg.anchor - timedelta(days=rng_master.randint(600, 1400), hours=rng_master.randint(1, 8))
        user = User(
            username=username, real_name=real_name, role="teacher", status="active",
            department=department, password_hash=teacher_hash, must_change_password=False,
            created_at=created_at, updated_at=created_at,
            password_changed_at=created_at + timedelta(days=rng_master.randint(1, 6)),
        )
        db.add(user)
        db.flush()
        teachers[username] = user
        user.__dict__["_style"] = style
        user.__dict__["_focus"] = focus
        user.__dict__["_index"] = idx

    # 班级计划在 org 中已建好；这里映射 code -> class dict (含 ORM 对象)
    class_by_code = {c["code"]: c for c in classes}
    major_objs = ctx["majors"]
    admins_by_major = {}

    # 重点人物分配：优先同专业同年级班级，不存在时同专业任意班级
    key_by_username = {p["username"]: p for p in KEY_PERSONAS}
    for klass in classes:
        klass.setdefault("members", [])
        klass.setdefault("used_seq", set())
    placed_personas: dict[str, dict] = {}
    available_majors = set(major_objs.keys())
    for persona in KEY_PERSONAS:
        if persona["major"] not in available_majors:
            continue
        candidates = [c for c in classes if c["status"] == "active" and c["major"] == persona["major"] and c["entry_year"] == persona["entry_year"]]
        if not candidates:
            candidates = [c for c in classes if c["status"] == "active" and c["major"] == persona["major"]]
        if not candidates and cfg.scale != "small":
            continue
        if not candidates:
            # small 场景：选同年级任意班
            candidates = [c for c in classes if c["status"] == "active" and c["entry_year"] == persona["entry_year"]] or [c for c in classes if c["status"] == "active"]
        if not candidates:
            continue
        cls = candidates[0]
        if len(cls["members"]) >= cls["size"]:
            # 找有容量的同专业班
            alt = [c for c in classes if c["status"] == "active" and c["major"] == persona["major"] and len(c["members"]) < c["size"]]
            if not alt:
                continue
            cls = alt[0]
        placed_personas[persona["username"]] = {**persona, "_class_code": cls["code"]}
        cls["key_personas"].append(persona)

    # 生成普通学生并填充班级
    used_names: set[str] = set()
    duplicate_names_allowed = 2
    students: list[dict] = []
    student_seq_by_class: dict[str, int] = {}
    student_by_username: dict[str, dict] = {}
    profiles: dict[str, dict] = {}

    def _student_no(cls, seq: int) -> str:
        year = cls["entry_year"]
        major_idx = MAJOR_INDEX.get(cls["major"], 9)
        parallel = int(cls["code"].rsplit("-", 1)[-1])
        return f"{year}{major_idx:02d}{parallel:02d}{seq:02d}"

    def _account_times(entry_year: int, is_key: bool, persona: dict | None, seq_seed):
        rng = make_rng(cfg.seed, "account-time", seq_seed)
        if persona and persona.get("joined_days_ago"):
            created = cfg.anchor - timedelta(days=persona["joined_days_ago"], hours=rng.randint(1, 9), minutes=rng.randint(3, 57))
            return created, created
        # 入学前后集中注册，但分散在若干天
        if entry_year >= 2026:
            base_day = datetime_date(cfg.term_start_year if False else cfg, entry_year)
        else:
            base_day = datetime_date(cfg, entry_year)
        created = base_day + timedelta(days=rng.randint(0, 16), hours=rng.randint(8, 21), minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
        changed = created + timedelta(hours=rng.randint(1, 72), minutes=rng.randint(2, 57))
        return created, changed

    def datetime_date(cfg_obj, year: int):
        # 入学年份的 8 月下旬（UTC 上午对应中国下午）
        from datetime import datetime, timezone
        day = 20 + (year * 7) % 8
        return datetime(year, 8, day, 1, 0, tzinfo=timezone.utc)

    # 先分配重点人物（保持稳定用户名）
    for persona in KEY_PERSONAS:
        info = placed_personas.get(persona["username"])
        if info is None:
            continue
        cls = class_by_code[info["_class_code"]]
        seq = 1
        while seq in cls["used_seq"]:
            seq += 1
        cls["used_seq"].add(seq)
        student_no = _student_no(cls, seq)
        created, changed = _account_times(cls["entry_year"], True, persona, persona["username"])
        profile = _profile_for(cfg, persona["username"], persona["archetype"], persona, cls["major"])
        nickname = None if persona["username"] in ("demo_zero_qi", "demo_silent_hou") else make_rng(cfg.seed, "nick", persona["username"]).choice(
            list(KPI_NICK_BY_ARCHETYPE.get(persona["archetype"], ("小星",))) + list(NICKNAME_CN[:6]) + list(NICKNAME_EN[:6])
        )
        status = "active"
        must_change = False
        temp_expires = None
        entry = {
            "username": persona["username"], "real_name": persona["real_name"],
            "student_no": student_no, "nickname": nickname, "class_code": cls["code"],
            "entry_year": cls["entry_year"], "major": cls["major"], "profile": profile,
            "created_at": created, "password_changed_at": changed, "status": status,
            "must_change_password": must_change, "temporary_password_expires_at": temp_expires,
            "is_key": True, "persona": persona,
        }
        students.append(entry)
        student_by_username[entry["username"]] = entry
        cls["members"].append(entry)
        profiles[entry["username"]] = profile

    # 再填充普通学生
    ordinary_index = 0
    for cls in classes:
        if cls["status"] != "active":
            continue
        need = cls["size"] - len(cls["members"])
        for _ in range(max(0, need)):
            ordinary_index += 1
            seed_key = f"ordinary-{cfg.scale}-{ordinary_index}"
            rng = make_rng(cfg.seed, "student", seed_key)
            archetype = rng.weighted([(key, ARCHETYPES[key]["share"]) for key in ARCHETYPE_ORDER])
            # 少量同名（合法，学号不同）
            allow_dup = duplicate_names_allowed > 0 and rng.chance(0.008) and len(used_names) > 10
            name_pool = list(used_names) if allow_dup else used_names
            if allow_dup:
                real_name = rng.choice(list(used_names))
                duplicate_names_allowed -= 1
            else:
                real_name = _make_name(rng, used_names)
            seq = 1
            while seq in cls["used_seq"]:
                seq += 1
            cls["used_seq"].add(seq)
            student_no = _student_no(cls, seq)
            username = student_no
            created, changed = _account_times(cls["entry_year"], False, None, username)
            status = "active"
            # 极少数停用历史账号
            if archetype == "rare" and rng.chance(0.35) and ordinary_index > 20:
                status = "disabled"
            must_change = False
            temp_expires = None
            if cls["entry_year"] == 2026 and rng.chance(0.42):
                must_change = True
                changed = None
                days = rng.randint(-12, 24)
                temp_expires = cfg.anchor + timedelta(days=days, hours=rng.randint(0, 20))
                if temp_expires <= created:
                    temp_expires = created + timedelta(days=3)
            elif rng.chance(0.02):
                must_change = True
                changed = None
                temp_expires = cfg.anchor - timedelta(days=rng.randint(1, 30))
            nickname = None
            roll = rng.random()
            if roll < 0.36:
                nickname = None
            elif roll < 0.5:
                nickname = f"{real_name[0]}.{real_name[-1].upper()}" if not real_name[-1].isascii() else f"{real_name[0]}.{real_name[-1]}"
            elif roll < 0.82:
                nickname = rng.choice(NICKNAME_CN + NICKNAME_EN)
            elif roll < 0.93:
                nickname = rng.choice(NICKNAME_CN + NICKNAME_EN) + str(rng.randint(1, 99))
            else:
                nickname = rng.choice(NICKNAME_CN + NICKNAME_EN) + rng.choice("_0123456789") + str(rng.randint(0, 9))
            profile = _profile_for(cfg, username, archetype, None, cls["major"])
            entry = {
                "username": username, "real_name": real_name, "student_no": student_no,
                "nickname": nickname, "class_code": cls["code"], "entry_year": cls["entry_year"],
                "major": cls["major"], "profile": profile, "created_at": created,
                "password_changed_at": changed, "status": status,
                "must_change_password": must_change, "temporary_password_expires_at": temp_expires,
                "is_key": False, "persona": None,
            }
            students.append(entry)
            student_by_username[username] = entry
            cls["members"].append(entry)
            profiles[username] = profile

    # 写入数据库
    admin_classes: dict[str, AdministrativeClass] = {}
    for cls in classes:
        major_obj = major_objs[cls["major"]]
        admin_class = AdministrativeClass(
            major_id=major_obj.id, code=cls["code"], name=cls["name"],
            entry_year=cls["entry_year"], status=cls["status"],
        )
        db.add(admin_class)
        db.flush()
        admin_classes[cls["code"]] = admin_class
        cls["admin_class_id"] = admin_class.id
        cls["admin_class"] = admin_class

    # 用户对象
    users_students: dict[str, User] = {}
    for entry in students:
        user = User(
            username=entry["username"], student_no=entry["student_no"], real_name=entry["real_name"],
            nickname=entry["nickname"], department=MAJOR_BY_CODE.get(entry["major"], {}).get("college"),
            role="student", status=entry["status"], password_hash=student_hash,
            must_change_password=entry["must_change_password"],
            password_changed_at=entry["password_changed_at"],
            temporary_password_expires_at=entry["temporary_password_expires_at"],
            created_at=entry["created_at"], updated_at=entry["created_at"],
        )
        db.add(user)
        db.flush()
        entry["user"] = user
        entry["user_id"] = user.id
        users_students[entry["username"]] = user

    # 行政班成员关系
    for cls in classes:
        admin_class = admin_classes[cls["code"]]
        for entry in cls["members"]:
            rng = make_rng(cfg.seed, "membership", entry["username"])
            joined = entry["created_at"] + timedelta(days=rng.randint(0, 5), hours=rng.randint(1, 20))
            status = "active"
            active_student_id = entry["user_id"]
            left_at = None
            # 跨班转入重点人物：先有一条已转出旧班记录，后写入当前班
            if "transfer_class" in entry["profile"].get("flags", ()):
                old_cls = next((c for c in classes if c["status"] == "active" and c["major"] == entry["major"] and c["code"] != cls["code"]), None)
                if old_cls is not None:
                    old_joined = entry["created_at"] + timedelta(days=1, hours=2)
                    old_left = cfg.anchor - timedelta(days=25, hours=rng.randint(1, 8))
                    old_row = AdministrativeClassMembership(
                        administrative_class_id=admin_classes[old_cls["code"]].id,
                        student_id=entry["user_id"], active_student_id=None,
                        status="transferred", joined_at=old_joined, left_at=old_left,
                    )
                    db.add(old_row)
                    db.flush()
                joined = cfg.anchor - timedelta(days=24, hours=rng.randint(1, 10))
            row = AdministrativeClassMembership(
                administrative_class_id=admin_class.id, student_id=entry["user_id"],
                active_student_id=active_student_id, status=status, joined_at=joined, left_at=left_at,
            )
            db.add(row)
            db.flush()
            entry["admin_membership_id"] = row.id

    # 归档班的历史移除成员（2 名停用/延期学生的历史关系）
    archived = next((c for c in classes if c["status"] == "archived"), None)
    if archived is not None:
        disabled = [e for e in students if e["status"] == "disabled"][:2]
        for entry in disabled:
            row = AdministrativeClassMembership(
                administrative_class_id=admin_classes[archived["code"]].id,
                student_id=entry["user_id"], active_student_id=None, status="removed",
                joined_at=entry["created_at"] + timedelta(days=10),
                left_at=cfg.anchor - timedelta(days=180),
            )
            db.add(row)
            db.flush()

    db.flush()
    logger.info("用户：管理员 %s、教师 %s、学生 %s（重点 %s）", len(admins), len(teachers), len(students),
                sum(1 for s in students if s["is_key"]))
    return {
        "admins": admins, "teachers": teachers, "students": students,
        "student_by_username": student_by_username, "users_students": users_students,
        "profiles": profiles, "classes": classes, "class_by_code": class_by_code,
        "admin_classes": admin_classes, "teachers_by_username": teachers,
    }
