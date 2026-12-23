# -*- coding: utf-8 -*-
"""学期、专业、课程内容、教学班、选课与课时学习进度。"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, time, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AcademicTerm, Chapter, Course, CourseEnrollment, Lesson, LessonProgress,
    Major, OfferingEnrollment, User,
)
from app.models.teaching import CourseOffering

from .calendar import build_calendar
from .content_courses import COURSES, FLAGSHIP_NOTES, MAJORS
from .content_people import COURSE_INTEREST_HINTS
from .dbio import BulkWriter, sample_beijing_datetime
from .rng import make_rng

logger = logging.getLogger("dai.seed_realistic.teaching")

COURSE_BY_CODE = {c["code"]: c for c in COURSES}
MAJOR_BY_CODE = {m["code"]: m for m in MAJORS}

# 非旗舰课程精简章节数（保持章节总数 100-180、课时总数 350-600）
TRIM_CHAPTERS = {
    "PY101": 1, "PY201": 1, "DS201": 2, "AL301": 1, "NU201": 1, "PD202": 1,
    "DV203": 1, "FE303": 1, "ST201": 1, "ST302": 1, "AI102": 1, "ML301": 1,
    "ML401": 1, "DL302": 1, "CV303": 1, "NLP304": 1, "DM305": 1, "DL401": 1,
    "AI402": 1, "WEB201": 1,
}

COVER_COLORS = ("1f4e79", "2e7d6b", "6b4c9a", "9a5b2e", "3b6ea5", "7a4b8a", "2f6f4f", "8a5a44", "455a7a")


def _cover_data_uri(code: str) -> str:
    digest = int(hashlib.md5(code.encode()).hexdigest()[:6], 16)
    color = COVER_COLORS[digest % len(COVER_COLORS)]
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='320' height='160'>"
        f"<rect width='100%25' height='100%25' fill='%23{color}'/>"
        f"<text x='18' y='92' font-size='30' fill='white'>{code}</text></svg>"
    )
    return "data:image/svg+xml;charset=utf-8," + quote(svg, safe="")


# ── 学期与专业 ───────────────────────────────────────────────────────
def create_academic_base(db: Session, cfg, ctx) -> None:
    helper = make_rng(cfg.seed, "calendar-tweak")
    cal = build_calendar(cfg.anchor, term_count=cfg.profile["terms"])
    ctx["calendar"] = cal
    terms: dict[str, AcademicTerm] = {}
    for term in cal.terms:
        row = AcademicTerm(
            code=term.code, name=term.name, start_date=term.start_date,
            end_date=term.end_date, status=term.status,
        )
        db.add(row)
        db.flush()
        terms[term.key] = row
        ctx[f"term_{term.key}"] = row
    ctx["terms"] = terms

    majors: dict[str, Major] = {}
    for item in MAJORS[: cfg.profile["majors"]]:
        row = Major(code=item["code"], name=item["name"], status="active")
        db.add(row)
        db.flush()
        majors[item["code"]] = row
    ctx["majors"] = majors
    ctx["term_simulated"] = cal.simulated
    logger.info("学期：%s；专业：%s", [t.code for t in cal.terms], list(majors))


# ── 教学班（课程教学班）计划 ──────────────────────────────────────────
STANDARD_OFFERING_SPECS = [
    # 已关闭历史学期（12 个教学班）
    ("closed-ai101-24", "closed", "AI101", "prof_zhou", ["AI-2024-01", "CS-2024-01"], "2024级人工智能与计算机合班", {}, {}),
    ("closed-ds201-24", "closed", "DS201", "prof_wu", ["CS-2024-01", "SE-2024-01"], "2024级计算机与软件合班", {}, {}),
    ("closed-st302-24", "closed", "ST302", "t_yang", ["DS-2024-01", "IS-2024-01"], "2024级数据科学与智能科学合班", {}, {}),
    ("closed-ml301-23", "closed", "ML301", "t_xu", ["AI-2023-01", "DS-2023-01"], "2023级人工智能与数据科学合班", {}, {}),
    ("closed-al301-23", "closed", "AL301", "t_huang", ["CS-2023-01", "SE-2023-01"], "2023级计算机与软件合班", {}, {}),
    ("closed-dm305-23", "closed", "DM305", "t_song", ["DS-2023-01"], "2023级数据科学合班", {}, {}),
    ("closed-py101-25", "closed", "PY101", "t_lin", ["AI-2025-01", "AI-2025-02", "CS-2025-01"], "2025级人工智能与计算机合班", {}, {}),
    ("closed-dv203-25", "closed", "DV203", "t_chen", ["DS-2025-01", "SE-2025-01"], "2025级数据科学与软件合班", {}, {}),
    ("closed-ai102-25", "closed", "AI102", "t_zhao", ["IS-2025-01", "SE-2025-01"], "2025级智能科学与软件合班", {}, {}),
    ("closed-st201-25", "closed", "ST201", "t_deng", ["CS-2025-01", "DS-2025-01"], "2025级计算机与数据科学合班", {}, {}),
    ("closed-ml401-23", "closed", "ML401", "prof_sun", ["AI-2023-01", "IS-2024-01"], "2023级人工智能与智能科学合班", {}, {}),
    ("closed-py201-24", "closed", "PY201", "t_ma", ["AI-2024-01", "SE-2024-01"], "2024级人工智能与软件合班", {}, {}),
    # 当前学期（35 个教学班）
    ("cur-ai101-ai25", "current", "AI101", "prof_zhou", ["AI-2025-01", "AI-2025-02"], "2025级人工智能1-2班旗舰班", {}, {}),
    ("cur-ds201-ai25", "current", "DS201", "prof_wu", ["AI-2025-01", "AI-2025-02"], "2025级人工智能1-2班", {}, {}),
    ("cur-ml301-ai25", "current", "ML301", "t_xu", ["AI-2025-01", "AI-2025-02"], "2025级人工智能1-2班", {}, {}),
    ("cur-st201-ai25", "current", "ST201", "t_deng", ["AI-2025-01", "AI-2025-02"], "2025级人工智能1-2班", {}, {}),
    ("cur-ai101-ds25", "current", "AI101", "t_lin", ["DS-2025-01"], "2025级数据科学旗舰班", {"manual": ["demo_newcomer_zhao"]}, {}),
    ("cur-py201-ds25", "current", "PY201", "t_ma", ["DS-2025-01"], "2025级数据科学班", {}, {}),
    ("cur-dv203-ds25", "current", "DV203", "t_chen", ["DS-2025-01"], "2025级数据科学班", {}, {}),
    ("cur-st302-ds25", "current", "ST302", "t_yang", ["DS-2025-01"], "2025级数据科学班", {}, {}),
    ("cur-ai101-cs25", "current", "AI101", "prof_sun", ["CS-2025-01"], "2025级计算机旗舰班", {}, {}),
    ("cur-ds201-cs25", "current", "DS201", "t_huang", ["CS-2025-01"], "2025级计算机班", {}, {}),
    ("cur-ml301-cs25", "current", "ML301", "prof_zhou", ["CS-2025-01"], "2025级计算机班", {}, {}),
    ("cur-py201-cs25", "current", "PY201", "t_ma", ["CS-2025-01"], "2025级计算机班", {}, {}),
    ("cur-ai102-seis25", "current", "AI102", "t_zhao", ["SE-2025-01", "IS-2025-01"], "2025级软件与智能科学合班", {}, {}),
    ("cur-dv203-se25", "current", "DV203", "t_chen", ["SE-2025-01"], "2025级软件工程班", {}, {"removed": ["demo_transfer_ma"]}),
    ("cur-py101-seis25", "current", "PY101", "t_lin", ["SE-2025-01", "IS-2025-01"], "2025级软件与智能科学合班", {}, {}),
    ("cur-ai101-ai24", "current", "AI101", "prof_zhou", ["AI-2024-01"], "2024级人工智能重修与平行班", {}, {}),
    ("cur-ml301-ai24", "current", "ML301", "t_xu", ["AI-2024-01"], "2024级人工智能班", {}, {}),
    ("cur-dl302-aiis24", "current", "DL302", "prof_sun", ["AI-2024-01", "IS-2024-01"], "2024级人工智能与智能科学合班", {}, {}),
    ("cur-cv303-aiis24", "current", "CV303", "t_cao", ["AI-2024-01", "IS-2024-01"], "2024级人工智能与智能科学合班", {}, {}),
    ("cur-dl401-ai24", "current", "DL401", "t_zheng", ["AI-2024-01"], "2024级人工智能实验班", {}, {}),
    ("cur-fe303-ds24", "current", "FE303", "t_chen", ["DS-2024-01"], "2024级数据科学班", {}, {}),
    ("cur-dm305-ds24", "current", "DM305", "t_song", ["DS-2024-01"], "2024级数据科学班", {}, {}),
    ("cur-pd202-ds24", "current", "PD202", "t_liu", ["DS-2024-01"], "2024级数据科学班", {}, {}),
    ("cur-nu201-dscs24", "current", "NU201", "t_liu", ["DS-2024-01", "CS-2024-01"], "2024级数据科学与计算机合班", {}, {}),
    ("cur-al301-csse24", "current", "AL301", "t_huang", ["CS-2024-01", "SE-2024-01"], "2024级计算机与软件合班", {}, {}),
    ("cur-ml401-seis24", "current", "ML401", "t_feng", ["SE-2024-01", "IS-2024-01"], "2024级软件与智能科学合班", {}, {}),
    ("cur-nlp304-csds24", "current", "NLP304", "t_gao", ["CS-2024-01", "DS-2024-01"], "2024级计算机与数据科学合班", {}, {}),
    ("cur-web201-se24", "current", "WEB201", "prof_he", ["SE-2024-01"], "2024级软件工程班（课程建设中）", {}, {}),
    ("cur-ai402-ai23ds23", "current", "AI402", "t_feng", ["AI-2023-01", "DS-2023-01"], "2023级人工智能与数据科学合班", {}, {}),
    ("cur-dm305-ds23", "current", "DM305", "t_song", ["DS-2023-01"], "2023级数据科学班", {}, {}),
    ("cur-py101-ai26", "current", "PY101", "prof_lin", ["AI-2026-01", "AI-2026-02", "CS-2026-01"], "2026级人工智能与计算机合班", {}, {}),
    ("cur-ai102-ai26", "current", "AI102", "t_zhao", ["AI-2026-01", "AI-2026-02", "CS-2026-01"], "2026级人工智能与计算机合班", {}, {}),
    ("cur-py101-ds26iot26", "current", "PY101", "t_wang", ["DS-2026-01", "IOT-2026-01"], "2026级数据科学与物联网合班", {}, {}),
    ("cur-ai102-ds26iot26", "current", "AI102", "prof_he", ["DS-2026-01", "IOT-2026-01"], "2026级数据科学与物联网合班", {}, {}),
    ("cur-ai403-whitelist", "current", "AI403", "t_gao", [], "AI 创新实践小班（限选）",
     {"manual": ["demo_elite_star", "demo_grinder_qian", "demo_tiebreak_luo", "demo_progress_li",
                 "demo_appeal_fang", "demo_practice_xu", "demo_private_high_xie", "demo_allbadges_broken_shen"]}, {}),
    # 未来学期（5 个计划教学班，无学生提交）
    ("future-ai101-ai25", "future", "AI101", "prof_zhou", ["AI-2025-01", "AI-2025-02"], "2025级人工智能1-2班（下学期计划）", {}, {"planned": True}),
    ("future-ml301-ds25", "future", "ML301", "t_yang", ["DS-2025-01"], "2025级数据科学班（下学期计划）", {}, {"planned": True}),
    ("future-dl302-ai24", "future", "DL302", "prof_sun", ["AI-2024-01"], "2024级人工智能班（下学期计划）", {}, {"planned": True}),
    ("future-web201-se24", "future", "WEB201", "prof_he", ["SE-2024-01"], "2024级软件工程班（课程建设计划）", {}, {"planned": True}),
    ("future-ai402-ai23", "future", "AI402", "t_feng", ["AI-2023-01", "DS-2023-01"], "2023级人工智能与数据科学（毕业设计计划）", {}, {"planned": True}),
]

SMALL_OFFERING_SPECS = [
    ("closed-ai101-24", "closed", "AI101", "prof_zhou", ["AI-2024-01", "CS-2024-01"], "2024级人工智能与计算机合班", {}, {}),
    ("closed-ds201-24", "closed", "DS201", "prof_wu", ["CS-2024-01", "AI-2024-01"], "2024级计算机与人工智能合班", {}, {}),
    ("closed-py101-25", "closed", "PY101", "t_lin", ["AI-2025-01", "DS-2025-01"], "2025级人工智能与数据科学合班", {}, {}),
    ("closed-ai102-25", "closed", "AI102", "t_chen", ["AI-2025-01"], "2025级人工智能班", {}, {}),
    ("cur-ai101-ai25ds25", "current", "AI101", "prof_zhou", ["AI-2025-01", "DS-2025-01"], "2025级旗舰班", {}, {}),
    ("cur-ds201-ai25", "current", "DS201", "prof_wu", ["AI-2025-01"], "2025级人工智能班", {}, {}),
    ("cur-ml301-ai25ds25", "current", "ML301", "t_lin", ["AI-2025-01", "DS-2025-01"], "2025级人工智能与数据科学合班", {}, {}),
    ("cur-dv203-ds25", "current", "DV203", "t_chen", ["DS-2025-01"], "2025级数据科学班", {}, {}),
    ("cur-st302-ds25", "current", "ST302", "prof_sun", ["DS-2025-01"], "2025级数据科学班", {}, {}),
    ("cur-py101-ds26", "current", "PY101", "t_chen", ["DS-2026-01"], "2026级数据科学班", {}, {}),
    ("cur-ai102-ds26", "current", "AI102", "prof_he", ["DS-2026-01"], "2026级数据科学班", {}, {}),
    ("cur-web201-cs24", "current", "WEB201", "prof_he", ["CS-2024-01"], "2024级计算机班（课程建设中）", {}, {}),
    ("future-ai101-ai25", "future", "AI101", "prof_zhou", ["AI-2025-01"], "2025级人工智能班（下学期计划）", {}, {"planned": True}),
    ("future-ml301-ds25", "future", "ML301", "prof_sun", ["DS-2025-01"], "2025级数据科学班（下学期计划）", {}, {"planned": True}),
]


def _large_offering_specs(cfg, classes) -> list[dict]:
    specs = []
    active = [c for c in classes if c["status"] == "active"]
    course_cycle = [c["code"] for c in COURSES]
    teacher_names = [t[0] for t in __import__("app.seed_realistic.content_courses", fromlist=["TEACHER_DEFS"]).TEACHER_DEFS]
    counter = 0
    for idx, cls in enumerate(active):
        if cls["entry_year"] == 2026:
            codes = ["PY101", "AI102", "DV203"]
        elif cls["entry_year"] == 2023:
            codes = ["AI402", "DM305", "AL301"]
        else:
            codes = [course_cycle[(idx + j * 5) % 12] for j in range(3)]
        for j, code in enumerate(codes):
            if code not in COURSE_BY_CODE:
                code = "AI101"
            key = f"cur-large-{idx:03d}-{j}"
            teacher = teacher_names[(counter + j) % len(teacher_names)]
            specs.append((key, "current", code, teacher, [cls["code"]], f"{cls['name']}（教学班{j + 1}）", {}, {}))
            counter += 1
    # 历史学期与未来学期少量计划班，保证覆盖
    for idx, cls in enumerate(active[:24]):
        code = "AI101" if idx % 3 == 0 else ("PY101" if idx % 3 == 1 else "ML301")
        specs.append((f"closed-large-{idx:03d}", "closed", code, teacher_names[idx % len(teacher_names)],
                      [cls["code"]], f"{cls['name']}（历史教学班）", {}, {}))
    for idx, cls in enumerate(active[:8]):
        specs.append((f"future-large-{idx:03d}", "future", "AI101" if idx % 2 == 0 else "ML301",
                      teacher_names[idx % len(teacher_names)], [cls["code"]],
                      f"{cls['name']}（下学期计划）", {}, {"planned": True}))
    return specs


def offering_specs(cfg, classes) -> list[dict]:
    if cfg.scale == "small":
        raw = SMALL_OFFERING_SPECS
    elif cfg.scale == "standard":
        raw = STANDARD_OFFERING_SPECS
    else:
        raw = _large_offering_specs(cfg, classes)
    out = []
    seen = set()
    for key, term, code, teacher, cls_codes, label, manual, extra in raw:
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "key": key, "term": term, "code": code, "teacher": teacher,
            "classes": list(cls_codes), "label": label,
            "manual": list(manual.get("manual", [])),
            "removed": list(extra.get("removed", [])),
            "planned": bool(extra.get("planned")),
        })
    return out


# ── 课程与课时内容 ───────────────────────────────────────────────────
def _chapter_titles(course_def: dict, full: bool) -> list[str]:
    titles = list(course_def["chapters"])
    trim = 0 if course_def.get("flagship") else TRIM_CHAPTERS.get(course_def["code"], 0)
    if trim and len(titles) > 2:
        # 保留首章与综合收尾章，去掉中间章节
        keep = len(titles) - trim
        if keep >= 2:
            titles = titles[: keep - 1] + titles[-1:]
    return titles if full else titles[:2]


def _lesson_content(course_def: dict, chapter_title: str, chapter_index: int, kind: str, lesson_index: int) -> str:
    title = course_def["title"]
    if course_def.get("flagship") and chapter_title in FLAGSHIP_NOTES and kind in ("概念导读", "核心讲解"):
        note, snippet = FLAGSHIP_NOTES[chapter_title]
        return (
            f"# {chapter_title}\n\n## 学习目标\n- 理解{chapter_title}的核心概念与适用场景\n"
            f"- 能够阅读并改写示例代码，说明每一步的输出\n- 识别常见错误并独立完成课后练习\n\n"
            f"## 核心内容\n{note}\n\n## 示例代码\n```python\n{snippet}\n```\n\n"
            f"## 学习提示\n先运行示例代码观察输出，再尝试修改输入数据；遇到报错时先阅读错误类型与行号，"
            f"把问题拆成最小可复现的例子。\n"
        )
    if kind == "动手实验":
        return (
            f"# {chapter_title}：动手实验\n\n## 实验目标\n围绕《{title}》第 {chapter_index + 1} 章“{chapter_title}”完成一个可运行的小实验。\n\n"
            f"## 实验要求\n1. 阅读 Notebook 中的讲解单元格，理解输入与预期输出。\n"
            f"2. 在学生代码单元格中补全实现，并运行全部单元格。\n3. 记录运行结果与至少一个边界输入。\n\n"
            f"## 考核要点\n代码能够运行、结果与题目要求一致、对空输入或异常输入做出合理处理。\n"
        )
    if kind == "易错点与练习":
        return (
            f"# {chapter_title}：易错点与练习\n\n## 常见错误\n- 忽略空输入、重复值、负数或边界下标。\n"
            f"- 混淆返回值与打印输出，导致自动判题无法比对结果。\n- 变量命名随意，修改一处后遗漏关联位置。\n\n"
            f"## 课堂练习\n1. 用一句话说明“{chapter_title}”解决了什么问题。\n2. 为课堂示例构造 2 组边界输入并验证输出。\n"
            f"3. 将代码拆分为一个主函数和一个辅助函数，保持结果不变。\n\n## 学习建议\n先写清输入输出契约，再从最小样例逐步扩展。\n"
        )
    # 非旗舰课程与通用讲解
    focus = next((kw for kw in course_def.get("keywords", ()) if kw in chapter_title or kw in course_def["title"]), chapter_title)
    snippets = {
        "Python": "values = [3, 1, 4, 1, 5]\nresult = [x for x in values if x > 2]\nprint(result)",
        "Pandas": "import pandas as pd\ndf = pd.DataFrame({'score': [80, 92, 75]})\nprint(df['score'].mean())",
        "NumPy": "import numpy as np\na = np.array([1, 2, 3])\nprint(a * 2, a.mean())",
        "统计": "values = [78, 85, 90, 66, 88]\nprint(round(sum(values) / len(values), 2))",
        "机器学习": "from sklearn.model_selection import train_test_split\n# 先划分数据，再拟合预处理参数与模型",
        "深度学习": "import numpy as np\nx = np.array([0.2, 0.8])\nprint(np.round(1 / (1 + np.exp(-x)), 4))",
        "数据": "records = [{'group': 'A', 'value': 2}, {'group': 'A', 'value': 3}]\nprint(sum(r['value'] for r in records))",
    }
    snippet = "print('hello')"
    for key, code in snippets.items():
        if key in (course_def["title"] + chapter_title + " " + " ".join(course_def.get("keywords", ()))):
            snippet = code
            break
    if kind == "概念导读":
        return (
            f"# {title} · {chapter_title}\n\n## 学习目标\n- 理解“{chapter_title}”在《{title}》知识体系中的位置\n"
            f"- 掌握与 {focus} 相关的基本概念和术语\n- 能够解释一个简单示例的执行过程\n\n"
            f"## 内容导读\n{chapter_title}是后续课程学习的重要基础。本节从实际教学案例出发，"
            f"介绍核心概念、常见表示方法与分析步骤。学习时请关注输入、处理过程与输出结果之间的关系。\n\n"
            f"## 示例\n```python\n{snippet}\n```\n\n## 学习建议\n边阅读边在环境中运行示例，"
            f"记录每行代码的作用；如果结果与预期不符，先检查数据类型与输入范围。\n"
        )
    return (
        f"# {title} · {chapter_title}：核心讲解\n\n## 关键知识点\n- {focus} 的基本原理与操作步骤\n"
        f"- 常见输入形式与结果检查方式\n- 典型错误及排查思路\n\n## 讲解\n在“{chapter_title}”中，"
        f"我们通常先明确问题目标，再选择合适的工具和方法。对于《{title}》的学习，建议把每一步拆成可验证的小任务，"
        f"用具体数据检查中间结果，避免一次性堆叠过多逻辑。\n\n## 代码示例\n```python\n{snippet}\n```\n\n"
        f"## 课堂思考\n如果输入数据为空、含有缺失值或规模扩大十倍，程序的行为会发生什么变化？\n"
    )


def _lesson_titles(chapter_title: str, has_notebook: bool) -> list[tuple[str, str]]:
    if has_notebook:
        return [
            (f"{chapter_title}：概念导读", "markdown"),
            (f"{chapter_title}：动手实验", "notebook"),
            (f"{chapter_title}：易错点与练习", "markdown"),
        ]
    return [
        (f"{chapter_title}：概念导读", "markdown"),
        (f"{chapter_title}：核心讲解", "markdown"),
        (f"{chapter_title}：易错点与练习", "markdown"),
    ]


def create_courses_and_offerings(db: Session, cfg, ctx, people: dict) -> None:
    cal = ctx["calendar"]
    terms = ctx["terms"]
    teachers = people["teachers"]
    teacher_list = list(teachers.values())
    classes_by_code = people["class_by_code"]
    specs = [spec for spec in offering_specs(cfg, people["classes"]) if spec["term"] in terms]
    current_codes = {spec["code"] for spec in specs if spec["term"] == "current"}
    if cfg.scale == "standard":
        # 确保目录中全部 22 门课程都在当前学期作为规范内容存在
        current_codes = set(COURSE_BY_CODE.keys())
    courses: dict[tuple[str, str], Course] = {}
    chapters_by_course: dict[int, list[Chapter]] = {}
    lessons_by_course: dict[int, list[Lesson]] = {}
    color_rng = make_rng(cfg.seed, "course-cover")

    def ensure_course(term_key: str, code: str, teacher: User) -> Course:
        key = (term_key, code)
        if key in courses:
            return courses[key]
        course_def = COURSE_BY_CODE.get(code)
        if course_def is None:
            raise KeyError(f"未知课程代码: {code}")
        term = terms[term_key]
        is_current = term_key == "current" or (cfg.scale == "standard" and code in current_codes and term_key == "current")
        if term_key == "current":
            status = "draft" if course_def["status"] == "draft" else "published"
        elif term_key == "closed":
            status = "draft" if course_def["status"] == "draft" else "published"
        else:
            status = "draft" if course_def["status"] == "draft" else "published"
        start_time = None
        if term_key != "future":
            start_time = cal.day(term_key).day(term.start_date, 8, 0) if hasattr(cal, "day") else datetime(term.start_date.year, term.start_date.month, term.start_date.day, 8, 0, tzinfo=timezone.utc)
        # 兼容 calendar.day 通过当前学期对象
        if term_key != "future":
            term_cal = getattr(cal, term_key)
            start_time = datetime.combine(term.start_date, time(0, 0), tzinfo=timezone.utc)
        description = (
            f"## 课程简介\n{course_def['summary']}\n\n"
            f"## 教学目标\n通过课堂讲解、编程练习与实验实践，掌握{course_def['title']}的核心知识与方法，"
            f"能够独立分析问题、编写规范代码并解释实验结果。\n\n"
            f"## 先修知识\n{course_def['prereq']}\n\n"
            f"## 适用专业\n" + "、".join(MAJOR_BY_CODE[m]["name"] for m in course_def.get("majors", []) if m in MAJOR_BY_CODE) + "\n\n"
            f"## 考核方式\n{course_def['assessment']}\n"
        )
        row = Course(
            code=course_def["code"], title=course_def["title"], description=description,
            status=status, teacher_id=teacher.id, academic_term_id=term.id,
            cover=_cover_data_uri(course_def["code"]),
            start_time=start_time, visibility=course_def.get("visibility", "class"),
            default_score=100.0,
        )
        db.add(row)
        db.flush()
        courses[key] = row
        # 章节与课时
        full = term_key == "current"
        shall = _chapter_titles(course_def, full) if term_key != "future" else []
        chapters = []
        lessons = []
        chapter_count = len(course_def["chapters"])
        for c_idx, chapter_title in enumerate(shall):
            if term_key == "closed" and c_idx >= 2:
                break
            chapter = Chapter(course_id=row.id, title=f"第{c_idx + 1}章 {chapter_title}", order_index=c_idx)
            db.add(chapter)
            db.flush()
            chapters.append(chapter)
            if term_key == "closed":
                kinds = [("概念导读", "markdown"), ("易错点与练习", "markdown")]
            elif term_key == "current":
                has_notebook = bool(course_def.get("flagship")) or (c_idx % 2 == 1 and c_idx < chapter_count - 1)
                kinds = _lesson_titles(chapter_title, has_notebook)
            else:
                kinds = []
            for l_idx, (lesson_title, content_type) in enumerate(kinds):
                lesson = Lesson(
                    chapter_id=chapter.id, title=lesson_title, content_type=content_type,
                    content=_lesson_content(course_def, chapter_title, c_idx, kinds[l_idx][0].split("：")[-1], l_idx),
                    order_index=l_idx, status="published",
                )
                db.add(lesson)
                db.flush()
                lessons.append(lesson)
        chapters_by_course[row.id] = chapters
        lessons_by_course[row.id] = lessons
        return row

    # 建课程内容：当前学期全部规范课程（standard 补齐未开课目录课程？按目录 22 门）
    if cfg.scale == "standard":
        for idx, code in enumerate(COURSE_BY_CODE.keys()):
            teacher_name = next((spec["teacher"] for spec in specs if spec["code"] == code), "prof_zhou")
            teacher = teachers.get(teacher_name) or teacher_list[0]
            ensure_course("current", code, teacher)
    else:
        for spec in specs:
            if spec["term"] != "current":
                continue
            teacher = teachers.get(spec["teacher"]) or teacher_list[0]
            ensure_course("current", spec["code"], teacher)

    # 关闭 / 未来学期课程行
    for spec in specs:
        if spec["term"] == "current":
            continue
        teacher = teachers.get(spec["teacher"]) or teacher_list[hash(spec["key"]) % len(teacher_list)]
        ensure_course(spec["term"], spec["code"], teacher)

    # 创建教学班与名单
    offerings: dict[str, dict] = {}
    offering_seq: dict[tuple[str, str], int] = {}
    offering_enrollment_rows: list[dict] = []
    course_enrollment_rows: list[dict] = []
    existing_enrollment_keys: set[tuple[int, int]] = set()
    enrollment_meta: dict[tuple[int, int], dict] = {}

    for spec_idx, spec in enumerate(specs):
        term_key = spec["term"]
        term = terms[term_key]
        course = courses[(term_key, spec["code"])]
        teacher = teachers.get(spec["teacher"])
        if teacher is None:
            teacher = teacher_list[(spec_idx + len(spec["code"])) % len(teacher_list)]
        seq_key = (term_key, spec["code"])
        offering_seq[seq_key] = offering_seq.get(seq_key, 0) + 1
        offering_code = f"{spec['code']}-{term.code}-{offering_seq[seq_key]:02d}"
        offering = CourseOffering(
            course_id=course.id, academic_term_id=term.id, teaching_class_id=None,
            teacher_id=teacher.id, code=offering_code,
            name=f"{course.title} · {spec['label']}", status="pending_assignment" if (spec["planned"] and spec["code"] == "WEB201") else "active",
        )
        db.add(offering)
        db.flush()

        term_cal = getattr(cal, term_key)
        roster: list[tuple[dict, datetime, str]] = []
        removed_usernames = set(spec["removed"])
        for class_code in spec["classes"]:
            cls = classes_by_code.get(class_code)
            if cls is None:
                continue
            for entry in cls["members"]:
                if entry["username"] in removed_usernames:
                    continue
                if entry["status"] != "active" and term_key != "closed":
                    continue
                if any(f in entry["profile"].get("flags", ()) for f in ("zero_activity", "no_course")):
                    continue
                roster.append((entry, None, "class"))
        # 手动加入学生（转班/新加入/限选）
        for username in spec["manual"]:
            entry = people["student_by_username"].get(username)
            if entry is None:
                continue
            if any(existing[0]["username"] == username for existing in roster):
                continue
            if any(f in entry["profile"].get("flags", ()) for f in ("zero_activity", "no_course")):
                continue
            roster.append((entry, None, "manual"))

        joined_list = []
        for entry, _, origin in roster:
            rng = make_rng(cfg.seed, "enroll-time", spec["key"], entry["username"])
            if term_key == "future":
                continue
            # 入班时间：选课周内分散；新加入/转入按账号创建时间
            if entry["is_key"] and entry["profile"].get("joined_days_ago"):
                joined_at = entry["created_at"] + timedelta(hours=rng.randint(2, 12), minutes=rng.randint(1, 59))
            elif entry["is_key"] and "transfer_class" in entry["profile"].get("flags", ()):
                joined_at = cfg.anchor - timedelta(days=24, hours=rng.randint(1, 10), minutes=rng.randint(1, 59))
            else:
                enroll_date = term_cal.enrollment_start + timedelta(days=rng.randint(0, max(0, (term_cal.enrollment_end - term_cal.enrollment_start).days)))
                joined_at = datetime(enroll_date.year, enroll_date.month, enroll_date.day,
                                     rng.randint(0, 15), rng.randint(0, 59), rng.randint(0, 59), tzinfo=timezone.utc) - timedelta(hours=8)
                if joined_at < entry["created_at"]:
                    joined_at = entry["created_at"] + timedelta(hours=rng.randint(1, 10))
                if joined_at > cfg.anchor:
                    joined_at = cfg.anchor - timedelta(days=rng.randint(1, 5))
            if term_key == "current" and entry["is_key"] and entry["username"] == "demo_transfer_ma":
                # 转班学生 24 天前转入新班，之前属于旧班并保留旧课程记录
                pass
            scope_key = f"{course.id}:{term.id}:{entry['user_id']}"
            offering_enrollment_rows.append({
                "offering_id": offering.id, "student_id": entry["user_id"], "status": "active",
                "origin": origin, "active_scope_key": scope_key,
                "created_at": joined_at, "updated_at": joined_at,
            })
            enrollment_meta[(offering.id, entry["user_id"])] = {
                "username": entry["username"], "joined_at": joined_at, "origin": origin,
                "entry": entry,
            }
            if (course.id, entry["user_id"]) not in existing_enrollment_keys:
                existing_enrollment_keys.add((course.id, entry["user_id"]))
                course_enrollment_rows.append({
                    "course_id": course.id, "student_id": entry["user_id"], "status": "enrolled",
                    "origin": origin, "created_at": joined_at, "updated_at": joined_at,
                })
            joined_list.append({"username": entry["username"], "user_id": entry["user_id"],
                                "joined_at": joined_at, "origin": origin, "entry": entry})

        # 被移出的选课记录（保留可审计历史，active_scope_key 置空）
        for username in removed_usernames:
            entry = people["student_by_username"].get(username)
            if entry is None:
                continue
            left_at = cfg.anchor - timedelta(days=19, hours=6, minutes=12)
            created_at = datetime(term_cal.enrollment_start.year, term_cal.enrollment_start.month, term_cal.enrollment_start.day, 2, 0, tzinfo=timezone.utc) + timedelta(days=2)
            offering_enrollment_rows.append({
                "offering_id": offering.id, "student_id": entry["user_id"], "status": "removed",
                "origin": "manual", "active_scope_key": None,
                "created_at": created_at, "updated_at": left_at,
            })
            offering_enrollment_rows[-1]["_removed"] = True
            course_enrollment_rows.append({
                "course_id": course.id, "student_id": entry["user_id"], "status": "dropped",
                "origin": "manual", "created_at": created_at, "updated_at": left_at,
            })
            existing_enrollment_keys.add((course.id, entry["user_id"]))

        offerings[spec["key"]] = {
            "key": spec["key"], "offering": offering, "offering_id": offering.id,
            "course": course, "course_id": course.id, "course_code": spec["code"],
            "course_def": COURSE_BY_CODE[spec["code"]], "term_key": term_key,
            "term": term, "teacher": teacher, "teacher_username": teacher.username,
            "label": spec["label"], "roster": joined_list, "planned": spec["planned"],
            "classes": spec["classes"], "code": spec["code"],
        }

    # 写入选课（ORM add_all，少量）
    for row in offering_enrollment_rows:
        row.pop("_removed", None)
        db.add(OfferingEnrollment(**row))
    for row in course_enrollment_rows:
        db.add(CourseEnrollment(**row))
    db.flush()

    ctx["courses"] = courses
    ctx["chapters_by_course"] = chapters_by_course
    ctx["lessons_by_course"] = lessons_by_course
    ctx["offerings"] = offerings
    ctx["enrollment_meta"] = enrollment_meta
    logger.info("课程记录 %s，教学班 %s，选课关系 %s", len(courses), len(offerings), len(enrollment_meta))


# ── 课时学习进度 ─────────────────────────────────────────────────────
def create_lesson_progress(db: Session, cfg, ctx, people: dict) -> int:
    cal = ctx["calendar"]
    writer = BulkWriter(db)
    lessons_by_course = ctx["lessons_by_course"]
    profiles = people["profiles"]
    rows: list[dict] = []
    total = 0

    for key, off in ctx["offerings"].items():
        term_key = off["term_key"]
        if term_key == "future" or off["planned"]:
            continue
        course_def = off["course_def"]
        if course_def["status"] == "draft":
            continue
        lessons = lessons_by_course.get(off["course_id"]) or []
        if not lessons:
            continue
        term_cal = getattr(cal, term_key)
        # 章节分组
        chapter_ids = []
        for lesson in lessons:
            if lesson.chapter_id not in chapter_ids:
                chapter_ids.append(lesson.chapter_id)
        chapters = ctx["chapters_by_course"][off["course_id"]]
        n_chapters = max(1, len(chapters))
        release_by_chapter: dict[int, datetime] = {}
        for c_idx, chapter in enumerate(chapters):
            week = 1 + min(15, int(c_idx * 14 / n_chapters))
            release_day = term_cal.week_date(week, 0)
            release_by_chapter[chapter.id] = datetime(release_day.year, release_day.month, release_day.day, 0, 0, tzinfo=timezone.utc)

        for member in off["roster"]:
            entry = member["entry"]
            profile = profiles[member["username"]]
            rng = make_rng(cfg.seed, "progress", key, member["username"])
            archetype = profile["archetype"]
            flags = profile.get("flags", ())
            interest = profile["course_interest"].get(off["course_code"], 1.0)
            # 基础完成度
            base_complete = {
                "elite": 0.96, "progress": 0.70, "upper_mid": 0.82, "steady": 0.62,
                "biased": 0.66, "procrastinator": 0.50, "weak_diligent": 0.52,
                "low_engagement": 0.20, "new_or_transfer": 0.40, "rare": 0.05,
            }.get(archetype, 0.6)
            if "hands_strong" in flags:
                base_complete += 0.12
            if "low_activity" in flags:
                base_complete = 0.12
            if "live_exam" in flags:
                base_complete = max(0.55, base_complete)
            if entry["username"] == "demo_newcomer_zhao":
                base_complete = 0.14
            base_complete = min(0.99, max(0.0, base_complete * (0.75 + 0.35 * interest) + rng.uniform(-0.05, 0.05)))
            joined_at = member["joined_at"].astimezone(timezone.utc) if member["joined_at"].tzinfo else member["joined_at"].replace(tzinfo=timezone.utc)
            # 当前学期只学习已发布到当前周的章节
            current_week = term_cal.current_week(cfg.anchor)
            window_end = cfg.anchor if term_key == "current" else datetime(term_cal.end_date.year, term_cal.end_date.month, term_cal.end_date.day, 15, 0, tzinfo=timezone.utc)
            available_chapters = len(chapters)
            if term_key == "current":
                available_chapters = max(1, int(round(n_chapters * min(1.0, max(0.05, current_week / 18.0)))))
            # 无障碍跳过一些课时
            skip_rate = {"elite": 0.0, "progress": 0.03, "upper_mid": 0.05, "steady": 0.09,
                         "biased": 0.1, "procrastinator": 0.14, "weak_diligent": 0.08,
                         "low_engagement": 0.35, "new_or_transfer": 0.15, "rare": 0.4}.get(archetype, 0.08)
            progress_curve = "progress_curve" in flags
            for lesson in lessons:
                chapter = next((c for c in chapters if c.id == lesson.chapter_id), None)
                if chapter is None:
                    continue
                if chapter.order_index >= available_chapters:
                    continue
                if term_key == "closed" and member["username"] in ("demo_makeup_gui", "demo_retake_duan") and chapter.order_index > 0:
                    # 历史不及格学生完成度偏低
                    pass
                if rng.chance(skip_rate):
                    continue
                p = base_complete
                if progress_curve:
                    frac = chapter.order_index / max(1, n_chapters - 1)
                    p = min(0.95, 0.35 + 0.6 * frac)
                if "low_activity" in flags:
                    p = 0.12 if chapter.order_index > 0 else 0.45
                roll = rng.random()
                if roll < p:
                    status = "completed"
                elif roll < p + 0.18:
                    status = "in_progress"
                else:
                    continue
                release = release_by_chapter.get(chapter.id, window_end - timedelta(days=14))
                start = max(release, joined_at)
                if term_key == "current" and "low_activity" in flags:
                    # 长期不活跃：只在较早时间有过学习
                    end_cap = min(window_end, cfg.anchor - timedelta(days=42))
                else:
                    end_cap = window_end
                if start >= end_cap:
                    continue
                # 当前开放在复习/近期有活动：部分时间靠近参考时间
                if term_key == "current" and not "low_activity" in flags and rng.chance(0.45):
                    recent_start = max(start, end_cap - timedelta(days=rng.randint(3, 21)))
                    accessed = sample_beijing_datetime(rng, profile, recent_start, end_cap)
                else:
                    accessed = sample_beijing_datetime(rng, profile, start, end_cap)
                rows.append({
                    "offering_id": off["offering_id"],
                    "scope_key": f"offering:{off['offering_id']}",
                    "lesson_id": lesson.id, "student_id": entry["user_id"], "status": status,
                    "last_accessed_at": accessed, "created_at": accessed, "updated_at": accessed,
                })
                if len(rows) >= 2000:
                    ids = writer.insert("lesson_progress", rows)
                    ctx["bulk_writer"] = writer
                    total += len(ids)
                    rows = []
    if rows:
        ids = writer.insert("lesson_progress", rows)
        ctx["bulk_writer"] = writer
        total += len(ids)
    ctx["bulk_writer"] = writer
    logger.info("课时学习进度：%s 条", total)
    return total
