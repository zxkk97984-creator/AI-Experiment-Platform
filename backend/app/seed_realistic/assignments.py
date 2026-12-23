# -*- coding: utf-8 -*-
"""正式作业、判题题目、可信评分版本与多次提交轨迹。"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Assignment, AssignmentAudienceStudent, CodeGrade, GradeOverride,
    JudgeGradingVersion, JudgeQuestion, ManualScoreAudit, QuestionRubric,
    Submission, User,
)
from app.services import grading_version_service as gv
from app.services.grading_values import encode_value
from app.services.score_merger import merge_scores
import ast


def _static_analysis_snapshot(code: str) -> dict:
    """轻量本地静态分析快照（不启动子进程/外部静态检查器）。"""
    try:
        tree = ast.parse(code)
        funcs = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        syntax_ok = True
    except SyntaxError:
        funcs, syntax_ok = [], False
    return {
        "syntax_valid": syntax_ok, "line_count": len(code.splitlines()),
        "functions": funcs[:10], "seed_fixture": True,
        "fixture_source": "realistic_seed_local_ast",
    }

from .content_courses import COURSES
from .content_people import COURSE_INTEREST_HINTS
from .dbio import BulkWriter, sample_beijing_datetime
from .rng import make_rng
from .tasks import TASKS, TASKS_BY_KEY, tasks_for_course

logger = logging.getLogger("dai.seed_realistic.assignments")

COURSE_DEF_BY_CODE = {c["code"]: c for c in COURSES}
DIFFICULTY_THRESHOLD = {"easy": 0.45, "medium": 0.58, "hard": 0.72}
CONTENT_ONLY_OFFERING = "cur-ml401-seis24"
BROKEN_STYLE_FEEDBACK = [
    "主体逻辑基本正确，但在边界输入下返回结果不符合要求，建议补充空列表与单元素判断。",
    "实现思路清晰，但存在变量未定义或缩进问题，提交前请在本地运行公开样例检查语法。",
    "部分隐藏用例未通过，主要问题在于循环终止条件或返回值类型与题目约定不一致。",
    "代码能够处理一般输入，但数据规模较大时效率偏低，可以尝试使用集合或排序优化。",
    "空输入或非法参数时抛出异常，建议先做参数校验并返回约定的默认值。",
]
GOOD_STYLE_FEEDBACK = [
    "实现正确、结构清晰，函数命名与边界处理符合要求，继续保持。",
    "全部测试用例通过，代码简洁易读，可以尝试补充注释说明关键步骤。",
    "逻辑完整，正确处理了空输入与重复元素等边界情况，结果稳定。",
]


def _utc(dt_date, hour=10, minute=0, second=0) -> datetime:
    return datetime(dt_date.year, dt_date.month, dt_date.day, hour, minute, second, tzinfo=timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _course_pool(ctx, cfg, course_code: str) -> list[dict]:
    cache = ctx.setdefault("task_pools", {})
    if course_code in cache:
        return cache[course_code]
    course_def = COURSE_DEF_BY_CODE.get(course_code, {})
    keywords = tuple(course_def.get("keywords", ())) or (course_def.get("title", ""),)
    pool = tasks_for_course(keywords, limit=90)
    if len(pool) < 12:
        extra = [t for t in TASKS if t not in pool]
        rng = make_rng(cfg.seed, "task-pool", course_code)
        rng.shuffle(extra)
        pool = pool + extra
    cache[course_code] = pool
    return pool


def _assignment_plans(cfg, ctx, offering: dict) -> list[dict]:
    """为单个教学班生成作业计划（不含学生提交）。"""
    term_key = offering["term_key"]
    key = offering["key"]
    cal = ctx["calendar"]
    term_cal = getattr(cal, term_key)
    course_def = offering["course_def"]
    rng = make_rng(cfg.seed, "assignment-plan", key)
    anchor = cfg.anchor
    if term_key == "future":
        return [{
            "ordinal": 0, "kind": "draft_future", "status": "draft",
            "published_at": None, "due_at": anchor + timedelta(days=rng.randint(35, 70)),
            "n_questions": 2, "audience": "all_enrolled", "max_attempts": 5,
            "title_prefix": "（计划）",
        }]
    if course_def["status"] == "draft":
        plans = []
        for i in range(2):
            plans.append({
                "ordinal": i, "kind": "draft", "status": "draft",
                "published_at": None, "due_at": anchor + timedelta(days=10 + i * 7 + rng.randint(0, 5)),
                "n_questions": 2, "audience": "all_enrolled", "max_attempts": 5,
                "title_prefix": "",
            })
        return plans
    if key == CONTENT_ONLY_OFFERING:
        return []
    if term_key == "closed":
        plans = []
        n = 3 if cfg.scale != "standard" or rng.chance(0.75) else 4
        base = datetime(term_cal.start_date.year, term_cal.start_date.month, term_cal.start_date.day, 1, 0, tzinfo=timezone.utc)
        for i in range(n):
            pub = base + timedelta(days=7 + i * 24 + rng.randint(0, 5), hours=rng.randint(1, 9), minutes=rng.randint(0, 59))
            due = pub + timedelta(days=12 + rng.randint(0, 4))
            if due > anchor:
                due = anchor - timedelta(days=2)
            plans.append({
                "ordinal": i, "kind": "closed_graded", "status": "published",
                "published_at": pub, "due_at": due,
                "n_questions": rng.choice([2, 3, 3, 4]), "audience": "all_enrolled",
                "max_attempts": rng.choice([5, 8, 8, 10]), "title_prefix": "",
            })
        return plans

    # 当前学期
    flagship = bool(course_def.get("flagship"))
    n = 4 if rng.chance(0.55) or flagship else 3
    if cfg.scale == "small":
        n = 2 if not flagship else 3
    plans = []
    # 第 1 个：已截止且完成评分
    pub0 = anchor - timedelta(days=rng.randint(40, 34), hours=rng.randint(0, 6))
    due0 = anchor - timedelta(days=rng.randint(24, 18), hours=rng.randint(1, 8))
    if due0 <= pub0:
        due0 = pub0 + timedelta(days=14)
    plans.append({
        "ordinal": 0, "kind": "closed_graded", "status": "published",
        "published_at": pub0, "due_at": due0,
        "n_questions": rng.choice([2, 3, 3, 4]), "audience": "all_enrolled",
        "max_attempts": rng.choice([5, 8, 8, 10]), "title_prefix": "",
    })
    # 第 2 个：已截止但仍有待人工/AI 复核提交
    pub1 = anchor - timedelta(days=rng.randint(27, 20), hours=rng.randint(0, 5))
    due1 = anchor - timedelta(days=rng.choice([2, 4, 6, 8]), hours=rng.randint(1, 6))
    if due1 <= pub1:
        pub1 = due1 - timedelta(days=12)
    plans.append({
        "ordinal": 1, "kind": "closed_recent", "status": "published",
        "published_at": pub1, "due_at": due1,
        "n_questions": rng.choice([2, 3, 3]), "audience": "all_enrolled",
        "max_attempts": rng.choice([5, 8, 8]), "title_prefix": "",
    })
    if n >= 3:
        # 第 3 个：进行中，截止时间覆盖 24 小时内 / 3 天内 / 7 天内
        due_choice = [0.35, 1.2, 2.6, 6.4][rng.randint(0, 3)]
        pub2 = anchor - timedelta(days=rng.randint(6, 12), hours=rng.randint(0, 7))
        due2 = anchor + timedelta(days=due_choice, minutes=rng.randint(10, 50))
        if pub2 >= due2:
            pub2 = due2 - timedelta(days=8)
        plans.append({
            "ordinal": 2, "kind": "ongoing", "status": "published",
            "published_at": pub2, "due_at": due2,
            "n_questions": rng.choice([2, 3, 3, 4]), "audience": "all_enrolled",
            "max_attempts": rng.choice([5, 8, 8, 10]), "title_prefix": "",
        })
    if n >= 4:
        if rng.chance(0.28):
            plans.append({
                "ordinal": 3, "kind": "draft", "status": "draft", "published_at": None,
                "due_at": anchor + timedelta(days=rng.randint(10, 20)),
                "n_questions": rng.choice([2, 3]), "audience": "all_enrolled",
                "max_attempts": 5, "title_prefix": "",
            })
        else:
            pub3 = anchor - timedelta(days=rng.randint(0, 4), hours=rng.randint(1, 8))
            due3 = anchor + timedelta(days=rng.randint(8, 17), hours=rng.randint(1, 10))
            plans.append({
                "ordinal": 3, "kind": "upcoming", "status": "published",
                "published_at": pub3, "due_at": due3,
                "n_questions": rng.choice([2, 3, 3]), "audience": "all_enrolled",
                "max_attempts": rng.choice([5, 8]), "title_prefix": "",
            })
    if flagship and key == "cur-ai101-ai25" and cfg.scale != "small":
        plans.append({
            "ordinal": len(plans), "kind": "extension", "status": "published",
            "published_at": anchor - timedelta(days=3, hours=rng.randint(1, 6)),
            "due_at": anchor + timedelta(days=10, hours=2),
            "n_questions": 1, "audience": "whitelist_only", "max_attempts": 3,
            "title_prefix": "拓展挑战：",
        })
    return plans


def _ensure_rubric(db: Session, question: JudgeQuestion, task: dict, cfg, index: int) -> QuestionRubric:
    snapshot = {
        "title": question.title, "description": task["description"],
        "function_name": task["function_name"], "is_exam": False,
        "teacher_constraints": question.teacher_constraints or {},
        "test_groups": question.test_groups or [],
        "reference_solution": task["solution"],
    }
    hash_snapshot = {k: v for k, v in snapshot.items() if k != "reference_solution"}
    source_hash = hashlib.sha256(json.dumps(hash_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    rubric_json = {
        "rubric_version": 1,
        "question_type": "课程作业编程题",
        "learning_objective": task["description"],
        "explicit_requirements": [
            f"实现 {task['function_name']} 函数并保持函数签名一致",
            "通过公开样例与隐藏测试，正确处理空输入、重复值与边界情况",
        ],
        "teacher_constraints": ["不得修改评测入口或绕过测试", "使用清晰可维护的 Python 实现"],
        "accepted_strategies": ["允许等价算法实现，只要输入输出契约一致", "允许合理使用标准库"],
        "algorithm_criteria": [
            {"id": "A1", "name": "核心功能实现", "points": 10, "description": "正常输入下得到正确结果"},
            {"id": "A2", "name": "算法思路与实现", "points": 6, "description": "实现逻辑合理"},
            {"id": "A3", "name": "边界处理与复杂度", "points": 4, "description": "覆盖边界情况"},
        ],
        "quality_criteria": [
            {"id": "Q1", "name": "可读性与命名", "points": 3, "description": "命名清晰"},
            {"id": "Q2", "name": "代码结构", "points": 3, "description": "结构清晰"},
            {"id": "Q3", "name": "重复与冗余", "points": 2, "description": "无明显冗余"},
            {"id": "Q4", "name": "接口、规范与安全", "points": 2, "description": "遵守接口约定"},
        ],
        "uncertain_items": [],
    }
    rubric = QuestionRubric(
        judge_question_id=question.id, version=1, status="locked",
        source_hash=source_hash, source_snapshot=snapshot, rubric_json=rubric_json,
        model_name="realistic-seed-fixture",
        raw_response=json.dumps(rubric_json, ensure_ascii=False),
        locked_at=cfg.anchor - timedelta(days=30),
    )
    db.add(rubric)
    db.flush()
    return rubric


def _encoded_cases(prefix: str, cases: list[dict]) -> list[dict]:
    out = []
    for idx, case in enumerate(cases):
        out.append({
            "id": f"{prefix}-{idx + 1}",
            "input": encode_value(tuple(case["args"])),
            "expected": encode_value(case["expected"]),
            "compare": {"kind": "literal"},
        })
    return out


def _create_question_version(db: Session, cfg, question: JudgeQuestion, task: dict, ai: bool) -> tuple[int, int | None]:
    """创建可信评分版本；返回 (version_id, rubric_id)。"""
    if ai:
        rubric = _ensure_rubric(db, question, task, cfg, question.id)
        cases = task["hidden_cases"]
        all_cases = _encoded_cases("F", cases)
        edge_cases = _encoded_cases("R", cases[-2:]) if len(cases) >= 2 else _encoded_cases("R", cases)
        payload = {
            "schema_version": 2, "entry_function": task["function_name"],
            "execution_model": "data_v1", "binary_cases": [],
            "groups": [
                {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60, "cases": all_cases},
                {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10, "cases": edge_cases},
            ],
        }
        actor_id = question.teacher_constraints.get("_teacher_id") if question.teacher_constraints else None
        version = gv.create_draft(
            db, question_kind="assignment", question_id=question.id, payload=payload,
            entry_function=task["function_name"], rubric_id=rubric.id, source_kind="manual",
            execution_mode="data_v1", grading_mode_snapshot="active",
            context_snapshot={"seed": True, "seed_realistic": True, "purpose": "合成 AI 评分 Fixture"},
            actor_id=actor_id, commit=False,
        )
        gv.confirm_version(db, version, actor_id=actor_id, confirm_isolated_case_v2=True)
        gv.activate_version(db, version, actor_id=actor_id)
        gv.set_question_current_version(db, question_kind="assignment", question_id=question.id, version_id=version.id)
        return version.id, rubric.id
    payload = {
        "schema_version": 2, "entry_function": task["function_name"], "execution_model": "data_v1",
        "binary_cases": _encoded_cases("B", task["hidden_cases"]), "groups": [],
    }
    version = gv.create_draft(
        db, question_kind="assignment", question_id=question.id, payload=payload,
        entry_function=task["function_name"], source_kind="manual", execution_mode="data_v1",
        grading_mode_snapshot="legacy",
        context_snapshot={"seed": True, "seed_realistic": True, "purpose": "合成确定性判题 Fixture"},
        actor_id=None, commit=False,
    )
    gv.confirm_version(db, version, actor_id=None, confirm_isolated_case_v2=True)
    gv.activate_version(db, version, actor_id=None)
    gv.set_question_current_version(db, question_kind="assignment", question_id=question.id, version_id=version.id)
    return version.id, None


def create_assignments(db: Session, cfg, ctx, people: dict) -> None:
    """创建作业/题目/评分版本；填充 ctx['assignment_questions'] 供提交生成使用。"""
    envs = ctx["envs"]
    profiles = people["profiles"]
    records: list[dict] = []
    question_records: list[dict] = []
    assignment_counter = 0
    question_counter = 0
    plan_title_bank = {
        "closed_graded": ["基础巩固练习", "阶段性编程作业", "章节综合训练", "核心知识点作业"],
        "closed_recent": ["综合应用作业", "数据分析编程作业", "算法实践作业", "模型实现作业"],
        "ongoing": ["本周编程作业", "阶段实验作业", "课堂延伸练习", "项目模块作业"],
        "upcoming": ["拓展阅读与编程", "下一阶段预习作业", "综合实践准备", "进阶编程任务"],
        "draft": ["草稿：待完善作业", "草稿：章节练习设计", "草稿：实验任务说明"],
        "draft_future": ["计划作业：课程预习", "计划作业：综合实践"],
        "extension": ["拓展挑战：限时编程任务"],
    }
    for key, off in ctx["offerings"].items():
        plans = _assignment_plans(cfg, ctx, off)
        if not plans:
            continue
        pool = _course_pool(ctx, cfg, off["course_code"])
        rng_off = make_rng(cfg.seed, "assignments", key)
        used_tasks: set[str] = set()
        env_slug = off["course_def"].get("env", "basic")
        env = envs.get(env_slug) or envs.get("basic")
        for plan in plans:
            assignment_counter += 1
            idx = plan["ordinal"]
            kind = plan["kind"]
            titles = plan_title_bank.get(kind, ["编程作业"])
            base_title = rng_off.choice(titles)
            title = f"{plan['title_prefix']}{base_title}" if plan["title_prefix"] else base_title
            if plan["status"] == "draft":
                title = ("草稿：" if not title.startswith("草稿") and not title.startswith("计划") else "") + title
            # 避免同一教学班同名
            base = title
            suffix = 2
            existing_titles = {r["assignment"].title for r in records if r["offering_key"] == key}
            while title in existing_titles:
                title = f"{base}（{suffix}）"
                suffix += 1
            created_at = (plan["published_at"] - timedelta(hours=rng_off.randint(2, 20))) if plan["published_at"] else cfg.anchor - timedelta(days=rng_off.randint(1, 6))
            # 题量控制：按计划题数，若题库不足则缩减
            n_q = min(plan["n_questions"], 4)
            chosen_tasks: list[dict] = []
            # 偏向选择与当前教学班进度匹配的难度：早期简单，后期中/难
            difficulty_order = ["easy", "medium", "hard"]
            pref_diff = difficulty_order[min(2, idx)] if kind not in ("draft", "draft_future") else "easy"
            for _ in range(n_q):
                candidates = [t for t in pool if t["key"] not in used_tasks]
                if not candidates:
                    candidates = [t for t in TASKS if t["key"] not in used_tasks] or TASKS
                preferred = [t for t in candidates if t["difficulty"] == pref_diff] or candidates
                r = rng_off.sub("q-pick", assignment_counter, len(chosen_tasks))
                task = r.choice(preferred)
                chosen_tasks.append(task)
                used_tasks.add(task["key"])
            first_task = chosen_tasks[0]
            imports = ["pytest"]
            if env_slug == "data":
                imports += ["numpy", "pandas"]
            assignment = Assignment(
                course_id=off["course_id"], offering_id=off["offering_id"],
                title=title,
                description=f"## 作业说明\n本次作业属于《{off['course'].title}》课程（{off['label']}）。\n"
                            f"请独立完成以下编程题，提交前先运行公开样例并检查边界输入。\n\n"
                            f"### 题目一：{first_task['title']}\n{first_task['prompt']}\n",
                status=plan["status"], due_at=plan["due_at"],
                published_at=plan["published_at"], created_by_id=off["teacher"].id,
                environment_version_id=env.id, import_policy_mode="restricted",
                allowed_imports=imports, audience_mode=plan["audience"],
                created_at=created_at, updated_at=created_at,
            )
            db.add(assignment)
            db.flush()
            rec = {
                "key": key, "offering_key": key, "assignment": assignment,
                "assignment_id": assignment.id, "plan": plan, "offering": off,
                "questions": [], "title": title,
            }
            records.append(rec)

            if plan["audience"] == "whitelist_only":
                roster_names = [m["username"] for m in off["roster"]][:12]
                for username in roster_names:
                    entry = people["student_by_username"].get(username)
                    if entry is None:
                        continue
                    db.add(AssignmentAudienceStudent(
                        assignment_id=assignment.id, student_id=entry["user_id"],
                        kind="include", created_by_id=off["teacher"].id,
                    ))
                db.flush()

            for q_idx, task in enumerate(chosen_tasks):
                question_counter += 1
                # 约 32% 的题目为 AI 综合评分（active），其余 legacy 确定性判题
                rng_ai = make_rng(cfg.seed, "ai-mode", key, question_counter)
                ai = rng_ai.chance(0.32) if plan["status"] == "published" else rng_ai.chance(0.2)
                q_title = f"{title} · {task['title']}" if len(chosen_tasks) > 1 else f"{title}：{task['title']}"
                if len(q_title) > 200:
                    q_title = q_title[:197] + "..."
                max_attempts = plan["max_attempts"] if plan["status"] == "published" else 5
                # 少数题目限制提交次数，覆盖达到最大提交次数场景
                if rng_ai.chance(0.15):
                    max_attempts = 3
                question = JudgeQuestion(
                    assignment_id=assignment.id, title=q_title,
                    description=task["prompt"], function_name=task["function_name"],
                    signature=task["signature"], starter_code=task["starter_code"],
                    public_cases=[{"id": c["id"], "args": c["args"], "expected": c["expected"]} for c in task["public_cases"]],
                    hidden_tests=json.dumps(task["hidden_cases"], ensure_ascii=False),
                    time_limit_ms=10000, memory_limit_mb=256, max_attempts=max_attempts,
                    grading_mode="active" if ai else "legacy",
                    teacher_constraints={
                        "seed_realistic": True, "task_key": task["key"],
                        "task_variant": task["difficulty"], "require_function": task["function_name"],
                        "_teacher_id": off["teacher"].id,
                    },
                    reference_solution=task["solution"],
                    test_groups=(
                        [{"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60},
                         {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10}]
                        if ai else []
                    ),
                    score_cap_rules=([{"id": "CAP1", "condition_code": "off_topic", "cap": 0,
                                       "description": "明显偏离题意时总分上限为 0"}] if ai else []),
                    environment_version_id=None, import_policy_mode="inherit",
                    allowed_imports=[], created_at=created_at, updated_at=created_at,
                )
                db.add(question)
                db.flush()
                version_id, rubric_id = _create_question_version(db, cfg, question, task, ai)
                # 清理内部临时字段
                constraints = dict(question.teacher_constraints or {})
                constraints.pop("_teacher_id", None)
                question.teacher_constraints = constraints
                db.flush()
                qrec = {
                    "question": question, "question_id": question.id, "task": task,
                    "ai": ai, "version_id": version_id, "rubric_id": rubric_id,
                    "assignment": assignment, "assignment_id": assignment.id,
                    "offering_key": key, "plan": plan, "q_index": q_idx,
                    "max_attempts": max_attempts,
                }
                rec["questions"].append(qrec)
                question_records.append(qrec)

    ctx["assignments"] = records
    ctx["assignment_questions"] = question_records
    logger.info("作业 %s 个，题目 %s 道（AI 综合评分 %s 道）", len(records), len(question_records),
                sum(1 for q in question_records if q["ai"]))


# ── 学生提交轨迹 ─────────────────────────────────────────────────────
def _ability_at(profile: dict, flags: tuple, progress_ratio: float) -> float:
    if "progress_curve" in flags:
        # 前四周约 45 分水平，中段提升，最近四周达到 80-90 分水平
        if progress_ratio < 0.3:
            return 0.44 + 0.05 * (progress_ratio / 0.3)
        if progress_ratio < 0.68:
            return min(0.95, 0.55 + (progress_ratio - 0.3) * 0.95)
        return min(0.97, 0.80 + (progress_ratio - 0.68) * 0.5)
    start = profile["start_ability"]
    ability = profile["ability"]
    return start + (ability - start) * max(0.0, min(1.0, progress_ratio)) + profile.get("growth", 0.0) * 0.3 * progress_ratio


def _pick_bug_variant(task: dict, rng, profile: dict, flags: tuple) -> dict:
    variants = task["variants"]
    bugs = [v for v in variants if v["kind"] != "accepted"]
    if not bugs:
        return variants[0]
    if "struggling" in flags or profile["archetype"] == "weak_diligent":
        # 薄弱学生更常出现语法/运行错误或 0 分变体
        low = [v for v in bugs if v["passed"] <= max(1, v["total"] // 2)]
        pool = low or bugs
    else:
        pool = bugs
    return rng.choice(pool)


def _pick_improving_bug(task: dict, rng, profile: dict, flags: tuple, earlier_pass: int) -> dict:
    bugs = [v for v in task["variants"] if v["kind"] != "accepted"]
    if not bugs:
        return task["variants"][0]
    bugs_sorted = sorted(bugs, key=lambda v: (v["passed"], v["kind"] == "compile_error"))
    pool = [v for v in bugs_sorted if v["passed"] >= earlier_pass] or bugs_sorted
    return rng.choice(pool)


def _should_pass(profile: dict, flags: tuple, task: dict, course_interest: float, progress_ratio: float,
                 rng) -> tuple[bool, float]:
    ability = _ability_at(profile, flags, progress_ratio)
    if "theory_strong" in flags:
        ability -= 0.06
    if "hands_strong" in flags:
        ability += 0.06
    if "struggling" in flags or profile["archetype"] == "weak_diligent":
        ability -= 0.04
    ability += (course_interest - 1.0) * 0.25
    threshold = DIFFICULTY_THRESHOLD.get(task["difficulty"], 0.58)
    p = 0.5 + (ability - threshold) * 2.4
    # 兴趣与投入修正
    p += (profile.get("initiative", 0.5) - 0.5) * 0.2
    if task["difficulty"] == "hard":
        p -= 0.06
    p = max(0.04, min(0.97, p))
    return rng.random() < p, p


def _attempt_count(cfg, profile: dict, flags: tuple, task: dict, will_pass: bool, p_pass: float, rng, max_attempts: int) -> int:
    archetype = profile["archetype"]
    if will_pass and task["difficulty"] == "easy" and rng.random() < (0.55 if archetype in ("elite", "upper_mid") else 0.35):
        return 1
    pairs = [(1, 30), (2, 27), (3, 20), (4, 13), (5, 7), (6, 3)]
    if "struggling" in flags or archetype == "weak_diligent":
        pairs = [(1, 10), (2, 18), (3, 24), (4, 20), (5, 14), (6, 14)]
    elif archetype == "elite":
        pairs = [(1, 48), (2, 32), (3, 14), (4, 5), (6, 1)]
    elif task["difficulty"] == "hard":
        pairs = [(1, 18), (2, 24), (3, 24), (4, 16), (5, 10), (6, 8)]
    elif archetype == "procrastinator":
        pairs = [(1, 34), (2, 26), (3, 20), (4, 12), (5, 5), (6, 3)]
    n = rng.weighted(pairs)
    if "recent_improve" in flags or "progress_curve" in flags:
        if will_pass:
            n = max(1, n - (1 if rng.chance(0.4) else 0))
    n = max(1, min(max_attempts, n))
    if not will_pass and n == 1 and rng.chance(0.35):
        n = min(max_attempts, 2)
    return n


def _deadline_fraction(profile: dict, flags: tuple, rng) -> float:
    """返回提交发生在发布..截止区间的归一化位置（0=刚发布，1=截止），遵循给定区间分布。"""
    if "procrastinator" in flags or profile["archetype"] == "procrastinator":
        # 拖延型集中在截止前 24 小时内/最后 2 小时
        if rng.chance(0.55):
            return rng.uniform(0.88, 0.998)
        if rng.chance(0.7):
            return rng.uniform(0.7, 0.9)
        return rng.uniform(0.3, 0.9)
    if "progress_curve" in flags and rng.chance(0.35):
        return rng.uniform(0.45, 0.85)
    roll = rng.random()
    # 10% 发布后较短时间；25% 前半段；30% 截止前 1-3 天；25% 截止前 24 小时；10% 最后 2 小时
    if roll < 0.10:
        return rng.uniform(0.02, 0.18)
    if roll < 0.35:
        return rng.uniform(0.18, 0.55)
    if roll < 0.65:
        return rng.uniform(0.62, 0.86)
    if roll < 0.90:
        return rng.uniform(0.86, 0.975)
    return rng.uniform(0.975, 0.998)


def _submission_interval_seconds(prev_variant: dict, next_variant: dict, rng) -> int:
    """根据上一次失败原因估算修改耗时（秒）。"""
    if prev_variant["kind"] == "compile_error":
        return rng.randint(30, 240)
    err = (prev_variant.get("error_type") or "")
    if err in ("ZeroDivisionError", "TypeError", "NameError", "ValueError", "IndexError"):
        lo, hi = 180, 900
    elif next_variant["passed"] > prev_variant["passed"] and prev_variant["passed"] >= max(1, prev_variant["total"] // 2):
        lo, hi = 180, 1200
    elif prev_variant["kind"] == "runtime_error":
        lo, hi = 60, 600
    else:
        lo, hi = 600, 3600
    if rng.chance(0.12):
        # 隔天重新学习后再提交
        return rng.randint(4 * 3600, 30 * 3600)
    return rng.randint(lo, hi)


def _manual_review_pending(profile: dict, flags: tuple, rng) -> bool:
    if "pending_review" in flags:
        return True
    return rng.random() < 0.014


def _ai_review_pending(profile: dict, flags: tuple, rng) -> bool:
    if "ai_review" in flags:
        return True
    base = 0.035 + profile.get("appeal_tendency", 0.05) * 0.1
    return rng.random() < base


def _result_details_legacy(task: dict, variant: dict, version_id: int, error_type: str | None) -> dict:
    outcomes = variant["outcomes"]
    total = variant["total"]
    passed = variant["passed"]
    cases = []
    p_count = f_count = 0
    for idx, outcome in enumerate(outcomes):
        case_id = task["hidden_cases"][idx]["id"]
        oc = outcome.get("outcome")
        cases.append({"id": case_id, "outcome": oc if oc == "passed" else ("wrong_answer" if oc == "wrong" else "runtime_error"),
                      "reason": outcome.get("error")})
        if oc == "passed":
            p_count += 1
        else:
            f_count += 1
    group = {
        "id": "@binary", "dimension": "F", "max_score": 100.0, "passed": p_count, "failed": f_count,
        "platform_errors": [], "cases": cases, "binary": True,
        "earned": 100.0 if passed == total else 0.0, "scored": True, "case_total": total,
    }
    return {
        "groups": [group], "case_details": cases,
        "f_score": None, "r_score": None, "binary_score": 100.0 if passed == total else 0.0,
        "tests_passed": passed, "tests_total": total, "platform_errors": [],
        "needs_review": False, "grading_version_id": version_id,
        "error_type": error_type, "seed_fixture": True, "fixture_source": "realistic_seed_reference_variant",
    }


def _result_details_active(task: dict, variant: dict, version_id: int,
                           ai_a: float, ai_q: float, merged, needs_review: bool) -> dict:
    outcomes = variant["outcomes"]
    total = variant["total"]
    f_cases = []
    r_indices = list(range(max(0, total - 2), total))
    f_passed = r_passed = 0
    for idx, outcome in enumerate(outcomes):
        case_id = task["hidden_cases"][idx]["id"]
        oc = outcome.get("outcome")
        norm = "passed" if oc == "passed" else ("wrong_answer" if oc == "wrong" else "runtime_error")
        f_cases.append({"id": case_id, "outcome": norm, "reason": outcome.get("error")})
        if oc == "passed":
            f_passed += 1
            if idx in r_indices:
                r_passed += 1
    f_score = round(60.0 * f_passed / total, 4) if total else 0.0
    r_score = round(10.0 * r_passed / len(r_indices), 4) if r_indices else 0.0
    groups = [
        {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60.0, "passed": f_passed,
         "failed": total - f_passed, "platform_errors": [], "cases": f_cases, "binary": False,
         "earned": f_score, "scored": True, "case_total": total},
        {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10.0, "passed": r_passed,
         "failed": len(r_indices) - r_passed, "platform_errors": [], "cases": [f_cases[i] for i in r_indices],
         "binary": False, "earned": r_score, "scored": True, "case_total": len(r_indices)},
    ]
    return {
        "groups": groups, "case_details": f_cases, "f_score": f_score, "r_score": r_score,
        "binary_score": None, "tests_passed": variant["passed"], "tests_total": total,
        "platform_errors": [], "needs_review": needs_review, "grading_version_id": version_id,
        "ai_dimensions": {"algorithm": ai_a, "quality": ai_q},
        "final_score_100": merged.final_score_100,
        "seed_fixture": True, "fixture_source": "realistic_seed_reference_variant",
    }


def _build_ai_result(task: dict, variant: dict, ai_a: float, ai_q: float, needs_review: bool,
                     reason: str | None) -> dict:
    passed_all = variant["kind"] == "accepted"
    err = variant.get("error_type")
    if passed_all:
        strengths = ["全部公开与隐藏用例通过", "边界输入处理完整"]
        issues, suggestions = [], ["可以进一步精简重复代码，并为关键边界补充注释。"]
        evidence = "全部隐藏用例通过"
    else:
        strengths = ["完成了函数框架并返回了结果"] if variant["passed"] > 0 else ["完成了基本函数结构"]
        if err:
            issues = [f"运行或语法错误：{err}", f"仅通过 {variant['passed']}/{variant['total']} 个隐藏用例"]
            suggestions = ["先在本地运行公开样例检查语法与缩进", "检查空输入、单元素与返回类型"]
        elif variant["passed"] > 0:
            issues = [f"部分用例未通过（{variant['passed']}/{variant['total']}）", "边界条件或特殊输入处理不完整"]
            suggestions = ["针对未通过用例检查循环边界与返回值", "补充空列表、重复值、负数等测试"]
        else:
            issues = ["核心逻辑与题目要求不一致", "隐藏用例全部失败"]
            suggestions = ["重新阅读题面输入输出约定", "先用最小样例手工推演再编写代码"]
        evidence = f"通过 {variant['passed']}/{variant['total']} 个用例" + (f"，错误类型 {err}" if err else "")
    a_items = [
        {"criterion_id": "A1", "criterion": "核心功能实现", "level": "complete" if passed_all else ("partial" if variant["passed"] > 0 else "missing"),
         "score": round(min(ai_a, 10.0), 2), "max_score": 10, "code_lines": [1, 2],
         "evidence": evidence, "reason_code": None, "deduction_reason": None if passed_all else "部分用例失败"},
        {"criterion_id": "A2", "criterion": "算法思路与实现", "level": "complete" if ai_a >= 12 else "partial",
         "score": round(max(0.0, min(ai_a - 10, 6.0)), 2), "max_score": 6, "code_lines": [2, 3],
         "evidence": "实现思路可读" if not passed_all else "思路与题解一致", "reason_code": None,
         "deduction_reason": None if ai_a >= 12 else "实现不完整"},
        {"criterion_id": "A3", "criterion": "边界处理与复杂度", "level": "partial" if ai_a < 18 else "complete",
         "score": round(max(0.0, min(ai_a - 16, 4.0)), 2), "max_score": 4, "code_lines": [3],
         "evidence": "已处理部分边界" if ai_a < 18 else "边界覆盖完整", "reason_code": None,
         "deduction_reason": None if ai_a >= 18 else "边界条件遗漏"},
    ]
    q_items = [
        {"criterion_id": "Q1", "criterion": "可读性与命名", "level": "complete" if ai_q >= 2.4 else "partial",
         "score": round(min(ai_q, 3.0), 2), "max_score": 3, "code_lines": [1],
         "evidence": "命名可读", "reason_code": None, "deduction_reason": None},
        {"criterion_id": "Q2", "criterion": "代码结构", "level": "complete" if ai_q >= 3.5 else "partial",
         "score": round(max(0.0, min(ai_q - 3, 3.0)), 2), "max_score": 3, "code_lines": [1, 2],
         "evidence": "结构清晰", "reason_code": None, "deduction_reason": None},
        {"criterion_id": "Q3", "criterion": "重复与冗余", "level": "complete" if ai_q >= 5.5 else "partial",
         "score": round(max(0.0, min(ai_q - 6, 2.0)), 2), "max_score": 2, "code_lines": [2],
         "evidence": "无明显冗余", "reason_code": None, "deduction_reason": None},
        {"criterion_id": "Q4", "criterion": "接口、规范与安全", "level": "complete" if ai_q >= 7.5 else "partial",
         "score": round(max(0.0, min(ai_q - 8, 2.0)), 2), "max_score": 2, "code_lines": [1],
         "evidence": "遵守函数签名", "reason_code": None, "deduction_reason": None},
    ]
    return {
        "rubric_version": 1,
        "algorithm": {"dimension_score": round(ai_a, 2), "dimension_max": 20.0, "items": a_items},
        "code_quality": {"dimension_score": round(ai_q, 2), "dimension_max": 10.0, "items": q_items},
        "triggered_cap_rule_ids": [],
        "uncertainties": ([reason] if needs_review and reason else []),
        "needs_teacher_review": needs_review,
        "review_reason": reason,
        "student_feedback": {
            "strengths": strengths, "issues": issues, "suggestions": suggestions,
            "code_suggestions": [],
        },
        "seed_fixture": True,
        "fixture_source": "realistic_seed_reference_variant",
    }


def _env_for_question(ctx, question: JudgeQuestion, assignment: Assignment):
    from app.models import EnvironmentVersion
    return ctx["env_by_id"][assignment.environment_version_id]


def create_submissions(db: Session, cfg, ctx, people: dict) -> dict:
    """为作业题目生成多次提交轨迹、判题 Fixture、AI 评分与教师复核。"""
    writer = BulkWriter(db)
    profiles = people["profiles"]
    roster_by_offering = {k: {m["username"]: m for m in off["roster"]} for k, off in ctx["offerings"].items()}
    terms = ctx["terms"]
    cal = ctx["calendar"]
    sub_rows: list[dict] = []
    code_grade_rows: list[dict] = []
    manual_rows: list[dict] = []
    override_rows: list[dict] = []
    manual_audit_rows: list[dict] = []
    # 预先分配 id 空间（BulkWriter 会返回连续 id，便于交叉引用）
    next_sub_id = None
    next_cg_id = None
    next_msa_id = None
    next_ov_id = None
    sub_id_counter = 0
    cg_id_counter = 0
    msa_id_counter = 0
    ov_id_counter = 0
    stats = {"submissions": 0, "code_grades": 0, "manual_pending": 0, "ai_pending": 0, "manual_resolved": 0}
    # 计算起始 id（空表，从 1 开始；使用已有 max + 1 兼容重复重置后的自增）
    from sqlalchemy import func as sa_func
    next_sub_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(Submission.id), 0))) or 0) + 1
    next_cg_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(CodeGrade.id), 0))) or 0) + 1
    next_msa_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(ManualScoreAudit.id), 0))) or 0) + 1
    next_ov_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(GradeOverride.id), 0))) or 0) + 1
    # 预先获取题目的 rubric/version 信息已在 question_records
    qrecs_by_offering: dict[str, list[dict]] = {}
    for qrec in ctx["assignment_questions"]:
        qrecs_by_offering.setdefault(qrec["offering_key"], []).append(qrec)

    for off_key, off in ctx["offerings"].items():
        if off["term_key"] == "future":
            continue
        roster = off["roster"]
        if not roster:
            continue
        qrecs = qrecs_by_offering.get(off_key, [])
        if not qrecs:
            continue
        course_def = off["course_def"]
        flagship = bool(course_def.get("flagship"))
        term_cal = getattr(cal, off["term_key"])
        if off["term_key"] == "closed":
            term_start = _utc(term_cal.start_date, 0)
            term_end = _utc(term_cal.end_date, 15)
        else:
            term_start = _utc(term_cal.start_date, 0)
            term_end = cfg.anchor
        for qrec in qrecs:
            question: JudgeQuestion = qrec["question"]
            assignment: Assignment = qrec["assignment"]
            plan = qrec["plan"]
            task = qrec["task"]
            ai = qrec["ai"]
            version_id = qrec["version_id"]
            rubric_id = qrec["rubric_id"]
            max_attempts = qrec["max_attempts"]
            if assignment.status != "published" or assignment.published_at is None:
                continue
            published_at = _as_utc(assignment.published_at)
            due_at = _as_utc(assignment.due_at) if assignment.due_at else None
            kind = plan["kind"]
            audience = assignment.audience_mode
            if audience == "whitelist_only":
                invite_ids = {s.student_id for s in db.scalars(select(AssignmentAudienceStudent).where(
                    AssignmentAudienceStudent.assignment_id == assignment.id,
                    AssignmentAudienceStudent.kind == "include"))}
                eligible_roster = [m for m in roster if m["entry"]["user_id"] in invite_ids]
            else:
                eligible_roster = roster
            env_version_id = assignment.environment_version_id
            allowed_imports_snapshot = list(assignment.allowed_imports or [])
            snapshot_mode = assignment.import_policy_mode or "restricted"
            for member in eligible_roster:
                username = member["username"]
                entry = member["entry"]
                profile = profiles[username]
                flags = tuple(profile.get("flags", ()))
                joined_at = _as_utc(member["joined_at"])
                if joined_at > published_at + timedelta(days=1) and kind not in ("closed_graded",):
                    if joined_at > cfg.anchor:
                        continue
                if entry["status"] == "disabled" and off["term_key"] != "closed":
                    continue
                if "zero_activity" in flags or "no_course" in flags:
                    continue
                if "one_practice" in flags and kind != "closed_graded":
                    continue
                rng = make_rng(cfg.seed, "submission", off_key, question.id, username)
                interest = profile["course_interest"].get(off["course_code"], 1.0)
                # 参与概率
                submit_base = {
                    "elite": 0.99, "progress": 0.92, "upper_mid": 0.95, "steady": 0.88,
                    "biased": 0.89, "procrastinator": 0.80, "weak_diligent": 0.90,
                    "low_engagement": 0.42, "new_or_transfer": 0.72, "rare": 0.15,
                }.get(profile["archetype"], 0.85)
                if entry["status"] == "disabled":
                    submit_base *= 0.45
                if "low_activity" in flags:
                    if kind in ("ongoing", "upcoming", "extension"):
                        continue
                    if kind == "closed_recent" and rng.chance(0.75):
                        continue
                if "newcomer" in flags:
                    if published_at < joined_at or kind not in ("ongoing", "upcoming", "closed_recent"):
                        continue
                    # 新加入学生只做最近入班后的一个作业，保证有少量提交且不产生入班前活动
                    if assignment.id % 2 == 0:
                        continue
                    submit_base = 0.92
                if "one_practice" in flags and kind == "closed_graded":
                    continue
                if "procrastinator" in flags and kind == "upcoming":
                    # 拖延型尚未开始
                    continue
                submit_prob = submit_base * (0.8 + 0.25 * interest)
                submit_prob *= max(0.1, 1.0 - profile.get("missing_rate", 0.05) * 1.2)
                if kind == "ongoing":
                    # 进行中作业：一部分学生已提交
                    progress = max(0.0, min(1.0, (cfg.anchor - published_at).total_seconds() / max(1.0, (due_at - published_at).total_seconds())))
                    early_bias = 0.45 if profile.get("early_finish", 0.1) > 0.2 else 0.22
                    if "procrastinator" in flags or profile["archetype"] == "procrastinator":
                        early_bias = 0.08
                    if "progress_curve" in flags or "recent_improve" in flags:
                        early_bias = 0.5
                    submit_prob *= min(1.0, early_bias + 0.25 * progress)
                elif kind == "upcoming":
                    submit_prob *= 0.16 if profile["archetype"] in ("elite", "progress", "upper_mid") else 0.06
                elif kind == "extension":
                    submit_prob *= 0.55
                if "newcomer" in flags:
                    # 新加入学生即使落在 upcoming 也至少完成少量入班后作业
                    submit_prob = max(submit_prob, 0.95)
                if rng.random() > submit_prob:
                    continue
                # 成功概率与尝试次数
                span = max(1.0, (due_at - published_at).total_seconds())
                ratio = max(0.0, min(1.0, (min(cfg.anchor, due_at) - published_at).total_seconds() / span))
                if "progress_curve" in flags:
                    # 依据作业时间动态体现进步：早期作业低、中段提升、近期高
                    ratio = max(0.0, min(1.0, (published_at - term_start).total_seconds() / max(1.0, (cfg.anchor - term_start).total_seconds())))
                will_pass, p_pass = _should_pass(profile, flags, task, interest, ratio, rng)
                if kind == "extension" and profile["archetype"] not in ("elite", "upper_mid", "progress"):
                    will_pass = will_pass and rng.chance(0.5)
                n_attempts = _attempt_count(cfg, profile, flags, task, will_pass, p_pass, rng, max_attempts)
                if joined_at > published_at:
                    published_at_effective = joined_at
                else:
                    published_at_effective = published_at
                effective_due = due_at
                if off["term_key"] == "closed":
                    effective_due = min(due_at, term_end)
                else:
                    effective_due = min(due_at, cfg.anchor)
                if effective_due <= published_at_effective:
                    continue
                # 选择最后提交时间
                frac = _deadline_fraction(profile, flags, rng)
                if kind == "upcoming":
                    frac = min(frac, 0.15)
                if "newcomer" in flags:
                    frac = max(frac, 0.5)
                total_span = (effective_due - published_at_effective).total_seconds()
                last_time = published_at_effective + timedelta(seconds=max(1.0, min(total_span, total_span * frac)))
                # 加一点分钟内随机秒，避免集中整点
                last_time = last_time + timedelta(seconds=rng.randint(2, 57))
                if last_time > effective_due:
                    last_time = effective_due - timedelta(seconds=rng.randint(5, 120))
                if last_time <= published_at_effective:
                    last_time = published_at_effective + timedelta(seconds=rng.randint(60, 900))
                # 构建变体序列（从前到后）
                variants_seq: list[dict] = []
                if will_pass:
                    bugs_count = n_attempts - 1
                    if bugs_count <= 0:
                        variants_seq = [task["variants"][0]]
                    else:
                        prev_pass = 0
                        chosen_bugs = []
                        for b_idx in range(bugs_count):
                            bug = _pick_improving_bug(task, rng.sub("bug", b_idx), profile, flags, prev_pass)
                            chosen_bugs.append(bug)
                            prev_pass = max(prev_pass, bug["passed"])
                        variants_seq = chosen_bugs + [task["variants"][0]]
                else:
                    chosen_bugs = []
                    for b_idx in range(max(1, n_attempts)):
                        bug = _pick_bug_variant(task, rng.sub("bug", b_idx), profile, flags)
                        chosen_bugs.append(bug)
                    variants_seq = chosen_bugs
                # 反推每次提交时间
                times: list[datetime] = [None] * len(variants_seq)
                times[-1] = last_time
                for idx in range(len(variants_seq) - 2, -1, -1):
                    gap = _submission_interval_seconds(variants_seq[idx], variants_seq[idx + 1], rng.sub("gap", idx))
                    prev = times[idx + 1] - timedelta(seconds=gap)
                    times[idx] = prev
                # 若首次时间早于发布时间，整体后移
                earliest = times[0]
                if earliest < published_at_effective:
                    shift = (published_at_effective - earliest) + timedelta(seconds=rng.randint(30, 600))
                    times = [t + shift for t in times]
                    if times[-1] > effective_due:
                        # 压缩到窗口内
                        span_avail = (effective_due - published_at_effective).total_seconds()
                        if span_avail > 60:
                            total_needed = (times[-1] - times[0]).total_seconds()
                            if total_needed > span_avail - 300:
                                factor = (span_avail - 300) / max(1.0, total_needed)
                                times = [published_at_effective + timedelta(seconds=30 + (t - times[0]).total_seconds() * factor) for t in times]
                            else:
                                times = [t - (times[-1] - effective_due) - timedelta(seconds=60) for t in times]
                        if times[0] < published_at_effective:
                            times = [published_at_effective + timedelta(seconds=30 + i * 60) for i in range(len(times))]
                # 决定状态：待人工复核 / AI待复核 / 已完成
                final_variant = variants_seq[-1]
                manual_pending = (not ai) and kind in ("ongoing", "closed_recent", "upcoming") and not will_pass and _manual_review_pending(profile, flags, rng)
                ai_needs_review = ai and kind not in ("closed_graded",) and _ai_review_pending(profile, flags, rng.sub("review"))
                manual_resolved = False
                resolved_score = None
                if not ai and not manual_pending and rng.chance(0.018) and kind in ("closed_recent", "closed_graded"):
                    manual_resolved = True
                for a_idx, (variant, submitted_at) in enumerate(zip(variants_seq, times)):
                    is_final = a_idx == len(variants_seq) - 1
                    sub_id_counter += 1
                    sub_id = next_sub_id + sub_id_counter - 1
                    started_at = submitted_at + timedelta(seconds=rng.randint(1, 8))
                    elapsed_ms = rng.randint(15, 420)
                    finished_at = started_at + timedelta(milliseconds=elapsed_ms)
                    client_request_id = hashlib.md5(f"{question.id}:{username}:{a_idx}".encode()).hexdigest()[:32]
                    request_digest = hashlib.sha256(variant["code"].encode("utf-8")).hexdigest()
                    # 默认结果
                    if ai:
                        f_passed = variant["passed"]
                        # A/Q 维度：基于通过率与代码风格（accepted 高，bug 低）
                        ratio_p = variant["passed"] / max(1, variant["total"])
                        ability = _ability_at(profile, flags, ratio)
                        ai_a = round(max(2.0, min(20.0, (4.0 + 14.0 * ratio_p) * (0.85 + 0.25 * ability))), 2)
                        ai_q = round(max(2.0, min(10.0, 4.0 + 4.0 * profile.get("discipline", 0.6) + rng.uniform(-0.8, 0.8))), 2)
                        merged = merge_scores(f=round(60.0 * variant["passed"] / max(1, variant["total"]), 4),
                                              a=ai_a, r=0.0, q=ai_q, cap=None, exam_points=None)
                        # 实际上 F/R 分别计分，重新按分组计算
                        f_score = round(60.0 * variant["passed"] / max(1, variant["total"]), 4)
                        r_idx = list(range(max(0, variant["total"] - 2), variant["total"]))
                        r_pass = sum(1 for i in r_idx if variant["outcomes"][i].get("outcome") == "passed")
                        r_score = round(10.0 * r_pass / max(1, len(r_idx)), 4)
                        merged = merge_scores(f=f_score, a=ai_a, r=r_score, q=ai_q, cap=None, exam_points=None)
                        needs_review = ai_needs_review and is_final
                        reason = rng.choice(["AI 置信度低，建议教师复核", "代码实现与题目要求存在差异，需人工确认", "边界处理存在歧义，转人工复核"]) if needs_review else None
                        details = _result_details_active(task, variant, version_id, ai_a, ai_q, merged, needs_review)
                        if is_final and manual_resolved:
                            # 教师已认可 AI 结果或人工定分
                            pass
                        if needs_review:
                            sub_status, grading_status, score = "running", "completed", None
                        else:
                            sub_status, grading_status, score = "graded", "completed", merged.final_score_100
                        if is_final and manual_resolved and not needs_review:
                            # 人工复核后调整分数
                            resolved_score = round(max(0.0, min(100.0, merged.final_score_100 + rng.choice([-3.0, 3.0, 5.0]))), 4)
                            score = resolved_score
                            details["manual_review_history"] = [{
                                "action": "override", "score_before": merged.final_score_100,
                                "score_after": resolved_score, "reason": "复核后认可等价实现，调整最终得分",
                                "actor_id": off["teacher"].id,
                            }]
                        sub_row = {
                            "id": sub_id, "question_id": question.id, "student_id": entry["user_id"],
                            "code": variant["code"], "status": sub_status, "grading_status": grading_status,
                            "attempt_count": a_idx, "queued_at": submitted_at, "started_at": started_at,
                            "finished_at": finished_at, "last_error": None,
                            "claim_token": None, "heartbeat_at": None, "result_revision": 1 if (is_final and (manual_resolved or needs_review)) else 0,
                            "stdout": "", "stderr": "", "score": score, "result_details": details,
                            "tests_passed": variant["passed"], "tests_total": variant["total"],
                            "execution_time_ms": elapsed_ms, "environment_version_id": env_version_id,
                            "import_policy_mode_snapshot": snapshot_mode, "allowed_imports_snapshot": allowed_imports_snapshot,
                            "client_request_id": client_request_id, "request_digest": request_digest,
                            "grading_version_id": version_id, "created_at": submitted_at, "updated_at": finished_at,
                        }
                        sub_rows.append(sub_row)
                        # CodeGrade（AI 提交）
                        cg_id_counter += 1
                        cg_id = next_cg_id + cg_id_counter - 1
                        needs_review_final = needs_review
                        cg_status = "review_required" if needs_review_final else "completed"
                        if is_final and manual_resolved and not needs_review_final:
                            cg_status = "completed"
                        ai_result = _build_ai_result(task, variant, ai_a, ai_q, needs_review_final, reason)
                        cg_row = {
                            "id": cg_id, "submission_id": sub_id, "exam_answer_id": None,
                            "practice_submission_id": None, "rubric_id": rubric_id,
                            "mode": "active", "status": cg_status, "result_revision": 1 if needs_review_final else 0,
                            "functional_score": f_score, "algorithm_score": ai_a,
                            "robustness_score": r_score, "quality_score": ai_q,
                            "raw_total": merged.raw_total, "score_cap": None,
                            "final_score_100": resolved_score if (is_final and manual_resolved and not needs_review_final) else merged.final_score_100,
                            "scaled_score": resolved_score if (is_final and manual_resolved and not needs_review_final) else merged.final_score_100,
                            "deterministic_details": {"groups": details["groups"], "source": {"result_revision": 0, "grading_version_id": version_id}, "grading_version_id": version_id},
                            "static_analysis": _static_analysis_snapshot(variant["code"]),
                            "ai_result": ai_result, "ai_token_usage": rng.randint(700, 2400),
                            "raw_response": json.dumps(ai_result, ensure_ascii=False),
                            "needs_teacher_review": needs_review_final,
                            "review_reason": reason,
                            "attempt_count": 1, "queued_at": submitted_at, "started_at": started_at,
                            "finished_at": finished_at, "last_error": None, "claim_token": None,
                            "created_at": submitted_at, "updated_at": finished_at,
                        }
                        code_grade_rows.append(cg_row)
                        stats["code_grades"] += 1
                        if needs_review_final:
                            stats["ai_pending"] += 1
                        if is_final and manual_resolved:
                            # 生成 GradeOverride
                            ov_id_counter += 1
                            original_snapshot = {"final_score_100": merged.final_score_100, "algorithm_score": ai_a,
                                                 "quality_score": ai_q, "functional_score": f_score, "robustness_score": r_score,
                                                 "needs_teacher_review": False}
                            replacement_snapshot = {**original_snapshot, "final_score_100": resolved_score,
                                                    "scaled_score": resolved_score, "requested_scores": {"final_score_100": resolved_score}}
                            override_rows.append({
                                "id": next_ov_id + ov_id_counter - 1, "code_grade_id": cg_id,
                                "original_snapshot": original_snapshot, "replacement_snapshot": replacement_snapshot,
                                "reason": "复核后确认等价实现，补充边界分项分值",
                                "reviewer_id": off["teacher"].id,
                                "created_at": finished_at + timedelta(minutes=rng.randint(30, 240)),
                                "updated_at": finished_at + timedelta(minutes=rng.randint(30, 240)),
                            })
                            stats["manual_resolved"] += 1
                    else:
                        # legacy 确定性判分
                        if manual_pending and is_final:
                            sub_status, grading_status, score = "review_required", "completed", None
                            details = _result_details_legacy(task, variant, version_id, variant.get("error_type"))
                            details["manual_review"] = {
                                "required": True,
                                "reason": "代码与题目要求存在差异，需教师人工确认最终得分",
                            }
                            stats["manual_pending"] += 1
                        elif manual_resolved and is_final:
                            resolved_score = round(rng.choice([70.0, 78.0, 85.0, 92.0, 60.0, 100.0]), 2)
                            sub_status, grading_status, score = "graded", "completed", resolved_score
                            details = _result_details_legacy(task, variant, version_id, variant.get("error_type"))
                            details["manual_review"] = {"required": True, "reason": "教师已人工评定"}
                            details["manual_review_history"] = [{
                                "action": "manual_score", "score_before": variant.get("binary_score"),
                                "score_after": resolved_score, "reason": "人工评定：认可部分正确实现与代码结构",
                                "actor_id": off["teacher"].id,
                            }]
                            stats["manual_resolved"] += 1
                        else:
                            sub_status, grading_status = "graded", "completed"
                            score = 100.0 if variant["kind"] == "accepted" else 0.0
                            details = _result_details_legacy(task, variant, version_id, variant.get("error_type"))
                        sub_rows.append({
                            "id": sub_id, "question_id": question.id, "student_id": entry["user_id"],
                            "code": variant["code"], "status": sub_status, "grading_status": grading_status,
                            "attempt_count": a_idx, "queued_at": submitted_at, "started_at": started_at,
                            "finished_at": finished_at, "last_error": None,
                            "claim_token": None, "heartbeat_at": None, "result_revision": 1 if is_final and (manual_pending or manual_resolved) else 0,
                            "stdout": "", "stderr": "", "score": score, "result_details": details,
                            "tests_passed": variant["passed"], "tests_total": variant["total"],
                            "execution_time_ms": elapsed_ms, "environment_version_id": env_version_id,
                            "import_policy_mode_snapshot": snapshot_mode, "allowed_imports_snapshot": allowed_imports_snapshot,
                            "client_request_id": client_request_id, "request_digest": request_digest,
                            "grading_version_id": version_id, "created_at": submitted_at, "updated_at": finished_at,
                        })
                        if is_final and manual_resolved:
                            msa_id_counter += 1
                            manual_audit_rows.append({
                                "id": next_msa_id + msa_id_counter - 1, "target_kind": "submission", "target_id": sub_id,
                                "score": resolved_score, "reason": "人工评定：认可部分正确实现与代码结构",
                                "actor_id": off["teacher"].id, "actor_role": "teacher", "result_revision": 1,
                                "previous_score": None, "source": "manual_score",
                                "created_at": finished_at + timedelta(minutes=rng.randint(20, 180)),
                                "updated_at": finished_at + timedelta(minutes=rng.randint(20, 180)),
                            })
                    stats["submissions"] += 1
                # 以上按尝试逐一生成；结束学生循环

    # 批量写入 submissions/code_grades/...
    if sub_rows:
        sub_ids = writer.insert("submissions", sub_rows)
    if code_grade_rows:
        writer.insert("code_grades", code_grade_rows)
    if override_rows:
        writer.insert("grade_overrides", override_rows)
    if manual_audit_rows:
        writer.insert("manual_score_audits", manual_audit_rows)
    ctx["bulk_writer"] = writer
    logger.info("作业提交 %(submissions)s 条，CodeGrade %(code_grades)s，待人工 %(manual_pending)s，AI 待复核 %(ai_pending)s", stats)
    return stats
