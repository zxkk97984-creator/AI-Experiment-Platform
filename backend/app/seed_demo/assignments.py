# -*- coding: utf-8 -*-
"""作业 / 判题题目 / 提交与判题结果（评审 5：真实判题优先 + Fixture 降级）。

- 核心演示链（旗舰课程 legacy 判题作业 x 固定画像学生）优先真实 Docker 判题；
- 背景/历史数据为显式 seed_fixture Fixture（result_details 带 seed_fixture 标记，
  结构遵循 worker 输出格式 groups/system_errors/f_score/r_score）；
- 环境绑定全部使用 basic 档位真实可用版本（不伪造 digest）。
"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Assignment,
    AssignmentAudienceStudent,
    Course,
    EnvironmentVersion,
    JudgeQuestion,
    Submission,
    User,
)

from .constants import (
    ARCHETYPES,
    BACKGROUND_ARCHETYPE,
    COURSE_CATALOG,
    FIXED_STUDENT_DEFS,
    FLAGSHIP_COURSE_TITLE,
)
from .judge_real import judge_submission_real
from .marks import mark
from .rng import make_rng
from .tasks import (
    AI_ROBUSTNESS_TESTS, BASIC_TASKS, DATA_TASKS, resolve_data_task, task_variant_for,
)
from .timeline import DemoClock

logger = logging.getLogger("dai.seed_demo.assignments")

# 作业定义唯一事实源在 timeline.DemoClock.ASSIGNMENT_SPECS
# (course_title, key, title, ai, publish_offset, due_offset)
ASSIGNMENT_DEFS = DemoClock.ASSIGNMENT_SPECS
# 普通任务索引：ai=True 用 DATA_TASKS，否则轮换 BASIC_TASKS
_TASK_INDEX = {
    **{key: idx for idx, key in enumerate(["hw1", "hw2", "hw3", "py1", "py2", "ds1", "ml1", "st1"])},
    # ai1=缺失成绩填充（DATA_TASKS[1]），ai2=向量标准化（DATA_TASKS[0]）。
    "ai1": 1,
    "ai2": 0,
}


def _task_for(ai: bool, task_index: int, env_by_slug: dict):
    """返回 (task, bound_environment)；AI 题仅在已验证原生依赖时用 NumPy/Pandas。"""
    if ai:
        function_name = DATA_TASKS[task_index % len(DATA_TASKS)]["function_name"]
        return resolve_data_task(function_name, env_by_slug)
    return BASIC_TASKS[task_index % len(BASIC_TASKS)], env_by_slug["basic"]


def _task_allowed_imports(task: dict) -> list[str]:
    allowed = ["pytest"]
    if task.get("variant") == "numpy":
        allowed.append("numpy")
    elif task.get("variant") == "pandas":
        allowed.append("pandas")
    return allowed


def course_teacher_key(course_title: str) -> str:
    for title, teacher_key, _env, _status, _topics in COURSE_CATALOG:
        if title == course_title:
            return teacher_key
    return "teacher_zhang"


def create_assignments_and_questions(
    db: Session, clock: DemoClock, users: dict, courses: dict,
    env_by_slug: dict, ai_enabled_questions: list, offerings: dict | None = None,
):
    """创建作业与判题题目。

    返回 (assignments_by_course, questions_by_key)：
    - assignments_by_course: {course_title: {key: Assignment}}
    - questions_by_key: {(course_title, key): JudgeQuestion}（每题取第一个题目）
    """
    offerings = offerings or {}
    basic_env = env_by_slug["basic"]
    assignments_by_course: dict[str, dict[str, Assignment]] = {}
    questions_by_key: dict = {}

    for (course_title, key, title, ai, _pub, _due) in ASSIGNMENT_DEFS:
        course = courses[course_title]
        task, env = _task_for(ai, _TASK_INDEX.get(key, 0), env_by_slug)
        allowed_imports = _task_allowed_imports(task)

        assignment = db.scalar(
            select(Assignment).where(
                Assignment.course_id == course.id,
                Assignment.title == title,
            )
        )
        if assignment is None:
            assignment = Assignment(
                course_id=course.id,
                title=title,
                description=task["description"],
                status="published",
                due_at=clock.assignment_due(key),
                published_at=clock.assignment_published(key),
                created_by_id=users[course_teacher_key(course_title)].id,
                environment_version_id=env.id,
                offering_id=offerings.get(course_title).id if offerings.get(course_title) else None,
                import_policy_mode="restricted",
                allowed_imports=allowed_imports,
            )
            db.add(assignment)
            db.flush()
            logger.info("[创建] 作业 %s", title)
        else:
            assignment.status = "published"
            assignment.description = task["description"]
            assignment.due_at = clock.assignment_due(key)
            assignment.published_at = clock.assignment_published(key)
            assignment.environment_version_id = env.id
            assignment.import_policy_mode = "restricted"
            assignment.allowed_imports = allowed_imports
            if offerings.get(course_title):
                assignment.offering_id = offerings[course_title].id
            db.flush()
            logger.info("[更新] 作业 %s", title)
        mark(db, "assignments", assignment.id)
        assignments_by_course.setdefault(course_title, {})[key] = assignment

        # 题目：AI 作业 1 题；普通作业 1-2 题
        q_count = 1 if ai else (1 if _TASK_INDEX.get(key, 0) % 3 == 0 else 2)
        for q_index in range(q_count):
            q_task, _q_env = _task_for(ai, _TASK_INDEX.get(key, 0) + q_index, env_by_slug)
            q_title = f"{title} - {q_task['title']}" if q_count > 1 else title
            question = db.scalar(
                select(JudgeQuestion).where(
                    JudgeQuestion.assignment_id == assignment.id,
                    JudgeQuestion.title == q_title,
                )
            )
            if question is None:
                kwargs = dict(
                    assignment_id=assignment.id,
                    title=q_title,
                    description=q_task["description"],
                    function_name=q_task["function_name"],
                    signature=q_task["signature"],
                    starter_code=q_task["starter"],
                    public_cases=q_task["cases"],
                    hidden_tests=q_task["hidden"],
                    time_limit_ms=10000,
                    memory_limit_mb=256,
                    max_attempts=5,
                    environment_version_id=None,  # 继承作业默认
                    import_policy_mode="inherit",
                    allowed_imports=[],
                )
                if ai:
                    kwargs["grading_mode"] = "active"
                    kwargs["teacher_constraints"] = {
                        "require_function": q_task["function_name"],
                        "seed_ai_demo": True,
                        "seed_task_variant": q_task.get("variant"),
                        "seed_environment_mode": q_task.get("environment_mode"),
                    }
                    kwargs["reference_solution"] = q_task["solution"]
                    kwargs["test_groups"] = _ai_test_groups(q_task)
                    kwargs["score_cap_rules"] = [
                        {"id": "CAP1", "condition_code": "off_topic", "cap": 0,
                         "description": "明显偏离题意时总分上限为 0"},
                        {"id": "CAP2", "condition_code": "hardcoded_public_examples", "cap": 20,
                         "description": "硬编码公开样例时总分上限为 20"},
                    ]
                question = JudgeQuestion(**kwargs)
                db.add(question)
                db.flush()
                logger.info("[创建] 题目 %s", q_title)
            else:
                if ai:
                    question.grading_mode = "active"
                # Demo任务定义是唯一事实源：重播时同步题面/模板/样例，修复旧版依赖错误。
                question.description = q_task["description"]
                question.function_name = q_task["function_name"]
                question.signature = q_task["signature"]
                question.starter_code = q_task["starter"]
                question.public_cases = q_task["cases"]
                question.hidden_tests = q_task["hidden"]
                question.time_limit_ms = 10000
                question.memory_limit_mb = 256
                question.max_attempts = 5
                if ai:
                    question.reference_solution = q_task["solution"]
                    question.test_groups = _ai_test_groups(q_task)
                    question.score_cap_rules = [
                        {"id": "CAP1", "condition_code": "off_topic", "cap": 0,
                         "description": "明显偏离题意时总分上限为 0"},
                        {"id": "CAP2", "condition_code": "hardcoded_public_examples", "cap": 20,
                         "description": "硬编码公开样例时总分上限为 20"},
                    ]
                    constraints = dict(question.teacher_constraints or {})
                    constraints.update({
                        "require_function": q_task["function_name"],
                        "seed_ai_demo": True,
                        "seed_task_variant": q_task.get("variant"),
                        "seed_environment_mode": q_task.get("environment_mode"),
                    })
                    question.teacher_constraints = constraints
                db.flush()
            mark(db, "judge_questions", question.id)
            if ai:
                ai_enabled_questions.append(question)
            if (course_title, key) not in questions_by_key:
                questions_by_key[(course_title, key)] = question
    _ensure_draft_assignment(
        db, users, courses, basic_env, offerings.get("Web API 开发入门"),
    )
    _ensure_extension_assignment(
        db, clock, users, courses[FLAGSHIP_COURSE_TITLE],
        offerings.get(FLAGSHIP_COURSE_TITLE), basic_env,
        assignments_by_course, questions_by_key,
    )
    db.flush()
    return assignments_by_course, questions_by_key


def _ensure_draft_assignment(
    db: Session, users: dict, courses: dict, env: EnvironmentVersion, offering,
) -> None:
    """保留一个草稿作业，验证教师编辑态不会出现在学生待办。"""
    course = courses.get("Web API 开发入门")
    if course is None:
        return
    title = "草稿作业：REST 接口设计"
    assignment = db.scalar(select(Assignment).where(
        Assignment.course_id == course.id, Assignment.title == title))
    if assignment is None:
        assignment = Assignment(
            course_id=course.id, title=title,
            description="教师草稿，尚未发布；学生不可见。",
            status="draft", created_by_id=users["teacher_zhao"].id,
            offering_id=offering.id if offering else None,
            environment_version_id=env.id, import_policy_mode="restricted",
            allowed_imports=["pytest"],
        )
        db.add(assignment)
        db.flush()
        logger.info("[创建] 草稿作业 %s", title)
    else:
        assignment.status = "draft"
        assignment.offering_id = offering.id if offering else assignment.offering_id
        db.flush()
    mark(db, "assignments", assignment.id)


def _ensure_extension_assignment(
    db: Session, clock: DemoClock, users: dict, course: Course, offering,
    env: EnvironmentVersion, assignments_by_course: dict, questions_by_key: dict,
) -> None:
    """发布范围只有 12 人的拓展作业，用于验证未安排学生的权重重分配。"""
    title = "拓展挑战：正数求和限时赛"
    assignment = db.scalar(select(Assignment).where(
        Assignment.course_id == course.id, Assignment.title == title))
    if assignment is None:
        assignment = Assignment(
            course_id=course.id, title=title,
            description="限时拓展挑战，只有获得邀请的学生参加；不计入缺交。",
            status="published", due_at=clock.day(10, 23, 59),
            published_at=clock.day(-3, 9), created_by_id=users["teacher_zhang"].id,
            environment_version_id=env.id,
            offering_id=offering.id if offering else None,
            audience_mode="whitelist_only",
            import_policy_mode="restricted", allowed_imports=["pytest"],
        )
        db.add(assignment)
        db.flush()
        logger.info("[创建] 拓展作业 %s", title)
    else:
        assignment.status = "published"
        assignment.audience_mode = "whitelist_only"
        assignment.due_at = clock.day(10, 23, 59)
        if offering is not None:
            assignment.offering_id = offering.id
        db.flush()
    mark(db, "assignments", assignment.id)

    invitees = users["students"][:12]
    for student in invitees:
        link = db.scalar(select(AssignmentAudienceStudent).where(
            AssignmentAudienceStudent.assignment_id == assignment.id,
            AssignmentAudienceStudent.student_id == student.id,
            AssignmentAudienceStudent.kind == "include",
        ))
        if link is None:
            link = AssignmentAudienceStudent(
                assignment_id=assignment.id, student_id=student.id,
                kind="include", created_by_id=users["teacher_zhang"].id,
            )
            db.add(link)
            db.flush()
        mark(db, "assignment_audience_students", link.id)

    task = BASIC_TASKS[0]
    question = db.scalar(select(JudgeQuestion).where(
        JudgeQuestion.assignment_id == assignment.id,
        JudgeQuestion.title == title,
    ))
    if question is None:
        question = JudgeQuestion(
            assignment_id=assignment.id, title=title,
            description=task["description"], function_name=task["function_name"],
            signature=task["signature"], starter_code=task["starter"],
            public_cases=task["cases"], hidden_tests=task["hidden"],
            time_limit_ms=10000, memory_limit_mb=256, max_attempts=1,
            environment_version_id=None, import_policy_mode="inherit",
            allowed_imports=[],
        )
        db.add(question)
        db.flush()
        logger.info("[创建] 拓展作业题目 %s", title)
    mark(db, "judge_questions", question.id)
    _ensure_extension_grading_version(db, question, users["teacher_zhang"])
    assignments_by_course.setdefault(course.title, {})["extension"] = assignment
    questions_by_key[(course.title, "extension")] = question


def _ensure_extension_grading_version(db: Session, question: JudgeQuestion, teacher: User) -> None:
    """为拓展题建立可信逐例隔离评分版本，保证演示提交走真实自动判题。"""
    from app.services import grading_version_service as grading_versions
    from app.services.grading_values import encode_value

    if grading_versions.active_version_for(
            db, question_kind="assignment", question_id=question.id) is not None:
        return
    payload = {
        "schema_version": 2,
        "entry_function": "sum_positive",
        "execution_model": "data_v1",
        "binary_cases": [
            {"id": "EXT-1", "input": encode_value(([-2, 3, 4],)), "expected": encode_value(7),
             "compare": {"kind": "literal"}},
            {"id": "EXT-2", "input": encode_value(([],)), "expected": encode_value(0),
             "compare": {"kind": "literal"}},
            {"id": "EXT-3", "input": encode_value(([-1, -2],)), "expected": encode_value(0),
             "compare": {"kind": "literal"}},
            {"id": "EXT-4", "input": encode_value(([5, 6, 7],)), "expected": encode_value(18),
             "compare": {"kind": "literal"}},
        ],
        "groups": [],
    }
    version = grading_versions.create_draft(
        db, question_kind="assignment", question_id=question.id, payload=payload,
        entry_function="sum_positive", source_kind="manual",
        context_snapshot={"seed": True, "purpose": "演示真实 Docker 自动判题"},
        actor_id=teacher.id,
    )
    grading_versions.confirm_version(
        db, version, actor_id=teacher.id, confirm_isolated_case_v2=True,
    )
    grading_versions.activate_version(db, version, actor_id=teacher.id)
    grading_versions.set_question_current_version(
        db, question_kind="assignment", question_id=question.id, version_id=version.id,
    )
    mark(db, "judge_grading_versions", version.id)
    logger.info("[创建] 拓展题可信评分版本 v%s", version.version)


def _ai_test_groups(task: dict) -> list[dict]:
    robustness = AI_ROBUSTNESS_TESTS.get(
        task["function_name"], "def test_robustness():\n    assert True\n"
    )
    return [
        {
            "id": "F1",
            "name": "功能正确性",
            "dimension": "F",
            "max_score": 60,
            "tests": task["hidden"],
        },
        {
            "id": "R1",
            "name": "鲁棒性与边界",
            "dimension": "R",
            "max_score": 10,
            "tests": robustness,
        },
    ]


def prepare_assignment_grading_fixtures(
    db: Session, clock: DemoClock, env_by_slug: dict, assignments_by_course: dict,
) -> int:
    """Create credible active versions BEFORE seeded submissions (and their snapshots).

    Legacy published tasks get binary_cases; active AI tasks get F=60/R=10,
    an already-locked rubric, and a frozen data_v1 version bound to the
    question. Rubric/version order is therefore rubric → version → submission.
    """
    from app.services import grading_version_service as grading_versions
    from app.services.grading_values import encode_value
    from .ai_grading import _ensure_rubric

    def encoded_cases(prefix: str, cases: list[dict]) -> list[dict]:
        result = []
        for index, case in enumerate(cases):
            result.append({
                "id": f"{prefix}-{index + 1}",
                "input": encode_value(tuple(case.get("args") or [])),
                "expected": encode_value(case.get("expected")),
                "compare": dict(case.get("compare") or {"kind": "literal"}),
            })
        return result

    created = 0
    for assignment_map in assignments_by_course.values():
        for key, assignment in assignment_map.items():
            if assignment.status != "published":
                continue
            questions = list(db.scalars(
                select(JudgeQuestion).where(JudgeQuestion.assignment_id == assignment.id)
                .order_by(JudgeQuestion.id)
            ).all())
            for question in questions:
                active = grading_versions.active_version_for(
                    db, question_kind="assignment", question_id=question.id,
                )
                if active is not None:
                    context = active.context_snapshot or {}
                    if context.get("seed") or context.get("seed_task_fixture"):
                        mark(db, "judge_grading_versions", active.id)
                        if question.current_grading_version_id != active.id:
                            grading_versions.set_question_current_version(
                                db, question_kind="assignment", question_id=question.id,
                                version_id=active.id,
                            )
                    continue
                task = task_for_question(question)
                mode = question.grading_mode or "legacy"
                rubric_id = None
                if mode in ("active", "shadow"):
                    rubric = _ensure_rubric(db, question, task, is_exam=False, clock=clock)
                    rubric_id = rubric.id
                    functional_cases = encoded_cases("F", task.get("cases") or [])
                    robustness_cases = encoded_cases("R", task.get("robustness_cases") or (task.get("cases") or [])[-1:])
                    if not functional_cases or not robustness_cases:
                        raise RuntimeError(f"演示 AI 题 {question.id} 缺少可信用例")
                    payload = {
                        "schema_version": 2,
                        "entry_function": task["function_name"],
                        "execution_model": "data_v1",
                        "binary_cases": [],
                        "groups": [
                            {"id": "F1", "name": "功能正确性", "dimension": "F",
                             "max_score": 60, "cases": functional_cases},
                            {"id": "R1", "name": "鲁棒性与边界", "dimension": "R",
                             "max_score": 10, "cases": robustness_cases},
                        ],
                    }
                else:
                    binary_cases = encoded_cases("B", task.get("cases") or [])
                    if not binary_cases:
                        raise RuntimeError(f"演示自动判题作业 {question.id} 缺少可信用例")
                    payload = {
                        "schema_version": 2,
                        "entry_function": task["function_name"],
                        "execution_model": "data_v1",
                        "binary_cases": binary_cases,
                        "groups": [],
                    }
                actor_id = assignment.created_by_id
                version = grading_versions.create_draft(
                    db, question_kind="assignment", question_id=question.id,
                    payload=payload, entry_function=task["function_name"],
                    rubric_id=rubric_id, source_kind="manual", execution_mode="data_v1",
                    context_snapshot={
                        "seed": True, "seed_task_fixture": True,
                        "purpose": "演示任务可信评分版本与冻结快照",
                        "task_variant": task.get("variant"),
                        "environment_mode": task.get("environment_mode"),
                    },
                    actor_id=actor_id,
                )
                grading_versions.confirm_version(
                    db, version, actor_id=actor_id, confirm_isolated_case_v2=True,
                )
                grading_versions.activate_version(db, version, actor_id=actor_id)
                grading_versions.set_question_current_version(
                    db, question_kind="assignment", question_id=question.id, version_id=version.id,
                )
                mark(db, "judge_grading_versions", version.id)
                created += 1
                logger.info("[评分版本] %s v%s (%s)", question.title, version.version, task.get("variant") or mode)
    db.flush()
    return created


def create_submissions(
    db: Session, clock: DemoClock, users: dict, assignments_by_course: dict,
    questions_by_key: dict, env: EnvironmentVersion, use_real_judge: bool,
) -> int:
    """为作业创建提交与判题结果；返回创建的提交数。"""
    students: list[User] = users["students"]
    archetype_map = {uname: a for uname, _n, a in FIXED_STUDENT_DEFS}
    total = 0

    for (course_title, key), question in questions_by_key.items():
        assignment = assignments_by_course[course_title][key]
        effective_env = db.get(
            EnvironmentVersion,
            question.environment_version_id or assignment.environment_version_id,
        ) or env
        snapshot_allowed = list(assignment.allowed_imports or [])
        snapshot_mode = assignment.import_policy_mode or "restricted"
        ai = question.grading_mode == "active"
        audience_ids = None
        if getattr(assignment, "audience_mode", "all_enrolled") != "all_enrolled":
            from app.services.audience_service import effective_student_ids
            audience_ids = set(effective_student_ids(
                db, task_type="assignment", task_id=assignment.id, course=assignment.course))
        for student in students:
            if audience_ids is not None and student.id not in audience_ids:
                continue
            archetype = archetype_map.get(student.username, BACKGROUND_ARCHETYPE)
            profile = ARCHETYPES[archetype]
            rng = make_rng("submission", student.username, question.title)

            submit_rate = profile["submit_rate"]
            if ai and archetype == BACKGROUND_ARCHETYPE:
                submit_rate = min(submit_rate, 0.6)
            if rng.random() > submit_rate:
                continue

            # 缺交控制：按画像 missing_assignments 比例随机跳过
            missing = profile["missing_assignments"]
            if missing and rng.random() < missing / 10.0:
                continue

            # 尝试次数：困难学生多次修改
            attempts = 1
            if archetype == "struggling":
                attempts = rng.randint(2, 3)
            elif archetype == "average":
                attempts = rng.randint(1, 2)

            for attempt in range(1, attempts + 1):
                existing = db.scalar(
                    select(Submission).where(
                        Submission.question_id == question.id,
                        Submission.student_id == student.id,
                        Submission.attempt_count == attempt - 1,
                    )
                )
                if existing is not None:
                    mark(db, "submissions", existing.id)
                    total += 1
                    continue

                is_final = attempt == attempts
                if is_final:
                    pass_prob = (profile["score_lo"] + profile["score_hi"]) / 200.0
                    wrong = rng.random() > pass_prob
                else:
                    wrong = True  # 前几次尝试是错的
                code, outcome = _student_code(question, wrong, rng)

                submitted_at = (
                    clock.day(2, 10) if key == "extension"
                    else _submission_time(clock, rng, key)
                )

                sub = Submission(
                    question_id=question.id,
                    student_id=student.id,
                    code=code,
                    status="queued",
                    grading_status="pending",
                    attempt_count=attempt - 1,
                    environment_version_id=effective_env.id,
                    import_policy_mode_snapshot=snapshot_mode,
                    allowed_imports_snapshot=snapshot_allowed,
                    grading_version_id=question.current_grading_version_id,
                )
                db.add(sub)
                db.flush()
                mark(db, "submissions", sub.id)

                judged = False
                # 真实判题：仅 legacy 题目 + 固定画像学生（elite/average）。
                # 注意：背景学生 archetype 也取 "average"，必须用 username in
                # archetype_map 限定在 4 个固定学生内，否则 56 个背景学生也会
                # 触发真实判题（上次技术债：525 条 system_error 的来源之一）。
                if (
                    use_real_judge and not ai
                    and student.username in archetype_map
                    and archetype in ("elite", "average")
                ):
                    judged = judge_submission_real(db, sub, question)
                if not judged:
                    _fixture_judge_result(sub, outcome, rng, submitted_at)
                total += 1
    db.flush()
    return total


def task_for_question(question: JudgeQuestion) -> dict:
    """从题目字段反查任务字典（用于 Fixture 生成代码）。"""
    variant = (question.teacher_constraints or {}).get("seed_task_variant")
    return task_variant_for(question.function_name, variant)


def _student_code(question: JudgeQuestion, wrong: bool, rng):
    """生成学生代码：正确=参考答案；错误=含缺陷的变体。"""
    task = task_for_question(question)
    if not wrong:
        return task["solution"], "accepted"
    variants = [
        (task["starter"] + "\n    return 0", "wrong_answer"),
        ("def " + task["function_name"] + "(*args):\n    return None", "wrong_answer"),
        (task["solution"].replace("return ", "return None # TODO "), "wrong_answer"),
    ]
    return rng.choice(variants)


def _submission_time(clock: DemoClock, rng, key: str):
    """提交时间：发布后、截止前 3 天内集中。"""
    from datetime import timedelta as _td

    published = clock.assignment_published(key)
    due = clock.assignment_due(key)
    span = (due - published).total_seconds()
    t = published + _td(seconds=rng.uniform(0, span))
    # 60% 概率落在截止前 3 天
    if rng.random() < 0.6:
        window = min(_td(days=3), due - published)
        t = due - _td(seconds=rng.uniform(0, window.total_seconds()))
    return t


def _fixture_judge_result(sub: Submission, outcome: str, rng, submitted_at):
    """Fixture 判题结果：结构遵循 worker 输出（seed_fixture 显式标记）。"""
    from datetime import timedelta as _td

    from app.services.deterministic_scoring import calculate_group_score

    if outcome == "accepted":
        counts = {"passed": 3, "failed": 0, "errors": 0, "skipped": 0}
    else:
        passed = rng.randint(0, 1)
        counts = {"passed": passed, "failed": 3 - passed, "errors": 0, "skipped": 0}
    f_score = calculate_group_score(60, counts)
    r_score = calculate_group_score(10, counts)
    sub.status = "accepted" if outcome == "accepted" else "wrong_answer"
    sub.score = 100.0 if outcome == "accepted" else round(f_score + r_score, 4)
    sub.grading_status = "completed"
    sub.finished_at = submitted_at + _td(minutes=rng.randint(1, 30))
    sub.execution_time_ms = rng.randint(5, 300)
    sub.result_details = {
        "groups": [
            {"id": "F1", "name": "功能正确性", "dimension": "F", "max_score": 60,
             "score": f_score, "counts": counts},
        ],
        "system_errors": [],
        "f_score": f_score,
        "r_score": r_score,
        "seed_fixture": True,
    }
