# -*- coding: utf-8 -*-
"""Demo 数据体系入口（评审 3.3/3.4）。

入口：python -m app.cli seed-demo [--reset-demo] [--reference-date now|YYYY-MM-DD]
      [--skip-env-check] [--force-fixture]

幂等：所有实体 get_or_create，二次运行产出一致；随机源 make_rng 按实体稳定 key 派生。
所有权：demo_seed_marks 登记；--reset-demo 只删登记数据。
"""
from __future__ import annotations

import logging
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import EnvironmentVersion

from .cleanup import reset_demo_data
from .constants import DEFAULT_REFERENCE_DATE
from .marks import ensure_marks_table
from .timeline import DemoClock
from .verify import verify_demo_data

logger = logging.getLogger("dai.seed_demo")

MODULES = ["users", "courses", "experiments", "assignments", "ai_grading", "exams", "gradebook", "announcements"]


class DemoSeedError(RuntimeError):
    """Atomic demo seed failure with stage/object/reason/rollback diagnostics."""


def resolve_reference_date(value: str | None) -> date:
    """解析 --reference-date：now -> 今天；YYYY-MM-DD -> 钉死；None -> 固定默认。"""
    if value is None:
        return DEFAULT_REFERENCE_DATE
    if value.strip().lower() in ("now", "today"):
        return datetime.now().date()
    return date.fromisoformat(value.strip())


def resolve_environments(db: Session, skip_env_check: bool = False) -> dict[str, EnvironmentVersion]:
    """解析可用的环境版本；basic 缺失时（除非跳过校验）报错退出，绝不伪造 digest。"""
    from app.services.environment_service import current_available_version

    basic = current_available_version(db, "basic")
    if basic is None and not skip_env_check:
        raise SystemExit(
            "Demo Seed 前置校验失败：basic 档位没有 available 且带 image_digest 的版本。\n"
            "请先执行：python -m app.cli seed-environments --enqueue 并启动环境构建 Worker，"
            "或使用 scripts/seed-basic-environment-mysql.py 完成一次性初始化。"
        )
    data = current_available_version(db, "data")
    return {"basic": basic, "data": data}


