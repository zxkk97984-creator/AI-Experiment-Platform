# -*- coding: utf-8 -*-
"""Notebook 模板、实验模块、课时/模块实验记录、提交评分与分关实验。"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func as sa_func, select
from sqlalchemy.orm import Session

from app.models import (
    ExperimentModule, ExperimentRecord, ExperimentReviewHistory, ExperimentSubmission,
    Lesson, NotebookTemplate, NotebookTemplateVersion, OfferingExperiment, User,
    LabAssessment, LabGradeRevision, LabRecord, LabRun, LabStageAttempt,
    LabStageFeedback, LabStageProgress, LabSubmission,
)

from .content_courses import COURSES
from .content_experiments import (
    EXPERIMENT_FEEDBACK, EXPERIMENT_THEMES, STAGE_TEMPLATES, STAGED_THEME_NAMES,
)
from .dbio import BulkWriter
from .rng import make_rng

logger = logging.getLogger("dai.seed_realistic.experiments")

COURSE_DEF_BY_CODE = {c["code"]: c for c in COURSES}
CONTENT_ONLY_OFFERING = "cur-ml401-seis24"


def _as_utc(v):
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _utc(d, hour=9, minute=0):
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc)


def _regular_cells(theme: tuple) -> list[dict]:
    name, objective, setup, exercise, imports, keywords, kind = theme
    return [
        {"id": "intro", "type": "markdown", "order": 0, "student_editable": False, "source_hidden": False,
         "source": f"# {name}\n\n## 实验目标\n{objective}\n\n## 教学背景与知识点\n本实验围绕“{name}”展开，"
                   f"结合课堂讲解完成数据准备、代码实现与结果分析。\n\n## 环境要求\nPython 3.12，允许导入："
                   f"{'、'.join(imports) if imports else '标准库'}。\n\n## 数据说明\n实验使用内置小型示例数据，"
                   f"所有数据均为教学合成数据，可重复运行。"},
        {"id": "setup", "type": "code", "order": 1, "student_editable": False, "source_hidden": True,
         "source": setup + "\n"},
        {"id": "exercise", "type": "code", "order": 2, "student_editable": True, "source_hidden": False,
         "source": exercise + "\n"},
        {"id": "report", "type": "markdown", "order": 3, "student_editable": False, "source_hidden": False,
         "source": "## 实验问题与报告\n1. 记录程序运行结果与至少一组边界输入。\n2. 说明你在实现中遇到的问题及解决方法。\n"
                   "3. 写下实验总结与改进建议。\n\n## 评分要求\n代码运行正确 60 分，边界处理与实验报告 30 分，"
                   "代码规范与可读性 10 分。"},
    ]


def _staged_template_cells(theme_name: str) -> list[dict]:
    cells = [{
        "id": "intro", "type": "markdown", "order": 0, "student_editable": False, "source_hidden": False,
        "source": f"# {theme_name}\n\n本实验采用分关式学习：按顺序完成读取与检查数据、数据清洗、特征处理、模型训练、预测、"
                  f"评价指标与实验报告等关卡。前一关通过后解锁下一关；修改前置关卡代码后，后续关卡需要重新验证。",
    }]
    for idx, (sid, title, hint) in enumerate(STAGE_TEMPLATES[:6]):
        cells.append({
            "id": sid, "type": "code", "order": idx + 1, "student_editable": True, "source_hidden": False,
            "source": f"# 第 {idx + 1} 关：{title}\n# 任务：{hint}\nstage = {idx + 1}\nresult = stage * 10\nprint(result)\n",
        })
    cells.append({
        "id": "report_stage", "type": "markdown", "order": 7, "student_editable": False, "source_hidden": False,
        "source": "## 选做挑战关与实验报告\n完成全部必做关卡后，可提交实验报告并尝试选做挑战任务（加分项，总分封顶 100）。",
    })
    return cells


def _staged_config(cells: list[dict], template_version_id: int, owner_id: int) -> dict:
    stages = []
    checks = []
    criteria = []
    for idx, (sid, title, hint) in enumerate(STAGE_TEMPLATES[:6]):
        required = sid != "stage6"  # 将“实验报告”作为可选/挑战关
        stages.append({"id": sid, "title": title, "cell_ids": [sid], "required": required,
                       "check_ids": [sid], "report_cell_ids": [], "timeout_seconds": None})
        checks.append({
            "id": sid, "kind": "stdout", "shape": [], "script": "", "cell_id": sid,
            "maximum": None, "minimum": None, "required": required, "stage_id": sid,
            "variable": "", "plot_kind": "image", "tolerance": 1e-6, "array_kind": "values",
            "stdout_mode": "exact", "maximum_rows": None, "minimum_rows": None,
            "message_fail": f"{title}未通过，请检查输出是否为 stage {idx + 1} passed",
            "message_pass": f"{title}通过", "student_hint": hint, "table_columns": [],
            "expected_value": None, "expected_dtypes": {}, "expected_length": None,
            "expected_output": f"stage {idx + 1} passed", "expected_unique": None,
            "expected_annotations": [],
        })
        criteria.append({"id": sid, "name": title, "levels": [], "source": "check",
                         "max_score": 100.0 / 6, "description": hint})
    config = {
        "metric": "macro_f1", "criteria": criteria, "confirmed": True,
        "resources": {"cpus": 1, "disk_mb": 2048, "memory_mb": 4096, "timeout_seconds": 1800},
        "task_type": "notebook", "dataset_id": None, "cell_checks": [], "full_target": 1,
        "progression": {
            "mode": "linear", "stages": stages, "checks": checks,
            "runtime": {"device": "cpu", "timeout_seconds": 7200, "idle_reclaim_seconds": 900,
                        "environment_version_id": None},
            "feedback": {"enabled": False, "criteria": []}, "reference": None,
            "bonus_criteria": [], "schema_version": 1,
        },
        "check_script": "import json\nfrom pathlib import Path\n# 合成教学检查脚本占位：按关卡校验输出\n",
        "requirements": "按顺序完成必做关卡并提交实验报告。",
        "teaching_mode": "guided", "zero_baseline": 0, "allow_external": True,
        "grade_selection": "highest", "max_submissions": 5,
        "reference_cells": cells,
        "benchmark_node_id": "",
        "evaluation_resources": {"cpus": 1, "disk_mb": 2048, "memory_mb": 4096, "timeout_seconds": 300},
        "reference_artifact_id": None, "environment_version_id": None,
        "efficiency_full_seconds": 1, "efficiency_zero_seconds": 60,
        "require_platform_training": False, "gpu_environment_version_id": None,
    }
    return config


# ═══════════════════════════════════════════════════════════════════
# 模板 / 模块 / 发布
# ═══════════════════════════════════════════════════════════════════
def create_templates_and_modules(db: Session, cfg, ctx, people: dict) -> None:
    anchor = cfg.anchor
    envs = ctx["envs"]
    teachers = people["teachers"]
    prof_sun = teachers.get("prof_sun") or next(iter(teachers.values()))
    prof_zhou = teachers.get("prof_zhou") or prof_sun
    theme_owner_cycle = [prof_sun, prof_sun, prof_zhou, prof_sun, prof_sun]
    n_modules = int(cfg.profile["modules"])
    n_staged = min(int(cfg.profile.get("staged_modules", 4)), min(len(STAGED_THEME_NAMES), n_modules // 3))
    n_regular = n_modules - n_staged
    # 生成 regular 模块主题列表（25 主题 × 基础/综合）
    regular_specs = []
    for i in range(n_regular):
        theme = EXPERIMENT_THEMES[i % len(EXPERIMENT_THEMES)]
        variant = "基础实验" if i < len(EXPERIMENT_THEMES) else "综合实验"
        name = f"{theme[0]} · {variant}"
        regular_specs.append((name, theme, variant))
    templates: list[dict] = []
    modules: list[dict] = []

    def _env_for_imports(imports: list[str]):
        data_env = envs.get("data") or envs["basic"]
        basic_env = envs["basic"]
        if any(i in imports for i in ("numpy", "pandas", "sklearn", "matplotlib", "scipy")):
            return data_env
        return basic_env

    for idx, (name, theme, variant) in enumerate(regular_specs):
        cells = _regular_cells(theme)
        if variant == "综合实验":
            cells[2]["source"] = theme[3] + "\n# 综合实验：补充边界输入并输出结果分析\n"
            cells[0]["source"] += "\n\n## 综合任务\n在基础实验之上增加边界输入与结果解释。"
        env = _env_for_imports(theme[4])
        # 前 3 个模块模板保持草稿状态（用于教师端草稿展示），其余发布
        is_draft = idx < 2 and cfg.scale != "small"
        owner = theme_owner_cycle[idx % len(theme_owner_cycle)]
        created_at = anchor - timedelta(days=200 - idx * 3, hours=idx % 7 + 1)
        template = NotebookTemplate(
            name=f"Notebook 模板：{name}", description=theme[1], status="draft" if is_draft else "published",
            owner_id=owner.id, draft_cells=cells, draft_revision=1,
            draft_metadata={"seed_realistic": True, "theme": theme[0], "variant": variant},
            draft_assets_dir=None, draft_environment_version_id=env.id,
            draft_import_policy_mode="restricted", draft_allowed_imports=list(theme[4]),
            created_at=created_at, updated_at=created_at,
        )
        db.add(template)
        db.flush()
        versions = []
        if not is_draft:
            digest = hashlib.sha256(json.dumps(cells, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            version = NotebookTemplateVersion(
                template_id=template.id, version_number=1, sha256=digest, cells=cells,
                cell_order=[c["id"] for c in cells],
                metadata={"seed_realistic": True, "theme": theme[0]},
                assets_dir=None, published_at=created_at + timedelta(days=1),
                published_by_id=owner.id, environment_version_id=env.id,
                import_policy_mode="restricted", allowed_imports=list(theme[4]),
            )
            db.add(version)
            db.flush()
            versions.append(version)
            # 少数模板创建 v2 不可变版本，用于验证历史版本保留
            if idx in (3, 7, 11) and not is_draft:
                cells_v2 = json.loads(json.dumps(cells, ensure_ascii=False))
                cells_v2[-1]["source"] += "\n\n> 版本说明：已补充边界数据与评分细则（v2）。"
                v2_time = anchor - timedelta(days=35)
                digest2 = hashlib.sha256(json.dumps(cells_v2, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                version2 = NotebookTemplateVersion(
                    template_id=template.id, version_number=2, sha256=digest2, cells=cells_v2,
                    cell_order=[c["id"] for c in cells_v2],
                    metadata={"seed_realistic": True, "theme": theme[0], "revision": 2},
                    assets_dir=None, published_at=v2_time, published_by_id=owner.id,
                    environment_version_id=env.id, import_policy_mode="restricted",
                    allowed_imports=list(theme[4]),
                )
                db.add(version2)
                db.flush()
                versions.append(version2)
                template.current_version_id = version2.id
                template.draft_cells = cells_v2
                template.updated_at = v2_time
            else:
                template.current_version_id = version.id
            db.flush()
        module = ExperimentModule(
            name=f"实验模块：{name}", description=theme[1], template_id=template.id,
            owner_id=owner.id, status="draft" if is_draft else "published",
            due_at=None, created_at=created_at, updated_at=created_at,
        )
        db.add(module)
        db.flush()
        rec = {
            "type": "regular", "name": name, "template": template, "template_id": template.id,
            "versions": versions, "current_version": versions[-1] if versions else None,
            "module": module, "module_id": module.id, "theme": theme, "keywords": theme[5],
            "imports": theme[4], "env": env, "status": template.status, "owner": owner,
            "objective": theme[1], "created_at": created_at,
        }
        templates.append(rec)
        modules.append(rec)

    # 分关实验模板与模块
    for idx in range(n_staged):
        name = STAGED_THEME_NAMES[idx % len(STAGED_THEME_NAMES)]
        cells = _staged_template_cells(name)
        env = envs.get("data") or envs["basic"]
        owner = prof_sun if idx % 2 == 0 else prof_zhou
        created_at = anchor - timedelta(days=150 - idx * 4)
        template = NotebookTemplate(
            name=f"Notebook 模板：{name}", description=f"分关式实验：{name}",
            status="published", owner_id=owner.id, draft_cells=cells, draft_revision=1,
            draft_metadata={"seed_realistic": True, "staged": True},
            draft_assets_dir=None, draft_environment_version_id=env.id,
            draft_import_policy_mode="restricted", draft_allowed_imports=["numpy", "pandas"],
            created_at=created_at, updated_at=created_at,
        )
        db.add(template)
        db.flush()
        digest = hashlib.sha256(json.dumps(cells, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        version = NotebookTemplateVersion(
            template_id=template.id, version_number=1, sha256=digest, cells=cells,
            cell_order=[c["id"] for c in cells], metadata={"seed_realistic": True, "staged": True},
            assets_dir=None, published_at=created_at + timedelta(days=1),
            published_by_id=owner.id, environment_version_id=env.id,
            import_policy_mode="restricted", allowed_imports=["numpy", "pandas"],
        )
        db.add(version)
        db.flush()
        template.current_version_id = version.id
        config = _staged_config(cells, version.id, owner.id)
        config_hash = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        assessment = LabAssessment(
            entry_key="", owner_id=owner.id, version=1, status="published", config=config,
            template_version_id=version.id, template_draft_revision=1,
            template_draft_hash=digest, config_hash=config_hash, validated_hash=config_hash,
            validation_run_id=None, published_at=created_at + timedelta(days=2),
            created_at=created_at + timedelta(days=1), updated_at=created_at + timedelta(days=2),
        )
        db.add(assessment)
        db.flush()
        module = ExperimentModule(
            name=f"分关实验：{name}", description=f"分关式实验：{name}（6 个必做关 + 选做挑战关）",
            template_id=template.id, owner_id=owner.id, status="published",
            created_at=created_at, updated_at=created_at,
        )
        db.add(module)
        db.flush()
        assessment.entry_key = f"module:{module.id}"
        db.flush()
        rec = {
            "type": "staged", "name": name, "template": template, "template_id": template.id,
            "versions": [version], "current_version": version, "module": module,
            "module_id": module.id, "assessment": assessment, "assessment_id": assessment.id,
            "keywords": ("数据", "模型", "特征", "评估", "Python", "机器学习"), "imports": ["numpy", "pandas"],
            "env": env, "status": "published", "owner": owner, "objective": module.description,
            "created_at": created_at,
        }
        templates.append(rec)
        modules.append(rec)

    ctx["templates"] = templates
    ctx["modules"] = modules
    ctx["module_by_id"] = {m["module_id"]: m for m in modules}
    # 课时预览、草稿和发布版使用同一主题。独立模板由课程负责人维护。
    from app.services.environment_service import installed_imports_for_version
    from app.services.import_policy import STDLIB_MODULES, inspect_student_imports
    from .content_courses import FLAGSHIP_NOTES

    available = {
        version.id: installed_imports_for_version(db, version.id)
        for version in ctx["env_by_id"].values()
    }

    def lesson_content(lesson):
        topic = lesson.title.removesuffix("：动手实验")
        # 优先复用本章讲解代码，其次只使用确实匹配主题且环境可用的示例。
        candidates = []
        if topic in FLAGSHIP_NOTES:
            note, snippet = FLAGSHIP_NOTES[topic]
            candidates.append((topic, note, "", snippet, [], (), "普通实验"))
        matches = [
            (sum(len(kw) for kw in theme[5] if kw.lower() in topic.lower()), theme)
            for theme in EXPERIMENT_THEMES
        ]
        candidates.extend(theme for weight, theme in sorted(matches, key=lambda pair: -pair[0]) if weight)
        for theme in candidates:
            required = inspect_student_imports(theme[2] + "\n" + theme[3]) - STDLIB_MODULES
            env = next((v for v in envs.values() if required <= available[v.id]), None)
            if env is not None:
                imports = sorted(required)
                return _regular_cells((topic, *theme[1:4], imports, *theme[5:])), env, imports
        # 仅有基础环境时保留本课任务，让学生在空白代码格中完成，不借用其他主题的代码。
        return [
            {"id": "intro", "type": "markdown", "order": 0, "student_editable": False,
             "source_hidden": False, "source": lesson.content},
            {"id": "exercise", "type": "code", "order": 1, "student_editable": True,
             "source_hidden": False, "source": f"# {topic}：实现本节示例，再补充一个边界输入并验证结果。\n"},
        ], envs["basic"], []

    for course in ctx["courses"].values():
        for lesson in ctx["lessons_by_course"].get(course.id, []):
            if lesson.content_type != "notebook":
                continue
            cells, env, allowed = lesson_content(lesson)
            meta = {"seed_realistic": True, "theme": lesson.title, "lesson_id": lesson.id}
            created_at = anchor - timedelta(days=180)
            template = NotebookTemplate(
                name=f"课时实验：{lesson.title}", description=lesson.title, status="published",
                owner_id=course.teacher_id, draft_cells=cells, draft_revision=1, draft_metadata=meta,
                draft_environment_version_id=env.id, draft_import_policy_mode="restricted",
                draft_allowed_imports=allowed, created_at=created_at, updated_at=created_at,
            )
            db.add(template)
            db.flush()
            version = NotebookTemplateVersion(
                template_id=template.id, version_number=1,
                sha256=hashlib.sha256(json.dumps(cells, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                cells=cells, cell_order=[c["id"] for c in cells], metadata=meta,
                published_at=created_at + timedelta(days=1), published_by_id=course.teacher_id,
                environment_version_id=env.id, import_policy_mode="restricted", allowed_imports=allowed,
            )
            db.add(version)
            db.flush()
            template.current_version_id = version.id
            lesson.template_id = template.id
    logger.info("Notebook 模板 %s（分关 %s），实验模块 %s（分关 %s）", len(templates), n_staged, len(modules), n_staged)


def release_offering_experiments(db: Session, cfg, ctx, people: dict) -> None:
    """将实验模块发布到教学班（offering_experiments）。"""
    anchor = cfg.anchor
    cal = ctx["calendar"]
    modules = [m for m in ctx["modules"] if m["status"] == "published"]
    regular = [m for m in modules if m["type"] == "regular"]
    staged = [m for m in modules if m["type"] == "staged"]
    deliveries: dict[str, list[dict]] = {}
    # 动态选择分关实验投放教学班（兼容 small 档位 key）
    preferred_staged = ["cur-ai101-ai25", "cur-ai101-ds25", "cur-ai101-cs25",
                        "cur-ml301-ai25", "cur-ai101-ai25ds25", "cur-ml301-ai25ds25"]
    staged_keys = [k for k in preferred_staged if k in ctx["offerings"]]
    if not staged_keys:
        staged_keys = [k for k, o in ctx["offerings"].items()
                       if o["term_key"] == "current" and o["course_code"] in ("AI101", "ML301")][:2]
    staged_plan: dict[str, list[dict]] = {}
    if staged_keys and staged:
        first_key = staged_keys[0]
        staged_plan[first_key] = [staged[(j) % len(staged)] for j in range(min(4, len(staged)))]
        for s_i, sk in enumerate(staged_keys[1:]):
            staged_plan[sk] = [staged[(4 + s_i * 2 + j) % len(staged)] for j in range(min(2, len(staged)))]
    key_hash_cache = {}
    for key, off in ctx["offerings"].items():
        if off["planned"] or off["term_key"] == "future":
            continue
        if key == CONTENT_ONLY_OFFERING:
            continue
        course_def = off["course_def"]
        if course_def["status"] == "draft":
            continue
        term_cal = getattr(cal, off["term_key"])
        if off["term_key"] == "closed":
            opens = _utc(term_cal.start_date, 1) + timedelta(days=30)
            deadline_base = _utc(term_cal.end_date, 14)
            n_pick = 2
        else:
            opens = anchor - timedelta(days=42, hours=3)
            deadline_base = None
            n_pick = 3 if off["course_code"] in ("AI101", "ML301", "DS201") else 2
        chosen: list[dict] = []
        # 关键词匹配选择 regular 模块
        keywords = " ".join(course_def.get("keywords", ())) + " " + course_def["title"]
        matched = [m for m in regular if any(k in (" ".join(m["keywords"]) + " " + m["name"]) for k in course_def.get("keywords", ()))]
        rng = make_rng(cfg.seed, "experiment-release", key)
        pool = matched or regular
        if len(pool) > n_pick:
            pool = rng.sample(pool, n_pick)
        chosen.extend(pool[:n_pick])
        if key in staged_plan:
            regular_tail = chosen[:1] if key != staged_keys[0] else chosen[:2]
            chosen = staged_plan[key] + regular_tail
        off_deliveries = []
        for midx, m in enumerate(chosen):
            if off["term_key"] == "closed":
                deadline = deadline_base - timedelta(days=3 + midx * 5)
            else:
                if midx == 0:
                    deadline = anchor - timedelta(days=rng.randint(2, 8), hours=rng.randint(0, 5))
                elif midx == 1:
                    deadline = anchor + timedelta(days=rng.randint(3, 9), hours=rng.randint(0, 4))
                else:
                    deadline = None if rng.chance(0.4) else anchor + timedelta(days=rng.randint(8, 16))
            created_at = opens - timedelta(days=rng.randint(2, 8))
            assessment_id = m.get("assessment_id") if m["type"] == "staged" else None
            delivery = OfferingExperiment(
                offering_id=off["offering_id"], entry_kind="module", entry_id=m["module_id"],
                template_version_id=m["current_version"].id, assessment_id=assessment_id,
                pending_assessment_id=None, status="published", opens_at=opens, deadline=deadline,
                created_at=created_at, updated_at=created_at,
            )
            db.add(delivery)
            db.flush()
            off_deliveries.append({
                "delivery": delivery, "delivery_id": delivery.id, "module": m,
                "opens_at": opens, "deadline": deadline,
            })
        deliveries[key] = off_deliveries
    ctx["deliveries"] = deliveries
    db.flush()
    logger.info("实验发布：%s 个教学班，共 %s 个模块投放", len(deliveries),
                sum(len(v) for v in deliveries.values()))


# ═══════════════════════════════════════════════════════════════════
# 实验记录与提交
# ═══════════════════════════════════════════════════════════════════
def _student_cells(version_cells: list[dict], profile: dict, rng, flags: tuple) -> tuple[dict, dict]:
    sources = {}
    outputs = {}
    ability = profile["ability"]
    if "hands_strong" in flags:
        ability = min(0.97, ability + 0.08)
    if "theory_strong" in flags:
        ability = max(0.2, ability - 0.08)
    for cell in version_cells:
        cid = cell["id"]
        if cell.get("type") == "code":
            src = cell.get("source") or ""
            if cell.get("student_editable"):
                if rng.random() < min(0.92, ability + 0.05):
                    # 较完整的实现：保留原逻辑并补充结果检查
                    src = src.rstrip() + "\nprint('result=', result if 'result' in dir() else locals().get('prediction', 'ok'))\n"
                    if rng.chance(0.3):
                        src = "# 学生作答：按步骤完成实验\n" + src
                elif rng.chance(0.5):
                    src = src.rstrip() + "\n# TODO: 补充边界处理\n"
                if rng.random() < min(0.9, ability + 0.08):
                    outputs[cid] = {
                        "outputs": [{"msg_type": "stream", "content": {"name": "stdout", "text": "运行完成：结果已输出\n"}}],
                        "execution_count": len(outputs) + 1,
                    }
            sources[cid] = src
        else:
            sources[cid] = cell.get("source") or ""
    return sources, outputs


def _experiment_score(profile: dict, flags: tuple, rng) -> float:
    ability = profile["ability"]
    if "hands_strong" in flags:
        ability = min(0.98, ability + 0.12)
    if "theory_strong" in flags:
        ability = max(0.15, ability - 0.14)
    if "progress_curve" in flags:
        ability = max(ability, 0.72)
    if "struggling" in flags or profile["archetype"] == "weak_diligent":
        ability = max(0.2, ability - 0.1)
    score = 50 + 46 * ability + rng.uniform(-8, 8)
    if rng.chance(0.06):
        score = rng.uniform(20, 48)
    return round(max(0.0, min(100.0, score)), 1)


def _experiment_feedback(score: float, rng, style: str) -> str:
    if score < 60:
        pool = [EXPERIMENT_FEEDBACK[2], EXPERIMENT_FEEDBACK[4], EXPERIMENT_FEEDBACK[6], EXPERIMENT_FEEDBACK[7]]
    elif score < 85:
        pool = [EXPERIMENT_FEEDBACK[1], EXPERIMENT_FEEDBACK[3], EXPERIMENT_FEEDBACK[5], EXPERIMENT_FEEDBACK[0]]
    else:
        pool = [EXPERIMENT_FEEDBACK[0], EXPERIMENT_FEEDBACK[1], EXPERIMENT_FEEDBACK[3], EXPERIMENT_FEEDBACK[5]]
    text = rng.choice(pool)
    if style == "strict":
        text += " 请对照评分细则检查边界情况与实验报告完整性。"
    elif style == "lenient":
        text += " 整体完成度不错，继续保持。"
    return text


def create_experiment_records(db: Session, cfg, ctx, people: dict) -> dict:
    """生成课时实验记录、模块实验记录、提交评分、复核历史与分关数据。"""
    anchor = cfg.anchor
    profiles = people["profiles"]
    cal = ctx["calendar"]
    writer = BulkWriter(db)
    record_counter = 0
    submission_counter = 0
    history_counter = 0
    next_record_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(ExperimentRecord.id), 0))) or 0) + 1
    next_sub_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(ExperimentSubmission.id), 0))) or 0) + 1
    next_hist_id = int(db.scalar(select(sa_func.coalesce(sa_func.max(ExperimentReviewHistory.id), 0))) or 0) + 1
    rec_rows: list[dict] = []
    sub_rows: list[dict] = []
    hist_rows: list[dict] = []
    # 待写入后创建分关的普通记录（需要在 flush 后用 ORM 创建 LabRecord 等）
    records_by_key: dict[tuple[str, int, int], dict] = {}

    def queue_record(off, member, *, lesson=None, module_rec=None, delivery=None,
                     started_at, status, sources, outputs, version, env_version_id, profile, flags, rng):
        nonlocal record_counter, submission_counter, history_counter
        record_counter += 1
        rec_id = next_record_id + record_counter - 1
        submitted_at = None
        completed_at = None
        score = None
        submission_plan = None
        rec_status = "started"
        if status in ("submitted", "graded"):
            submitted_at = started_at + timedelta(hours=rng.randint(2, 96), minutes=rng.randint(0, 59))
            if submitted_at > anchor:
                submitted_at = anchor - timedelta(minutes=rng.randint(5, 120))
            if submitted_at <= started_at:
                submitted_at = started_at + timedelta(minutes=rng.randint(15, 240))
            rec_status = "submitted"
            attempts = 1
            if rng.chance(0.16):
                attempts = 2
            submission_plan = []
            for attempt in range(1, attempts + 1):
                sub_time = submitted_at + timedelta(minutes=(attempt - 1) * rng.randint(10, 600))
                if sub_time > anchor:
                    sub_time = anchor - timedelta(minutes=rng.randint(1, 40))
                if sub_time < started_at:
                    sub_time = started_at + timedelta(minutes=rng.randint(5, 120))
                submission_plan.append({"attempt": attempt, "submitted_at": sub_time})
        rec_row = {
            "id": rec_id, "offering_id": off["offering_id"],
            "scope_key": f"offering:{off['offering_id']}",
            "lesson_id": lesson.id if lesson is not None else None,
            "module_id": module_rec["module_id"] if module_rec is not None else None,
            "template_version_id": version.id, "student_id": member["user_id"],
            "status": rec_status, "cells_sources": sources, "cells_outputs": outputs,
            "record_revision": 2 if (submission_plan and len(submission_plan) > 1) else 1,
            "started_at": started_at, "submitted_at": submitted_at, "completed_at": None,
            "environment_version_id": env_version_id, "created_at": started_at,
            "updated_at": submitted_at or started_at,
        }
        rec_rows.append(rec_row)
        return rec_row, submission_plan

    # 1) 课时实验 + 模块实验记录
    for key, off in ctx["offerings"].items():
        if off["term_key"] == "future" or off["planned"]:
            continue
        course_def = off["course_def"]
        if course_def["status"] == "draft":
            continue
        term_cal = getattr(cal, off["term_key"])
        teacher = off["teacher"]
        teacher_style = getattr(teacher, "_style", None) or "balanced"
        deliveries = ctx["deliveries"].get(key, [])
        lesson_tasks = []
        if off["term_key"] == "current":
            lessons = ctx["lessons_by_course"].get(off["course_id"]) or []
            chapters = ctx["chapters_by_course"].get(off["course_id"]) or []
            n_chapters = max(1, len(chapters))
            current_week = term_cal.current_week(anchor)
            available_chapters = max(1, int(round(n_chapters * min(1.0, max(0.05, current_week / 18.0)))))
            chapter_by_id = {c.id: c for c in chapters}
            for lesson in lessons:
                if lesson.content_type != "notebook" or lesson.template_id is None:
                    continue
                chap = chapter_by_id.get(lesson.chapter_id)
                if chap is None or chap.order_index >= available_chapters:
                    continue
                lesson_tasks.append(lesson)
        for member in off["roster"]:
            username = member["username"]
            entry = member["entry"]
            profile = profiles[username]
            flags = tuple(profile.get("flags", ()))
            if entry["status"] != "active" and off["term_key"] != "closed":
                continue
            if "zero_activity" in flags or "no_course" in flags or "one_practice" in flags:
                continue
            rng = make_rng(cfg.seed, "experiment-record", key, username)
            interest = profile["course_interest"].get(off["course_code"], 1.0)
            participation = {
                "elite": 0.95, "progress": 0.82, "upper_mid": 0.82, "steady": 0.68,
                "biased": 0.68, "procrastinator": 0.52, "weak_diligent": 0.7,
                "low_engagement": 0.18, "new_or_transfer": 0.35, "rare": 0.08,
            }.get(profile["archetype"], 0.65) * (0.78 + 0.25 * interest)
            if "hands_strong" in flags:
                participation = min(0.98, participation + 0.15)
            if "theory_strong" in flags:
                participation = max(0.1, participation - 0.12)
            if "low_activity" in flags:
                participation *= 0.4
            if "newcomer" in flags:
                participation = 0.35
            joined_at = _as_utc(member["joined_at"])
            # 模块实验记录
            for d_info in deliveries:
                mrec = d_info["module"]
                opens = _as_utc(d_info["opens_at"])
                if mrec["type"] == "staged" and username == "demo_lab_partial_han":
                    pass  # 重点人物必参与分关实验
                elif rng.random() > participation:
                    continue
                if joined_at > opens + timedelta(days=2) and not ("newcomer" in flags and mrec["type"] == "regular" and rng.chance(0.4)):
                    continue
                version = mrec["current_version"]
                if not version:
                    continue
                cells = version.cells or []
                sources, outputs = _student_cells(cells, profile, rng, flags)
                start_time = max(opens, joined_at) + timedelta(days=rng.randint(0, max(0, min(10, int((anchor - max(opens, joined_at)).days / 3)))), hours=rng.randint(0, 9), minutes=rng.randint(0, 59))
                if start_time > anchor - timedelta(hours=2):
                    start_time = max(opens, anchor - timedelta(days=rng.randint(1, 3), hours=rng.randint(1, 8)))
                # 状态计划
                roll = rng.random()
                if mrec["type"] == "staged":
                    status = "started" if roll < 0.15 else ("submitted" if roll < 0.55 else "graded")
                else:
                    if roll < 0.15:
                        status = "started"
                    elif roll < 0.45:
                        status = "submitted"
                    else:
                        status = "graded"
                if username == "demo_lab_partial_han" and mrec["type"] == "staged" and key == "cur-ai101-ai25":
                    status = "submitted"
                rec_row, submission_plan = queue_record(
                    off, member, module_rec=mrec, delivery=d_info, started_at=start_time,
                    status=status, sources=sources, outputs=outputs, version=version,
                    env_version_id=version.environment_version_id or mrec["env"].id,
                    profile=profile, flags=flags, rng=rng,
                )
                records_by_key[("module", rec_row["id"], 0)] = {
                    "rec_row": rec_row, "offering": off, "member": member, "profile": profile,
                    "flags": flags, "version_cells": cells, "module_rec": mrec,
                    "submission_plan": submission_plan, "teacher": teacher,
                    "teacher_style": teacher_style, "rng": rng, "key": key,
                }
            # 课时 Notebook 实验记录
            for lesson in lesson_tasks:
                if rng.random() > participation * 0.72:
                    continue
                # 课时发布时间：章节日期的近似
                start_time = max(joined_at, anchor - timedelta(days=rng.randint(2, 60), hours=rng.randint(1, 9)))
                if start_time > anchor:
                    start_time = anchor - timedelta(days=1)
                tpl = db.get(NotebookTemplate, lesson.template_id) if lesson.template_id else None
                if tpl is None or tpl.current_version_id is None:
                    continue
                version = db.get(NotebookTemplateVersion, tpl.current_version_id)
                if version is None:
                    continue
                # 若模板有 v2 且开始时间早于 v2 发布时间，则使用 v1
                if version.version_number == 2:
                    v1 = db.scalar(select(NotebookTemplateVersion).where(
                        NotebookTemplateVersion.template_id == tpl.id,
                        NotebookTemplateVersion.version_number == 1))
                    if v1 is not None and start_time < _as_utc(version.published_at):
                        version = v1
                cells = version.cells or []
                sources, outputs = _student_cells(cells, profile, rng, flags)
                roll = rng.random()
                if roll < 0.2:
                    status = "started"
                elif roll < 0.48:
                    status = "submitted"
                else:
                    status = "graded"
                rec_row, submission_plan = queue_record(
                    off, member, lesson=lesson, started_at=start_time, status=status,
                    sources=sources, outputs=outputs, version=version,
                    env_version_id=version.environment_version_id or ctx["envs"]["basic"].id,
                    profile=profile, flags=flags, rng=rng,
                )
                records_by_key[("lesson", rec_row["id"], 0)] = {
                    "rec_row": rec_row, "offering": off, "member": member, "profile": profile,
                    "flags": flags, "version_cells": cells, "module_rec": None,
                    "submission_plan": submission_plan, "teacher": teacher,
                    "teacher_style": teacher_style, "rng": rng, "key": key,
                }

    # 2) 生成提交与评分
    # 控制旗舰教师待批改实验数量：给 prof_zhou 的当前旗舰班保留一批未评分提交
    pending_quota = {}
    subs_by_record: dict[int, list[dict]] = {}
    for rec_id, info in records_by_key.items():
        rec_row = info["rec_row"]
        offering = info["offering"]
        username = info["member"]["username"]
        profile = info["profile"]
        flags = info["flags"]
        rng = info["rng"]
        teacher = info["teacher"]
        teacher_style = info["teacher_style"]
        plan = info["submission_plan"]
        if not plan:
            continue
        # 是否已评分 / 复核
        is_flagship_teacher = teacher.username in ("prof_zhou", "prof_sun", "prof_chen") or teacher.username == offering["teacher_username"]
        pending_key = (teacher.id, offering["key"])
        pending_count = pending_quota.get(pending_key, 0)
        leave_pending = False
        comment_only = False
        if teacher.username in ("prof_zhou", "prof_sun") and offering["term_key"] == "current":
            # 每次约保留若干待评分；分布自然
            target_pending = 9 if teacher.username == "prof_zhou" else 6
            if pending_count < target_pending and rng.chance(0.5 if offering["key"] == "cur-ai101-ai25" else 0.28):
                leave_pending = True
                pending_quota[pending_key] = pending_count + 1
        if username == "demo_lab_partial_han" and info["module_rec"] and info["module_rec"]["type"] == "staged":
            leave_pending = False
            comment_only = rng.chance(0.4)
        for p_idx, attempt_plan in enumerate(plan):
            last_attempt = p_idx == len(plan) - 1
            score = None
            feedback = None
            reviewed_by = None
            reviewed_at = None
            review_revision = 1
            if leave_pending:
                score, feedback = None, None
            elif comment_only and last_attempt:
                score = None
                feedback = "代码结构完整，但实验报告缺少结果分析，请补充后等待教师复核。"
            else:
                if rng.random() < 0.86:
                    score = _experiment_score(profile, flags, rng)
                    if last_attempt:
                        feedback = _experiment_feedback(score, rng, teacher_style)
                    else:
                        feedback = "第一次提交已评分，建议根据反馈继续完善实验。"
                    reviewed_by = teacher.id
                    reviewed_at = attempt_plan["submitted_at"] + timedelta(hours=rng.randint(1, 70), minutes=rng.randint(0, 59))
                    if reviewed_at > anchor:
                        reviewed_at = min(anchor, attempt_plan["submitted_at"] + timedelta(minutes=rng.randint(20, 240)))
            submission_counter += 1
            sub_id = next_sub_id + submission_counter - 1
            new_sub_row = {
                "id": sub_id, "record_id": rec_row["id"], "attempt_number": attempt_plan["attempt"],
                "client_request_id": f"rsexp-{rec_row['id']}-{attempt_plan['attempt']}",
                "cells_snapshot": rec_row["cells_sources"], "outputs_snapshot": rec_row["cells_outputs"],
                "submitted_at": attempt_plan["submitted_at"], "score": score, "feedback": feedback,
                "reviewed_by_id": reviewed_by, "reviewed_at": reviewed_at,
                "review_revision": 1, "created_at": attempt_plan["submitted_at"],
                "updated_at": reviewed_at or attempt_plan["submitted_at"],
            }
            sub_rows.append(new_sub_row)
            subs_by_record.setdefault(rec_row["id"], []).append(new_sub_row)
            # 复核/调分历史（少数）
            if last_attempt and score is not None and rng.chance(0.10):
                score_after = round(max(0.0, min(100.0, score + rng.choice([-4.0, 3.0, 5.0, 6.0]))), 1)
                action = rng.choice(["adjust", "regrade"])
                review_revision = 2
                sub_rows[-1]["score"] = score_after
                sub_rows[-1]["review_revision"] = 2
                history_counter += 1
                hist_rows.append({
                    "id": next_hist_id + history_counter - 1, "submission_id": sub_id, "revision": 2,
                    "action": action, "score_before": score, "score_after": score_after,
                    "feedback_before": feedback, "feedback_after": feedback + " 经复核调整了评分说明。",
                    "reason": "复核发现实验报告补充了评估分析" if action == "adjust" else "按统一评分细则重新核算实验指标",
                    "actor_id": teacher.id, "actor_role": "teacher", "reviewed_by_id": teacher.id,
                    "reviewed_at": reviewed_at, "operation_id": f"op-{sub_id}-2",
                    "created_at": reviewed_at, "updated_at": reviewed_at,
                })
        # 更新记录状态
        rec_sub_list = subs_by_record.get(rec_row["id"], [])
        if not leave_pending and any(r["score"] is not None for r in rec_sub_list):
            rec_row["status"] = "graded"
            last_sub = rec_sub_list[-1]
            rec_row["completed_at"] = last_sub["reviewed_at"] or last_sub["submitted_at"]
            rec_row["updated_at"] = rec_row["completed_at"]
        elif leave_pending or comment_only:
            rec_row["status"] = "submitted"

    if rec_rows:
        writer.insert("experiment_records", rec_rows)
    if sub_rows:
        writer.insert("experiment_submissions", sub_rows)
    if hist_rows:
        writer.insert("experiment_review_histories", hist_rows)
    ctx["bulk_writer"] = writer
    db.flush()

    # 3) 分关实验数据（LabRecord / LabStageProgress / Attempts / LabSubmission / GradeRevision）
    staged_stats = _create_staged_lab_data(db, cfg, ctx, people, records_by_key, writer)
    total_submissions = int(db.scalar(select(sa_func.count()).select_from(ExperimentSubmission)) or 0)
    total_records = int(db.scalar(select(sa_func.count()).select_from(ExperimentRecord)) or 0)
    logger.info("实验记录 %s 条，实验提交 %s 条，复核历史 %s 条；分关：%s", total_records, total_submissions, len(hist_rows), staged_stats)
    return {"records": total_records, "submissions": total_submissions, "staged": staged_stats}


def _create_staged_lab_data(db: Session, cfg, ctx, people, records_by_key, writer: BulkWriter) -> dict:
    """为分关实验模块创建 LabRecord、关卡进度/尝试、提交与评分修订。"""
    anchor = cfg.anchor
    profiles = people["profiles"]
    stage_ids = [s[0] for s in STAGE_TEMPLATES[:6]]
    stage_titles = [s[1] for s in STAGE_TEMPLATES[:6]]
    created_progress = attempts = lab_submissions = revisions = 0
    # 收集分关模块的记录
    staged_infos = []
    for info in records_by_key.values():
        mrec = info.get("module_rec")
        if mrec and mrec["type"] == "staged":
            staged_infos.append(info)
    # 重点学生 + 旗舰班部分学生指定状态模式
    status_patterns = [
        "all_passed", "partial", "failed_first", "teacher_confirmed", "stale_downstream", "in_progress", "all_passed", "all_passed", "partial", "failed_first",
    ]
    pattern_idx = 0
    # 为每条分关记录创建 LabRecord（评估绑定）
    lab_records_by_record: dict[int, LabRecord] = {}
    for info in staged_infos:
        rec_row = info["rec_row"]
        mrec = info["module_rec"]
        # 仅对一部分记录创建分关进度（大多学生停留在普通记录或未开始）
        username = info["member"]["username"]
        is_focus = username in ("demo_lab_partial_han", "demo_elite_star", "demo_average_zhou", "demo_struggling_wang",
                                "demo_progress_li", "demo_procrastinator_sun", "demo_procrastinator_sun",
                                "demo_theory_liang", "demo_practice_xu", "demo_grinder_qian")
        if not is_focus and info["rng"].random() > 0.42:
            continue
        if username == "demo_lab_partial_han":
            pattern = "partial"
        elif username == "demo_elite_star":
            pattern = "all_passed"
        elif username == "demo_struggling_wang":
            pattern = "failed_first"
        elif username == "demo_progress_li":
            pattern = "teacher_confirmed"
        elif username == "demo_grinder_qian":
            pattern = "stale_downstream"
        elif username == "demo_practice_xu":
            pattern = "all_passed"
        elif username == "demo_theory_liang":
            pattern = "failed_first"
        else:
            pattern = status_patterns[pattern_idx % len(status_patterns)]
            pattern_idx += 1
        lab_record = LabRecord(
            record_id=rec_row["id"], assessment_id=mrec["assessment_id"], generation=1,
            selected_submission_id=None, progression_revision=1, kernel_generation=1,
            runtime_state="ready", created_at=rec_row["started_at"], updated_at=rec_row["started_at"],
        )
        db.add(lab_record)
        db.flush()
        lab_records_by_record[rec_row["id"]] = lab_record
        # 关卡状态
        progress_rows = []
        pattern_statuses = {
            "all_passed": ["passed"] * 6,
            "partial": ["passed", "passed", "failed", "locked", "locked", "locked"],
            "failed_first": ["failed", "locked", "locked", "locked", "locked", "locked"],
            "teacher_confirmed": ["teacher_confirmed", "passed", "passed", "passed", "passed", "teacher_confirmed"],
            "stale_downstream": ["passed", "stale", "stale", "locked", "locked", "locked"],
            "in_progress": ["passed", "in_progress", "locked", "locked", "locked", "locked"],
        }[pattern]
        start_base = _as_utc(rec_row["started_at"])
        for idx, sid in enumerate(stage_ids):
            st = pattern_statuses[idx]
            if st == "locked":
                row = LabStageProgress(
                    record_id=rec_row["id"], assessment_id=mrec["assessment_id"], stage_id=sid,
                    status="locked", attempt_count=0, latest_attempt_id=None, passed_attempt_id=None,
                    input_digest=None, stale_reason=None,
                    created_at=start_base + timedelta(minutes=idx * 5), updated_at=start_base + timedelta(minutes=idx * 5),
                )
                db.add(row)
                db.flush()
                created_progress += 1
                continue
            if st in ("passed", "teacher_confirmed", "stale", "failed", "in_progress"):
                latest_attempt = None
                passed_attempt = None
                n_att = 1
                if pattern == "failed_first" and idx == 0:
                    n_att = 2
                if pattern == "partial" and idx == 2:
                    n_att = 1
                prev_attempt_id = None
                for a_idx in range(1, n_att + 1):
                    t = start_base + timedelta(minutes=idx * 12 + a_idx * 4)
                    if st in ("passed", "teacher_confirmed", "stale"):
                        att_status = "passed"
                    elif st == "failed":
                        att_status = "failed"
                    else:
                        att_status = "running" if a_idx == n_att else "failed"
                    if pattern == "failed_first" and idx == 0:
                        att_status = "failed" if a_idx == 1 else ("passed" if st in ("passed", "teacher_confirmed") else st)
                        if a_idx == 1 and st in ("passed", "teacher_confirmed"):
                            # 第一关先失败一次，随后通过（status 使用 passed）
                            att_status = "failed"
                    # 对于 failed_first 模式，第 0 关应为 failed 状态，两次尝试都失败/最新为 failed
                    if pattern == "failed_first" and idx == 0:
                        att_status = "failed"
                    digest = hashlib.sha256(f"{rec_row['id']}:{sid}:{a_idx}".encode()).hexdigest()
                    att = LabStageAttempt(
                        record_id=rec_row["id"], assessment_id=mrec["assessment_id"], stage_id=sid,
                        execution_id=None, kernel_generation=1, source="auto", status=att_status,
                        input_digest=digest, evidence_digest=hashlib.sha256(f"evi:{digest}".encode()).hexdigest(),
                        evidence_ref={"synthetic": True, "stage_id": sid}, result={"synthetic": True, "checks": [{"id": sid, "status": "passed" if att_status == "passed" else "failed"}]},
                        decision=None, decision_reason=None, actor_id=None, client_request_id=None,
                        started_at=t, finished_at=t + timedelta(seconds=45),
                        created_at=t, updated_at=t + timedelta(seconds=45),
                    )
                    db.add(att)
                    db.flush()
                    attempts += 1
                    latest_attempt = att.id
                    if att_status == "passed":
                        passed_attempt = att.id
                # partial 模式第 3 关处于 failed 并保留第 1 次尝试
                status_map = {"passed": "passed", "teacher_confirmed": "teacher_confirmed", "stale": "stale",
                              "failed": "failed", "in_progress": "in_progress"}
                row = LabStageProgress(
                    record_id=rec_row["id"], assessment_id=mrec["assessment_id"], stage_id=sid,
                    status=status_map[st],
                    attempt_count=max(1, n_att) if st != "in_progress" else 1,
                    latest_attempt_id=latest_attempt,
                    passed_attempt_id=passed_attempt if st in ("passed", "teacher_confirmed", "stale") else None,
                    input_digest=hashlib.sha256(f"{rec_row['id']}:{sid}".encode()).hexdigest(),
                    stale_reason=("修改前置关卡代码，需要重新验证" if st == "stale" else None),
                    created_at=start_base + timedelta(minutes=idx * 12),
                    updated_at=start_base + timedelta(minutes=idx * 12 + 50),
                )
                db.add(row)
                db.flush()
                created_progress += 1
        # 已完成的必做关卡 → 可形成实验提交与 LabSubmission/LabGradeRevision
        completed_required = pattern in ("all_passed", "teacher_confirmed") or (pattern == "partial" and False)
        rec = db.get(ExperimentRecord, rec_row["id"])
        if completed_required and rec is not None:
            # 找/建 ExperimentSubmission（若普通流程没建）
            existing_sub = db.scalar(select(ExperimentSubmission).where(ExperimentSubmission.record_id == rec.id))
            sub_time = _as_utc(rec_row["started_at"]) + timedelta(days=1, hours=3)
            if existing_sub is None:
                existing_sub = ExperimentSubmission(
                    record_id=rec.id, attempt_number=1,
                    client_request_id=f"rslab-{rec.id}-1",
                    cells_snapshot=rec.cells_sources, outputs_snapshot=rec.cells_outputs,
                    submitted_at=sub_time, score=None, feedback=None,
                    created_at=sub_time, updated_at=sub_time,
                )
                db.add(existing_sub)
                db.flush()
            total = round(72 + 25 * profiles[username]["ability"] + (6 if pattern == "teacher_confirmed" else 0), 1)
            total = max(40.0, min(100.0, total))
            revision = LabGradeRevision(
                submission_id=existing_sub.id, assessment_id=mrec["assessment_id"], run_id=None,
                source="teacher" if pattern == "teacher_confirmed" else "automatic",
                total=total,
                items=[{"criterion_id": sid, "name": title, "score": round(total / 6, 2), "max_score": round(100 / 6, 2), "reason": "关卡通过"} for sid, title in zip(stage_ids, stage_titles)],
                metrics={"passed_required": 6, "bonus_awarded": pattern == "teacher_confirmed"},
                feedback="全部必做关卡通过，实验报告完整，结果与指标计算一致。" if pattern == "teacher_confirmed" else "必做关卡已通过，评分指标与实验结果一致。",
                reason=None, reviewer_id=info["teacher"].id if pattern == "teacher_confirmed" else None,
                published_at=sub_time + timedelta(hours=2), created_at=sub_time + timedelta(hours=1),
                updated_at=sub_time + timedelta(hours=2),
            )
            db.add(revision)
            db.flush()
            revisions += 1
            lab_sub = LabSubmission(
                submission_id=existing_sub.id, assessment_id=mrec["assessment_id"],
                artifact_id=None, current_run_id=None, published_grade_id=revision.id,
                submission_hash=hashlib.sha256(f"labsub:{rec.id}:{existing_sub.id}".encode()).hexdigest(),
                quota_charged=True, review_requested=(pattern == "teacher_confirmed"),
                review_reason=("等待教师确认选做挑战关成绩" if pattern == "teacher_confirmed" else None),
                created_at=sub_time, updated_at=sub_time + timedelta(hours=2),
            )
            db.add(lab_sub)
            db.flush()
            lab_submissions += 1
            existing_sub.score = total
            existing_sub.feedback = revision.feedback
            existing_sub.reviewed_by_id = info["teacher"].id
            existing_sub.reviewed_at = sub_time + timedelta(hours=2)
            rec.status = "graded"
            rec.completed_at = sub_time + timedelta(hours=2)
            rec.updated_at = rec.completed_at
            db.flush()
        elif pattern in ("partial", "failed_first", "in_progress", "stale_downstream"):
            rec2 = db.get(ExperimentRecord, rec_row["id"])
            if rec2 is not None:
                rec2.status = "started"
                rec2.submitted_at = None
                rec2.completed_at = None
                db.flush()
    db.flush()
    return {"records": len(lab_records_by_record), "stage_progress": created_progress,
            "attempts": attempts, "lab_submissions": lab_submissions, "grade_revisions": revisions}
