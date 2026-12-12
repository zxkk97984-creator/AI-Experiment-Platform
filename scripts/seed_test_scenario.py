# -*- coding: utf-8 -*-
"""
本地开发定制测试数据生成器
============================
生成 5 个学生账号（demo_student_01~05）+ 复用 teacher_zhang，
包含课时进度、作业提交、考试记录、实验记录、公告、通知、成绩册等全量数据。

用法（在 backend/ 目录执行）：
    python ../scripts/seed_test_scenario.py

脚本幂等：已存在的实体会被复用/更新，可重复运行。
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select
from app.database import SessionLocal
from app.models import (
    User, AcademicTerm, Major, TeachingClass, TeachingClassStudent,
    AdministrativeClass, AdministrativeClassMembership,
    Course, Chapter, Lesson, LessonProgress,
    CourseOffering, OfferingEnrollment, CourseEnrollment,
    Assignment, JudgeQuestion, Submission,
    Exam, ExamQuestion, ExamSubmission, ExamAnswer, ExamGrade,
    NotebookTemplate, NotebookTemplateVersion, ExperimentModule,
    ExperimentRecord, ExperimentSubmission,
    Announcement, AnnouncementRead, Notification, NotificationRead,
    Gradebook, GradebookCategory, GradebookColumn, GradebookEntry, GradebookSnapshot,
    EnvironmentVersion,
)
from app.security import hash_password
from app.services.offering_service import enroll_student
from app.services.deterministic_scoring import calculate_group_score

# ── 固定配置 ────────────────────────────────────────────────────────────
REF_DATE = date(2026, 11, 25)          # 今天，所有历史数据以此为锚点
PASSWORD = "Test1234!"                 # 与现有内部种子账号一致
TERM_CODE = "2026-INTERNAL-TEST"       # 复用现有学期
TEACHER_USERNAME = "teacher_zhang"     # 复用现有教师

STUDENT_DEFS = [
    # (username, real_name, student_no, archetype)
    ("demo_student_01", "张伟", "20260001", "elite"),
    ("demo_student_02", "李娜", "20260002", "average"),
    ("demo_student_03", "王强", "20260003", "average"),
    ("demo_student_04", "刘洋", "20260004", "struggling"),
    ("demo_student_05", "陈静", "20260005", "new"),
]

PROFILES = {
    "elite":      {"submit": 1.00, "lo": 92, "hi": 100, "lesson": 1.00, "exp": 3, "exam": 1.00},
    "average":    {"submit": 0.90, "lo": 72, "hi": 88,  "lesson": 0.75, "exp": 2, "exam": 0.90},
    "struggling": {"submit": 0.60, "lo": 35, "hi": 58,  "lesson": 0.40, "exp": 1, "exam": 0.60},
    "new":        {"submit": 0.40, "lo": 50, "hi": 75,  "lesson": 0.20, "exp": 1, "exam": 0.40},
}

COURSE_DEFS = [
    ("Python 程序设计（2026 测试班）", "CS-TEST-PY", ["Python 基础", "函数与模块", "数据结构入门"]),
    ("数据结构与算法（2026 测试班）", "CS-TEST-DS", ["线性结构", "树与递归", "排序算法"]),
]

ASSIGNMENT_DEFS = [
    # (title, publish_offset, due_offset, function_name)
    ("作业一：正数求和", -80, -60, "sum_positive"),
    ("作业二：括号匹配", -55, -35, "is_balanced"),
    ("作业三：二分查找", -30, -10, "binary_search"),
]

EXAM_DEFS = [
    # (title, start_offset, end_offset, review_offset)
    ("期中测验：Python 基础", -35, -31, -28),
    ("阶段性测验：数据结构", -18, -14, -12),
]

TASK_SOLUTIONS = {
    "sum_positive": (
        "def sum_positive(values):\n"
        "    return sum(v for v in values if v > 0)\n",
        "def sum_positive(values):\n    # TODO\n    return 0\n",
    ),
    "is_balanced": (
        "def is_balanced(text):\n"
        "    stack = []\n"
        "    pairs = {')': '(', ']': '[', '}': '{'}\n"
        "    for ch in text:\n"
        "        if ch in '([{':\n"
        "            stack.append(ch)\n"
        "        elif ch in ')]}':\n"
        "            if not stack or stack.pop() != pairs[ch]:\n"
        "                return False\n"
        "    return not stack\n",
        "def is_balanced(text):\n    return True\n",
    ),
    "binary_search": (
        "def binary_search(nums, target):\n"
        "    lo, hi = 0, len(nums) - 1\n"
        "    while lo <= hi:\n"
        "        mid = (lo + hi) // 2\n"
        "        if nums[mid] == target:\n"
        "            return mid\n"
        "        if nums[mid] < target:\n"
        "            lo = mid + 1\n"
        "        else:\n"
        "            hi = mid - 1\n"
        "    return -1\n",
        "def binary_search(nums, target):\n    return 0\n",
    ),
}


def dt(offset, hour=10, minute=0):
    return datetime.combine(
        REF_DATE + timedelta(days=offset), time(hour, minute), tzinfo=timezone.utc
    )


def get_or_create(db, model, **kwargs):
    conditions = [getattr(model, k) == v for k, v in kwargs.items()]
    row = db.scalar(select(model).where(*conditions))
    if row is None:
        row = model(**kwargs)
        db.add(row)
        db.flush()
    return row


# ── 1. 用户 ─────────────────────────────────────────────────────────────
def ensure_users(db):
    password_hash = hash_password(PASSWORD)
    teacher = db.scalar(select(User).where(User.username == TEACHER_USERNAME))
    if teacher is None:
        raise RuntimeError(f"未找到教师账号 {TEACHER_USERNAME}，请先运行内部种子")

    students = {}
    for username, real_name, student_no, archetype in STUDENT_DEFS:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            user = User(
                username=username, real_name=real_name, role="student",
                status="active", student_no=student_no, password_hash=password_hash,
                department="计算机学院",
            )
            db.add(user)
            db.flush()
            print(f"[创建] 学生 {username} {real_name}")
        else:
            user.real_name = real_name
            user.student_no = student_no
            user.role, user.status = "student", "active"
            user.department = "计算机学院"
            db.flush()
        students[username] = user
    return teacher, students


# ── 2. 学期 / 教学班 / 行政班 / 选课 ───────────────────────────────────
def ensure_academics(db, students):
    term = db.scalar(select(AcademicTerm).where(AcademicTerm.code == TERM_CODE))
    if term is None:
        raise RuntimeError(f"未找到学期 {TERM_CODE}，请先运行内部种子")

    major = get_or_create(db, Major, code="CS-TEST", name="计算机科学与技术", status="active")

    tc = db.scalar(
        select(TeachingClass).where(
            TeachingClass.academic_term_id == term.id,
            TeachingClass.code == "TEST-2026-01班",
        )
    )
    if tc is None:
        tc = TeachingClass(
            academic_term_id=term.id, code="TEST-2026-01班",
            name="2026 测试教学班", status="active",
        )
        db.add(tc)
        db.flush()

    admin_class = db.scalar(select(AdministrativeClass).where(AdministrativeClass.code == "CS-TEST-2026-01"))
    if admin_class is None:
        admin_class = AdministrativeClass(
            major_id=major.id, code="CS-TEST-2026-01", name="计算机 2026 测试班",
            entry_year=2026, status="active",
        )
        db.add(admin_class)
        db.flush()

    for user in students.values():
        member = db.scalar(
            select(TeachingClassStudent).where(
                TeachingClassStudent.teaching_class_id == tc.id,
                TeachingClassStudent.student_id == user.id,
            )
        )
        if member is None:
            db.add(TeachingClassStudent(
                teaching_class_id=tc.id, student_id=user.id, status="active"
            ))
            db.flush()
        adm = db.scalar(
            select(AdministrativeClassMembership).where(
                AdministrativeClassMembership.active_student_id == user.id
            )
        )
        if adm is None:
            db.add(AdministrativeClassMembership(
                administrative_class_id=admin_class.id, student_id=user.id,
                active_student_id=user.id, status="active",
                joined_at=dt(-95),
            ))
            db.flush()
    db.flush()
    return term, tc


# ── 3. 课程 / 章节 / 课时 / 教学班实例 / 选课 ─────────────────────────
def ensure_courses(db, teacher, students, term, tc):
    courses = {}
    for title, code, topics in COURSE_DEFS:
        course = db.scalar(select(Course).where(Course.title == title))
        if course is None:
            course = Course(
                title=title, code=code,
                description=f"《{title}》——本地测试课程，覆盖章节、课时、作业、考试与实验。",
                status="published", teacher_id=teacher.id,
                academic_term_id=term.id, visibility="class",
                start_time=dt(-90), default_score=100.0,
            )
            db.add(course)
            db.flush()
            print(f"[创建] 课程 {title}")

        lessons = []
        for ci, topic in enumerate(topics):
            chapter = db.scalar(
                select(Chapter).where(Chapter.course_id == course.id, Chapter.title == f"第{ci+1}章 {topic}")
            )
            if chapter is None:
                chapter = Chapter(course_id=course.id, title=f"第{ci+1}章 {topic}", order_index=ci)
                db.add(chapter)
                db.flush()
            for li, suffix in enumerate(["概念导读", "课堂讲解", "动手实验"]):
                lesson = db.scalar(
                    select(Lesson).where(Lesson.chapter_id == chapter.id, Lesson.title == f"{topic}：{suffix}")
                )
                if lesson is None:
                    lesson = Lesson(
                        chapter_id=chapter.id, title=f"{topic}：{suffix}",
                        content_type="notebook" if suffix == "动手实验" else "markdown",
                        content=f"# {topic}：{suffix}\n\n这是《{title}》的测试课时内容。",
                        order_index=li, status="published",
                    )
                    db.add(lesson)
                    db.flush()
                lessons.append(lesson)

        offering = db.scalar(
            select(CourseOffering).where(
                CourseOffering.course_id == course.id,
                CourseOffering.academic_term_id == term.id,
                CourseOffering.code == f"TEST-{code}",
            )
        )
        if offering is None:
            offering = CourseOffering(
                course_id=course.id, academic_term_id=term.id,
                teaching_class_id=tc.id, teacher_id=teacher.id,
                code=f"TEST-{code}", name=f"{title} · 2026 测试班",
                status="active",
            )
            db.add(offering)
            db.flush()
        for user in students.values():
            occupied = db.scalar(
                select(OfferingEnrollment.id).where(
                    OfferingEnrollment.active_scope_key == f"{course.id}:{term.id}:{user.id}",
                    OfferingEnrollment.offering_id != offering.id,
                )
            )
            if occupied:
                continue
            existing = db.scalar(
                select(OfferingEnrollment).where(
                    OfferingEnrollment.offering_id == offering.id,
                    OfferingEnrollment.student_id == user.id,
                )
            )
            if existing is None:
                enroll_student(db, offering, user.id, origin="class")
        db.flush()
        courses[title] = {"course": course, "offering": offering, "lessons": lessons}
    return courses


# ── 4. 作业 / 题目 / 提交 ───────────────────────────────────────────────
def fixture_judge(sub, accepted, rng, submitted_at):
    if accepted:
        counts = {"passed": 3, "failed": 0, "errors": 0, "skipped": 0}
    else:
        passed = rng.randint(0, 1)
        counts = {"passed": passed, "failed": 3 - passed, "errors": 0, "skipped": 0}
    f_score = calculate_group_score(60, counts)
    r_score = calculate_group_score(10, counts)
    sub.status = "accepted" if accepted else "wrong_answer"
    sub.score = 100.0 if accepted else round(f_score + r_score, 2)
    sub.grading_status = "completed"
    sub.finished_at = submitted_at + timedelta(minutes=rng.randint(1, 20))
    sub.execution_time_ms = rng.randint(5, 300)
    sub.result_details = {
        "groups": [{
            "id": "F1", "name": "功能正确性", "dimension": "F",
            "max_score": 60, "score": f_score, "counts": counts,
        }],
        "system_errors": [], "f_score": f_score, "r_score": r_score,
        "seed_fixture": True,
    }


def ensure_assignments(db, courses, students, teacher, env):
    total = 0
    for title, cdata in courses.items():
        course, offering = cdata["course"], cdata["offering"]
        for a_title, pub_off, due_off, func_name in ASSIGNMENT_DEFS:
            assignment = db.scalar(
                select(Assignment).where(Assignment.course_id == course.id, Assignment.title == a_title)
            )
            if assignment is None:
                solution, starter = TASK_SOLUTIONS[func_name]
                assignment = Assignment(
                    course_id=course.id, title=a_title,
                    description=f"测试作业：实现 {func_name} 函数。",
                    status="published", due_at=dt(due_off, 23, 59),
                    published_at=dt(pub_off, 9), created_by_id=teacher.id,
                    environment_version_id=env.id, offering_id=offering.id,
                    import_policy_mode="restricted", allowed_imports=["pytest"],
                )
                db.add(assignment)
                db.flush()

            question = db.scalar(
                select(JudgeQuestion).where(
                    JudgeQuestion.assignment_id == assignment.id, JudgeQuestion.title == a_title
                )
            )
            if question is None:
                solution, starter = TASK_SOLUTIONS[func_name]
                question = JudgeQuestion(
                    assignment_id=assignment.id, title=a_title,
                    description=f"实现函数 {func_name}。",
                    function_name=func_name,
                    signature=f"{func_name}(...)",
                    starter_code=starter,
                    public_cases=json.dumps([
                        {"input": "[1, -2, 3]", "expected": "4"} if func_name == "sum_positive"
                        else {"input": "'()'", "expected": "True"}
                    ], ensure_ascii=False),
                    hidden_tests=json.dumps([
                        {"input": "[1, 2, 3]", "expected": "6"},
                        {"input": "[]", "expected": "0"},
                        {"input": "[-1, -2]", "expected": "0"},
                    ], ensure_ascii=False),
                    time_limit_ms=10000, memory_limit_mb=256, max_attempts=5,
                    environment_version_id=None, import_policy_mode="inherit",
                    allowed_imports=[], grading_mode="legacy",
                )
                db.add(question)
                db.flush()

            for username, user in students.items():
                profile = PROFILES[STUDENT_DEFS[[s[0] for s in STUDENT_DEFS].index(username)][3]]
                rng = random.Random(f"{username}|{a_title}|{course.title}")
                if rng.random() > profile["submit"]:
                    continue
                accepted = rng.random() < (profile["lo"] + profile["hi"]) / 200.0
                solution, starter = TASK_SOLUTIONS[func_name]
                submitted_at = dt(due_off) - timedelta(days=rng.randint(0, 5), hours=rng.randint(0, 8))
                client_key = f"scenario-{user.id}-{question.id}"
                sub = db.scalar(
                    select(Submission).where(
                        Submission.student_id == user.id,
                        Submission.question_id == question.id,
                        Submission.client_request_id == client_key,
                    )
                )
                if sub is None:
                    sub = Submission(
                        question_id=question.id, student_id=user.id,
                        code=solution if accepted else starter,
                        status="queued", grading_status="pending", attempt_count=0,
                        environment_version_id=env.id,
                        import_policy_mode_snapshot="restricted",
                        allowed_imports_snapshot=["pytest"],
                        client_request_id=client_key,
                    )
                    db.add(sub)
                    db.flush()
                    fixture_judge(sub, accepted, rng, submitted_at)
                    total += 1
    db.flush()
    return total


# ── 5. 考试 / 题目 / 提交 / 答案 / 成绩 ────────────────────────────────
EXAM_QUESTIONS = [
    ("single_choice", "下列关于 Python 列表的说法，正确的是？", 20,
     {"A": "元素类型必须一致", "B": "可通过下标访问", "C": "列表不可变", "D": "只能存数字"},
     {"correct": ["B"]}),
    ("single_choice", "调用 len('Python') 的返回值是？", 20,
     {"A": "5", "B": "6", "C": "7", "D": "报错"}, {"correct": ["B"]}),
    ("multi_choice", "以下哪些是 Python 内置数据结构？", 20,
     {"A": "list", "B": "dict", "C": "set", "D": "tuple"},
     {"correct": ["A", "B", "C", "D"]}),
    ("fill_blank", "Python 中定义函数使用关键字 ____。", 20, None,
     {"blanks": [{"id": "b1", "accepted_answers": ["def"], "case_sensitive": False}]}),
    ("code", "编程题：实现正数求和函数", 20, None, {}),
]


def ensure_exams(db, courses, students, teacher):
    total = 0
    for ci, (title, cdata) in enumerate(courses.items()):
        course, offering = cdata["course"], cdata["offering"]
        e_title, start_off, end_off, review_off = EXAM_DEFS[ci]
        exam = db.scalar(select(Exam).where(Exam.course_id == course.id, Exam.title == e_title))
        if exam is None:
            exam = Exam(
                course_id=course.id, offering_id=offering.id, title=e_title,
                status="published", duration_minutes=60,
                start_at=dt(start_off, 9), end_at=dt(end_off, 17),
                created_by_id=teacher.id,
                show_score_after_grading=True, show_questions_after_review=True,
                show_answers_after_review=True, review_released_at=dt(review_off, 10),
                review_released_by_id=teacher.id,
                exam_kind="midterm", timing_mode="unified",
            )
            db.add(exam)
            db.flush()

        questions = []
        for qi, (qtype, prompt, points, options, correct) in enumerate(EXAM_QUESTIONS):
            q = db.scalar(
                select(ExamQuestion).where(ExamQuestion.exam_id == exam.id, ExamQuestion.order_index == qi)
            )
            if q is None:
                q = ExamQuestion(
                    exam_id=exam.id, question_type=qtype, prompt=prompt,
                    points=points, options=options, correct_answer=correct,
                    order_index=qi, grading_mode="legacy",
                    starter_code=("def sum_positive(values):\n    pass" if qtype == "code" else None),
                    time_limit_ms=10000 if qtype == "code" else None,
                    memory_limit_mb=256 if qtype == "code" else None,
                )
                db.add(q)
                db.flush()
            questions.append(q)

        for username, user in students.items():
            archetype = STUDENT_DEFS[[s[0] for s in STUDENT_DEFS].index(username)][3]
            profile = PROFILES[archetype]
            rng = random.Random(f"exam|{username}|{e_title}")
            if rng.random() > profile["exam"]:
                continue
            sub = db.scalar(
                select(ExamSubmission).where(
                    ExamSubmission.exam_id == exam.id, ExamSubmission.student_id == user.id
                )
            )
            if sub is None:
                start = dt(start_off, 9) + timedelta(minutes=rng.randint(5, 40))
                sub = ExamSubmission(
                    exam_id=exam.id, student_id=user.id, status="graded",
                    score=None, started_at=start,
                    expires_at=start + timedelta(minutes=60),
                    last_saved_at=start + timedelta(minutes=30),
                    submitted_at=start + timedelta(minutes=rng.randint(35, 55)),
                    graded_at=dt(review_off, 12), submission_reason="submit",
                )
                db.add(sub)
                db.flush()
                total_score = 0
                for q in questions:
                    right = rng.random() < (profile["lo"] + profile["hi"]) / 200.0
                    if q.question_type == "single_choice":
                        ans = ExamAnswer(
                            submission_id=sub.id, question_id=q.id,
                            selected_options=[list(q.options.keys())[0] if right else list(q.options.keys())[1]],
                            score=q.points if right else 0, grading_status="completed",
                        )
                    elif q.question_type == "multi_choice":
                        ans = ExamAnswer(
                            submission_id=sub.id, question_id=q.id,
                            selected_options=sorted((q.correct_answer or {}).get("correct", [])) if right else ["A"],
                            score=q.points if right else 0, grading_status="completed",
                        )
                    elif q.question_type == "fill_blank":
                        ans = ExamAnswer(
                            submission_id=sub.id, question_id=q.id,
                            text_answers={"b1": "def" if right else "func"},
                            score=q.points if right else 0, grading_status="completed",
                        )
                    else:
                        ans = ExamAnswer(
                            submission_id=sub.id, question_id=q.id,
                            code_answer=TASK_SOLUTIONS["sum_positive"][0] if right else TASK_SOLUTIONS["sum_positive"][1],
                            score=q.points if right else 0, grading_status="completed",
                        )
                    db.add(ans)
                    db.flush()
                    total_score += ans.score or 0
                sub.score = float(total_score)
                db.flush()
                grade = db.scalar(
                    select(ExamGrade).where(ExamGrade.exam_id == exam.id, ExamGrade.student_id == user.id)
                )
                if grade is None:
                    db.add(ExamGrade(exam_id=exam.id, student_id=user.id, score=float(total_score)))
                    db.flush()
                total += 1
    db.flush()
    return total


# ── 6. 实验模板 / 记录 / 提交 ──────────────────────────────────────────
EXPERIMENT_SPECS = [
    ("测试实验一：列表与数据处理", "掌握列表推导与数据清洗。"),
    ("测试实验二：函数与模块化", "掌握函数拆分与模块复用。"),
]


def ensure_experiments(db, teacher, env, students):
    modules = []
    for name, objective in EXPERIMENT_SPECS:
        cells = [
            {"id": "intro", "type": "markdown", "source": f"# {name}\n\n{objective}", "order": 0,
             "student_editable": False, "source_hidden": False},
            {"id": "setup", "type": "code", "source": "import math\nprint('ready')", "order": 1,
             "student_editable": False, "source_hidden": True},
            {"id": "exercise", "type": "code", "source": "# 在此完成实验\nprint(sum([1, 2, 3]))", "order": 2,
             "student_editable": True, "source_hidden": False},
        ]
        digest = hashlib.sha256(json.dumps(cells, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        template = db.scalar(select(NotebookTemplate).where(NotebookTemplate.name == name))
        if template is None:
            template = NotebookTemplate(
                name=name, description=objective, status="published", owner_id=teacher.id,
                draft_cells=cells, draft_revision=1, draft_metadata={"scenario": True},
                draft_assets_dir=None, draft_environment_version_id=env.id,
                draft_import_policy_mode="restricted", draft_allowed_imports=["numpy"],
            )
            db.add(template)
            db.flush()
        version = db.scalar(
            select(NotebookTemplateVersion).where(
                NotebookTemplateVersion.template_id == template.id,
                NotebookTemplateVersion.version_number == 1,
            )
        )
        if version is None:
            version = NotebookTemplateVersion(
                template_id=template.id, version_number=1, sha256=digest,
                cells=cells, cell_order=[c["id"] for c in cells],
                notebook_metadata={"scenario": True}, assets_dir=None,
                published_by_id=teacher.id, environment_version_id=env.id,
                import_policy_mode="restricted", allowed_imports=["numpy"],
            )
            db.add(version)
            db.flush()
        if template.current_version_id != version.id:
            template.current_version_id = version.id
            db.flush()
        module = db.scalar(select(ExperimentModule).where(ExperimentModule.name == name))
        if module is None:
            module = ExperimentModule(
                name=name, description=objective, template_id=template.id,
                owner_id=teacher.id, status="published",
            )
            db.add(module)
            db.flush()
        modules.append((module, version, {c["id"]: c["source"] for c in cells}))

    for module, version, cells_sources in modules:
        for username, user in students.items():
            archetype = STUDENT_DEFS[[s[0] for s in STUDENT_DEFS].index(username)][3]
            level = PROFILES[archetype]["exp"]
            rng = random.Random(f"exp|{username}|{module.name}")
            if rng.random() > level / 3.0:
                continue
            record = db.scalar(
                select(ExperimentRecord).where(
                    ExperimentRecord.module_id == module.id, ExperimentRecord.student_id == user.id
                )
            )
            if record is None:
                started = dt(-60) + timedelta(days=rng.randint(0, 45))
                record = ExperimentRecord(
                    module_id=module.id, template_version_id=version.id,
                    student_id=user.id, status="started", cells_sources=cells_sources,
                    record_revision=1, started_at=started,
                    environment_version_id=version.environment_version_id,
                )
                db.add(record)
                db.flush()
            if level >= 2:
                submitted = (record.started_at or dt(-30)) + timedelta(days=1)
                record.status = "submitted"
                record.submitted_at = submitted
                sub = db.scalar(
                    select(ExperimentSubmission).where(
                        ExperimentSubmission.record_id == record.id,
                        ExperimentSubmission.attempt_number == 1,
                    )
                )
                if sub is None:
                    sub = ExperimentSubmission(
                        record_id=record.id, attempt_number=1,
                        client_request_id=f"scenario-exp-{record.id}-1",
                        cells_snapshot=dict(cells_sources), submitted_at=submitted,
                    )
                    db.add(sub)
                    db.flush()
                if rng.random() < {"elite": 1.0, "average": 0.6, "struggling": 0.2, "new": 0.3}[archetype]:
                    score = rng.randint(85, 100) if archetype == "elite" else rng.randint(60, 95)
                    sub.score = score
                    sub.feedback = "实验完成度良好，继续注意边界情况。"
                    sub.reviewed_by_id = teacher.id
                    sub.reviewed_at = submitted + timedelta(days=1)
                    record.status = "graded"
                    record.completed_at = sub.reviewed_at
            db.flush()
    db.flush()


# ── 7. 课时进度 ─────────────────────────────────────────────────────────
def ensure_progress(db, courses, students):
    for username, user in students.items():
        archetype = STUDENT_DEFS[[s[0] for s in STUDENT_DEFS].index(username)][3]
        ratio = PROFILES[archetype]["lesson"]
        rng = random.Random(f"progress|{username}")
        for cdata in courses.values():
            lessons = cdata["lessons"]
            count = max(1, int(round(len(lessons) * ratio)))
            for lesson in lessons[:count]:
                existing = db.scalar(
                    select(LessonProgress).where(
                        LessonProgress.lesson_id == lesson.id,
                        LessonProgress.student_id == user.id,
                    )
                )
                if existing is None:
                    db.add(LessonProgress(
                        lesson_id=lesson.id, student_id=user.id, status="completed",
                        last_accessed_at=dt(-70) + timedelta(days=rng.randint(0, 60)),
                    ))
                    db.flush()
    db.flush()


# ── 8. 公告 + 已读 ──────────────────────────────────────────────────────
def ensure_announcements(db, teacher, courses, students):
    defs = [
        ("测试课程開课通知", "欢迎选课，请按时完成课程任务。", "normal", "global", None, -90, -20),
        ("期中考试安排（测试）", "期中测验即将开始，请提前复习。", "important", "course", 0, -40, -20),
        ("实验提交说明（测试）", "实验请在截止前提交并记录结果。", "normal", "course", 1, -25, 5),
    ]
    for title, content, priority, scope, ci, pub_off, exp_off in defs:
        course_id = list(courses.values())[ci]["course"].id if ci is not None else None
        ann = db.scalar(select(Announcement).where(Announcement.title == title, Announcement.author_id == teacher.id))
        if ann is None:
            ann = Announcement(
                title=title, content=content, priority=priority, scope=scope,
                course_id=course_id, author_id=teacher.id,
                published_at=dt(pub_off, 9), expires_at=dt(exp_off, 23, 59),
            )
            db.add(ann)
            db.flush()
        for user in students.values():
            read = db.scalar(
                select(AnnouncementRead).where(
                    AnnouncementRead.announcement_id == ann.id, AnnouncementRead.user_id == user.id
                )
            )
            if read is None:
                db.add(AnnouncementRead(
                    announcement_id=ann.id, user_id=user.id,
                    read_at=ann.published_at + timedelta(hours=2),
                ))
                db.flush()
    db.flush()


# ── 9. 通知 + 已读 ──────────────────────────────────────────────────────
def ensure_notifications(db, teacher, students):
    recipients = list(students.values()) + [teacher]
    for user in recipients:
        specs = [
            ("assignment", "作业提醒", "你有新的作业任务，请及时完成。", "assignment", None, "/student/assignments"),
            ("exam", "考试提醒", "考试安排已发布，请留意时间。", "exam", None, "/student/exams"),
            ("grade", "成绩发布", "新的成绩已发布，请查看。", "gradebook", None, "/student/grades"),
        ]
        for i, (ntype, title, content, entity_kind, entity_id, route) in enumerate(specs):
            key = f"scenario:{user.id}:{ntype}:{i}"
            notif = db.scalar(
                select(Notification).where(
                    Notification.recipient_id == user.id, Notification.dedupe_key == key
                )
            )
            if notif is None:
                notif = Notification(
                    recipient_id=user.id, type=ntype, title=title, content=content,
                    entity_kind=entity_kind, entity_id=entity_id, route=route,
                    priority="normal", dedupe_key=key, visible=True,
                )
                db.add(notif)
                db.flush()
            if user.role == "student" and i < 2:
                read = db.scalar(
                    select(NotificationRead).where(
                        NotificationRead.notification_id == notif.id, NotificationRead.user_id == user.id
                    )
                )
                if read is None:
                    db.add(NotificationRead(notification_id=notif.id, user_id=user.id, read_at=dt(-5)))
                    db.flush()
    db.flush()


# ── 10. 成绩册 ──────────────────────────────────────────────────────────
def ensure_gradebooks(db, courses, students, teacher):
    for title, cdata in courses.items():
        offering = cdata["offering"]
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == offering.id))
        if book is None:
            book = Gradebook(offering_id=offering.id, revision=1)
            db.add(book)
            db.flush()

        cat_key = f"scenario-cat-{offering.id}"
        category = db.scalar(
            select(GradebookCategory).where(
                GradebookCategory.gradebook_id == book.id, GradebookCategory.key == cat_key
            )
        )
        if category is None:
            category = GradebookCategory(
                gradebook_id=book.id, key=cat_key, title="平时与考试",
                weight=Decimal("100"), weight_mode="equal", position=0,
            )
            db.add(category)
            db.flush()

        col_key = f"scenario-col-{offering.id}"
        column = db.scalar(
            select(GradebookColumn).where(GradebookColumn.gradebook_id == book.id, GradebookColumn.key == col_key)
        )
        if column is None:
            column = GradebookColumn(
                gradebook_id=book.id, category_id=category.id, key=col_key,
                title="综合成绩（测试）", weight=None, source_kind="manual",
                source_id=None, selection="latest", position=0,
                allocation_status="allocated",
            )
            db.add(column)
            db.flush()

        for username, user in students.items():
            archetype = STUDENT_DEFS[[s[0] for s in STUDENT_DEFS].index(username)][3]
            entry = db.scalar(
                select(GradebookEntry).where(
                    GradebookEntry.column_id == column.id, GradebookEntry.student_id == user.id
                )
            )
            if entry is None:
                score = {
                    "elite": 95, "average": 78, "struggling": 48, "new": 62,
                }[archetype]
                entry = GradebookEntry(
                    column_id=column.id, student_id=user.id,
                    state="scored", score=Decimal(str(score)),
                    reason="测试数据", updated_by_id=teacher.id,
                )
                db.add(entry)
                db.flush()

        snapshot_id = f"scenario-snap-{offering.id}"
        snap = db.get(GradebookSnapshot, snapshot_id)
        if snap is None:
            payload = {
                "offering_id": offering.id,
                "columns": [{"key": col_key, "title": "综合成绩（测试）"}],
                "students": [{"username": u.username} for u in students.values()],
            }
            digest = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            db.add(GradebookSnapshot(
                id=snapshot_id, gradebook_id=book.id, revision=1,
                kind="published", payload=payload, payload_hash=digest,
                reason="测试数据", actor_id=teacher.id,
            ))
            db.flush()
        if book.published_snapshot_id != snapshot_id:
            book.published_snapshot_id = snapshot_id
            db.flush()
    db.flush()


# ── 主流程 ──────────────────────────────────────────────────────────────
def main():
    db = SessionLocal()
    try:
        print("=== 开始生成定制测试数据 ===")
        teacher, students = ensure_users(db)
        print(f"[完成] 教师 {teacher.username}，学生 {len(students)} 名")

        term, tc = ensure_academics(db, students)
        print(f"[完成] 学期 {term.code}，教学班 {tc.code}")

        basic = db.scalar(
            select(EnvironmentVersion).where(
                EnvironmentVersion.profile_id == 1,
                EnvironmentVersion.status == "available",
            )
        )
        if basic is None:
            raise RuntimeError("basic 档位没有 available 环境版本")
        print(f"[完成] 环境版本 id={basic.id}")

        courses = ensure_courses(db, teacher, students, term, tc)
        print(f"[完成] 课程 {len(courses)} 门")

        n_sub = ensure_assignments(db, courses, students, teacher, basic)
        print(f"[完成] 作业提交 {n_sub} 条")

        n_exam = ensure_exams(db, courses, students, teacher)
        print(f"[完成] 考试提交 {n_exam} 条")

        ensure_experiments(db, teacher, basic, students)
        print("[完成] 实验记录")

        ensure_progress(db, courses, students)
        print("[完成] 课时进度")

        ensure_announcements(db, teacher, courses, students)
        print("[完成] 公告与已读")

        ensure_notifications(db, teacher, students)
        print("[完成] 通知与已读")

        ensure_gradebooks(db, courses, students, teacher)
        print("[完成] 成绩册")

        db.commit()
        print("=== 全部完成并已提交 ===")
        print("账号：demo_student_01 ~ demo_student_05 / 密码：Test1234!")
        print("教师：teacher_zhang / 密码：Test1234!")
    except Exception as exc:
        db.rollback()
        print(f"[失败] {exc}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
