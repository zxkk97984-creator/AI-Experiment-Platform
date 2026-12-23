# -*- coding: utf-8 -*-
"""正式考试、随堂测验、补考、逐题作答、监考事件与成绩汇总。"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func as sa_func, select, update
from sqlalchemy.orm import Session

from app.models import (
    CodeGrade, Exam, ExamAnswer, ExamAudienceStudent, ExamEvent, ExamGrade,
    ExamQuestion, ExamSubmission, QuestionRubric, User,
)
from app.services import grading_version_service as gv
from app.services.grading_version_service import freeze_exam_versions
from app.services.exam_grading import FinalizeOutcome, finalize_if_ready
from app.services.exam_service import freeze_exam_shuffle, score_non_code_answer
from app.services.grading_values import encode_value
from app.services.score_merger import merge_scores

from .assignments import GOOD_STYLE_FEEDBACK, BROKEN_STYLE_FEEDBACK, _ensure_rubric
from .content_courses import COURSES
from .content_experiments import QUESTION_BANK
from .dbio import sample_beijing_datetime
from .rng import make_rng
from .tasks import TASKS, tasks_for_course

logger = logging.getLogger("dai.seed_realistic.exams")

COURSE_DEF_BY_CODE = {c["code"]: c for c in COURSES}
CONTENT_ONLY_OFFERING = "cur-ml401-seis24"


def _as_utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _utc(d: date, hour: int = 9, minute: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc)


def _exam_plan(cfg, ctx, offering: dict) -> list[dict]:
    term_key = offering["term_key"]
    cal = ctx["calendar"]
    term_cal = getattr(cal, term_key)
    anchor = cfg.anchor
    key = offering["key"]
    course_def = offering["course_def"]
    rng = make_rng(cfg.seed, "exam-plan", key)
    if term_key == "future":
        return [{
            "kind": "draft_future", "title": f"计划考试：{course_def['title']} 综合测试",
            "status": "draft", "exam_kind": "final", "start_at": None, "end_at": None,
            "duration": 90, "include_code": False, "tier": "draft",
        }]
    if course_def["status"] == "draft":
        return [{
            "kind": "draft", "title": f"草稿考试：{course_def['title']} 基础测验",
            "status": "draft", "exam_kind": "quiz", "start_at": None, "end_at": None,
            "duration": 45, "include_code": False, "tier": "draft",
        }]
    if key == CONTENT_ONLY_OFFERING:
        return []
    if term_key == "closed":
        mid_start = _utc(term_cal.midterm_start, 9)
        mid_end = _utc(term_cal.midterm_start, 9) + timedelta(days=3, hours=8)
        final_start = _utc(term_cal.final_start, 9)
        final_end = _utc(term_cal.final_start, 9) + timedelta(days=3, hours=8)
        plans = [
            {
                "kind": "midterm", "title": f"{course_def['title']} 期中考试",
                "status": "published", "exam_kind": "midterm", "start_at": mid_start,
                "end_at": mid_end, "duration": 90, "include_code": flagship_of(course_def) or rng.chance(0.4),
                "tier": "closed_midterm", "show": True,
                "review_released_at": mid_end + timedelta(days=rng.randint(2, 5)),
            },
            {
                "kind": "final", "title": f"{course_def['title']} 期末考试",
                "status": "published", "exam_kind": "final", "start_at": final_start,
                "end_at": final_end, "duration": 120, "include_code": flagship_of(course_def) or rng.chance(0.35),
                "tier": "closed_final", "show": True,
                "review_released_at": final_end + timedelta(days=rng.randint(2, 5)),
            },
        ]
        if rng.chance(0.4):
            q_end = _utc(term_cal.start_date, 9) + timedelta(days=rng.randint(35, 60), hours=8)
            plans.append({
                "kind": "quiz", "title": f"{course_def['title']} 阶段测验",
                "status": "published", "exam_kind": "quiz", "start_at": q_end - timedelta(days=1),
                "end_at": q_end, "duration": 45, "include_code": False, "tier": "closed_quiz",
                "show": True, "review_released_at": q_end + timedelta(days=2),
            })
        return plans
    # 当前学期
    plans: list[dict] = []
    is_published_course = course_def["status"] != "draft"
    if not is_published_course:
        return []
    key_hash = int(hashlib.md5(key.encode()).hexdigest()[:8], 16)
    mid_start = _utc(term_cal.midterm_start, 9)
    mid_end = _utc(term_cal.midterm_start, 9) + timedelta(days=2, hours=6)
    final_start = _utc(term_cal.final_start, 9)
    final_end = _utc(term_cal.final_start, 9) + timedelta(days=2, hours=6)
    # 期中：约 55% 教学班；flagship 主班必为已完成并公开讲评
    flagship_main = key in ("cur-ai101-ai25", "cur-ai101-ai25ds25")
    if flagship_main or key_hash % 100 < 55:
        plans.append({
            "kind": "midterm", "title": f"{course_def['title']} 期中考试",
            "status": "published", "exam_kind": "midterm", "start_at": mid_start,
            "end_at": mid_end, "duration": 90,
            "include_code": flagship_of(course_def) or (key_hash % 3 == 0),
            "tier": "current_midterm", "show": True,
            "review_released_at": mid_end + timedelta(days=rng.randint(2, 4)),
            "open_quiz": False,
        })
    # 期末考试（未开始，无提交）
    if key_hash % 100 < 50 or flagship_main:
        plans.append({
            "kind": "final", "title": f"{course_def['title']} 期末考试",
            "status": "published", "exam_kind": "final", "start_at": final_start,
            "end_at": final_end, "duration": 120, "include_code": flagship_of(course_def),
            "tier": "current_final_upcoming", "show": False, "review_released_at": None,
        })
    # 随堂/章节测验：约 88% 教学班
    if flagship_main:
        # 进行中的开放随堂测验（真实当前活动）
        open_start = anchor - timedelta(minutes=15)
        open_end = anchor + timedelta(minutes=95)
        plans.append({
            "kind": "open_quiz", "title": "随堂测验：函数、列表与字典（进行中）",
            "status": "published", "exam_kind": "quiz", "start_at": open_start,
            "end_at": open_end, "duration": 60, "include_code": False,
            "tier": "open", "show": True, "review_released_at": None,
        })
    if key_hash % 100 < 88:
        quiz_kind = key_hash % 4
        if quiz_kind == 0:
            # 已结束，答卷状态混合（graded/submitted/grading/review_required）
            q_end = anchor - timedelta(days=rng.randint(3, 8), hours=rng.randint(0, 5))
            q_start = q_end - timedelta(days=2)
            tier = "quiz_mixed"
        elif quiz_kind == 1:
            # 已结束并完成评分，成绩已公开
            q_end = anchor - timedelta(days=rng.randint(8, 14), hours=rng.randint(0, 5))
            q_start = q_end - timedelta(days=2)
            tier = "quiz_graded"
        else:
            # 即将开始，无提交
            q_start = anchor + timedelta(days=rng.randint(2, 7), hours=rng.randint(1, 8))
            q_end = q_start + timedelta(days=1)
            tier = "quiz_upcoming"
        plans.append({
            "kind": "quiz", "title": f"{course_def['title']} 章节测验",
            "status": "published", "exam_kind": "quiz", "start_at": q_start,
            "end_at": q_end, "duration": 45, "include_code": tier == "quiz_mixed",
            "tier": tier, "show": tier != "quiz_upcoming" and rng.chance(0.8),
            "review_released_at": (q_end + timedelta(days=1)) if tier == "quiz_graded" else None,
        })
    # 个别教学班保留一个草稿考试
    if key_hash % 100 < 8:
        plans.append({
            "kind": "draft", "title": f"草稿考试：{course_def['title']} 综合测验",
            "status": "draft", "exam_kind": "quiz", "start_at": None, "end_at": None,
            "duration": 60, "include_code": False, "tier": "draft",
        })
    return plans


def flagship_of(course_def: dict) -> bool:
    return bool(course_def.get("flagship"))


def _pick_bank_questions(cfg, ctx, course_def: dict, count: int, rng) -> list[dict]:
    keywords = list(course_def.get("keywords", ())) + [course_def["title"]]
    def score(q):
        text = q["prompt"] + " " + " ".join(q["tags"])
        return sum(1 for kw in keywords if kw and kw in text)
    ordered = sorted(enumerate(QUESTION_BANK), key=lambda pair: (-score(pair[1]), pair[0]))
    top = [q for _, q in ordered]
    matched = [q for q in top if score(q) > 0]
    pool = matched if len(matched) >= count else top
    # 确定性按 rng 轮换题型选取
    chosen = []
    used = set()
    qtypes = ["single_choice", "multi_choice", "fill_blank", "true_false"]
    for i in range(count):
        candidates = [q for q in pool if id(q) not in used and q["qtype"] == qtypes[i % len(qtypes)]]
        if not candidates:
            candidates = [q for q in pool if id(q) not in used]
        if not candidates:
            break
        q = rng.choice(candidates)
        used.add(id(q))
        chosen.append(q)
    return chosen


def _exam_code_version(db, cfg, question: ExamQuestion, task: dict, teacher_id: int) -> tuple[int, int]:
    rubric_snap = _exam_rubric(db, cfg, question, task, teacher_id)
    cases = task["hidden_cases"]
    encoded = []
    for idx, case in enumerate(cases):
        encoded.append({"id": f"F-{idx + 1}", "input": encode_value(tuple(case["args"])),
                        "expected": encode_value(case["expected"]), "compare": {"kind": "literal"}})
    edge = []
    for idx, case in enumerate(cases[-2:] if len(cases) >= 2 else cases):
        edge.append({"id": f"R-{idx + 1}", "input": encode_value(tuple(case["args"])),
                     "expected": encode_value(case["expected"]), "compare": {"kind": "literal"}})
    payload = {
        "schema_version": 2, "entry_function": task["function_name"], "execution_model": "data_v1",
        "binary_cases": [],
        "groups": [
            {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60, "cases": encoded},
            {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10, "cases": edge},
        ],
    }
    version = gv.create_draft(
        db, question_kind="exam", question_id=question.id, payload=payload,
        entry_function=task["function_name"], rubric_id=rubric_snap.id, source_kind="manual",
        execution_mode="data_v1", grading_mode_snapshot="active",
        context_snapshot={"seed": True, "seed_realistic": True, "purpose": "合成考试 AI 评分 Fixture"},
        actor_id=teacher_id, commit=False,
    )
    gv.confirm_version(db, version, actor_id=teacher_id, confirm_isolated_case_v2=True)
    gv.activate_version(db, version, actor_id=teacher_id)
    gv.set_question_current_version(db, question_kind="exam", question_id=question.id, version_id=version.id)
    return version.id, rubric_snap.id


def _exam_rubric(db, cfg, question: ExamQuestion, task: dict, teacher_id: int) -> QuestionRubric:
    rubric_json = {
        "rubric_version": 1, "question_type": "考试编程题",
        "learning_objective": task["description"],
        "explicit_requirements": [f"实现 {task['function_name']} 函数并保持签名", "正确处理边界输入"],
        "teacher_constraints": ["不得修改评测入口或绕过测试"],
        "accepted_strategies": ["允许等价算法实现"],
        "algorithm_criteria": [
            {"id": "A1", "name": "核心功能实现", "points": 10, "description": "功能正确"},
            {"id": "A2", "name": "算法思路与实现", "points": 6, "description": "思路合理"},
            {"id": "A3", "name": "边界处理与复杂度", "points": 4, "description": "边界完整"},
        ],
        "quality_criteria": [
            {"id": "Q1", "name": "可读性与命名", "points": 3, "description": "命名清晰"},
            {"id": "Q2", "name": "代码结构", "points": 3, "description": "结构清晰"},
            {"id": "Q3", "name": "重复与冗余", "points": 2, "description": "无明显冗余"},
            {"id": "Q4", "name": "接口、规范与安全", "points": 2, "description": "遵守接口约定"},
        ],
        "uncertain_items": [],
    }
    snapshot = {"title": question.prompt, "description": task["description"],
                "function_name": task["function_name"], "is_exam": True,
                "teacher_constraints": question.teacher_constraints or {},
                "test_groups": question.test_groups or [], "reference_solution": task["solution"]}
    source_hash = hashlib.sha256(json.dumps({k: v for k, v in snapshot.items() if k != "reference_solution"},
                                            ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    rubric = QuestionRubric(
        exam_question_id=question.id, version=1, status="locked",
        source_hash=source_hash, source_snapshot=snapshot, rubric_json=rubric_json,
        model_name="realistic-seed-fixture", raw_response=json.dumps(rubric_json, ensure_ascii=False),
        locked_at=cfg.anchor - timedelta(days=60),
    )
    db.add(rubric)
    db.flush()
    return rubric


def _create_exam_row(db, cfg, ctx, off, plan: dict, teacher_id: int) -> Exam:
    rng = make_rng(cfg.seed, "exam-row", off["key"], plan["title"])
    created_at = (plan["start_at"] - timedelta(days=rng.randint(10, 18), hours=rng.randint(1, 8))) if plan["start_at"] else cfg.anchor - timedelta(days=rng.randint(2, 10))
    review_released_at = plan.get("review_released_at")
    exam = Exam(
        course_id=off["course_id"], offering_id=off["offering_id"], title=plan["title"],
        status=plan["status"], duration_minutes=plan["duration"],
        start_at=plan["start_at"], end_at=plan["end_at"], exam_kind=plan["exam_kind"],
        timing_mode="unified", shuffle_questions=rng.chance(0.3), shuffle_options=rng.chance(0.35),
        show_score_after_grading=bool(plan.get("show", False)),
        score_published_at=review_released_at if plan.get("show") else None,
        show_questions_after_review=bool(review_released_at),
        show_answers_after_review=bool(review_released_at),
        review_released_at=review_released_at,
        review_released_by_id=teacher_id if review_released_at else None,
        created_by_id=teacher_id, audience_mode="all_enrolled",
        created_at=created_at, updated_at=created_at,
    )
    db.add(exam)
    db.flush()
    return exam


def create_exams(db: Session, cfg, ctx, people: dict) -> None:
    """创建考试、题目与评分版本；填充 ctx['exams']。"""
    exams: dict[str, dict] = {}
    exam_counter = 0
    for key, off in ctx["offerings"].items():
        plans = _exam_plan(cfg, ctx, off)
        if not plans:
            continue
        course_def = off["course_def"]
        pool = tasks_for_course(tuple(course_def.get("keywords", ())) or (course_def["title"],), limit=20) or TASKS[:10]
        for plan in plans:
            exam_counter += 1
            rng = make_rng(cfg.seed, "exam-build", key, plan["title"])
            exam = _create_exam_row(db, cfg, ctx, off, plan, off["teacher"].id)
            questions: list[dict] = []
            include_code = bool(plan.get("include_code")) and plan["status"] == "published"
            if plan["tier"] in ("draft", "draft_future") and not include_code:
                obj_count = 3 if plan["tier"] == "draft" else 2
            else:
                obj_count = 5 if plan["exam_kind"] in ("midterm", "final") else 4
            if include_code:
                obj_count = max(2, obj_count - 1)
            bank_qs = _pick_bank_questions(cfg, ctx, course_def, obj_count, rng)
            # 分值：总分 100
            code_points = 20 if include_code else 0
            base_points = (100 - code_points) // max(1, len(bank_qs)) if bank_qs else 0
            remainder = (100 - code_points) - base_points * len(bank_qs)
            order = 0
            for qi, qdef in enumerate(bank_qs):
                points = base_points + (remainder if qi == len(bank_qs) - 1 else 0)
                question = ExamQuestion(
                    exam_id=exam.id, question_type=qdef["qtype"], prompt=qdef["prompt"],
                    options=qdef.get("options"), correct_answer=qdef["correct_answer"],
                    points=points, order_index=order, grading_mode="legacy",
                    teacher_constraints={"seed_realistic": True, "bank": True},
                    test_groups=[], score_cap_rules=[],
                    created_at=exam.created_at, updated_at=exam.created_at,
                )
                db.add(question)
                db.flush()
                questions.append({"question": question, "qdef": qdef, "code": False, "task": None})
                order += 1
            if include_code:
                task = rng.choice(pool)
                question = ExamQuestion(
                    exam_id=exam.id, question_type="code", prompt=f"编程题：{task['title']}。{task['description']}",
                    options=None, correct_answer={}, points=code_points, order_index=order,
                    starter_code=task["starter_code"],
                    public_cases=[{"id": c["id"], "args": c["args"], "expected": c["expected"]} for c in task["public_cases"]],
                    hidden_tests=json.dumps(task["hidden_cases"], ensure_ascii=False),
                    time_limit_ms=10000, memory_limit_mb=256, grading_mode="active",
                    teacher_constraints={"seed_realistic": True, "task_key": task["key"],
                                         "require_function": task["function_name"]},
                    reference_solution=task["solution"],
                    test_groups=[{"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60},
                                 {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10}],
                    score_cap_rules=[{"id": "CAP1", "condition_code": "off_topic", "cap": 0,
                                      "description": "明显偏离题意时总分上限为 0"}],
                    created_at=exam.created_at, updated_at=exam.created_at,
                )
                db.add(question)
                db.flush()
                version_id, rubric_id = _exam_code_version(db, cfg, question, task, off["teacher"].id)
                questions.append({"question": question, "qdef": None, "code": True, "task": task,
                                  "version_id": version_id, "rubric_id": rubric_id})
                order += 1
            rec = {
                "key": f"{key}:{plan['title']}", "offering_key": key, "offering": off,
                "course_id": off["course_id"], "offering_id": off["offering_id"],
                "exam": exam, "exam_id": exam.id, "plan": plan, "questions": questions,
                "teacher": off["teacher"], "rng_key": key,
            }
            exams[rec["key"]] = rec
    ctx["exams"] = exams
    ctx["exams_by_offering"] = {}
    for rec in exams.values():
        ctx["exams_by_offering"].setdefault(rec["offering_key"], []).append(rec)
    logger.info("考试 %s 场，题目 %s 道（含编程题 %s 道）", len(exams),
                sum(len(r["questions"]) for r in exams.values()),
                sum(1 for r in exams.values() for q in r["questions"] if q["code"]))


# ═══════════════════════════════════════════════════════════════════
# 答卷、逐题作答、补考与监考事件
# ═══════════════════════════════════════════════════════════════════
def _pick_objective_answer(question: ExamQuestion, profile: dict, rng, flags: tuple,
                           theory_skill: float, interest: float, *, force_wrong: bool = False) -> dict:
    qtype = question.question_type
    correct_doc = question.correct_answer or {}
    p_correct = max(0.06, min(0.96, 0.22 + 0.72 * theory_skill + (interest - 1.0) * 0.35))
    if force_wrong:
        p_correct = 0.04
    if profile["archetype"] == "elite":
        p_correct = min(0.97, p_correct + 0.08)
    if "theory_strong" in flags:
        p_correct = min(0.97, p_correct + 0.15)
    if "hands_strong" in flags or "theory_weak" in flags:
        p_correct = max(0.08, p_correct - 0.17)
    if profile["archetype"] in ("weak_diligent", "low_engagement", "rare"):
        p_correct = max(0.05, p_correct - 0.12)
    if profile.get("exam_anxiety", 0.3) > 0.5:
        p_correct = max(0.05, p_correct - 0.08)
    if qtype in ("single_choice",):
        correct = list(correct_doc.get("correct") or [])
        options = list((question.options or {}).keys())
        if rng.random() < p_correct and correct:
            return {"selected_options": [correct[0]]}
        wrong = [k for k in options if k not in set(correct)]
        return {"selected_options": [rng.choice(wrong)] if wrong else correct[:1]}
    if qtype == "multi_choice":
        correct = list(correct_doc.get("correct") or [])
        options = list((question.options or {}).keys())
        roll = rng.random()
        if roll < p_correct:
            return {"selected_options": sorted(correct)}
        if roll < p_correct + 0.22 and len(correct) > 1:
            return {"selected_options": sorted(rng.sample(correct, len(correct) - 1))}
        wrong = [k for k in options if k not in set(correct)]
        if wrong and correct:
            return {"selected_options": sorted(set(correct[:1] + [rng.choice(wrong)]))}
        return {"selected_options": sorted(correct[:-1] if len(correct) > 1 else correct)}
    if qtype == "true_false":
        correct = list(correct_doc.get("correct") or [])
        if rng.random() < min(0.95, p_correct + 0.08):
            return {"selected_options": correct[:1]}
        return {"selected_options": ["F" if correct == ["T"] else "T"]}
    if qtype == "fill_blank":
        accepted_map = {}
        for blank in correct_doc.get("blanks", []):
            bid = str(blank.get("id", ""))
            accepted = list(blank.get("accepted_answers") or [])
            if rng.random() < p_correct and accepted:
                accepted_map[bid] = accepted[0]
            elif accepted:
                wrong_forms = ["__错误", accepted[0] + " ", accepted[0].upper() if accepted[0].islower() else accepted[0].lower()]
                accepted_map[bid] = rng.choice(wrong_forms)
            else:
                accepted_map[bid] = ""
        return {"text_answers": accepted_map}
    return {}


def _exam_code_answer_and_grade(db, cfg, rec: dict, sub: ExamSubmission, qrec: dict, profile: dict,
                                flags: tuple, ability: float, interest: float, rng, *,
                                submission_started: datetime, frozen_points: float,
                                leave_pending: bool = False, force_review: bool = False,
                                override_score_percent: float | None = None, allow_review: bool = False,
                                force_fail: bool = False):
    task = qrec["task"]
    question = qrec["question"]
    variants = task["variants"]
    correct_v = variants[0]
    bugs = [v for v in variants if v["kind"] != "accepted"] or [correct_v]
    will_pass = rng.random() < max(0.05, min(0.94, (ability - 0.5) * 2.2 + 0.45 + (interest - 1) * 0.3))
    if "theory_strong" in flags:
        will_pass = will_pass and rng.chance(0.8)
    if "struggling" in flags or profile["archetype"] == "weak_diligent":
        will_pass = will_pass and rng.chance(0.65)
    if force_fail:
        will_pass = False
        variant = min(variants, key=lambda v: (v["passed"], v["total"]))
    else:
        variant = correct_v if will_pass else rng.choice(bugs)
        if override_score_percent is not None:
            # 定向构造考试表现（如进步型/补考）
            target_passed = max(0, min(variant["total"], round(variant["total"] * override_score_percent / 100.0)))
            cands = sorted(variants, key=lambda v: abs(v["passed"] - target_passed))
            variant = cands[0]
    answer = ExamAnswer(
        submission_id=sub.id, question_id=question.id, version=1,
        code_answer=variant["code"], selected_options=None, text_answers=None,
        score=None, grading_status="pending" if leave_pending else "completed",
        attempt_count=1, queued_at=submission_started,
        started_at=submission_started,
        finished_at=(None if leave_pending else submission_started + timedelta(seconds=rng.randint(4, 25))),
        result_revision=0,
        grading_version_id=qrec.get("version_id"),
    )
    db.add(answer)
    db.flush()
    if leave_pending:
        return answer, None
    # 计算确定性 F/R 与 AI 维度
    outcomes = variant["outcomes"]
    total = variant["total"]
    passed = variant["passed"]
    f_score = round(60.0 * passed / max(1, total), 4)
    r_idx = list(range(max(0, total - 2), total))
    r_pass = sum(1 for i in r_idx if outcomes[i].get("outcome") == "passed")
    r_score = round(10.0 * r_pass / max(1, len(r_idx)), 4)
    ratio_p = passed / max(1, total)
    ai_a = round(max(2.0, min(20.0, (4.0 + 14.0 * ratio_p) * (0.85 + 0.25 * ability))), 2)
    ai_q = round(max(2.0, min(10.0, 4.0 + 4.0 * profile.get("discipline", 0.6) + rng.uniform(-0.8, 0.8))), 2)
    merged = merge_scores(f=f_score, a=ai_a, r=r_score, q=ai_q, cap=None, exam_points=frozen_points)
    needs_review = force_review or (allow_review and rng.chance(0.035) and not will_pass)
    cg_status = "review_required" if needs_review else "completed"
    review_reason = "AI 置信度低，建议教师复核" if needs_review else None
    groups = []
    case_details = []
    for idx, outcome in enumerate(outcomes):
        oc = outcome.get("outcome")
        norm = "passed" if oc == "passed" else ("wrong_answer" if oc == "wrong" else "runtime_error")
        case_details.append({"id": task["hidden_cases"][idx]["id"], "outcome": norm, "reason": outcome.get("error")})
    groups = [
        {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60.0, "passed": passed,
         "failed": total - passed, "platform_errors": [], "cases": case_details, "binary": False,
         "earned": f_score, "scored": True, "case_total": total},
        {"id": "R1", "name": "鲁棒性与边界", "dimension": "R", "max_score": 10.0, "passed": r_pass,
         "failed": len(r_idx) - r_pass, "platform_errors": [], "cases": [case_details[i] for i in r_idx],
         "binary": False, "earned": r_score, "scored": True, "case_total": len(r_idx)},
    ]
    ai_result = {
        "rubric_version": 1,
        "algorithm": {"dimension_score": ai_a, "dimension_max": 20.0,
                      "items": [{"criterion_id": "A1", "criterion": "核心功能实现",
                                 "level": "complete" if passed == total else "partial",
                                 "score": round(min(ai_a, 10.0), 2), "max_score": 10,
                                 "code_lines": [1, 2], "evidence": f"通过 {passed}/{total} 个用例",
                                 "reason_code": None, "deduction_reason": None if passed == total else "部分用例失败"}]},
        "code_quality": {"dimension_score": ai_q, "dimension_max": 10.0,
                         "items": [{"criterion_id": "Q1", "criterion": "可读性与命名",
                                    "level": "complete" if ai_q >= 2.4 else "partial",
                                    "score": round(min(ai_q, 3.0), 2), "max_score": 3,
                                    "code_lines": [1], "evidence": "命名清晰", "reason_code": None, "deduction_reason": None}]},
        "triggered_cap_rule_ids": [], "uncertainties": (["AI 置信度低，建议教师复核"] if needs_review else []),
        "needs_teacher_review": needs_review, "review_reason": review_reason,
        "student_feedback": {"strengths": ["完成核心功能"] if passed == total else ["完成基本框架"],
                             "issues": [] if passed == total else [f"有 {total - passed} 个隐藏用例未通过"],
                             "suggestions": ["继续保持"] if passed == total else ["检查边界输入与返回类型"],
                             "code_suggestions": []},
        "seed_fixture": True, "fixture_source": "realistic_seed_reference_variant",
    }
    cg = CodeGrade(
        exam_answer_id=answer.id, submission_id=None, practice_submission_id=None,
        rubric_id=qrec["rubric_id"], mode="active", status=cg_status, result_revision=1 if needs_review else 0,
        functional_score=f_score, algorithm_score=ai_a, robustness_score=r_score, quality_score=ai_q,
        raw_total=merged.raw_total, score_cap=None,
        final_score_100=None if needs_review else merged.final_score_100,
        scaled_score=None if needs_review else merged.scaled_score,
        deterministic_details={"groups": groups, "grading_version_id": qrec["version_id"],
                               "source": {"result_revision": 0, "grading_version_id": qrec["version_id"]}},
        static_analysis={}, ai_result=ai_result, ai_token_usage=rng.randint(600, 2000),
        raw_response=json.dumps(ai_result, ensure_ascii=False),
        needs_teacher_review=needs_review, review_reason=review_reason, attempt_count=1,
        queued_at=submission_started, started_at=submission_started,
        finished_at=submission_started + timedelta(seconds=rng.randint(6, 30)),
        last_error=None, claim_token=None,
    )
    db.add(cg)
    db.flush()
    if needs_review:
        answer.score = None
        answer.grading_status = "completed"
    else:
        answer.score = merged.scaled_score
        answer.grading_status = "completed"
        answer.tests_passed = passed
        answer.tests_total = total
        answer.finished_at = cg.finished_at
    return answer, cg


def _finalize_and_backdate(db, cfg, sub: ExamSubmission, *, graded_at: datetime):
    db.info["dai_external_transaction"] = True
    result = finalize_if_ready(sub.id, db)
    db.refresh(sub)
    if result.outcome == FinalizeOutcome.GRADED:
        sub.graded_at = graded_at
        db.execute(update(ExamGrade).where(
            ExamGrade.exam_id == sub.exam_id, ExamGrade.student_id == sub.student_id
        ).values(created_at=graded_at, updated_at=graded_at))
    elif result.outcome == FinalizeOutcome.REVIEW_REQUIRED:
        if sub.status == "review_required":
            sub.review_required_at = graded_at
    db.flush()
    return result


def create_exam_submissions(db: Session, cfg, ctx, people: dict) -> None:
    """按考试类型生成答卷、逐题答案、关系冻结、成绩汇总、补考与监考事件。"""
    profiles = people["profiles"]
    anchor = cfg.anchor
    exams_by_offering = ctx["exams_by_offering"]
    exams = ctx["exams"]
    created_subs = 0
    created_answers = 0
    created_events = 0
    created_grades = 0
    # 1) 正考答卷
    for rec in exams.values():
        plan = rec["plan"]
        exam: Exam = rec["exam"]
        off = rec["offering"]
        tier = plan["tier"]
        if plan["status"] != "published" or exam.start_at is None:
            continue
        if tier in ("current_final_upcoming", "quiz_upcoming"):
            continue  # 未开始，无提交
        term_start = _utc(getattr(ctx["calendar"], off["term_key"]).start_date, 0)
        for member in off["roster"]:
            username = member["username"]
            entry = member["entry"]
            profile = profiles[username]
            flags = tuple(profile.get("flags", ()))
            # 补考型/重修型在历史旗舰课程正考中必须不及格，保证后续补考/重修关系真实
            closed_final_fail = (
                tier == "closed_final" and off["key"] == "closed-ai101-24"
                and username in ("demo_makeup_gui", "demo_retake_duan")
            )
            if entry["status"] != "active" and off["term_key"] != "closed":
                continue
            if "zero_activity" in flags or "no_course" in flags:
                continue
            if "one_practice" in flags and tier not in ("closed_midterm", "closed_final"):
                continue
            joined_at = _as_utc(member["joined_at"])
            if tier == "open":
                # 开放测验：仅 key 指定学生 + 部分普通学生正在答题或已交卷
                if username == "demo_in_exam_chen":
                    pass
                elif username not in ("demo_average_zhou", "demo_struggling_wang", "demo_progress_li", "demo_theory_liang") and not rng_take(cfg, rec, username, 0.12):
                    continue
            if joined_at > exam.start_at + timedelta(days=1) and tier not in ("closed_midterm", "closed_final", "closed_quiz"):
                # 新加入学生不参加入班前的考试
                if joined_at > exam.start_at + timedelta(days=1):
                    continue
            rng = make_rng(cfg.seed, "exam-sub", rec["key"], username)
            interest = profile["course_interest"].get(off["course_code"], 1.0)
            ability = _ability_at_exam(profile, flags, exam.start_at)
            # 缺考概率
            if tier in ("quiz_mixed", "quiz_graded", "open"):
                absent_rate = {"elite": 0.02, "progress": 0.04, "upper_mid": 0.04, "steady": 0.08,
                               "biased": 0.08, "procrastinator": 0.14, "weak_diligent": 0.05,
                               "low_engagement": 0.45, "new_or_transfer": 0.2, "rare": 0.5}.get(profile["archetype"], 0.07)
                if "low_activity" in flags:
                    absent_rate = 0.7
            else:
                absent_rate = {"elite": 0.0, "progress": 0.01, "upper_mid": 0.02, "steady": 0.04,
                               "biased": 0.03, "procrastinator": 0.08, "weak_diligent": 0.02,
                               "low_engagement": 0.3, "new_or_transfer": 0.08, "rare": 0.4}.get(profile["archetype"], 0.03)
                if tier == "closed_final" and username in ("demo_makeup_gui", "demo_retake_duan") and off["key"] == "closed-ai101-24":
                    absent_rate = 0.0
            if "high_absence_marker" in flags:
                absent_rate = 0.6
            if rng.random() < absent_rate:
                continue
            existing = db.scalar(select(ExamSubmission).where(
                ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == entry["user_id"]))
            if existing is not None:
                continue
            # 作答时间
            window_start = _as_utc(exam.start_at)
            window_end = _as_utc(exam.end_at)
            duration = timedelta(minutes=exam.duration_minutes)
            if tier == "open":
                if username == "demo_in_exam_chen":
                    started_at = anchor - timedelta(minutes=rng.randint(6, 12))
                    status_plan = "started"
                else:
                    # 一部分 started，一部分已提交
                    roll = rng.random()
                    if roll < 0.35:
                        started_at = anchor - timedelta(minutes=rng.randint(4, 13))
                        status_plan = "started"
                    elif roll < 0.6:
                        started_at = anchor - timedelta(minutes=rng.randint(35, 50))
                        status_plan = "submitted"
                    else:
                        started_at = anchor - timedelta(minutes=rng.randint(55, 70))
                        status_plan = "graded"
                if started_at < window_start:
                    started_at = window_start + timedelta(minutes=2)
            else:
                # 正常进入：开考后 0-35 分钟，少量临近允许时间进入
                roll = rng.random()
                if roll < 0.72:
                    offset_min = rng.randint(0, 30)
                elif roll < 0.92:
                    offset_min = rng.randint(30, 70)
                else:
                    offset_min = max(0, rng.randint(70, max(75, int((window_end - window_start).total_seconds() // 60) - exam.duration_minutes - 5)))
                started_at = window_start + timedelta(minutes=offset_min, seconds=rng.randint(0, 59))
                if started_at + duration > window_end:
                    # 允许窗口较长时不会发生；否则贴近结束进入
                    started_at = max(window_start, window_end - duration - timedelta(minutes=rng.randint(1, 10)))
                status_plan = "graded"
            # 计划交卷时间
            time_up = rng.chance(0.12) and status_plan != "started"
            if status_plan == "started":
                submitted_at = None
                expires_at = started_at + duration
                last_saved_at = (anchor - timedelta(minutes=rng.randint(1, 8))) if rng.chance(0.7) else None
            else:
                if time_up:
                    submitted_at = started_at + duration
                else:
                    frac = rng.uniform(0.38, 0.95)
                    if "procrastinator" in flags or profile["archetype"] == "procrastinator":
                        frac = rng.uniform(0.82, 0.99)
                    completed_all = rng.random() > 0.18
                    submitted_at = started_at + duration * frac
                    if submitted_at > window_end:
                        submitted_at = window_end
                expires_at = started_at + duration
                if submitted_at > expires_at:
                    submitted_at = expires_at
                    time_up = True
                last_saved_at = submitted_at - timedelta(seconds=rng.randint(5, 180))
                if last_saved_at < started_at:
                    last_saved_at = started_at
            # 状态计划（针对混合/审核）
            if status_plan != "started":
                if tier == "quiz_mixed":
                    roll = rng.random()
                    if roll < 0.55:
                        status_plan = "graded"
                    elif roll < 0.78:
                        status_plan = "submitted"
                    elif roll < 0.92:
                        status_plan = "grading"
                    else:
                        status_plan = "review_required"
                elif tier == "open":
                    status_plan = "graded" if status_plan == "graded" else "submitted"
                else:
                    status_plan = "graded"
            # 进行中答卷不设过期时间：避免隔离演示 API 的后台过期扫描器把 Fixture
            # 进行中答卷自动交卷并生成未登记行；待人工/等待判题答卷不填 submitted_at，
            # 避免后台扫描器按 5 分钟阈值自动恢复并重写 Fixture 状态。
            stored_expires_at = None if (tier == "open" and status_plan == "started") else expires_at
            stored_submitted_at = None if status_plan in ("submitted", "grading") else submitted_at
            sub = ExamSubmission(
                exam_id=exam.id, student_id=entry["user_id"], status=status_plan,
                score=None, started_at=started_at, expires_at=stored_expires_at,
                last_saved_at=last_saved_at, submission_reason=("time_up" if time_up else ("submit" if submitted_at else None)),
                submitted_at=stored_submitted_at, graded_at=None,
                review_reason=None, review_required_at=None,
                blur_count=0, away_total_ms=0, device_switch_count=0,
                write_generation=1,
                created_at=started_at, updated_at=submitted_at or started_at,
            )
            db.add(sub)
            db.flush()
            try:
                freeze_exam_versions(db, sub)
                if exam.shuffle_questions or exam.shuffle_options:
                    freeze_exam_shuffle(exam, sub, db)
            except Exception as exc:
                logger.warning("冻结考试版本失败 %s: %s", rec["key"], exc)
                raise
            created_subs += 1
            if status_plan == "started":
                # 开放测验中正在作答的学生：写入少量已保存答案（未评分）
                if username == "demo_in_exam_chen":
                    for qrec in rec["questions"][:2]:
                        if qrec["code"]:
                            continue
                        question = qrec["question"]
                        ans = ExamAnswer(
                            submission_id=sub.id, question_id=question.id, version=1,
                            selected_options=["A"] if question.question_type != "fill_blank" else None,
                            text_answers=({"b1": "def"} if question.question_type == "fill_blank" else None),
                            score=None, grading_status="pending",
                            saved_at_hint=None if False else None,
                        ) if False else ExamAnswer(
                            submission_id=sub.id, question_id=question.id, version=1,
                            selected_options=["A"] if question.question_type != "fill_blank" else None,
                            text_answers=({"b1": "def"} if question.question_type == "fill_blank" else None),
                            score=None, grading_status="pending",
                        )
                        db.add(ans)
                        db.flush()
                        created_answers += 1
                continue
            if status_plan == "submitted":
                continue  # 已交卷等待开始评分，不生成答案
            # 生成逐题作答
            needs_review_flag = status_plan == "review_required"
            code_review_assigned = False
            for qrec in rec["questions"]:
                question: ExamQuestion = qrec["question"]
                if qrec["code"]:
                    frozen = _frozen_points(sub, question.id)
                    if status_plan == "grading":
                        ans, _cg = _exam_code_answer_and_grade(
                            db, cfg, rec, sub, qrec, profile, flags, ability, interest, rng,
                            submission_started=started_at, frozen_points=frozen, leave_pending=True,
                            allow_review=(tier == "quiz_mixed"), force_fail=closed_final_fail)
                    else:
                        force_review = needs_review_flag and not code_review_assigned
                        if force_review:
                            code_review_assigned = True
                        ans, _cg = _exam_code_answer_and_grade(
                            db, cfg, rec, sub, qrec, profile, flags, ability, interest, rng,
                            submission_started=started_at, frozen_points=frozen,
                            force_review=force_review, allow_review=(tier == "quiz_mixed"),
                            force_fail=closed_final_fail)
                    created_answers += 1
                    continue
                if status_plan == "grading" and rng.chance(0.2):
                    # 存在待完成的客观题（平台评分中）
                    ans = ExamAnswer(
                        submission_id=sub.id, question_id=question.id, version=1,
                        selected_options=[], text_answers={}, score=None, grading_status="pending",
                    )
                    db.add(ans)
                    db.flush()
                    created_answers += 1
                    continue
                fields = _pick_objective_answer(question, profile, rng, flags,
                                                theory_skill=_theory_skill(profile, flags), interest=interest,
                                                force_wrong=closed_final_fail)
                # 未完成全部题目：部分学生留空白题
                if rng.chance(0.08) and status_plan != "review_required":
                    fields = {"selected_options": []} if question.question_type != "fill_blank" else {"text_answers": {}}
                ans = ExamAnswer(
                    submission_id=sub.id, question_id=question.id, version=1,
                    selected_options=fields.get("selected_options"),
                    text_answers=fields.get("text_answers"),
                    score=None, grading_status="completed",
                )
                frozen = _frozen_points(sub, question.id)
                ans.score = score_non_code_answer(question, ans, points=frozen)
                db.add(ans)
                db.flush()
                created_answers += 1
            db.flush()
            if status_plan == "grading":
                # 留在 grading 等待状态，不汇总
                sub.updated_at = started_at
                db.flush()
                continue
            # 汇总（grading 状态）— review_required 由 code answer 的 CodeGrade 驱动
            if status_plan == "review_required" and not code_review_assigned:
                # 没有代码题可触发复核时，将父状态保持 review_required 并记录原因
                sub.review_reason = "客观题评分存在争议，需教师人工确认"
                sub.review_required_at = _as_utc(sub.submitted_at) + timedelta(hours=rng.randint(1, 20))
                sub.status = "review_required"
                db.flush()
                continue
            # 先置 grading 以走正式 finalizer
            sub.status = "grading"
            db.flush()
            graded_at = _as_utc(sub.submitted_at) + timedelta(minutes=rng.randint(5, 180))
            # 对历史考试，graded_at 不能晚于参考时间/学期归档
            if off["term_key"] == "closed":
                cap = _utc(getattr(ctx["calendar"], "closed").end_date, 15)
                if graded_at > cap:
                    graded_at = cap
            if graded_at < _as_utc(sub.submitted_at):
                graded_at = _as_utc(sub.submitted_at) + timedelta(minutes=2)
            result = _finalize_and_backdate(db, cfg, sub, graded_at=graded_at)
            if result.outcome == FinalizeOutcome.GRADED:
                created_grades += 1
            # 部分学生答卷成绩与进步型/得分边界修正（通过写回答案分数会破坏一致性，因此不做分数硬改）
        # 2) 开放测验：为部分已提交/进行中答卷生成监考事件（在下面统一处理）
    # 3) 闭学期期末考试补考
    for rec in list(exams.values()):
        if rec["plan"]["tier"] != "closed_final":
            continue
        off = rec["offering"]
        original: Exam = rec["exam"]
        teacher = rec["teacher"]
        failed = list(db.execute(
            select(ExamSubmission.student_id, ExamSubmission.score, User.username)
            .join(User, User.id == ExamSubmission.student_id)
            .where(ExamSubmission.exam_id == original.id, ExamSubmission.status == "graded",
                   ExamSubmission.score < 60).order_by(ExamSubmission.student_id)
        ).all())
        # 保底：如果该教学班无人不及格，则跳过补考安排（避免生成无资格补考）
        if not failed:
            continue
        cal_closed = ctx["calendar"].closed
        makeup_start = _utc(cal_closed.makeup_start, 9)
        makeup_end = _utc(cal_closed.makeup_start, 9) + timedelta(days=2, hours=6)
        rng_m = make_rng(cfg.seed, "makeup", rec["key"])
        title = f"{off['course'].title} 补考（正考：{original.title}）"
        if len(title) > 200:
            title = title[:197] + "..."
        makeup = _create_exam_row(db, cfg, ctx, off, {
            "kind": "makeup", "title": title, "status": "published", "exam_kind": original.exam_kind,
            "start_at": makeup_start, "end_at": makeup_end, "duration": 90,
            "include_code": False, "tier": "makeup", "show": True,
            "review_released_at": makeup_end + timedelta(days=2),
        }, teacher.id)
        makeup.makeup_for_id = original.id
        makeup.makeup_rule = "capped"
        makeup.audience_mode = "whitelist_only"
        makeup.show_score_after_grading = True
        makeup.show_questions_after_review = True
        makeup.show_answers_after_review = True
        db.flush()
        bank_qs = _pick_bank_questions(cfg, ctx, off["course_def"], 4, rng_m)
        base_pts = 100 // max(1, len(bank_qs))
        rem = 100 - base_pts * len(bank_qs)
        mq_records = []
        for qi, qdef in enumerate(bank_qs):
            q = ExamQuestion(
                exam_id=makeup.id, question_type=qdef["qtype"], prompt=qdef["prompt"],
                options=qdef.get("options"), correct_answer=qdef["correct_answer"],
                points=base_pts + (rem if qi == len(bank_qs) - 1 else 0), order_index=qi,
                grading_mode="legacy", teacher_constraints={"seed_realistic": True, "bank": True},
                test_groups=[], score_cap_rules=[],
                created_at=makeup.created_at, updated_at=makeup.created_at,
            )
            db.add(q)
            db.flush()
            mq_records.append({"question": q, "code": False, "task": None})
        include_count = 0
        attend_count = 0
        for student_id, score, username in failed:
            entry = people["student_by_username"].get(username)
            if entry is None:
                continue
            if username == "demo_retake_duan":
                # 重修型保留正考不及格记录，不参加补考，通过当前学期重修
                continue
            # 补考资格名单
            db.add(ExamAudienceStudent(exam_id=makeup.id, student_id=student_id, kind="include",
                                       created_by_id=teacher.id))
            profile = profiles[username]
            rng = make_rng(cfg.seed, "makeup-sub", rec["key"], username)
            # 并非所有不及格学生都参加补考：覆盖缺考、通过、仍未通过、等待评分
            roll = rng.random()
            if roll < 0.22 and username != "demo_makeup_gui":
                continue  # 已获资格但缺考
            attend_count += 1
            started_at = makeup_start + timedelta(minutes=rng.randint(3, 35), seconds=rng.randint(0, 59))
            expires_at = started_at + timedelta(minutes=makeup.duration_minutes)
            submitted_at = started_at + timedelta(minutes=rng.randint(40, 88))
            if submitted_at > expires_at:
                submitted_at = expires_at
            # 补考表现：多数及格但 capped 60，部分仍不及格，极少数更高
            if username == "demo_makeup_gui":
                # 重点补考型：完整参加补考且及格，由成绩簿按 capped 规则封顶 60
                target_pct = 100.0
                status_plan = "graded"
            else:
                makeup_roll = rng.random()
                if makeup_roll < 0.58:
                    target_pct = rng.uniform(62, 86)
                    status_plan = "graded"
                elif makeup_roll < 0.86:
                    target_pct = rng.uniform(30, 58)
                    status_plan = "graded"
                elif makeup_roll < 0.94:
                    target_pct = rng.uniform(55, 72)
                    status_plan = "grading"
                else:
                    target_pct = rng.uniform(62, 80)
                    status_plan = "review_required"
            gradebook_target = off["key"] in ctx.get("gradebook_closed_keys", ())
            if gradebook_target and status_plan in ("grading", "review_required"):
                status_plan = "graded"
            if status_plan == "review_required" and username not in ("demo_makeup_gui",):
                status_plan = "graded"
            sub = ExamSubmission(
                exam_id=makeup.id, student_id=student_id, status=status_plan, score=None,
                started_at=started_at, expires_at=expires_at,
                last_saved_at=submitted_at - timedelta(seconds=30),
                submission_reason="submit" if submitted_at < expires_at else "time_up",
                submitted_at=(None if status_plan in ("submitted", "grading") else submitted_at),
                write_generation=1,
                created_at=started_at, updated_at=submitted_at,
            )
            db.add(sub)
            db.flush()
            freeze_exam_versions(db, sub)
            if makeup.shuffle_questions or makeup.shuffle_options:
                freeze_exam_shuffle(makeup, sub, db)
            created_subs += 1
            # 逐题答案：根据目标正确率生成
            for qrec in mq_records:
                question = qrec["question"]
                # 以目标正确率控制答对/答错，最后按真实 score_non_code_answer 计算总分
                p_target = max(0.0, min(1.0, target_pct / 100.0))
                correct_doc = question.correct_answer or {}
                qtype = question.question_type
                if qtype == "fill_blank":
                    ans_fields = {}
                    for blank in correct_doc.get("blanks", []):
                        bid = str(blank.get("id", ""))
                        accepted = list(blank.get("accepted_answers") or [])
                        if rng.random() < p_target and accepted:
                            ans_fields[bid] = accepted[0]
                        elif accepted:
                            ans_fields[bid] = "__错误"
                    ans = ExamAnswer(submission_id=sub.id, question_id=question.id, version=1,
                                     text_answers=ans_fields, score=None, grading_status="completed")
                elif qtype == "multi_choice":
                    correct = list(correct_doc.get("correct") or [])
                    options = list((question.options or {}).keys())
                    if rng.random() < p_target:
                        selected = sorted(correct)
                    elif rng.chance(0.5) and len(correct) > 1:
                        selected = sorted(rng.sample(correct, len(correct) - 1))
                    else:
                        wrong = [k for k in options if k not in set(correct)]
                        selected = sorted(set(correct[:1] + ([rng.choice(wrong)] if wrong else [])))
                    ans = ExamAnswer(submission_id=sub.id, question_id=question.id, version=1,
                                     selected_options=selected, score=None, grading_status="completed")
                else:
                    correct = list(correct_doc.get("correct") or [])
                    options = list((question.options or {}).keys())
                    if rng.random() < p_target and correct:
                        selected = [correct[0]]
                    else:
                        wrong = [k for k in options if k not in set(correct)]
                        selected = [rng.choice(wrong)] if wrong else []
                    ans = ExamAnswer(submission_id=sub.id, question_id=question.id, version=1,
                                     selected_options=selected, score=None, grading_status="completed")
                frozen = _frozen_points(sub, question.id)
                ans.score = score_non_code_answer(question, ans, points=frozen)
                db.add(ans)
                db.flush()
                created_answers += 1
            if status_plan == "grading":
                continue
            if status_plan == "review_required":
                sub.status = "review_required"
                sub.review_reason = "补考答卷需教师人工复核"
                sub.review_required_at = _as_utc(submitted_at) + timedelta(hours=rng.randint(1, 18))
                db.flush()
                continue
            sub.status = "grading"
            db.flush()
            graded_at = _as_utc(submitted_at) + timedelta(minutes=rng.randint(5, 120))
            result = _finalize_and_backdate(db, cfg, sub, graded_at=graded_at)
            if result.outcome == FinalizeOutcome.GRADED:
                created_grades += 1
        # 更新补考记录到 ctx 供成绩簿统计
        rec["makeup"] = {
            "exam": makeup, "exam_id": makeup.id, "original_exam_id": original.id,
            "questions": mq_records, "failed_count": len(failed), "attend_count": attend_count,
        }
    # 4) 监考事件（仅开放/近期测验，使用合成脱敏设备指纹）
    events_created = 0
    for rec in exams.values():
        if rec["plan"]["tier"] not in ("open", "quiz_mixed"):
            continue
        exam = rec["exam"]
        subs = list(db.scalars(select(ExamSubmission).where(ExamSubmission.exam_id == exam.id)).all())
        for sub in subs:
            rng = make_rng(cfg.seed, "exam-events", exam.id, sub.id)
            if sub.status == "started" and sub.student_id is not None:
                # 只给当前开放测验中的少量学生生成事件
                if rng.random() > 0.55:
                    continue
            elif rng.random() > 0.35:
                continue
            start = _as_utc(sub.started_at)
            end = _as_utc(sub.submitted_at) if sub.submitted_at else anchor
            if end <= start:
                end = start + timedelta(minutes=5)
            ip_hash = hashlib.sha256(f"synthetic-ip-{sub.id}-{exam.id}".encode()).hexdigest()
            ua_hash = hashlib.sha256(f"synthetic-ua-{sub.id}-{exam.id}".encode()).hexdigest()
            base_min = max(1, int((end - start).total_seconds() // 60))
            events = []
            blur_count = 0
            away_total = 0
            device_switch = 0
            # 1-2 次失焦/回到页面
            for k in range(rng.randint(0, 2)):
                t1 = start + timedelta(minutes=rng.randint(1, max(1, base_min - 4)), seconds=rng.randint(0, 50))
                dur = rng.randint(4000, 45000)
                t2 = min(end, t1 + timedelta(milliseconds=dur))
                events.append({"kind": "blur", "payload": {"reason": "window_blur", "synthetic": True},
                               "client_ts": t1, "server_ts": t1 + timedelta(milliseconds=200),
                               "duration_ms": None, "dedupe_key": f"evt-{sub.id}-blur-{k}"})
                events.append({"kind": "focus", "payload": {"reason": "window_focus", "synthetic": True},
                               "client_ts": t2, "server_ts": t2 + timedelta(milliseconds=180),
                               "duration_ms": dur, "dedupe_key": f"evt-{sub.id}-focus-{k}"})
                blur_count += 1
                away_total += dur
            if rng.chance(0.28):
                t = start + timedelta(minutes=rng.randint(2, max(2, base_min - 1)))
                events.append({"kind": "reconnect", "payload": {"attempt": 1, "synthetic": True},
                               "client_ts": t, "server_ts": t + timedelta(milliseconds=500),
                               "duration_ms": None, "dedupe_key": f"evt-{sub.id}-reconnect-0"})
            if rng.chance(0.10):
                t = start + timedelta(minutes=rng.randint(3, max(3, base_min - 1)))
                events.append({"kind": "device_switch", "payload": {"from": "device-a", "to": "device-b", "synthetic": True},
                               "client_ts": t, "server_ts": t + timedelta(milliseconds=300),
                               "duration_ms": None, "dedupe_key": f"evt-{sub.id}-device-0"})
                device_switch += 1
            if rng.chance(0.10):
                t = start + timedelta(minutes=rng.randint(2, max(2, base_min - 1)))
                events.append({"kind": "warning", "payload": {"message": "检测到切换页面，请专注考试", "synthetic": True},
                               "client_ts": t, "server_ts": t + timedelta(milliseconds=250),
                               "duration_ms": None, "dedupe_key": f"evt-{sub.id}-warning-0"})
            if rng.chance(0.08):
                t = start + timedelta(minutes=rng.randint(2, max(2, base_min - 1)))
                events.append({"kind": "autosave_rejected", "payload": {"code": "VERSION_CONFLICT", "synthetic": True},
                               "client_ts": t, "server_ts": t + timedelta(milliseconds=150),
                               "duration_ms": None, "dedupe_key": f"evt-{sub.id}-autosave-0"})
            for ev in events:
                dedupe = ev["dedupe_key"]
                # 幂等：duplicate 上报不会生成重复事件（唯一约束 + 我们不重复插入）
                exists = db.scalar(select(ExamEvent.id).where(
                    ExamEvent.submission_id == sub.id, ExamEvent.dedupe_key == dedupe))
                if exists:
                    continue
                db.add(ExamEvent(
                    exam_id=exam.id, submission_id=sub.id, kind=ev["kind"], payload=ev["payload"],
                    client_ts=ev["client_ts"], server_ts=ev["server_ts"],
                    duration_ms=ev["duration_ms"], ip_hash=ip_hash, ua_hash=ua_hash,
                    dedupe_key=dedupe, created_at=ev["server_ts"], updated_at=ev["server_ts"],
                ))
                events_created += 1
            sub.blur_count = blur_count
            sub.away_total_ms = away_total
            sub.device_switch_count = device_switch
        db.flush()
    created_events = events_created

    ctx["exam_stats"] = {"submissions": created_subs, "answers": created_answers,
                         "grades": created_grades, "events": created_events}
    logger.info("考试答卷 %s 份，逐题作答 %s 条，汇总成绩 %s 条，监考事件 %s 条",
                created_subs, created_answers, created_grades, created_events)


def rng_take(cfg, rec, username, probability: float) -> bool:
    rng = make_rng(cfg.seed, "open-take", rec["key"], username)
    return rng.random() < probability


def _ability_at_exam(profile: dict, flags: tuple, when: datetime) -> float:
    # 与作业相同的长期能力曲线（以参考日期为终点的相对进度由 profile 粗略估计）
    if "progress_curve" in flags:
        return 0.72
    start = profile["start_ability"]
    end = profile["ability"]
    if "theory_strong" in flags:
        end = max(0.3, end - 0.05)
    if "hands_strong" in flags:
        end = min(0.97, end + 0.04)
    return start + (end - start) * 0.78


def _theory_skill(profile: dict, flags: tuple) -> float:
    base = profile.get("ability", 0.65)
    if "theory_strong" in flags:
        base += 0.16
    if "hands_strong" in flags or "theory_weak" in flags:
        base -= 0.16
    if profile["archetype"] == "elite":
        base += 0.06
    if "struggling" in flags or profile["archetype"] == "weak_diligent":
        base -= 0.06
    return max(0.05, min(0.97, base))


def _frozen_points(sub: ExamSubmission, question_id: int) -> float:
    from app.services.grading_version_service import frozen_points_for_question
    points = frozen_points_for_question(sub, question_id)
    if points is None:
        raise RuntimeError(f"答卷缺少冻结分值: submission={sub.id}, question={question_id}")
    return points