def run_demo_seed(
    db: Session,
    *,
    reference_date: str | None = None,
    reset: bool = False,
    skip_env_check: bool = False,
    force_fixture: bool = False,
    run_verify: bool = True,
) -> dict:
    """执行 Demo 播种；业务写入、最终校验与提交属于同一事务。

    The marks table DDL runs first on its own (DDL implicitly commits on
    MySQL). Every business step afterwards only flushes; validation reads the
    uncommitted batch, and the single commit happens only after validation.
    ``finalize_if_ready`` detects ``dai_external_transaction`` so the seed can
    reuse the real finalizer without its internal per-submission commits.
    """
    stage = "初始化"
    reset_applied = False
    previous_external = db.info.get("dai_external_transaction")
    try:
        if reset:
            stage = "重置既有演示数据"
            logger.info("== [reset-demo] 清理既有 Demo 数据 ==")
            reset_demo_data(db)
            reset_applied = True

        stage = "准备所有权登记表（DDL 在业务事务之前）"
        ensure_marks_table(db)
        db.info["dai_external_transaction"] = True
        clock = DemoClock.from_reference_date(resolve_reference_date(reference_date))
        logger.info("== Demo Seed 启动：参考日期 %s，种子 %s ==", clock.ref.date(), "20260815")

        stage = "环境解析（前置校验）"
        env_by_slug = resolve_environments(db, skip_env_check=skip_env_check)
        logger.info("环境：basic=%s data=%s", env_by_slug["basic"].id if env_by_slug["basic"] else None,
                    env_by_slug["data"].id if env_by_slug["data"] else None)

        stage = "用户 / 学期 / 教学班"
        from . import users as users_mod
        user_map = users_mod.create_users(db, clock)
        academics = users_mod.create_academics(db, clock, user_map)
        user_map["_term"] = academics["term"]

        stage = "课程 / 章节 / 课时 / 进度"
        from . import courses as courses_mod
        courses = courses_mod.create_courses(db, clock, user_map, academics["term"], env_by_slug)
        offerings = users_mod.link_courses_to_classes(db, courses, academics["classes"])
        from .constants import WHITELIST_COURSE_TITLE
        offerings[WHITELIST_COURSE_TITLE] = courses_mod.create_course_whitelists(db, user_map, courses)
        users_mod.create_retake_classes(db, user_map, courses, academics["term"])
        courses_mod.create_lesson_progress(db, clock, user_map, courses)

        stage = "实验模板 / 模块 / 记录 / 提交"
        from . import experiments as experiments_mod
        from .constants import FLAGSHIP_COURSE_TITLE
        experiments = experiments_mod.create_experiments(db, clock, user_map, env_by_slug)
        experiments_mod.create_offering_experiments(db, clock, experiments, offerings)
        flagship_offering = offerings.get(FLAGSHIP_COURSE_TITLE)
        experiments_mod.create_experiment_records(
            db, clock, user_map, experiments, courses,
            offering_id=flagship_offering.id if flagship_offering else None,
        )

        stage = "作业 / 题目 / 提交（真实判题优先 + Fixture 降级）"
        from . import assignments as assignments_mod
        from .judge_real import real_judge_available
        ai_questions: list = []
        assignments_map, questions_by_key = assignments_mod.create_assignments_and_questions(
            db, clock, user_map, courses, env_by_slug, ai_questions, offerings,
        )
        stage = "作业可信评分版本（先锁定 Rubric/版本，再造提交）"
        assignments_mod.prepare_assignment_grading_fixtures(
            db, clock, env_by_slug, assignments_map,
        )
        stage = "作业提交与冻结快照"
        use_real = False
        if not force_fixture:
            ok, reason = real_judge_available(db)
            if ok:
                use_real = True
                logger.info("真实判题可用：核心演示链将运行真实 Docker 判题")
            else:
                logger.warning("真实判题不可用（%s），全部提交降级为 seed_fixture", reason)
        sub_count = assignments_mod.create_submissions(
            db, clock, user_map, assignments_map, questions_by_key,
            env_by_slug["basic"], use_real_judge=use_real,
        )

        stage = "作业 AI 评分（Fixture）"
        from . import ai_grading as ai_mod
        cg_count = ai_mod.create_assignment_ai_grades(db, clock, user_map, ai_questions)

        stage = "考试 / 题目与可信评分版本"
        from . import exams as exams_mod
        exams = exams_mod.create_exams(db, clock, user_map, courses, offerings)
        ai_mod.prepare_exam_grading_fixtures(db, clock, user_map, exams)

        stage = "考试答卷与冻结快照"
        exams_mod.create_exam_submissions(db, clock, user_map, exams)

        stage = "考试 AI 评分（Fixture）"
        cg_count += ai_mod.create_exam_ai_grades(db, clock, user_map, exams)

        stage = "考试正式汇总（复用 finalizer，外部事务）"
        exam_grade_count = exams_mod.sync_exam_grades(db, exams)

        stage = "补考、缺交确认、免修、调分与历史发布版本"
        exams_mod.fill_makeup(db, clock, user_map, exams)
        exam_grade_count += exams_mod.sync_exam_grades(db, {"makeup": exams["makeup"]})

        from . import gradebook as gradebook_mod
        gradebook_summary = gradebook_mod.create_flagship_gradebook(
            db, user_map, courses, offerings, exams, reference_at=clock.ref,
        )

        stage = "公告与已读"
        from . import announcements as ann_mod
        ann_mod.create_announcements(db, clock, user_map, courses, exams)

        # 校验始终执行；run_verify 仅为兼容旧调用保留，不再允许绕过最终校验。
        stage = "最终校验"
        db.flush()
        summary = verify_demo_data(db)

        stage = "统一提交"
        db.commit()
        logger.info(
            "== Demo Seed 完成：submissions=%s code_grades=%s exam_grades=%s ==",
            sub_count, cg_count, exam_grade_count,
        )
        return {
            "submissions": sub_count,
            "code_grades": cg_count,
            "exam_grades": exam_grade_count,
            "gradebook": gradebook_summary,
            "verification_skipped": False,
            **summary,
        }
    except Exception as exc:
        rollback_result = "已回滚本批未提交业务写入"
        try:
            db.rollback()
        except Exception as rollback_exc:  # pragma: no cover - defensive diagnostic
            rollback_result = f"回滚失败：{type(rollback_exc).__name__}: {rollback_exc}"
        reset_note = "；注意：--reset-demo 的旧演示数据清理已先行提交，不在本次回滚范围" if reset_applied else ""
        message = (
            f"Demo Seed 失败：阶段={stage}；对象=当前阶段批次（对象标识见原因）；"
            f"原因={type(exc).__name__}: {exc}；回滚结果={rollback_result}{reset_note}。"
        )
        logger.error(message)
        raise DemoSeedError(message) from exc
    finally:
        if previous_external is None:
            db.info.pop("dai_external_transaction", None)
        else:
            db.info["dai_external_transaction"] = previous_external
