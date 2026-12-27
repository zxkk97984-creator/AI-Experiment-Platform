# -*- coding: utf-8 -*-
"""仿真测试数据生成器入口。

命令：python -m app.cli seed-realistic [--scale small|standard|large] [--seed N]
      [--reference-date now|YYYY-MM-DD] [--dry-run] [--verify] [--reset-realistic]
      [--reset-only] [--verify-only] [--force-fixture]

设计边界：
- 只写隔离测试/演示库；拒绝 production，校验主机/数据库名与占用情况；
- 单事务写入业务数据 + 所有权 marks；失败整体回滚；DDL 辅助表先生成提交；
- 历史/AI/Docker 评分均为显式标记的合成 Fixture，不调用任何外部 AI、队列或 Docker；
- 清理仅按 marks 删除本批次行，遇到非本批次外键引用时安全失败。
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import OrderedDict
from pathlib import Path
from datetime import date, datetime, timezone

from sqlalchemy import func as sa_func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal

from .config import RealisticConfig, SafetyError, SCALE_PROFILES, assert_safe_target
from .registry import (
    MARKS_TABLE, MarkRegistry, business_row_counts, cleanup_batches,
    ensure_registry_tables, get_batch, insert_batch, list_batches, reset_precheck,
)

logger = logging.getLogger("dai.seed_realistic")

CURRENT_VERSION = "realistic-1"


class RealisticSeedError(RuntimeError):
    """带阶段/对象/回滚诊断的批处理失败。"""


def realistic_password() -> str:
    value = os.environ.get("DAI_REALISTIC_PASSWORD") or "Realistic2026!"
    return value


def _resolve_envs(db: Session) -> dict:
    from app.services.environment_service import current_available_version
    basic = current_available_version(db, "basic")
    if basic is None:
        raise RealisticSeedError(
            "目标库缺少 basic 可用环境版本；请先在隔离库执行 bootstrap 并确保开发 basic 镜像可用。"
        )
    data = current_available_version(db, "data") or basic
    torch_env = current_available_version(db, "torch-cpu") or data or basic
    envs = {"basic": basic, "data": data, "torch-cpu": torch_env}
    by_id = {v.id: v for v in envs.values()}
    return {"envs": envs, "env_by_id": by_id}


def _plan_preview(cfg: RealisticConfig) -> dict:
    from .people import plan_classes
    from .teaching import offering_specs
    from .tasks import TASKS
    profile = cfg.profile
    # 试算班级与教学班数量（不连接数据库）
    pseudo_classes = plan_classes(cfg)
    pseudo_specs = offering_specs(cfg, [{"code": c["code"], "status": c["status"]} for c in pseudo_classes])
    return {
        "batch_id": cfg.batch_id,
        "scale": cfg.scale,
        "seed": cfg.seed,
        "reference_date": cfg.reference_date,
        "fixed_reference": cfg.fixed_reference,
        "planned": {
            "admins": profile["admins"], "teachers": profile["teachers"],
            "students": profile["students"], "majors": profile["majors"],
            "administrative_classes": len(pseudo_classes),
            "offerings": len(pseudo_specs),
            "terms": profile["terms"],
            "practice_problems": min(profile["practice_problems"], len(TASKS)),
            "modules": profile["modules"], "staged_modules": profile["staged_modules"],
            "templates": profile["templates"],
            "assignments_target": profile["assignments_target"],
            "exams_target": profile["exams_target"],
            "quizzes_target": profile["quizzes_target"],
            "makeups_target": profile["makeups_target"],
            "announcements_target": profile["announcements_target"],
            "detail_factor": profile["detail_factor"],
        },
        "notes": [
            "dry-run 不写入任何业务数据，不创建登记表 DDL，不投递判题/AI 任务。",
            "所有历史 AI/判题成绩为带 seed_fixture 标记的合成 Fixture，不宣称真实执行。",
        ],
    }


def _check_target(db: Session) -> dict:
    settings = get_settings()
    # 以当前 Session 实际绑定的数据库 URL 做安全校验（兼容测试注入/隔离库切换）
    actual_url = str(db.get_bind().url.render_as_string(hide_password=False))
    safety_target = type("SafetyTarget", (), {
        "environment": os.environ.get("DAI_ENVIRONMENT", getattr(settings, "environment", "development")),
        "database_url": actual_url,
    })()
    return assert_safe_target(safety_target)


def _preflight(db: Session, cfg: RealisticConfig, *, reset: bool, dry_run: bool) -> dict:
    safety = _check_target(db)
    batches = list_batches(db)
    existing = get_batch(db, cfg.batch_id)
    occupancy = business_row_counts(db)
    foreign_rows = {k: v for k, v in occupancy.items() if v > 0}
    info = {
        "safety": safety, "batches": batches, "existing": existing,
        "occupancy": occupancy, "reset": reset, "dry_run": dry_run,
    }
    # ① 同参数批次已完成 → 幂等无操作（除非要求重置）
    if existing and existing["status"] == "completed" and existing["config_hash"] == cfg.config_hash and not reset:
        info["action"] = "noop"
        return info
    # ② 目标库存在非本工具数据且没有对应批次
    other_batches = [b for b in batches if b["batch_id"] != cfg.batch_id]
    if foreign_rows and not batches:
        raise RealisticSeedError(
            "目标数据库已存在业务数据（" + ", ".join(f"{k}={v}" for k, v in foreign_rows.items()) +
            "），且没有 realistic 批次登记；拒绝在未知/演示/生产数据上写入。请使用全新隔离库。"
        )
    if (existing or other_batches) and not reset:
        info["action"] = "blocked_existing"
        return info
    if other_batches and reset and not dry_run:
        ids = [b["batch_id"] for b in batches]
        blockers = reset_precheck(db, ids)
        if blockers:
            raise RealisticSeedError("重置被阻止：" + "；".join(blockers[:10]))
    info["action"] = "reset_and_generate" if (existing or other_batches or reset) else "generate"
    return info


def reset_realistic_data(db: Session, *, dry_run: bool = False, batch_id: str | None = None) -> dict:
    """安全清理 realistic 批次（默认全部批次，或指定 batch_id）；返回清理摘要。"""
    from sqlalchemy import text as sa_text
    _check_target(db)
    batches = list_batches(db)
    if not batches:
        return {"deleted": 0, "batches": [], "message": "没有 realistic 批次"}
    ids = [batch_id] if batch_id else [b["batch_id"] for b in batches]
    ids = [i for i in ids if any(b["batch_id"] == i for b in batches)]
    # 清理前收集本批次拥有的材料物理文件（在提交成功后删除，避免提交失败时提前删文件）
    files_to_remove: list[str] = []
    roots: set[str] = set()
    try:
        batch_rows = db.execute(sa_text(
            f"SELECT batch_id, summary_json FROM realistic_seed_batches WHERE batch_id IN ({','.join(':b' + str(i) for i in range(len(ids)))})"
        ), {f"b{i}": b for i, b in enumerate(ids)}).all() if ids else []
        for bid, summary_json in batch_rows:
            try:
                data = json.loads(summary_json) if summary_json else {}
                if data.get("material_root"):
                    roots.add(data["material_root"])
            except Exception:
                pass
        if ids and not dry_run:
            # 仅收集本次清理批次 marks 登记的 storage_objects，绝不误删其他批次/外部资料文件
            params = {f"b{i}": b for i, b in enumerate(ids)}
            placeholders = ",".join(f":b{i}" for i in range(len(ids)))
            mark_rows = db.execute(sa_text(
                f"SELECT row_id FROM {MARKS_TABLE} WHERE table_name='storage_objects' AND batch_id IN ({placeholders})"
            ), params).scalars().all()
            marked_obj_ids = {int(r) for r in mark_rows if str(r).lstrip("-").isdigit()}
            if marked_obj_ids:
                from app.models import StorageObject
                keys = list(db.scalars(select(StorageObject.object_key).where(
                    StorageObject.id.in_(marked_obj_ids),
                    StorageObject.namespace == "course-materials",
                )))
                if roots:
                    for root in roots:
                        root_path = Path(root)
                        for key in keys:
                            files_to_remove.append(str(root_path / key))
                elif db.get_bind().dialect.name != "sqlite":
                    from app.config import get_settings
                    root_path = Path(get_settings().material_storage_path).resolve()
                    files_to_remove = [str(root_path / k) for k in keys]
    except Exception:
        files_to_remove = []
    result = cleanup_batches(db, ids, dry_run=dry_run)
    if not dry_run:
        db.commit()
        if files_to_remove:
            from .materials import remove_material_files
            removed = 0
            for root in roots or {None}:
                subset = [f for f in files_to_remove if root is None or str(f).startswith(str(Path(root)))]
                if subset:
                    removed += remove_material_files(subset, Path(root) if root else None)
            result["files_removed"] = removed
            # SQLite 测试材料根目录清理空目录
            for root in roots:
                try:
                    rp = Path(root)
                    if rp.is_dir() and not any(rp.iterdir()):
                        rp.rmdir()
                except OSError:
                    pass
    return result


def verify_existing(db: Session, batch_id: str | None = None) -> dict:
    from .verify import verify_realistic_data
    batches = list_batches(db)
    if not batches:
        raise RealisticSeedError("尚无可验证的 realistic 批次；请先运行 seed-realistic。")
    batch = next((b for b in batches if b["batch_id"] == batch_id), None) if batch_id else batches[-1]
    if batch is None:
        raise RealisticSeedError(f"未找到批次: {batch_id}")
    cfg = RealisticConfig.build(
        scale=batch["scale"], seed=int(batch["seed"]),
        reference_date=batch["reference_date"],
    )
    # 验证时使用批次登记时的锚点时间（固定日期批次）
    try:
        anchor = datetime.fromisoformat(batch["anchor_at"])
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        cfg = RealisticConfig(
            scale=cfg.scale, seed=cfg.seed, reference_date=cfg.reference_date,
            anchor=anchor, fixed_reference=cfg.fixed_reference, force_fixture=True, profile=dict(SCALE_PROFILES[cfg.scale]),
        )
    except Exception:
        pass
    return verify_realistic_data(db, cfg, batch["batch_id"])


def run_realistic_seed(
    db: Session,
    *,
    scale: str = "standard",
    seed: int = 20261223,
    reference_date: str | None = "now",
    dry_run: bool = False,
    verify: bool = False,
    reset: bool = False,
    reset_only: bool = False,
    verify_only: bool = False,
    force_fixture: bool = True,
    batch_id: str | None = None,
    progress=None,
) -> dict:
    """执行生成/清理/验证；返回 summary（含 counts/stats/checks）。"""
    def _log(step: str, msg: str = ""):
        logger.info("[%s] %s", step, msg)
        if progress:
            progress(step, msg)

    started = time.time()
    cfg = RealisticConfig.build(scale=scale, seed=seed, reference_date=reference_date, force_fixture=force_fixture)
    if verify_only:
        report = verify_existing(db, batch_id)
        report["elapsed_seconds"] = round(time.time() - started, 2)
        return report
    if reset_only:
        if dry_run:
            _check_target(db)
            pre = _plan_preview(cfg)
            batches = list_batches(db)
            if batch_id:
                batches = [b for b in batches if b["batch_id"] == batch_id]
                if not batches:
                    raise RealisticSeedError(f"未找到批次: {batch_id}")
            ids = [b["batch_id"] for b in batches]
            blockers = reset_precheck(db, ids) if ids else []
            return {"dry_run": True, "action": "reset_preview", "batches": batches,
                    "blockers": blockers, "plan": pre}
        result = reset_realistic_data(db, dry_run=False, batch_id=batch_id)
        result["elapsed_seconds"] = round(time.time() - started, 2)
        return result
    # 预检与安全
    pre = _preflight(db, cfg, reset=reset, dry_run=dry_run)
    if pre["action"] == "noop":
        existing = pre["existing"]
        summary = json.loads(existing["summary_json"]) if existing.get("summary_json") else {}
        summary = summary or {}
        summary["noop"] = True
        summary["action"] = "noop_already_completed"
        summary["batch_id"] = cfg.batch_id
        if verify:
            summary["verification"] = verify_existing(db, cfg.batch_id)
        return summary
    if pre["action"] == "blocked_existing":
        batches = pre["batches"]
        raise RealisticSeedError(
            "目标库已存在 realistic 批次（" + ", ".join(b["batch_id"] for b in batches) +
            "）；如确认替换请使用 --reset-realistic（仅按所有权 marks 清理本工具数据）。"
        )
    if dry_run:
        preview = {"dry_run": True, "batch_id": cfg.batch_id, "plan": _plan_preview(cfg),
                   "safety": pre["safety"], "action": pre["action"]}
        if reset or pre["batches"]:
            batches = pre["batches"]
            ids = [b["batch_id"] for b in batches]
            preview["would_reset"] = {
                "batches": ids,
                "blockers": reset_precheck(db, ids) if ids else [],
                "rows": int(db.execute(
                    __import__("sqlalchemy").text(f"SELECT COUNT(*) FROM {MARKS_TABLE}")
                ).scalar() or 0) if ids else 0,
            }
        return preview

    # 非 dry-run：正式执行；重置与生成分开提交（清理先提交，生成失败不回滚清理）
    if reset and pre["batches"]:
        reset_result = reset_realistic_data(db, dry_run=False)
        _log("reset", f"已清理旧批次 {reset_result.get('deleted', 0)} 行")
    ensure_registry_tables(db)
    # 重置后重新检查占用（是否有非本工具业务数据残留）
    remaining = {k: v for k, v in business_row_counts(db).items() if v > 0 and not list_batches(db)}
    if remaining and not list_batches(db):
        raise RealisticSeedError(
            "清理 realistic 批次后仍存在其他业务数据（" + ", ".join(f"{k}={v}" for k, v in remaining.items()) +
            "），拒绝覆盖其他数据。"
        )
    previous_external = db.info.get("dai_external_transaction")
    stage = "初始化"
    reset_applied = bool(reset and pre["batches"])
    try:
        db.info["dai_external_transaction"] = True
        stage = "环境解析"
        env_info = _resolve_envs(db)
        ctx = {
            "password": realistic_password(),
            "envs": env_info["envs"],
            "env_by_id": env_info["env_by_id"],
        }
        from . import people as people_mod
        from . import teaching as teaching_mod
        from . import assignments as assignments_mod
        from . import practice as practice_mod
        from . import exams as exams_mod
        from . import experiments as experiments_mod
        from . import materials as materials_mod
        from . import gradebook as gradebook_mod
        from . import social as social_mod
        from .gradebook import CLOSED_GRADEBOOK_KEYS
        from .verify import verify_realistic_data
        ctx["gradebook_closed_keys"] = frozenset(CLOSED_GRADEBOOK_KEYS)

        stage = "学期、专业与行政班"
        _log("org", "创建学期、专业")
        teaching_mod.create_academic_base(db, cfg, ctx)
        classes = people_mod.plan_classes(cfg)
        stage = "用户与画像"
        _log("people", "创建管理员、教师、学生与画像")
        people = people_mod.create_people(db, cfg, ctx, classes)
        ctx["people"] = people
        stage = "课程内容与教学班"
        _log("courses", "创建课程、章节、课时、教学班与选课")
        teaching_mod.create_courses_and_offerings(db, cfg, ctx, people)
        stage = "课时学习进度"
        _log("progress", "生成课时学习进度")
        progress_count = teaching_mod.create_lesson_progress(db, cfg, ctx, people)
        stage = "正式作业与提交"
        _log("assignments", "创建作业、题目与评分版本")
        assignments_mod.create_assignments(db, cfg, ctx, people)
        _log("submissions", "生成多次提交轨迹与判题/AI 评分 Fixture")
        assignment_stats = assignments_mod.create_submissions(db, cfg, ctx, people)
        stage = "自主练习"
        _log("practice", "创建自主练习题库与评分版本")
        practice_mod.create_practice_bank(db, cfg, ctx, people)
        _log("practice", "生成刷题轨迹、统计重算与徽章")
        practice_stats = practice_mod.create_practice_submissions(db, cfg, ctx, people)
        stage = "考试与补考"
        _log("exams", "创建考试、题目与评分版本")
        exams_mod.create_exams(db, cfg, ctx, people)
        _log("exams", "生成答卷、逐题作答、补考与监考事件")
        exams_mod.create_exam_submissions(db, cfg, ctx, people)
        stage = "实验与分关学习"
        _log("experiments", "创建 Notebook 模板、实验模块与发布关系")
        experiments_mod.create_templates_and_modules(db, cfg, ctx, people)
        experiments_mod.release_offering_experiments(db, cfg, ctx, people)
        _log("experiments", "生成实验记录、提交、评分与分关数据")
        experiment_stats = experiments_mod.create_experiment_records(db, cfg, ctx, people)
        stage = "课程资料"
        _log("materials", "生成课程资料真实文件与元数据")
        material_stats = materials_mod.create_course_materials(db, cfg, ctx, people)
        stage = "成绩簿"
        _log("gradebook", "通过正式成绩簿服务生成/发布/调整/归档")
        gradebook_stats = gradebook_mod.create_gradebooks(db, cfg, ctx, people)
        stage = "公告、通知与成绩异议"
        _log("social", "创建公告与已读回执")
        ann_stats = social_mod.create_announcements(db, cfg, ctx, people)
        _log("social", "创建成绩异议与人工调整")
        appeal_stats = social_mod.create_appeals(db, cfg, ctx, people)
        _log("social", "创建通知与已读回执")
        notif_stats = social_mod.create_notifications(db, cfg, ctx, people)
        _log("social", "创建账号批次与业务审计")
        batch_stats = social_mod.create_batches_and_audits(db, cfg, ctx, people)
        stage = "所有权登记与一致性校验"
        _log("marks", "登记本批次所有权 marks")
        registry = MarkRegistry(db, cfg.batch_id)
        registry.sweep_tables()
        db.flush()
        _log("verify", "执行数据库一致性与统计校验")
        report = verify_realistic_data(db, cfg, cfg.batch_id)
        if not report["passed"]:
            fails = "; ".join(f"{c['name']}: {c['detail']}" for c in report["failures"][:8])
            raise RealisticSeedError(f"数据一致性校验失败（{len(report['failures'])} 项）：{fails}")
        summary = {
            "batch_id": cfg.batch_id,
            "scale": cfg.scale,
            "seed": cfg.seed,
            "reference_date": cfg.reference_date,
            "fixed_reference": cfg.fixed_reference,
            "anchor_at": cfg.anchor.isoformat(),
            "simulated_term": bool(ctx.get("term_simulated")),
            "elapsed_seconds": round(time.time() - started, 2),
            "mode": "synthetic_fixture", "force_fixture": bool(force_fixture),
            "stats": {
                "lesson_progress": progress_count,
                "assignment_submissions": assignment_stats,
                "practice": practice_stats,
                "experiments": experiment_stats,
                "materials": material_stats,
                "material_root": ctx.get("material_root"),
                "gradebook": {k: v for k, v in gradebook_stats.items() if k != "results"},
                "announcements": {k: v for k, v in ann_stats.items() if k != "announcement_rows"},
                "appeals": appeal_stats,
                "notifications": notif_stats,
                "admin_batches": batch_stats,
            },
            "counts": report["counts"],
            "stats_summary": report["stats"],
            "checks_total": len(report["checks"]),
            "checks_passed": len(report["checks"]) - len(report["failures"]),
            "failures": report["failures"],
            "verified_at": report["verified_at"],
            "material_root": ctx.get("material_root"),
            "password_hint": "由 DAI_REALISTIC_PASSWORD 提供；默认仅用于隔离本地演示环境，详见 docs/demo-data.md",
        }
        stage = "写入批次登记并提交"
        insert_batch(db, cfg=cfg, status="completed", summary=summary)
        db.commit()
        summary["elapsed_seconds"] = round(time.time() - started, 2)
        if verify:
            summary["verification"] = report
        _log("done", f"完成：批次 {cfg.batch_id}，耗时 {summary['elapsed_seconds']}s")
        return summary
    except Exception as exc:
        rollback_result = "已回滚本批未提交业务写入"
        try:
            db.rollback()
        except Exception as rollback_exc:
            rollback_result = f"回滚失败：{type(rollback_exc).__name__}: {rollback_exc}"
        # 回滚后清理本次已写入的隔离材料文件
        try:
            local_ctx = locals().get("ctx") or {}
            files = local_ctx.get("written_files") or []
            if files:
                from .materials import remove_material_files
                remove_material_files(files, Path(local_ctx["material_root"]) if local_ctx.get("material_root") else None)
        except Exception:
            pass
        reset_note = "；注意：--reset-realistic 已先提交的清理不在本次回滚范围" if reset_applied else ""
        if isinstance(exc, RealisticSeedError):
            raise RealisticSeedError(
                f"阶段={stage}；{exc}；{rollback_result}{reset_note}"
            ) from exc
        raise RealisticSeedError(
            f"仿真数据生成失败：阶段={stage}；原因={type(exc).__name__}: {exc}；{rollback_result}{reset_note}"
        ) from exc
    finally:
        if previous_external is None:
            db.info.pop("dai_external_transaction", None)
        else:
            db.info["dai_external_transaction"] = previous_external


def print_summary(summary: dict) -> None:
    """在 CLI 中友好输出生成摘要（不输出任何凭据）。"""
    if summary.get("dry_run"):
        plan = summary.get("plan", {})
        print("=" * 64)
        print("仿真数据 dry-run 预览（未写入数据库）")
        print("=" * 64)
        print(f"批次: {summary.get('batch_id')}  规模: {plan.get('scale')}  种子: {plan.get('seed')}  参考日期: {plan.get('reference_date')}")
        for key, value in (plan.get("planned") or {}).items():
            print(f"  {key:24s}: {value}")
        print(f"动作: {summary.get('action')}")
        if summary.get("would_reset"):
            wr = summary["would_reset"]
            print(f"将清理旧批次: {wr['batches']}（登记 {wr['rows']} 行）")
            if wr["blockers"]:
                print("阻塞:", "; ".join(wr["blockers"][:5]))
        if summary.get("safety"):
            print("目标数据库:", summary["safety"].get("masked"))
        return
    if summary.get("noop"):
        print("=" * 64)
        print(f"批次 {summary.get('batch_id')} 已存在且参数一致：幂等跳过（noop）。")
        print("如需重建：python -m app.cli seed-realistic --reset-realistic ...")
        print("=" * 64)
        if summary.get("verification"):
            _print_verify(summary["verification"])
        return
    if "passed" in summary and isinstance(summary.get("checks"), list):
        _print_verify(summary)
        return
    print("=" * 64)
    print("人工智能基础实验平台 —— 仿真测试数据生成完成")
    print("=" * 64)
    print(f"批次: {summary.get('batch_id')}  规模: {summary.get('scale')}  种子: {summary.get('seed')}")
    print(f"参考日期: {summary.get('reference_date')}  固定锚点: {summary.get('fixed_reference')}  模拟教学周: {summary.get('simulated_term')}")
    print(f"耗时: {summary.get('elapsed_seconds')}s  模式: {summary.get('mode')}（合成 Fixture）")
    counts = summary.get("counts") or {}
    labels = OrderedDict([
        ("users", "用户"), ("majors", "专业"), ("administrative_classes", "行政班"),
        ("course_offerings", "教学班（授课实例）"), ("courses", "课程记录"), ("courses_distinct_titles", "去重课程门数"),
        ("chapters", "章节"), ("lessons", "课时"), ("lesson_progress", "课时进度"),
        ("assignments", "正式作业"), ("judge_questions", "编程题"), ("submissions", "正式提交"),
        ("code_grades", "CodeGrade(AI/判题)"), ("practice_problems", "自主练习题"),
        ("practice_submissions", "自主练习提交"), ("practice_student_stats", "练习统计快照"),
        ("practice_badge_awards", "练习徽章"), ("exams", "考试（含补考/草稿）"),
        ("exam_questions", "考试题目"), ("exam_submissions", "考试答卷"),
        ("exam_answers", "逐题作答"), ("experiment_modules", "实验模块"),
        ("notebook_templates", "Notebook 模板"), ("experiment_records", "实验记录"),
        ("experiment_submissions", "实验提交"), ("lab_assessments", "分关评估"),
        ("lab_stage_progress", "分关进度"), ("course_materials", "课程资料"),
        ("gradebooks", "成绩簿"),
        ("gradebook_snapshots", "成绩簿快照"), ("grade_appeals", "成绩异议"),
        ("grade_overrides", "人工复核/覆盖"), ("manual_score_audits", "人工评分审计"),
        ("announcements", "公告"), ("announcement_reads", "公告已读"),
        ("notifications", "通知"), ("notification_reads", "通知已读"),
        ("audit_events", "业务审计"), ("admin_batches", "账号批次"),
        ("major_business_rows", "主要业务记录合计"),
    ])
    for key, label in labels.items():
        print(f"  {label:22s}: {counts.get(key, 0)}")
    print(f"校验: {summary.get('checks_passed')}/{summary.get('checks_total')} 项通过")
    if summary.get("verification"):
        _print_verify(summary["verification"])
    print("重点账号与使用说明见 docs/demo-data.md 与 docs/realistic-demo-accounts.md")


def _print_verify(report: dict) -> None:
    print("-" * 64)
    print(f"一致性校验：{'通过' if report.get('passed') else '存在失败项'}")
    for item in report.get("checks", []):
        mark = "OK  " if item["passed"] else "FAIL"
        print(f"  [{mark}] {item['name']}: {item['detail']}")
    stats = report.get("stats") or {}
    if stats:
        print("统计摘要:", json.dumps(stats, ensure_ascii=False, default=str)[:1800])
