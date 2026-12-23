# -*- coding: utf-8 -*-
"""自主练习题库、评分版本、刷题轨迹、统计快照、徽章与榜单数据。"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.practice import (
    PracticeBadgeAward, PracticeBoardPreference, PracticeProblem, PracticeSettings,
    PracticeStudentStat, PracticeSubmission, PracticeUsageLog,
)
from app.models import CodeGrade, QuestionRubric, User
from app.services import grading_version_service as gv
from app.services import practice_service, practice_stats_service
from app.services.grading_values import encode_value
from app.services.score_merger import merge_scores

from .content_courses import COURSES
from .content_people import COURSE_INTEREST_HINTS
from .dbio import BulkWriter
from .rng import make_rng
from .tasks import TASKS

logger = logging.getLogger("dai.seed_realistic.practice")

COURSE_DEF_BY_CODE = {c["code"]: c for c in COURSES}
SOLVED_THRESHOLD = 60.0
ATTEMPT_DIST = [(1, 30), (2, 27), (3, 20), (4, 13), (5, 7), (6, 3)]
PRACTICE_AI_EVAL = [
    "实现思路正确，核心功能完整，边界条件处理到位，代码结构清晰。",
    "主体逻辑正确，但对空输入或重复元素的处理还有遗漏，建议补充边界判断。",
    "能够通过大部分功能用例，边界用例失败较多，建议检查循环终止条件与返回类型。",
    "代码结构基本完整，但运行存在错误，未能通过核心功能测试，请本地调试后重新提交。",
    "当前实现与题目要求存在偏差，隐藏用例通过率较低，建议重新阅读输入输出约定。",
]


def _as_utc(value: datetime) -> datetime:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _utc_dt(d: date, hour: int = 12, minute: int = 0, second: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, second, tzinfo=timezone.utc)


def _practice_cases(cases: list[dict], *, limit: int | None = None) -> list[dict]:
    out = []
    rows = cases[:limit] if limit is not None else cases
    for case in rows:
        out.append({
            "id": case["id"],
            "input": encode_value(tuple(case["args"])),
            "expected": encode_value(case["expected"]),
            "compare": {"kind": "literal"},
        })
    return out


def _encoded_binary_cases(task: dict, *, old_subset: bool = False) -> list[dict]:
    cases = task["hidden_cases"][:-1] if old_subset else task["hidden_cases"]
    out = []
    for idx, case in enumerate(cases):
        out.append({
            "id": case["id"],
            "input": encode_value(tuple(case["args"])),
            "expected": encode_value(case["expected"]),
            "compare": {"kind": "literal"},
        })
    return out


def _prefixed_cases(task: dict, prefix: str, cases: list[dict] | None = None) -> list[dict]:
    rows = task["hidden_cases"] if cases is None else cases
    out = []
    for idx, case in enumerate(rows):
        out.append({
            "id": f"{prefix}-{idx + 1}",
            "input": encode_value(tuple(case["args"])),
            "expected": encode_value(case["expected"]),
            "compare": {"kind": "literal"},
        })
    return out


def _create_version(db, problem: PracticeProblem, payload: dict, mode: str, actor_id: int,
                    rubric_id: int | None = None, context: dict | None = None):
    version = gv.create_draft(
        db, question_kind="practice_problem", question_id=problem.id, payload=payload,
        entry_function=problem.function_name, rubric_id=rubric_id, source_kind="manual",
        execution_mode="data_v1", grading_mode_snapshot=mode,
        context_snapshot=context or {"title": problem.title, "source": "realistic_seed"},
        actor_id=actor_id, commit=False,
    )
    gv.confirm_version(db, version, actor_id=actor_id, confirm_isolated_case_v2=True)
    gv.activate_version(db, version, actor_id=actor_id)
    gv.set_question_current_version(db, question_kind="practice_problem", question_id=problem.id, version_id=version.id)
    return version


def _practice_rubric(db, problem: PracticeProblem, task: dict, actor_id: int, cfg):
    rubric_json = {
        "rubric_version": 1, "question_type": "自主练习编程题",
        "learning_objective": task["description"],
        "explicit_requirements": [f"实现 {task['function_name']} 函数", "通过全部隐藏用例并处理边界情况"],
        "teacher_constraints": ["不得修改评测入口或绕过测试", "保持函数签名与返回类型一致"],
        "accepted_strategies": ["允许等价算法实现", "允许使用标准库与题目环境允许的包"],
        "algorithm_criteria": [
            {"id": "A1", "name": "核心功能实现", "points": 10, "description": "功能用例通过"},
            {"id": "A2", "name": "算法思路", "points": 6, "description": "思路合理"},
            {"id": "A3", "name": "边界与复杂度", "points": 4, "description": "边界完整"},
        ],
        "quality_criteria": [
            {"id": "Q1", "name": "可读性与命名", "points": 3, "description": "命名清晰"},
            {"id": "Q2", "name": "代码结构", "points": 3, "description": "结构清晰"},
            {"id": "Q3", "name": "重复与冗余", "points": 2, "description": "无明显冗余"},
            {"id": "Q4", "name": "接口与规范", "points": 2, "description": "遵守接口约定"},
        ],
        "uncertain_items": [],
    }
    snapshot = {"title": problem.title, "description": task["description"],
                "function_name": task["function_name"], "is_exam": False,
                "teacher_constraints": problem.teacher_constraints or {},
                "test_groups": problem.test_groups or [],
                "reference_solution": task["solution"]}
    source_hash = hashlib.sha256(json.dumps({k: v for k, v in snapshot.items() if k != "reference_solution"},
                                            ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    rubric = QuestionRubric(
        practice_problem_id=problem.id, version=1, status="locked",
        source_hash=source_hash, source_snapshot=snapshot, rubric_json=rubric_json,
        model_name="realistic-seed-fixture", raw_response=json.dumps(rubric_json, ensure_ascii=False),
        locked_at=cfg.anchor - timedelta(days=60),
    )
    db.add(rubric)
    db.flush()
    return rubric


# ═══════════════════════════════════════════════════════════════════
# 题库与评分版本
# ═══════════════════════════════════════════════════════════════════
def create_practice_bank(db: Session, cfg, ctx, people: dict) -> None:
    total_target = min(int(cfg.profile["practice_problems"]), len(TASKS))
    ai_count = min(int(cfg.profile.get("practice_ai_problems", 4)), max(1, total_target // 12))
    rng = make_rng(cfg.seed, "practice-bank")
    indices = list(range(len(TASKS)))
    rng.shuffle(indices)
    ai_indices = set(indices[:ai_count])
    det_indices = [i for i in indices[ai_count:]]
    det_indices.sort()
    det_count = total_target - ai_count
    det_tasks = [TASKS[i] for i in det_indices[:det_count]]
    ai_tasks = [TASKS[i] for i in sorted(ai_indices)]

    admins = people["admins"]
    admin_actor = admins.get("admin_lab") or admins.get("admin_ops") or next(iter(admins.values()))
    admin_ops = admins.get("admin_ops") or admin_actor
    anchor = cfg.anchor
    course_start = _utc_dt(ctx["calendar"].closed.start_date, 0)
    base_pub = min(course_start - timedelta(days=45), anchor - timedelta(days=420))
    if base_pub > anchor - timedelta(days=300):
        base_pub = anchor - timedelta(days=330)
    # 题目→作业题映射，用于 from_assignment 来源
    judge_by_task: dict[str, int] = {}
    for qrec in ctx.get("assignment_questions", []):
        if qrec["plan"]["status"] == "published":
            judge_by_task.setdefault(qrec["task"]["key"], qrec["question_id"])
    # 选题时间与热度：少数最新题目只有少量提交，另留 3 道近期新题几乎无人提交
    det_pub_dates: dict[str, datetime] = {}
    newest_n = min(10, max(2, len(det_tasks) // 20))
    for idx, task in enumerate(det_tasks):
        r = make_rng(cfg.seed, "practice-pubdate", task["key"])
        if idx >= len(det_tasks) - newest_n:
            # 最近 22 天发布的新题
            pub = anchor - timedelta(days=2 + (idx % 20), hours=r.randint(1, 9), minutes=r.randint(0, 59))
        else:
            span_days = max(30, int((anchor - timedelta(days=35) - base_pub).days))
            offset = int((task["key"].__hash__() if False else r.randint(0, span_days)))
            # 按题目 key 稳定分散，避免 Python hash 随机化
            digest = int(hashlib.md5(task["key"].encode()).hexdigest()[:8], 16)
            offset = digest % span_days
            pub = base_pub + timedelta(days=offset, hours=r.randint(1, 10), minutes=r.randint(0, 59))
        det_pub_dates[task["key"]] = pub

    problem_records: list[dict] = []
    problems_orm: list[PracticeProblem] = []

    def add_problem(task: dict, *, ai: bool, idx: int) -> dict:
        r = make_rng(cfg.seed, "practice-problem", task["key"], "ai" if ai else "det")
        title = task["title"]
        if ai:
            title = f"{title}（AI 综合评分）"
        if len(title) > 200:
            title = title[:197] + "..."
        # 状态分布：draft 约 3%，archived 约 3%（保留管理端草稿/归档样本，
        # 同时保证已发布确定性题库足以覆盖刷题达人的高通过题量）
        status_roll = r.random()
        if not ai and status_roll < 0.03:
            status = "draft"
        elif not ai and status_roll < 0.06:
            status = "archived"
        else:
            status = "published"
        if ai:
            status = "published"
        if status == "draft":
            published_at = None
            archived_at = None
            created_at = anchor - timedelta(days=r.randint(1, 25), hours=r.randint(1, 8))
        else:
            if ai:
                published_at = anchor - timedelta(days=r.randint(12, 60), hours=r.randint(1, 8), minutes=r.randint(0, 50))
            else:
                published_at = det_pub_dates.get(task["key"]) or (base_pub + timedelta(days=r.randint(0, max(1, int((anchor - base_pub).days - 40)))))
            created_at = published_at - timedelta(days=r.randint(1, 12), hours=r.randint(0, 12))
            archived_at = (published_at + timedelta(days=r.randint(20, 70))) if status == "archived" else None
            if archived_at and archived_at > anchor:
                archived_at = anchor - timedelta(days=r.randint(3, 20))
        tags = list(task["tags"])
        if ai and "AI综合评分" not in tags:
            tags.append("AI综合评分")
        # 来源分布
        source_kind = "admin_made"
        source_judge_id = None
        roll = r.random()
        if not ai and roll < 0.2 and task["key"] in judge_by_task:
            source_kind = "from_assignment"
            source_judge_id = judge_by_task[task["key"]]
        elif roll > 0.9:
            source_kind = "ai_generated"
        prompt = task["prompt"]
        if ai:
            prompt = prompt + "\n\n> 本题为 AI 综合评分题：平台先执行确定性用例，再结合算法思路与代码质量给出综合得分。"
        problem = PracticeProblem(
            title=title, difficulty=task["difficulty"], tags=tags, prompt=prompt,
            starter_code=task["starter_code"],
            public_cases=_practice_cases(task["public_cases"]),
            hidden_tests=_practice_cases(task["hidden_cases"]),
            test_groups=([{"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60},
                          {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10}] if ai else []),
            time_limit_ms=10000, memory_limit_kb=262144,
            grading_mode="ai" if ai else "deterministic",
            teacher_constraints={"seed_realistic": True, "task_key": task["key"]},
            reference_solution=task["solution"], score_cap_rules=[],
            function_name=task["function_name"], source_kind=source_kind,
            source_judge_question_id=source_judge_id, status=status,
            total_attempts=0, distinct_solvers=0,
            created_by_id=admin_actor.id,
            published_at=published_at, archived_at=archived_at,
            created_at=created_at, updated_at=archived_at or published_at or created_at,
        )
        db.add(problem)
        db.flush()
        legacy_version_id = active_version_id = rubric_id = None
        old_version_id = None
        cutover_at = None
        if status != "draft":
            payload = {
                "schema_version": 2, "entry_function": task["function_name"],
                "execution_model": "isolated_case_v2",
                "binary_cases": _encoded_binary_cases(task), "groups": [],
            }
            # 少数题目产生历史旧版本（旧版本成绩保留但不计入当前榜）
            old_scenario = (not ai) and (status == "published") and (idx % max(25, len(det_tasks) // 6) == 3)
            if old_scenario and published_at is not None and (anchor - published_at).days > 40:
                old_payload = {
                    "schema_version": 2, "entry_function": task["function_name"],
                    "execution_model": "isolated_case_v2",
                    "binary_cases": _encoded_binary_cases(task, old_subset=True), "groups": [],
                }
                v1 = _create_version(db, problem, old_payload, "legacy", admin_ops.id,
                                     context={"title": problem.title, "source": "realistic_seed_old"})
                old_version_id = v1.id
                cutover_at = published_at + (anchor - published_at) * 0.55
                v2 = _create_version(db, problem, payload, "legacy", admin_ops.id,
                                     context={"title": problem.title, "source": "realistic_seed_update"})
                legacy_version_id = v2.id
                problem.current_grading_version_id = v2.id
            else:
                v1 = _create_version(db, problem, payload, "legacy", admin_ops.id)
                legacy_version_id = v1.id
                problem.current_grading_version_id = v1.id
            if ai:
                rubric = _practice_rubric(db, problem, task, admin_actor.id, cfg)
                rubric_id = rubric.id
                all_cases = _prefixed_cases(task, "F")
                edge_cases_src = task["hidden_cases"][-2:] if len(task["hidden_cases"]) >= 2 else task["hidden_cases"]
                edge = _prefixed_cases(task, "R", edge_cases_src)
                ai_payload = {
                    "schema_version": 2, "entry_function": task["function_name"],
                    "execution_model": "data_v1", "binary_cases": [],
                    "groups": [
                        {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60, "cases": all_cases},
                        {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10, "cases": edge},
                    ],
                }
                v_ai = _create_version(db, problem, ai_payload, "active", admin_actor.id, rubric_id=rubric.id,
                                       context={"title": problem.title, "source": "realistic_seed_ai"})
                active_version_id = v_ai.id
                problem.current_grading_version_id = v_ai.id
            problem.total_attempts = 0
            problem.distinct_solvers = 0
            db.flush()
        rec = {
            "problem": problem, "problem_id": problem.id, "task": task, "title": title,
            "difficulty": task["difficulty"], "tags": tags, "ai": ai, "status": status,
            "published_at": published_at, "created_at": created_at, "legacy_version_id": legacy_version_id,
            "active_version_id": active_version_id, "rubric_id": rubric_id,
            "old_version_id": old_version_id, "cutover_at": cutover_at,
            "hidden_cases": task["hidden_cases"], "public_cases": task["public_cases"],
            "topic": task["topic"], "variants": task["variants"],
        }
        problem_records.append(rec)
        problems_orm.append(problem)
        return rec

    for idx, task in enumerate(det_tasks):
        add_problem(task, ai=False, idx=idx)
    for idx, task in enumerate(ai_tasks):
        add_problem(task, ai=True, idx=idx + len(det_tasks))

    ctx["practice_problems"] = problem_records
    ctx["practice_problems_orm"] = problems_orm
    # 平台练习设置单行
    settings = PracticeSettings(
        id=1, grading_mode="deterministic", daily_submission_cap_per_student=50,
        daily_ai_budget_tokens=0, daily_ai_budget_amount=0.0, ai_amount_per_1k_tokens=0.01,
        max_concurrent_practice_jobs=2, updated_by_id=admin_ops.id,
        created_at=anchor - timedelta(days=120), updated_at=anchor - timedelta(days=30),
    )
    db.add(settings)
    db.flush()
    logger.info("自主练习题目：%s 道（确定性 %s，AI 综合 %s；含草稿 %s、归档 %s）",
                len(problem_records), sum(1 for p in problem_records if not p["ai"]),
                sum(1 for p in problem_records if p["ai"]),
                sum(1 for p in problem_records if p["status"] == "draft"),
                sum(1 for p in problem_records if p["status"] == "archived"))


# ═══════════════════════════════════════════════════════════════════
# 学生刷题计划与提交
# ═══════════════════════════════════════════════════════════════════
LONG_TAIL = [
    ("0", 0.12), ("1-5", 0.18), ("6-20", 0.22), ("21-50", 0.23),
    ("51-100", 0.12), ("101-180", 0.08), ("180+", 0.05),
]
BUCKET_RANGE = {
    "0": (0, 0), "1-5": (1, 5), "6-20": (6, 20), "21-50": (21, 50),
    "51-100": (51, 100), "101-180": (101, 180), "180+": (181, 285),
}
# 用于覆盖徽章/题数边界的学生（按用户名排序后挑选普通学生）
BOUNDARY_OVERRIDES = [
    {"solved": 10, "attempted": 13, "streak": 1},
    {"solved": 9, "attempted": 12, "streak": 2},
    {"solved": 49, "attempted": 56, "streak": 3},
    {"solved": 50, "attempted": 58, "streak": 6},
    {"solved": 50, "attempted": 57, "streak": 7},
    {"solved": 50, "attempted": 50, "streak": 0},
]


def _pick_boundary_students(ctx, people, count: int) -> list[str]:
    chosen = []
    for username in sorted(people["student_by_username"].keys()):
        entry = people["student_by_username"][username]
        if entry["is_key"] or entry["status"] != "active":
            continue
        # 优先选有旗舰课程的学生，保证练习数据贴近主展示课程
        enrolled = any(m["username"] == username for m in ctx["offerings"].get("cur-ai101-ai25", {}).get("roster", []))
        if enrolled:
            chosen.append(username)
            if len(chosen) >= count:
                break
    return chosen


def _target_attempted(cfg, profile: dict, rng, available_count: int, boundary: dict | None) -> tuple[int, int]:
    """返回 (attempted, solved)。"""
    if boundary is not None:
        att = min(available_count, boundary["attempted"])
        solved = min(att, boundary["solved"])
        return att, solved
    if profile.get("practice_attempted", -1) >= 0:
        att = min(available_count, int(profile["practice_attempted"]))
        solved = min(att, int(profile.get("practice_solved", 0)))
        return att, solved
    archetype = profile["archetype"]
    # 依据练习倾向调整长尾桶概率
    propensity = profile.get("practice", 0.4)
    pairs = []
    for bucket, share in LONG_TAIL:
        w = share
        if bucket in ("0", "1-5"):
            w *= max(0.35, 1.4 - propensity)
        elif bucket in ("51-100", "101-180", "180+"):
            w *= 0.45 + 1.7 * propensity
        if archetype in ("elite", "upper_mid") and bucket in ("51-100", "101-180", "180+"):
            w *= 1.35
        if archetype in ("low_engagement", "rare", "new_or_transfer") and bucket != "0":
            w *= 0.4 if bucket in ("1-5", "6-20") else 0.12
        if "practice_grinder" in profile.get("flags", ()):
            w *= 1.0
        if "theory_strong" in profile.get("flags", ()) and bucket in ("51-100", "101-180", "180+"):
            w *= 0.5
        if "practice_private" in profile.get("flags", ()):
            w *= 1.2
        pairs.append((bucket, w))
    bucket = rng.weighted(pairs)
    lo, hi = BUCKET_RANGE[bucket]
    if bucket == "0":
        return 0, 0
    hi = min(hi, available_count)
    if hi < lo:
        return max(0, hi), 0
    attempted = rng.randint(lo, hi)
    attempted = min(attempted, available_count)
    # 通过比例与能力/练习倾向相关
    ability = max(0.25, profile["ability"])
    ratio = 0.38 + 0.52 * ability + 0.12 * (propensity - 0.5) + rng.uniform(-0.08, 0.10)
    ratio = max(0.25, min(0.96, ratio))
    solved = int(round(attempted * ratio))
    solved = max(0, min(attempted, solved))
    return attempted, solved


def _select_problems(cfg, rng, student_key: str, profile: dict, candidates: list[dict],
                     count: int, *, max_pub_date: date) -> list[dict]:
    """按题目热度、专业偏好与难度用确定性加权采样（Efraimidis-Spirakis）选题。"""
    if count <= 0:
        return []
    eligible = [p for p in candidates if p["published_at"] is not None and p["published_at"].date() <= max_pub_date
                and p["status"] == "published" and not p["ai"]]
    if count > len(eligible):
        count = len(eligible)
    if count <= 0:
        return []
    major = profile.get("major", "AI")
    hints = COURSE_INTEREST_HINTS.get(major, ())
    interest_bias = 0.75 + 0.25 * profile.get("course_interest", {}).get("AI101", 1.0)
    # 全局热度：基础题/靠前题目更热，困难题与新题更冷
    weights = []
    for idx, p in enumerate(eligible):
        base = 0.55 + 1.45 * (1.0 + idx) ** -0.28
        if p["difficulty"] == "easy":
            base *= 1.35
        elif p["difficulty"] == "hard":
            base *= 0.55
        days_old = max(0, (cfg.anchor.date() - p["published_at"].date()).days)
        if days_old < 24:
            base *= 0.16 + 0.012 * days_old
        text = p["title"] + " " + p["topic"] + " " + " ".join(p["tags"])
        if any(h in text for h in hints):
            base *= 1.18 * interest_bias
        ability = profile["ability"]
        if ability < 0.5 and p["difficulty"] == "hard":
            base *= 0.35
        if ability > 0.85 and p["difficulty"] == "easy":
            base *= 0.78
        weights.append(max(0.02, base))
    # 生成确定性指数键
    keyed = []
    for p, w in zip(eligible, weights):
        u = rng.random()
        u = max(1e-9, min(1.0 - 1e-9, u))
        key = -math.log(u) / w
        keyed.append((key, p["problem_id"], p))
    keyed.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in keyed[:count]]


def _sample_solve_dates(rng, solved: int, start_date: date, end_date: date, profile: dict,
                        flags: tuple, streak_target: int) -> list[date]:
    """生成 solved 个首次通过日期（可重复日期），覆盖连续打卡/断签/近期波动等模式。"""
    if solved <= 0:
        return []
    span = (end_date - start_date).days
    if span < 0:
        return [end_date] * solved
    dates: list[date] = []
    if "broken_streak" in flags:
        # 历史上有 7 天连续打卡，但最近 20+ 天没有新通过
        block_end = end_date - timedelta(days=20)
        block_start = block_end - timedelta(days=6)
        for i in range(7):
            dates.append(block_start + timedelta(days=i))
        remaining = solved - len(dates)
        for _ in range(max(0, remaining)):
            d = start_date + timedelta(days=rng.randint(0, max(0, (block_start - start_date).days - 1)))
            if d.weekday() >= 5 and rng.chance(0.5):
                d = d - timedelta(days=2)
                if d < start_date:
                    d = start_date
            dates.append(d)
        dates.sort()
        return dates[:solved] if len(dates) >= solved else dates + [dates[-1]] * (solved - len(dates))
    if "stale_practice" in flags or "low_activity" in flags:
        # 较早活动，近期无活动
        end_cap = min(end_date, end_date)
        remaining = solved
        while remaining > 0:
            d = start_date + timedelta(days=rng.randint(0, max(0, span // 2)))
            dates.append(d)
            remaining -= 1
        dates.sort()
        return dates
    if streak_target > 0:
        t = min(streak_target, solved, span + 1)
        for i in range(t):
            dates.append(end_date - timedelta(days=t - 1 - i))
        remaining = solved - t
        early_span = (end_date - timedelta(days=t)).toordinal() - start_date.toordinal()
        for _ in range(max(0, remaining)):
            if early_span <= 0:
                dates.append(end_date - timedelta(days=t))
                continue
            offset = rng.randint(0, early_span)
            d = start_date + timedelta(days=offset)
            if d.weekday() >= 5 and rng.chance(0.55):
                d = d - timedelta(days=2)
                if d < start_date:
                    d = start_date
            dates.append(d)
        dates.sort()
        return dates
    # 普通/进步型/拖延型：按模型生成日期集合
    remaining = solved
    # 部分学生近期连续打卡
    if solved >= 10 and rng.chance(0.24):
        t = min(rng.randint(3, 9), solved, span + 1)
        for i in range(t):
            dates.append(end_date - timedelta(days=t - 1 - i))
        remaining -= t
    # 部分学生有过 7 天连续打卡
    if remaining >= 7 and rng.chance(0.20):
        block_end = end_date - timedelta(days=rng.randint(1, min(50, max(1, span))))
        block_start = block_end - timedelta(days=6)
        if block_start >= start_date:
            for i in range(7):
                dates.append(block_start + timedelta(days=i))
            remaining -= 7
    if "progress_curve" in flags or "recent_improve" in flags:
        # 近四周通过量明显提高
        recent_start = max(start_date, end_date - timedelta(days=27))
        recent_span = max(0, (end_date - recent_start).days)
        recent_n = min(remaining, max(1, int(solved * 0.45)))
        for _ in range(recent_n):
            dates.append(recent_start + timedelta(days=rng.randint(0, recent_span)))
        remaining -= recent_n
    if profile["archetype"] == "procrastinator" or "procrastinator" in flags:
        # 集中在若干突击日
        clusters = max(1, min(6, remaining // 4 or 1))
        centers = [start_date + timedelta(days=rng.randint(0, span)) for _ in range(clusters)]
        for _ in range(remaining):
            c = rng.choice(centers)
            dates.append(min(end_date, max(start_date, c + timedelta(days=rng.randint(-1, 1)))))
    else:
        # 工作日偏多 + 自然间隔，偶尔隔几天中断
        while remaining > 0:
            d = start_date + timedelta(days=rng.randint(0, span))
            if d.weekday() >= 5 and rng.chance(0.62):
                d = d - timedelta(days=2)
                if d < start_date:
                    d = start_date
            dates.append(d)
            remaining -= 1
    if not dates:
        dates = [end_date] * solved
    dates.sort()
    while len(dates) < solved:
        dates.append(dates[-1])
    return dates[:solved]


def _practice_time_on_date(rng, profile: dict, day: date, *, lo: datetime, hi: datetime) -> datetime:
    """在指定日期内采样练习提交时间（北京 08:05-23:55 => UTC 同日 00:05-15:55）。"""
    day_start = datetime(day.year, day.month, day.day, 0, 5, tzinfo=timezone.utc)
    day_end = datetime(day.year, day.month, day.day, 15, 55, tzinfo=timezone.utc)
    lo = max(lo, day_start)
    hi = min(hi, day_end)
    if hi <= lo:
        return lo
    pref = profile.get("hour_pref", "evening")
    buckets = [(0.04, 0, 1), (0.10, 1, 4), (0.24, 4, 8), (0.28, 8, 11), (0.24, 11, 14), (0.10, 14, 15)]
    if pref == "morning":
        buckets = [(0.16, 0, 2), (0.34, 2, 8), (0.20, 8, 11), (0.18, 11, 14), (0.12, 14, 15)]
    elif pref == "afternoon":
        buckets = [(0.05, 0, 2), (0.15, 2, 6), (0.30, 6, 10), (0.35, 10, 14), (0.15, 14, 15)]
    elif pref == "night":
        buckets = [(0.08, 0, 3), (0.12, 3, 7), (0.22, 7, 11), (0.30, 11, 14), (0.28, 14, 15)]
    total = sum(w for w, _, _ in buckets)
    roll = rng.random() * total
    acc = 0.0
    lo_h, hi_h = 8, 11
    for w, a, b in buckets:
        acc += w
        if roll <= acc:
            lo_h, hi_h = a, b
            break
    for _ in range(14):
        hour = rng.randint(lo_h, hi_h)
        dt = datetime(day.year, day.month, day.day, hour, rng.randint(0, 59), rng.randint(0, 59), tzinfo=timezone.utc)
        if lo <= dt <= hi:
            return dt
    span = int((hi - lo).total_seconds())
    if span <= 1:
        return lo
    return lo + timedelta(seconds=rng.randint(1, span - 1))


def _practice_result_details(task: dict, variant_passed: int, variant_outcomes: list[dict],
                             version_id: int, *, old_subset: bool = False) -> dict:
    total = len(variant_outcomes)
    cases = []
    for idx, outcome in enumerate(variant_outcomes):
        case_id = task["hidden_cases"][idx]["id"] if idx < len(task["hidden_cases"]) else f"c{idx + 1}"
        oc = outcome.get("outcome")
        cases.append({
            "id": case_id,
            "outcome": "passed" if oc == "passed" else ("wrong_answer" if oc == "wrong" else "runtime_error"),
            "reason": outcome.get("error"),
        })
    return {
        "groups": [{
            "id": "@binary", "dimension": "F", "max_score": 100.0,
            "passed": variant_passed, "failed": total - variant_passed,
            "platform_errors": [], "cases": cases, "binary": True,
            "earned": 100.0 if variant_passed == total else 0.0,
            "scored": True, "case_total": total,
        }],
        "platform_errors": [],
        "grading_version_id": version_id,
        "seed_fixture": True, "fixture_source": "realistic_seed_reference_variant",
        "error_type": None if variant_passed == total else ("runtime_error" if any(c["outcome"] == "runtime_error" for c in cases) else "wrong_answer"),
    }


def create_practice_submissions(db: Session, cfg, ctx, people: dict) -> dict:
    """生成自主练习提交、AI 评分 Fixture、统计重算、徽章、用量与公开榜偏好。"""
    profiles = people["profiles"]
    anchor = cfg.anchor
    anchor_date = cfg.reference_date
    writer = BulkWriter(db)
    problems = ctx["practice_problems"]
    det_problems = [p for p in problems if not p["ai"] and p["status"] == "published"]
    all_det = [p for p in problems if not p["ai"]]
    ai_problems = [p for p in problems if p["ai"] and p["status"] == "published"]
    if not det_problems:
        return {"submissions": 0}
    study_window_start = cfg.anchor - timedelta(days=270)
    term_start_dt = _utc_dt(ctx["calendar"].current.start_date, 0)
    closed_start_dt = _utc_dt(ctx["calendar"].closed.start_date, 0)

    # 选定边界覆盖学生
    boundary_students = _pick_boundary_students(ctx, people, len(BOUNDARY_OVERRIDES))
    boundary_map = {u: BOUNDARY_OVERRIDES[i] for i, u in enumerate(boundary_students)}

    # 统计每个学生的计划，串联 twin 同步
    student_entries = [e for e in people["students"] if e["status"] in ("active", "disabled")]
    twin_plan_holder: dict | None = None
    submissions_rows: list[dict] = []
    code_grade_rows: list[dict] = []
    usage_rows: dict[tuple[date, str, int, str], float] = {}
    preference_rows: list[dict] = []
    sub_counter = 0
    cg_counter = 0
    from sqlalchemy import func as sa_func
    next_sub_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(PracticeSubmission.id), 0))) or 0) + 1
    next_cg_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(CodeGrade.id), 0))) or 0) + 1
    next_pref_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(PracticeBoardPreference.id), 0))) or 0) + 1
    next_usage_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(PracticeUsageLog.id), 0))) or 0) + 1
    plan_summaries: dict[str, dict] = {}
    pref_added: set[str] = set()
    # 预先计算哪些学生参与练习（含 twin 同步计划）
    sorted_students = sorted(student_entries, key=lambda e: (not e["is_key"], e["username"]))

    def build_student_plan(entry: dict) -> dict | None:
        nonlocal sub_counter, cg_counter
        username = entry["username"]
        profile = profiles[username]
        flags = tuple(profile.get("flags", ()))
        if "zero_activity" in flags or "no_course" in flags:
            return None
        rng = make_rng(cfg.seed, "practice-plan", username)
        # 时间窗口
        created_date = (_as_utc(entry["created_at"])).date()
        if entry["profile"].get("joined_days_ago"):
            win_start = created_date + timedelta(days=1)
            win_end = anchor_date
        elif "stale_practice" in flags or "low_activity" in flags or "broken_streak" in flags:
            win_start = max((anchor - timedelta(days=260)).date(), created_date + timedelta(days=1))
            win_end = anchor_date - timedelta(days=42 if "low_activity" in flags else 0)
            if "broken_streak" in flags:
                win_end = anchor_date - timedelta(days=25)
        elif "one_practice" in flags:
            win_start = anchor_date - timedelta(days=20)
            win_end = anchor_date - timedelta(days=15)
        elif entry["entry_year"] >= 2026:
            win_start = max(created_date + timedelta(days=2), _utc_dt(ctx["calendar"].current.start_date, 0).date() - timedelta(days=3))
            win_end = anchor_date
        else:
            win_start = max((anchor - timedelta(days=270)).date(), created_date + timedelta(days=2))
            win_end = anchor_date
        if win_end < win_start:
            win_end = win_start
        # 针对 twin 同步：使用与罗一诺相同的随机计划种子
        plan_username = username
        if "tiebreak_twin" in flags:
            plan_username = "demo_tiebreak_luo"
        prng = make_rng(cfg.seed, "practice-plan-body", plan_username)
        boundary = boundary_map.get(username)
        target_att, target_solved = _target_attempted(cfg, profile, prng, len(det_problems), boundary)
        if "tiebreak_twin" in flags and twin_plan_holder is not None:
            target_att = twin_plan_holder["attempted"]
            target_solved = twin_plan_holder["solved"]
        # 旧版本场景题目若过早发布也没关系；按活动日期前可用
        selected = _select_problems(cfg, prng, plan_username, profile, det_problems, target_att,
                                    max_pub_date=win_end)
        attempted = len(selected)
        solved = min(target_solved, attempted)
        # 选择要“最终通过”的题目：按成功率排序取前 solved 道
        ability = _ability_for_practice(profile, flags, 1.0)
        scored_probs = []
        for p in selected:
            diff = {"easy": 0.0, "medium": 0.1, "hard": 0.22}.get(p["difficulty"], 0.1)
            text = p["title"] + " " + p["topic"] + " " + " ".join(p["tags"])
            interest = 1.0
            if any(h in text for h in COURSE_INTEREST_HINTS.get(profile["major"], ())):
                interest += 0.06
            if "theory_strong" in flags:
                ability_adj = ability - 0.08
            elif "hands_strong" in flags:
                ability_adj = ability + 0.07
            else:
                ability_adj = ability
            p_success = max(0.05, min(0.97, 0.5 + (ability_adj - 0.55 - diff) * 2.3 + (interest - 1)))
            if "struggling" in flags or profile["archetype"] == "weak_diligent":
                p_success = max(0.05, p_success - 0.08)
            scored_probs.append((p_success + prng.uniform(-0.05, 0.05), p["problem_id"], p))
        scored_probs.sort(key=lambda x: (-x[0], x[1]))
        solved_ids = {pid for _, pid, _ in scored_probs[:solved]}
        # 通过日期
        streak_target = int(profile.get("streak_target", 0) or 0)
        if boundary is not None:
            streak_target = boundary["streak"]
        if "tiebreak_twin" in flags and twin_plan_holder is not None:
            streak_target = twin_plan_holder["streak_target"]
        solve_dates = _sample_solve_dates(prng, solved, win_start, win_end, profile, flags, streak_target)
        solved_problems = [p for p in selected if p["problem_id"] in solved_ids]
        solved_problems.sort(key=lambda p: (p["published_at"].date(), p["problem_id"]))
        if "tiebreak_twin" in flags and twin_plan_holder is not None:
            # 与罗一诺题目、成绩完全一致，仅通过日期整体后移 1 天（达成时间不同）
            pass
        # 若题目发布时间晚于分配的通过日期，则顺延日期
        adjusted_dates = list(solve_dates)
        for i, p in enumerate(solved_problems):
            pub_date = p["published_at"].date()
            if i < len(adjusted_dates) and adjusted_dates[i] < pub_date:
                new_d = min(win_end, max(pub_date, adjusted_dates[i] + timedelta(days=7)))
                # 不早于前一个日期，保持顺序
                if i > 0:
                    new_d = max(new_d, adjusted_dates[i - 1])
                adjusted_dates[i] = min(win_end, new_d)
        if "all_badges" in flags and len(solved_problems) >= 7:
            # 全徽章学生必须真实拥有 7 天连续首次通过记录（供 streak_7 徽章历史达成时间）
            block_end = win_end
            block_start = block_end - timedelta(days=6)
            feasible: list[tuple[int, dict]] = []
            for idx, p in enumerate(solved_problems):
                if p["published_at"].date() > block_start:
                    continue
                if p.get("old_version_id") and p.get("cutover_at"):
                    if _as_utc(p["cutover_at"]).date() >= block_start:
                        continue
                feasible.append((idx, p))
                if len(feasible) >= 7:
                    break
            if len(feasible) < 7:
                feasible = [(idx, p) for idx, p in enumerate(solved_problems)
                            if p["published_at"].date() <= block_start][:7]
            for j, (idx, _p) in enumerate(feasible[:7]):
                adjusted_dates[idx] = block_start + timedelta(days=j)
        plan_subs: list[dict] = []
        first_solve_events: list[tuple[datetime, int, str]] = []
        old_problem_cutover_examples = 0
        # 通过题目的提交轨迹
        for i, p in enumerate(solved_problems):
            day = adjusted_dates[i] if i < len(adjusted_dates) else win_end
            sub_rng = prng.sub("problem", p["problem_id"])
            variant_list = [v for v in p["variants"] if v["kind"] != "accepted"]
            variants_all = p["variants"]
            correct_v = variants_all[0]
            # 尝试次数：通过型 1-4 次为主
            n_attempts = sub_rng.weighted([(1, 38), (2, 30), (3, 20), (4, 9), (5, 3)])
            if p["difficulty"] == "hard":
                n_attempts = min(5, n_attempts + sub_rng.choice([0, 1, 1]))
            if "struggling" in flags or profile["archetype"] == "weak_diligent":
                n_attempts = max(2, min(5, n_attempts + 1))
            n_attempts = min(n_attempts, 5)
            # 早期失败变体（<60 或部分通过但交错）
            beta = max(0.1, min(0.96, _ability_for_practice(profile, flags, i / max(1, len(solved_problems) - 1))))
            earlier_variants = []
            for a in range(n_attempts - 1):
                # 选取未通过变体；分数通常低于 60，避免提前计入通关
                low_bugs = [v for v in variant_list if (v["passed"] * 100.0 / max(1, v["total"])) < 60]
                mid_bugs = [v for v in variant_list if 60 <= (v["passed"] * 100.0 / max(1, v["total"])) < 100]
                pool = low_bugs or variant_list or [correct_v]
                if mid_bugs and a >= n_attempts - 2 and sub_rng.chance(0.45):
                    pool = mid_bugs
                earlier_variants.append(sub_rng.choice(pool))
            # 旧版本场景：若题目存在旧版本且该生提交日期早于切割日，安排部分尝试绑定旧版本
            old_v = p.get("old_version_id")
            cutover = p.get("cutover_at")
            final_day = day
            if old_v and cutover:
                cutover_date = _as_utc(cutover).date()
                if final_day < cutover_date and win_end >= cutover_date:
                    final_day = cutover_date + timedelta(days=sub_rng.randint(0, max(0, (win_end - cutover_date).days)))
                # 若最终日仍早于切割日，则把前一次尝试放到切割日前，最终提交在切割日后不现实时使用当前版本
                if final_day < cutover_date:
                    # 所有提交仍用当前版本（极端窗口不足时）
                    old_v = None
                elif final_day > cutover_date and earlier_variants and sub_rng.chance(0.55):
                    # 前一次尝试在切割日前使用旧版本
                    pass
            # 生成时间
            final_hi = anchor if final_day == anchor_date else _utc_dt(final_day, 23, 59)
            final_time = _practice_time_on_date(sub_rng, profile, final_day,
                                                lo=_as_utc(p["published_at"]), hi=final_hi)
            times = [None] * n_attempts
            times[-1] = final_time
            for a in range(n_attempts - 2, -1, -1):
                gap_min = sub_rng.randint(2, 160)
                prev = times[a + 1] - timedelta(minutes=gap_min, seconds=sub_rng.randint(0, 59))
                day_lo = datetime(final_day.year, final_day.month, final_day.day, 0, 5, tzinfo=timezone.utc)
                lo_bound = max(day_lo, _as_utc(p["published_at"]))
                if prev < lo_bound:
                    # 保持在同一秒前推：第一次提交靠近当日最早可用时间
                    prev = lo_bound + timedelta(seconds=a * 3 + sub_rng.randint(0, 2))
                times[a] = prev
            for a, variant in enumerate(earlier_variants + [correct_v]):
                submitted_at = times[a]
                use_old = bool(old_v and cutover and submitted_at < cutover and a < n_attempts - 1)
                version_id = p["legacy_version_id"]
                outcomes = variant["outcomes"]
                passed_count = variant["passed"]
                if use_old:
                    version_id = old_v
                    outcomes = variant["outcomes"][:-1]
                    passed_count = sum(1 for o in outcomes if o.get("outcome") == "passed")
                total = len(outcomes)
                score = round(100.0 * passed_count / total, 4) if total else 0.0
                if a == n_attempts - 1:
                    version_id = p["legacy_version_id"]
                    outcomes = variant["outcomes"]
                    passed_count = variant["passed"]
                    total = variant["total"]
                    score = 100.0
                    if old_v and cutover and submitted_at < cutover:
                        # 最终通过发生在切割日前：改绑当前版本时间在切割日后
                        cutover_date = _as_utc(cutover).date()
                        if cutover_date <= win_end:
                            final_day = min(win_end, cutover_date + timedelta(days=1))
                            hi2 = anchor if final_day == anchor_date else _utc_dt(final_day, 23, 59)
                            submitted_at = _practice_time_on_date(sub_rng, profile, final_day,
                                                                  lo=max(_as_utc(p["published_at"]), _utc_dt(final_day, 0, 5)),
                                                                  hi=hi2)
                            times[a] = submitted_at
                        else:
                            version_id = old_v
                            outcomes = variant["outcomes"][:-1]
                            passed_count = sum(1 for o in outcomes if o.get("outcome") == "passed")
                            total = len(outcomes)
                            score = 100.0 if passed_count == total else round(100.0 * passed_count / total, 4)
                details = _practice_result_details(p["task"], passed_count, outcomes, version_id, old_subset=use_old)
                sub_counter += 1
                finished = submitted_at + timedelta(seconds=sub_rng.randint(1, 4))
                started = submitted_at
                code = variant["code"]
                plan_subs.append({
                    "id": next_sub_id + sub_counter - 1, "problem_id": p["problem_id"],
                    "student_id": entry["user_id"], "code": code,
                    "client_request_id": f"rs-{p['problem_id']}-{entry['user_id']}-{a}",
                    "request_digest": hashlib.sha256(code.encode("utf-8")).hexdigest(),
                    "grading_mode": "deterministic", "grading_version_id": version_id,
                    "code_grade_id": None, "grading_status": "completed", "claim_token": None,
                    "lease_until": None, "attempt_count": a, "result_revision": 0,
                    "score": score, "max_score": 100.0, "deterministic_score": score,
                    "functional_score": None, "algorithm_score": None, "robustness_score": None,
                    "quality_score": None, "tests_passed": passed_count, "tests_total": total,
                    "result_details": details, "stdout": "", "stderr": "",
                    "execution_time_ms": sub_rng.randint(8, 260), "last_error": None,
                    "counted_for_rank": True, "queued_at": submitted_at, "started_at": started,
                    "finished_at": finished, "ai_reserved_tokens": None, "ai_price_per_1k": None,
                    "ai_actual_tokens": None, "ai_settled_at": None,
                    "created_at": submitted_at, "updated_at": finished,
                })
                usage_key = (finished.date(), "student", entry["user_id"], "submissions")
                usage_rows[usage_key] = usage_rows.get(usage_key, 0.0) + 1.0
                if a == n_attempts - 1 and score >= SOLVED_THRESHOLD and version_id == p["legacy_version_id"]:
                    first_solve_events.append((finished, p["problem_id"], entry["username"]))
                # 该提交用于记录（后面汇总）
                plan_subs[-1]["_first_solve"] = (a == n_attempts - 1 and score >= SOLVED_THRESHOLD and version_id == p["legacy_version_id"])
                plan_subs[-1]["_problem_rec"] = p
        # 未通过/部分完成的题目
        unsolved_problems = [p for p in selected if p["problem_id"] not in solved_ids]
        for p in unsolved_problems:
            sub_rng = prng.sub("unsolved", p["problem_id"])
            pub_d = p["published_at"].date()
            earliest = max(win_start, pub_d)
            if earliest > win_end:
                continue
            # 尝试 1-3 次，全部使用得分 <60 的变体（部分通过但不通关）
            low_bugs = [v for v in p["variants"] if v["kind"] != "accepted" and (v["passed"] * 100.0 / max(1, v["total"])) < 60]
            if not low_bugs:
                low_bugs = [v for v in p["variants"] if v["kind"] != "accepted"] or [p["variants"][0]]
            n_attempts = sub_rng.weighted([(1, 55), (2, 30), (3, 15)])
            day = earliest + timedelta(days=sub_rng.randint(0, max(0, (win_end - earliest).days)))
            hi = anchor if day == anchor_date else _utc_dt(day, 23, 59)
            last_time = _practice_time_on_date(sub_rng, profile, day, lo=_as_utc(p["published_at"]), hi=hi)
            times = [None] * n_attempts
            times[-1] = last_time
            for a in range(n_attempts - 2, -1, -1):
                prev = times[a + 1] - timedelta(minutes=sub_rng.randint(3, 120), seconds=sub_rng.randint(0, 59))
                lo_bound = max(datetime(day.year, day.month, day.day, 0, 5, tzinfo=timezone.utc), _as_utc(p["published_at"]))
                if prev < lo_bound:
                    prev = lo_bound + timedelta(seconds=a * 2 + 1)
                times[a] = prev
            for a in range(n_attempts):
                variant = sub_rng.choice(low_bugs)
                submitted_at = times[a]
                version_id = p["legacy_version_id"]
                outcomes = variant["outcomes"]
                # 旧版本：若提交早于切割日则绑定旧版本且少一个用例
                old_v = p.get("old_version_id")
                cutover = p.get("cutover_at")
                if old_v and cutover and submitted_at < cutover:
                    version_id = old_v
                    outcomes = variant["outcomes"][:-1]
                passed_count = sum(1 for o in outcomes if o.get("outcome") == "passed")
                total = len(outcomes)
                score = round(100.0 * passed_count / total, 4) if total else 0.0
                # 保证未通过题得分 <60（若删去用例后比例变化仍按实际结果）
                details = _practice_result_details(p["task"], passed_count, outcomes, version_id,
                                                   old_subset=bool(old_v and cutover and submitted_at < cutover))
                sub_counter += 1
                finished = submitted_at + timedelta(seconds=sub_rng.randint(1, 4))
                code = variant["code"]
                plan_subs.append({
                    "id": next_sub_id + sub_counter - 1, "problem_id": p["problem_id"],
                    "student_id": entry["user_id"], "code": code,
                    "client_request_id": f"rs-{p['problem_id']}-{entry['user_id']}-{a}",
                    "request_digest": hashlib.sha256(code.encode("utf-8")).hexdigest(),
                    "grading_mode": "deterministic", "grading_version_id": version_id,
                    "code_grade_id": None, "grading_status": "completed", "claim_token": None,
                    "lease_until": None, "attempt_count": a, "result_revision": 0,
                    "score": score, "max_score": 100.0, "deterministic_score": score,
                    "functional_score": None, "algorithm_score": None, "robustness_score": None,
                    "quality_score": None, "tests_passed": passed_count, "tests_total": total,
                    "result_details": details, "stdout": "", "stderr": "",
                    "execution_time_ms": sub_rng.randint(8, 240), "last_error": None,
                    "counted_for_rank": True, "queued_at": submitted_at, "started_at": submitted_at,
                    "finished_at": finished, "ai_reserved_tokens": None, "ai_price_per_1k": None,
                    "ai_actual_tokens": None, "ai_settled_at": None,
                    "created_at": submitted_at, "updated_at": finished,
                    "_first_solve": False, "_problem_rec": p,
                })
                usage_key = (finished.date(), "student", entry["user_id"], "submissions")
                usage_rows[usage_key] = usage_rows.get(usage_key, 0.0) + 1.0
        # AI 综合评分题
        ai_selected: list[dict] = []
        if ai_problems:
            ai_target = 0
            if entry["is_key"]:
                ai_map = {"demo_elite_star": 8, "demo_grinder_qian": 8, "demo_tiebreak_luo": 5,
                          "demo_tiebreak_twin": 5, "demo_progress_li": 4, "demo_practice_xu": 6,
                          "demo_appeal_fang": 4, "demo_private_high_xie": 4,
                          "demo_allbadges_broken_shen": 3, "demo_average_zhou": 2,
                          "demo_theory_liang": 3, "demo_hands_xu": 3}
                ai_target = ai_map.get(username, 0)
                if "tiebreak_twin" in flags:
                    ai_target = 5
            elif solved >= 10 and prng.chance(0.10):
                ai_target = prng.randint(1, 2)
            if ai_target > 0:
                ai_sel = prng.sample(ai_problems, min(ai_target, len(ai_problems)))
                # 时间放在已有活动日期内（避免破坏连续打卡/断签模式）
                candidate_days = sorted({t.date() for t in [r for r in []]})  # placeholder
                existing_days = sorted({r["finished_at"].date() for r in plan_subs if r["finished_at"] is not None})
                if not existing_days:
                    existing_days = [max(win_start, min(win_end, anchor_date - timedelta(days=prng.randint(2, 15))))]
                recent_days = [d for d in existing_days if d >= anchor_date - timedelta(days=60)] or existing_days
                for p in ai_sel:
                    a_rng = prng.sub("ai-problem", p["problem_id"])
                    day = a_rng.choice(recent_days if not ("stale_practice" in flags or "low_activity" in flags) else existing_days)
                    if day < p["published_at"].date():
                        continue
                    n_attempts = 1 if a_rng.chance(0.55) else 2
                    variants_all = p["variants"]
                    correct_v = variants_all[0]
                    bug_pool = [v for v in variants_all if v["kind"] != "accepted"] or [correct_v]
                    will_pass = a_rng.random() < min(0.9, max(0.25, ability))
                    seq = [bug_pool[0] if n_attempts > 1 else (correct_v if will_pass else a_rng.choice(bug_pool))]
                    if n_attempts > 1:
                        seq = [a_rng.choice(bug_pool), correct_v if will_pass else a_rng.choice(bug_pool)]
                    hi = anchor if day == anchor_date else _utc_dt(day, 23, 55)
                    final_time = _practice_time_on_date(a_rng, profile, day, lo=_as_utc(p["published_at"]), hi=hi)
                    times = [final_time - timedelta(minutes=a_rng.randint(2, 90)) for _ in seq]
                    if times[0] < max(_as_utc(p["published_at"]), datetime(day.year, day.month, day.day, 0, 5, tzinfo=timezone.utc)):
                        base_lo = max(_as_utc(p["published_at"]), datetime(day.year, day.month, day.day, 0, 5, tzinfo=timezone.utc))
                        times = [base_lo + timedelta(seconds=a_rng.randint(1, 3) + idx * 5) for idx in range(len(seq))]
                        final_time = times[-1]
                    for a, variant in enumerate(seq):
                        submitted_at = times[a]
                        outcomes = variant["outcomes"]
                        total = variant["total"]
                        passed = variant["passed"]
                        f_score = round(60.0 * passed / max(1, total), 4)
                        r_idx = list(range(max(0, total - 2), total))
                        r_pass = sum(1 for idx in r_idx if outcomes[idx].get("outcome") == "passed")
                        r_score = round(10.0 * r_pass / max(1, len(r_idx)), 4)
                        ratio_p = passed / max(1, total)
                        ai_a = round(max(2.0, min(20.0, (4.0 + 14.0 * ratio_p) * (0.85 + 0.25 * ability))), 2)
                        ai_q = round(max(2.0, min(10.0, 4.0 + 4.0 * profile.get("discipline", 0.6) + a_rng.uniform(-0.8, 0.8))), 2)
                        merged = merge_scores(f=f_score, a=ai_a, r=r_score, q=ai_q, cap=None, exam_points=None)
                        needs_review = (a == len(seq) - 1) and (
                            "ai_review" in flags and a_rng.chance(0.4) or a_rng.chance(0.025)
                        )
                        if "appeal_adjusted" in flags and p["problem_id"] == ai_sel[0]["problem_id"] and a == len(seq) - 1:
                            needs_review = False
                        groups = []
                        cases_detail = []
                        for idx, outcome in enumerate(outcomes):
                            oc = outcome.get("outcome")
                            norm = "passed" if oc == "passed" else ("wrong_answer" if oc == "wrong" else "runtime_error")
                            cases_detail.append({"id": p["task"]["hidden_cases"][idx]["id"], "outcome": norm, "reason": outcome.get("error")})
                        groups = [
                            {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60.0,
                             "passed": passed, "failed": total - passed, "platform_errors": [],
                             "cases": cases_detail, "binary": False, "earned": f_score, "scored": True, "case_total": total},
                            {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10.0,
                             "passed": r_pass, "failed": len(r_idx) - r_pass, "platform_errors": [],
                             "cases": [cases_detail[i] for i in r_idx], "binary": False, "earned": r_score,
                             "scored": True, "case_total": len(r_idx)},
                        ]
                        det_score = round(f_score + r_score, 4)
                        finished = submitted_at + timedelta(seconds=a_rng.randint(2, 12))
                        sub_counter += 1
                        sub_id = next_sub_id + sub_counter - 1
                        cg_id = None
                        score = None if needs_review else merged.final_score_100
                        grading_status = "review_required" if needs_review else "completed"
                        status = "running" if needs_review else "completed"
                        ai_result = {
                            "rubric_version": 1,
                            "algorithm": {"dimension_score": round(ai_a, 2), "dimension_max": 20.0,
                                          "items": [{"criterion_id": "A1", "criterion": "核心功能实现", "level": "complete" if passed == total else "partial",
                                                     "score": round(min(ai_a, 10.0), 2), "max_score": 10, "code_lines": [1, 2],
                                                     "evidence": f"通过 {passed}/{total} 个用例", "reason_code": None,
                                                     "deduction_reason": None if passed == total else "部分用例未通过"}]},
                            "code_quality": {"dimension_score": round(ai_q, 2), "dimension_max": 10.0,
                                             "items": [{"criterion_id": "Q1", "criterion": "可读性与命名", "level": "complete" if ai_q >= 2.4 else "partial",
                                                        "score": round(min(ai_q, 3.0), 2), "max_score": 3, "code_lines": [1],
                                                        "evidence": "命名清晰", "reason_code": None, "deduction_reason": None}]},
                            "triggered_cap_rule_ids": [],
                            "uncertainties": (["AI 置信度低，建议教师复核"] if needs_review else []),
                            "needs_teacher_review": needs_review,
                            "review_reason": "AI 置信度低，建议教师复核" if needs_review else None,
                            "student_feedback": {
                                "strengths": ["核心逻辑正确"] if passed == total else ["完成了基本函数结构"],
                                "issues": [] if passed == total else [f"存在 {total - passed} 个隐藏用例未通过，请检查边界输入处理"],
                                "suggestions": ["继续优化代码可读性"] if passed == total else ["建议补充空输入与单元素测试，核对返回值类型"],
                                "code_suggestions": [],
                            },
                            "seed_fixture": True, "fixture_source": "realistic_seed_reference_variant",
                        }
                        # 插入 CodeGrade
                        cg_counter += 1
                        cg_id = next_cg_id + cg_counter - 1
                        code_grade_rows.append({
                            "id": cg_id, "submission_id": None, "exam_answer_id": None,
                            "practice_submission_id": sub_id, "rubric_id": p["rubric_id"],
                            "mode": "active", "status": "review_required" if needs_review else "completed",
                            "result_revision": 1 if needs_review else 0,
                            "functional_score": f_score, "algorithm_score": ai_a, "robustness_score": r_score,
                            "quality_score": ai_q, "raw_total": merged.raw_total, "score_cap": None,
                            "final_score_100": None if needs_review else merged.final_score_100,
                            "scaled_score": None if needs_review else merged.final_score_100,
                            "deterministic_details": {"groups": groups, "grading_version_id": p["active_version_id"],
                                                      "source": {"result_revision": 0, "grading_version_id": p["active_version_id"]}},
                            "static_analysis": {}, "ai_result": ai_result,
                            "ai_token_usage": a_rng.randint(600, 2200),
                            "raw_response": json.dumps(ai_result, ensure_ascii=False),
                            "needs_teacher_review": needs_review,
                            "review_reason": "AI 置信度低，建议教师复核" if needs_review else None,
                            "attempt_count": 1, "queued_at": submitted_at, "started_at": submitted_at,
                            "finished_at": finished, "last_error": None, "claim_token": None,
                            "created_at": submitted_at, "updated_at": finished,
                        })
                        submissions_rows.append({
                            "id": sub_id, "problem_id": p["problem_id"], "student_id": entry["user_id"],
                            "code": variant["code"], "client_request_id": f"rsai-{p['problem_id']}-{entry['user_id']}-{a}",
                            "request_digest": hashlib.sha256(variant["code"].encode("utf-8")).hexdigest(),
                            "grading_mode": "ai", "grading_version_id": p["active_version_id"],
                            "code_grade_id": cg_id, "grading_status": grading_status, "claim_token": None,
                            "lease_until": None, "attempt_count": a, "result_revision": 1 if needs_review else 0,
                            "score": score, "max_score": 100.0, "deterministic_score": det_score,
                            "functional_score": f_score, "algorithm_score": ai_a, "robustness_score": r_score,
                            "quality_score": ai_q, "tests_passed": passed, "tests_total": total,
                            "result_details": {"groups": groups, "platform_errors": [], "grading_version_id": p["active_version_id"]},
                            "stdout": "", "stderr": "", "execution_time_ms": a_rng.randint(15, 300), "last_error": None,
                            "counted_for_rank": True, "queued_at": submitted_at, "started_at": submitted_at,
                            "finished_at": finished,
                            "ai_reserved_tokens": 1500 if not needs_review else 1800,
                            "ai_price_per_1k": 0.01,
                            "ai_actual_tokens": code_grade_rows[-1]["ai_token_usage"],
                            "ai_settled_at": finished + timedelta(seconds=3),
                            "created_at": submitted_at, "updated_at": finished,
                            "_first_solve": False, "_problem_rec": p,
                        })
                        usage_key = (finished.date(), "student", entry["user_id"], "submissions")
                        usage_rows[usage_key] = usage_rows.get(usage_key, 0.0) + 1.0
                        tok_key = (finished.date(), "platform", 0, "ai_tokens")
                        usage_rows[tok_key] = usage_rows.get(tok_key, 0.0) + float(code_grade_rows[-1]["ai_token_usage"])
                        amt_key = (finished.date(), "platform", 0, "ai_amount")
                        usage_rows[amt_key] = usage_rows.get(amt_key, 0.0) + round(code_grade_rows[-1]["ai_token_usage"] / 1000.0 * 0.01, 4)
        return {
            "username": username, "plan_username": plan_username, "attempted": attempted,
            "solved": solved, "streak_target": streak_target, "subs": plan_subs,
            "first_solves": first_solve_events, "win_start": win_start, "win_end": win_end,
            "boundary": boundary is not None,
        }

    for entry in sorted_students:
        username = entry["username"]
        profile = profiles[username]
        flags = tuple(profile.get("flags", ()))
        if username == "demo_tiebreak_luo":
            plan = build_student_plan(entry)
            twin_plan_holder = plan
            if plan:
                plan_summaries[username] = plan
                for row in plan["subs"]:
                    submissions_rows.append({k: v for k, v in row.items() if not k.startswith("_")})
                # 保留 plan["subs"] 供并列对照学生复制
        elif "tiebreak_twin" in flags:
            base = twin_plan_holder
            if base is None or not base.get("subs"):
                plan_summaries[username] = None
                continue
            shift = timedelta(days=1)
            if any(r["finished_at"] + shift > anchor for r in base["subs"]):
                shift = -timedelta(days=1)
            twin_rows = []
            for row in base["subs"]:
                nr = {k: v for k, v in row.items() if not k.startswith("_")}
                sub_counter += 1
                nr["id"] = next_sub_id + sub_counter - 1
                nr["student_id"] = entry["user_id"]
                state = row.get("_problem_rec") or {}
                pid = nr["problem_id"]
                attempt_no = nr.get("attempt_count", 0)
                nr["client_request_id"] = f"rs-{pid}-{entry['user_id']}-{attempt_no}"
                for field in ("finished_at", "queued_at", "started_at", "created_at", "updated_at"):
                    if nr.get(field) is not None:
                        nr[field] = nr[field] + shift
                d = nr["finished_at"].date()
                usage_key = (d, "student", entry["user_id"], "submissions")
                usage_rows[usage_key] = usage_rows.get(usage_key, 0.0) + 1.0
                twin_rows.append(nr)
            submissions_rows.extend(twin_rows)
            twin_plan = dict(base)
            twin_plan["username"] = username
            twin_plan["subs"] = []
            plan_summaries[username] = twin_plan
            base["subs"] = []
        else:
            plan = build_student_plan(entry)
            if plan is None:
                plan_summaries[username] = None
                continue
            plan_summaries[username] = plan
            for row in plan["subs"]:
                submissions_rows.append({k: v for k, v in row.items() if not k.startswith("_")})
            plan["subs"] = []  # 释放内存
        # 公开榜偏好
        plan = plan_summaries.get(username)
        if plan is not None and plan["attempted"] > 0 and username not in pref_added:
            pref_added.add(username)
            opt_in = bool(profile.get("opt_in", False))
            decided = _utc_dt(plan["win_start"], 12) + timedelta(days=prng_days(username))
            preference_rows.append({
                "id": next_pref_id + len(preference_rows),
                "student_id": entry["user_id"], "platform_opt_in": opt_in,
                "decided_at": min(decided, _as_utc(anchor)),
                "created_at": min(decided, _as_utc(anchor)),
                "updated_at": min(decided, _as_utc(anchor)),
            })
        elif plan is not None and plan["attempted"] == 0:
            # 有偏好行但未参加者（用于 opt-in=false 语义可选）
            pass
        # 分批写入，避免内存过大
        if len(submissions_rows) >= 3000:
            writer.insert("practice_submissions", submissions_rows)
            submissions_rows = []
            if code_grade_rows:
                writer.insert("code_grades", code_grade_rows)
                code_grade_rows = []

    if submissions_rows:
        writer.insert("practice_submissions", submissions_rows)
    if code_grade_rows:
        writer.insert("code_grades", code_grade_rows)
    if preference_rows:
        writer.insert("practice_board_preferences", preference_rows)
    if usage_rows:
        usage_insert = []
        for idx, ((d, scope, sid, metric), amount) in enumerate(sorted(usage_rows.items())):
            usage_insert.append({
                "id": next_usage_id + idx, "date": d, "scope": scope, "student_id": sid,
                "metric": metric, "amount": round(float(amount), 4),
                "created_at": _utc_dt(d, 16), "updated_at": _utc_dt(d, 16),
            })
        writer.insert("practice_usage_logs", usage_insert)
    ctx["bulk_writer"] = writer
    ctx["practice_plan_summaries"] = plan_summaries
    # 更新题目的 total_attempts / distinct_solvers（从真实提交重算）
    _refresh_problem_counters(db, ctx)
    # 统计重算（正式服务）
    db.flush()
    recalc = practice_stats_service.recompute_all(db, commit=False, today=cfg.reference_date)
    db.flush()
    # 徽章发放（按当前口径从真实提交推导）
    _award_badges(db, cfg, ctx, people)
    total_subs = int(db.scalar(select(sa_func.count()).select_from(PracticeSubmission)) or 0)
    total_cg = int(db.scalar(select(sa_func.count()).select_from(CodeGrade).where(CodeGrade.practice_submission_id.is_not(None))) or 0)
    total_badges = int(db.scalar(select(sa_func.count()).select_from(PracticeBadgeAward)) or 0)
    logger.info("自主练习提交 %s 条（AI 评分 %s 条），统计重算 %s，徽章 %s 枚", total_subs, total_cg, recalc, total_badges)
    return {"submissions": total_subs, "code_grades": total_cg, "recalc": recalc, "badges": total_badges}


def prng_days(username: str) -> int:
    h = int(hashlib.md5(username.encode()).hexdigest()[:6], 16)
    return h % 90


def _ability_for_practice(profile: dict, flags: tuple, progress_ratio: float) -> float:
    if "progress_curve" in flags:
        if progress_ratio < 0.3:
            return 0.46
        if progress_ratio < 0.68:
            return 0.52 + (progress_ratio - 0.3) * 1.1
        return min(0.95, 0.80 + (progress_ratio - 0.68) * 0.45)
    start = profile["start_ability"]
    end = profile["ability"]
    return start + (end - start) * max(0.0, min(1.0, progress_ratio))


def _refresh_problem_counters(db: Session, ctx) -> None:
    from sqlalchemy import func as sa_func
    rows = db.execute(
        select(PracticeSubmission.problem_id, sa_func.count(PracticeSubmission.id),
               sa_func.count(sa_func.distinct(PracticeSubmission.student_id)))
        .group_by(PracticeSubmission.problem_id)
    ).all()
    counts = {int(pid): (int(total), int(solvers)) for pid, total, solvers in rows}
    for p in ctx.get("practice_problems_orm", []):
        total, solvers = counts.get(p.id, (0, 0))
        p.total_attempts = total
        p.distinct_solvers = solvers
    db.flush()


def _award_badges(db: Session, cfg, ctx, people: dict) -> None:
    """根据当前评分版本与真实提交重算徽章，获得时间为历史达成时间。"""
    profiles = people["profiles"]
    eligible = practice_stats_service._eligible_versions(db)
    student_ids = list(db.scalars(select(User.id).where(User.role == "student")).all())
    # 拉取全部练习提交一次，按学生分组计算
    rows_by_student: dict[int, list[dict]] = defaultdict(list)
    raw = db.execute(
        select(
            PracticeSubmission.id, PracticeSubmission.student_id, PracticeSubmission.problem_id,
            PracticeSubmission.grading_mode, PracticeSubmission.score, PracticeSubmission.finished_at,
            PracticeSubmission.grading_version_id,
        ).where(PracticeSubmission.score.is_not(None), PracticeSubmission.counted_for_rank.is_(True))
        .order_by(PracticeSubmission.id)
    ).all()
    for sid, student_id, problem_id, board, score, finished, version_id in raw:
        board_map = eligible.get(board)
        if not board_map or board_map.get(int(problem_id)) != version_id:
            continue
        rows_by_student[int(student_id)].append({
            "submission_id": int(sid), "problem_id": int(problem_id), "board": board,
            "score": float(score), "finished_at": _as_utc(finished), "grading_version_id": version_id,
        })
    awards = []
    from sqlalchemy import func as sa_func
    next_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(PracticeBadgeAward.id), 0))) or 0) + 1
    for student_id in student_ids:
        rows = rows_by_student.get(student_id) or []
        if not rows:
            continue
        det_metrics = practice_stats_service.board_metrics(rows, "deterministic")
        activity = practice_stats_service.activity_state(rows, today=cfg.reference_date)
        solved_count = det_metrics["solved_count"]
        streak_days = activity["streak_days"]
        if solved_count <= 0 and streak_days <= 0:
            continue
        # 每道题的首次通过时间（确定性榜当前版本）
        first_by_problem: dict[int, tuple[datetime, int]] = {}
        for row in rows:
            if row["board"] != "deterministic" or row["score"] < SOLVED_THRESHOLD or row["finished_at"] is None:
                continue
            pid = row["problem_id"]
            t = row["finished_at"]
            if pid not in first_by_problem or t < first_by_problem[pid][0]:
                first_by_problem[pid] = (t, row["submission_id"])
        ordered_first = sorted(first_by_problem.values(), key=lambda x: (x[0], x[1]))
        # 通过题数徽章
        thresholds = [("first_solved", 1), ("solved_10", 10), ("solved_50", 50)]
        for badge_key, threshold in thresholds:
            if solved_count >= threshold and len(ordered_first) >= threshold:
                when, sub_id = ordered_first[threshold - 1]
                awards.append({
                    "id": next_id + len(awards), "student_id": student_id, "badge_key": badge_key,
                    "progress_value": threshold, "source_submission_id": sub_id,
                    "awarded_at": when, "created_at": when, "updated_at": when,
                })
        # 连续打卡 7 天徽章：按首次通过日期找最早连续 7 天
        if streak_days >= 7 or len(ordered_first) >= 7:
            # 以“某题首次通过日期”为活跃日
            first_by_date: dict[date, tuple[datetime, int]] = {}
            for pid, (t, sub_id) in first_by_problem.items():
                d = t.date()
                if d not in first_by_date or t > first_by_date[d][0]:
                    first_by_date[d] = (t, sub_id)
            days = sorted(first_by_date)
            run = 1
            streak_when = None
            for idx in range(1, len(days)):
                if (days[idx] - days[idx - 1]).days == 1:
                    run += 1
                else:
                    run = 1
                if run >= 7 and streak_when is None:
                    streak_when = first_by_date[days[idx]]
            if streak_when is not None:
                # 历史达成时间：7 天连续结束当天最后一个首次通过
                awards.append({
                    "id": next_id + len(awards), "student_id": student_id, "badge_key": "streak_7",
                    "progress_value": 7, "source_submission_id": streak_when[1],
                    "awarded_at": streak_when[0], "created_at": streak_when[0], "updated_at": streak_when[0],
                })
    if awards:
        writer = ctx.get("bulk_writer") or BulkWriter(db)
        writer.insert("practice_badge_awards", awards)
        ctx["bulk_writer"] = writer
        db.flush()
