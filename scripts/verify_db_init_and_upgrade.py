#!/usr/bin/env python3
"""Verify empty-database bootstrap and historical-copy upgrade paths (plan 03.5).

Runs the unified bootstrap entrypoint against a fresh disposable database and
a historical copy pinned just before the operations migrations, inserts
representative roster/submission/gradebook-snapshot rows, upgrades to head and
compares counts, schema parity, Alembic single-head state and basic
environment availability.  Only disposable targets are accepted.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BOOTSTRAP = ROOT / "scripts" / "bootstrap_database.py"
SEED = ROOT / "scripts" / "seed-basic-environment-mysql.py"
HISTORICAL_REVISION = "20261222_0001"
REVISION_A = "b4c5d6e7f890"


def _disposable_env(db_url: str) -> dict:
    env = os.environ.copy()
    env.update({
        "DAI_DATABASE_URL": db_url,
        "DAI_ENV_FILE": "",
        "DAI_ENVIRONMENT": "development",
        "DAI_MIGRATION_MODE": "disposable",
        "DAI_AI_ENABLED": "false",
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def _run(argv: list[str], env: dict, *, cwd: Path = BACKEND, timeout: int = 300) -> dict:
    proc = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    return {"argv": argv[:4], "returncode": proc.returncode,
            "stdout_tail": (proc.stdout or "")[-1200:], "stderr_tail": (proc.stderr or "")[-1200:]}


def run_bootstrap(db_url: str) -> dict:
    return _run([sys.executable, str(BOOTSTRAP)], _disposable_env(db_url), cwd=ROOT)


def run_alembic(db_url: str, revision: str) -> dict:
    env = _disposable_env(db_url)
    return _run([sys.executable, "-m", "alembic", "-c", str(BACKEND / "alembic.ini"), "upgrade", revision], env)


def run_seed(db_url: str) -> dict:
    return _run([sys.executable, str(SEED)], _disposable_env(db_url), cwd=ROOT)


def _is_safe_target(db_url: str, confirm: bool) -> tuple[bool, str]:
    if db_url.startswith("sqlite"):
        return True, ""
    lowered = db_url.lower()
    if not any(marker in lowered for marker in ("disposable", "_test", "test_", "capacity", "migration_test")):
        return False, "目标数据库名必须包含 disposable/test/capacity/migration_test 标记"
    if not confirm:
        return False, "MySQL 目标必须显式传入 --confirm-disposable"
    return True, ""


def _import_app(db_url: str):
    os.environ["DAI_DATABASE_URL"] = db_url
    os.environ["DAI_ENV_FILE"] = ""
    os.environ["DAI_ENVIRONMENT"] = "development"
    os.environ["DAI_MIGRATION_MODE"] = "disposable"
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from sqlalchemy import create_engine, inspect, text
    from app.database import Base
    import app.models  # noqa: F401
    from app.database_schema import NON_ORM_SCHEMA_TABLES

    engine = create_engine(db_url)
    return engine, Base, inspect, text, NON_ORM_SCHEMA_TABLES


def schema_report(db_url: str) -> dict:
    engine, Base, inspect, text, non_orm = _import_app(db_url)
    try:
        inspector = inspect(engine)
        db_tables = set(inspector.get_table_names())
        orm_tables = set(Base.metadata.tables)
        unexpected = sorted(db_tables - orm_tables - set(non_orm) - {"alembic_version"})
        missing = sorted(orm_tables - db_tables)
        column_diffs = {}
        for table in sorted(orm_tables & db_tables):
            db_cols = {c["name"] for c in inspector.get_columns(table)}
            orm_cols = {c.name for c in Base.metadata.tables[table].columns}
            if db_cols != orm_cols:
                column_diffs[table] = {"missing_in_db": sorted(orm_cols - db_cols), "extra_in_db": sorted(db_cols - orm_cols)}
        current = []
        basic = []
        with engine.connect() as conn:
            if "alembic_version" in db_tables:
                current = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            if {"environment_versions", "environment_profiles"} <= db_tables:
                basic = conn.execute(text(
                    "SELECT ep.slug, ev.status, ev.image_digest FROM environment_versions ev "
                    "JOIN environment_profiles ep ON ep.id = ev.profile_id WHERE ep.slug='basic'"
                )).all()
        heads = []
        try:
            from alembic.config import Config
            from alembic.script import ScriptDirectory

            cfg = Config(str(BACKEND / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND / "alembic"))
            heads = list(ScriptDirectory.from_config(cfg).get_heads())
        except Exception as exc:  # noqa: BLE001
            heads = [f"error:{type(exc).__name__}"]
        return {
            "current_revision": current[0] if current else None,
            "alembic_heads": heads,
            "single_head": len(heads) == 1,
            "unexpected_tables": unexpected,
            "missing_tables": missing,
            "column_diffs": column_diffs,
            "basic_versions": [{"slug": row[0], "status": row[1], "has_digest": bool(row[2])} for row in basic],
            "basic_available": any(row[0] == "basic" and row[1] == "available" and row[2] for row in basic),
            "schema_ok": not unexpected and not missing and not column_diffs,
        }
    finally:
        engine.dispose()


def _insert_historical_rows(db_url: str) -> dict:
    """Insert representative rows on a schema pinned at HISTORICAL_REVISION."""
    engine, Base, _inspect, text, _non_orm = _import_app(db_url)
    tables = Base.metadata.tables
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    marker = uuid.uuid4().hex[:8]
    counts: dict[str, int] = {}
    with engine.begin() as conn:
        basic = conn.execute(text(
            "SELECT ev.id FROM environment_versions ev JOIN environment_profiles ep ON ep.id=ev.profile_id "
            "WHERE ep.slug='basic' AND ev.status='available' ORDER BY ev.version_number DESC LIMIT 1"
        )).scalar()
        teacher_id = conn.execute(tables["users"].insert().values(
            username=f"hist_teacher_{marker}", real_name="历史教师", role="teacher", status="active",
            password_hash="x", session_version=1, must_change_password=False, credential_version=1,
        )).inserted_primary_key[0]
        student_id = conn.execute(tables["users"].insert().values(
            username=f"hist_student_{marker}", real_name="历史学生", role="student", status="active",
            password_hash="x", session_version=1, must_change_password=False, credential_version=1,
        )).inserted_primary_key[0]
        term_id = conn.execute(tables["academic_terms"].insert().values(
            code=f"hist-{marker}", name="历史学期", start_date=now.date(), end_date=now.date(),
            status="active",
        )).inserted_primary_key[0]
        class_id = conn.execute(tables["teaching_classes"].insert().values(
            academic_term_id=term_id, code=f"hist-class-{marker}", name="历史教学班", status="active",
        )).inserted_primary_key[0]
        conn.execute(tables["teaching_class_students"].insert().values(
            teaching_class_id=class_id, student_id=student_id, status="active",
        ))
        course_id = conn.execute(tables["courses"].insert().values(
            title="历史课程", description="历史副本", status="published", visibility="public",
            default_score=100.0, teacher_id=teacher_id, academic_term_id=term_id,
        )).inserted_primary_key[0]
        conn.execute(tables["course_teaching_classes"].insert().values(
            course_id=course_id, teaching_class_id=class_id,
        ))
        offering_id = conn.execute(tables["course_offerings"].insert().values(
            course_id=course_id, academic_term_id=term_id, teaching_class_id=class_id,
            code=f"OFF-{marker}", name="历史教学班", teacher_id=teacher_id, status="active",
            leaderboard_named=False,
        )).inserted_primary_key[0]
        conn.execute(tables["offering_enrollments"].insert().values(
            offering_id=offering_id, student_id=student_id, status="active", origin="class",
            active_scope_key=f"{course_id}:{term_id}:{student_id}",
        ))
        assignment_id = conn.execute(tables["assignments"].insert().values(
            course_id=course_id, offering_id=offering_id, title="历史作业", description="",
            status="published", environment_version_id=basic, created_by_id=teacher_id,
            import_policy_mode="unrestricted", allowed_imports=[], audience_mode="course",
        )).inserted_primary_key[0]
        question_id = conn.execute(tables["judge_questions"].insert().values(
            assignment_id=assignment_id, title="历史题目", description="", function_name="solve",
            public_cases=[], hidden_tests="assert True", time_limit_ms=10000, memory_limit_mb=256,
            grading_mode="legacy", teacher_constraints={}, test_groups=[], score_cap_rules=[],
            import_policy_mode="unrestricted", allowed_imports=[],
        )).inserted_primary_key[0]
        conn.execute(tables["submissions"].insert().values(
            question_id=question_id, student_id=student_id, code="def solve():\n    return 1",
            status="graded", grading_status="completed", attempt_count=1,
            environment_version_id=basic, import_policy_mode_snapshot="unrestricted",
            allowed_imports_snapshot=[], score=100.0, result_revision=1,
        ))
        gradebook_id = conn.execute(tables["gradebooks"].insert().values(
            offering_id=offering_id, revision=1, published_snapshot_id=None,
        )).inserted_primary_key[0]
        snapshot_id = str(uuid.uuid4())
        payload_json = json.dumps({"students": [{"student_id": student_id, "total": 100.0}]})
        import hashlib

        conn.execute(tables["gradebook_snapshots"].insert().values(
            id=snapshot_id, gradebook_id=gradebook_id, revision=1, kind="published",
            payload=payload_json, payload_hash=hashlib.sha256(payload_json.encode()).hexdigest(),
            source_snapshot_id=None, reason="历史快照", actor_id=teacher_id,
        ))
        conn.execute(tables["gradebooks"].update().where(tables["gradebooks"].c.id == gradebook_id)
                     .values(published_snapshot_id=snapshot_id))
        checks = {
            "users": "SELECT COUNT(*) FROM users",
            "teaching_class_members": "SELECT COUNT(*) FROM teaching_class_students",
            "offerings": "SELECT COUNT(*) FROM course_offerings",
            "enrollments": "SELECT COUNT(*) FROM offering_enrollments",
            "submissions": "SELECT COUNT(*) FROM submissions",
            "gradebook_snapshots": "SELECT COUNT(*) FROM gradebook_snapshots",
        }
        for name, sql in checks.items():
            counts[name] = int(conn.execute(text(sql)).scalar() or 0)
    engine.dispose()
    return counts


def _table_counts(db_url: str, queries: dict[str, str]) -> dict[str, int]:
    engine, _Base, _inspect, text, _non_orm = _import_app(db_url)
    try:
        with engine.connect() as conn:
            return {name: int(conn.execute(text(sql)).scalar() or 0) for name, sql in queries.items()}
    finally:
        engine.dispose()


def verify_sqlite_target(target: Path) -> dict:
    """Fresh + interrupted + historical upgrade on one temporary SQLite target."""
    db_url = f"sqlite:///{target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    report: dict = {"target_kind": "sqlite", "fresh": {}, "interrupted": {}, "historical": {}}

    fresh = run_bootstrap(db_url)
    report["fresh"]["bootstrap"] = fresh
    report["fresh"]["schema"] = schema_report(db_url)
    rerun = run_bootstrap(db_url)
    report["fresh"]["idempotent_rerun"] = rerun

    # interrupted after migration A: bootstrap must resume (seed + remaining migrations)
    interrupted_path = target.with_name(target.stem + "-interrupted.db")
    if interrupted_path.exists():
        interrupted_path.unlink()
    interrupted_url = f"sqlite:///{interrupted_path}"
    step_a = run_alembic(interrupted_url, REVISION_A)
    resumed = run_bootstrap(interrupted_url)
    report["interrupted"] = {
        "step_a": step_a, "resume": resumed, "schema": schema_report(interrupted_url),
    }
    try:
        interrupted_path.unlink()
    except OSError:
        pass

    # historical copy: schema at previous head with representative rows, then upgrade
    historical_path = target.with_name(target.stem + "-historical.db")
    if historical_path.exists():
        historical_path.unlink()
    historical_url = f"sqlite:///{historical_path}"
    steps = []
    steps.append(run_alembic(historical_url, REVISION_A))
    steps.append(run_seed(historical_url))
    steps.append(run_alembic(historical_url, HISTORICAL_REVISION))
    before_counts = {}
    if all(step["returncode"] == 0 for step in steps):
        before_counts = _insert_historical_rows(historical_url)
        upgrade = run_bootstrap(historical_url)
    else:
        upgrade = {"returncode": 1, "stdout_tail": "", "stderr_tail": "historical setup failed"}
    checks = {
        "users": "SELECT COUNT(*) FROM users",
        "teaching_class_members": "SELECT COUNT(*) FROM teaching_class_students",
        "offerings": "SELECT COUNT(*) FROM course_offerings",
        "enrollments": "SELECT COUNT(*) FROM offering_enrollments",
        "submissions": "SELECT COUNT(*) FROM submissions",
        "gradebook_snapshots": "SELECT COUNT(*) FROM gradebook_snapshots",
    }
    after_counts = _table_counts(historical_url, checks) if upgrade["returncode"] == 0 else {}
    report["historical"] = {
        "setup_steps": steps,
        "upgrade": upgrade,
        "before_counts": before_counts,
        "after_counts": after_counts,
        "counts_preserved": bool(before_counts) and before_counts == after_counts,
        "schema": schema_report(historical_url) if upgrade["returncode"] == 0 else {},
    }
    try:
        historical_path.unlink()
    except OSError:
        pass

    errors = []
    fresh_schema = report["fresh"]["schema"]
    if fresh["returncode"] != 0:
        errors.append("空库 bootstrap 失败")
    if not fresh_schema.get("single_head") or fresh_schema.get("current_revision") != (fresh_schema.get("alembic_heads") or [None])[0]:
        errors.append("Alembic 单头或当前版本不一致")
    if not fresh_schema.get("schema_ok"):
        errors.append("空库迁移后 ORM 模型与数据库结构存在漂移")
    if not fresh_schema.get("basic_available"):
        errors.append("basic 环境版本不可用")
    if rerun["returncode"] != 0:
        errors.append("空库重复 bootstrap 失败")
    if step_a["returncode"] != 0 or resumed["returncode"] != 0 or not report["interrupted"]["schema"].get("schema_ok"):
        errors.append("迁移 A 后中断重入失败")
    if upgrade["returncode"] != 0:
        errors.append("历史副本升级失败")
    if not report["historical"]["counts_preserved"]:
        errors.append("历史副本升级后数据计数不一致")
    hist_schema = report["historical"].get("schema") or {}
    if hist_schema and not hist_schema.get("schema_ok"):
        errors.append("历史副本升级后存在结构漂移")
    if hist_schema and not hist_schema.get("basic_available"):
        errors.append("历史副本升级后 basic 环境不可用")
    report["ok"] = not errors
    report["errors"] = errors
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=None,
                        help="可选 MySQL 可丢弃目标；默认在临时目录运行 SQLite 全流程")
    parser.add_argument("--confirm-disposable", action="store_true")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.database_url and not args.database_url.startswith("sqlite"):
        ok, reason = _is_safe_target(args.database_url, args.confirm_disposable)
        if not ok:
            print(json.dumps({"ok": False, "errors": [reason]}, ensure_ascii=False))
            return 2
        # MySQL target: empty DB only.
        report = {"target_kind": "mysql-disposable"}
        pre_schema = schema_report(args.database_url)
        if pre_schema.get("current_revision") is not None or pre_schema.get("unexpected_tables"):
            report.update({"ok": False, "errors": ["目标数据库非空，拒绝用于初始化验证"]})
        else:
            run = run_bootstrap(args.database_url)
            after = schema_report(args.database_url)
            errors = []
            if run["returncode"] != 0:
                errors.append("空库 bootstrap 失败")
            if not after.get("single_head") or not after.get("schema_ok") or not after.get("basic_available"):
                errors.append("MySQL 初始化后结构/单头/basic 环境检查失败")
            report.update({"bootstrap": run, "schema": after, "ok": not errors, "errors": errors})
    else:
        if args.database_url:
            db_path = Path(args.database_url.replace("sqlite:///", ""))
            report = verify_sqlite_target(db_path)
            if not args.keep:
                try:
                    db_path.unlink()
                except OSError:
                    pass
        else:
            tmp_dir = Path(tempfile.mkdtemp(prefix="dai-db-verify-"))
            try:
                report = verify_sqlite_target(tmp_dir / "fresh.db")
            finally:
                if not args.keep:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
