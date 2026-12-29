#!/usr/bin/env python3
"""Prepare repeatable capacity scenarios on a disposable database (plan 05.1).

Creates dedicated accounts, a published course/offering, teaching classes,
a notebook template with a fixed dataset/cell and one experiment record per
student.  The identity manifest (with credentials) is written separately with
owner-only permissions; the report contains only the run id and sanitized
metadata.  Preflight fails the run when any account, offering, environment or
record ownership does not match.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _safe_target(database_url: str, confirm: bool) -> tuple[bool, str]:
    if not confirm:
        return False, "必须显式传入 --allow-disposable-database"
    if os.environ.get("DAI_ENVIRONMENT", "development") not in ("development", "test"):
        return False, "容量场景只允许 development/test 环境"
    lowered = database_url.lower()
    if not any(marker in lowered for marker in ("disposable", "capacity", "school", "_test", "test_", "tmp", "temp")):
        return False, "目标数据库名必须包含 disposable/capacity/school/test/tmp 标记"
    return True, ""


def _password_hash(password: str) -> str:
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from app.security import hash_password

    return hash_password(password)


def _model_imports():
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from app.database import create_engine_from_url, sessionmaker_for_engine
    from app.models import (
        AcademicTerm, Assignment, Course, CourseOffering, CourseTeachingClass,
        ExperimentModule, ExperimentRecord, JudgeQuestion, NotebookTemplate,
        NotebookTemplateVersion, OfferingEnrollment, OfferingExperiment,
        TeachingClass, TeachingClassStudent, User, EnvironmentProfile, EnvironmentVersion,
    )
    return {
        "create_engine_from_url": create_engine_from_url,
        "sessionmaker_for_engine": sessionmaker_for_engine,
        "AcademicTerm": AcademicTerm, "Assignment": Assignment, "Course": Course,
        "CourseOffering": CourseOffering, "CourseTeachingClass": CourseTeachingClass,
        "ExperimentModule": ExperimentModule, "ExperimentRecord": ExperimentRecord,
        "JudgeQuestion": JudgeQuestion, "NotebookTemplate": NotebookTemplate,
        "NotebookTemplateVersion": NotebookTemplateVersion,
        "OfferingEnrollment": OfferingEnrollment, "OfferingExperiment": OfferingExperiment,
        "TeachingClass": TeachingClass, "TeachingClassStudent": TeachingClassStudent,
        "User": User, "EnvironmentProfile": EnvironmentProfile,
        "EnvironmentVersion": EnvironmentVersion,
    }


def _class_size(scenario: str) -> int:
    return {"single": 40, "multi": 20, "concentrated": 20}.get(scenario, 20)


def prepare_scenario(database_url: str, *, students: int, scenario: str, seed: int,
                     run_id: str, base_url: str, password: str | None = None) -> tuple[dict, dict, list[str]]:
    m = _model_imports()
    engine = m["create_engine_from_url"](database_url)
    Session = m["sessionmaker_for_engine"](engine)
    password = password or f"Cap-{secrets.token_urlsafe(12)}"
    password_hash = _password_hash(password)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    manifest_students = []
    errors: list[str] = []
    course_id = offering_ids = None
    try:
        with Session() as db:
            basic = db.query(m["EnvironmentVersion"]).join(
                m["EnvironmentProfile"],
                m["EnvironmentVersion"].profile_id == m["EnvironmentProfile"].id,
            ).filter(
                m["EnvironmentProfile"].slug == "basic",
                m["EnvironmentVersion"].status == "available",
            ).order_by(m["EnvironmentVersion"].version_number.desc()).first()
            if basic is None:
                raise RuntimeError("缺少可用的 basic 环境版本，无法准备容量场景")
            teacher = db.query(m["User"]).filter_by(username=f"cap_teacher_{run_id}").first()
            if teacher is None:
                teacher = m["User"](
                    username=f"cap_teacher_{run_id}", real_name=f"容量教师 {run_id}",
                    role="teacher", status="active", password_hash=password_hash,
                    must_change_password=False, session_version=1, credential_version=1,
                )
                db.add(teacher)
                db.flush()
            term = m["AcademicTerm"](
                code=f"cap-{run_id}", name=f"容量测试学期 {run_id}",
                start_date=date.today() - timedelta(days=1), end_date=date.today() + timedelta(days=120),
                status="active",
            )
            db.add(term)
            db.flush()
            course = m["Course"](
                title=f"容量课程 {scenario} {run_id}", description="容量验证专用",
                status="published", visibility="public", default_score=100.0,
                teacher_id=teacher.id, academic_term_id=term.id,
            )
            db.add(course)
            db.flush()
            size = _class_size(scenario)
            class_count = max(1, (students + size - 1) // size)
            classes = []
            for index in range(class_count):
                klass = m["TeachingClass"](
                    academic_term_id=term.id, code=f"cap-{run_id}-{index+1}",
                    name=f"容量教学班 {index+1}", status="active",
                )
                db.add(klass)
                db.flush()
                classes.append(klass)
                db.add(m["CourseTeachingClass"](course_id=course.id, teaching_class_id=klass.id))
            offering = m["CourseOffering"](
                course_id=course.id, academic_term_id=term.id, teaching_class_id=classes[0].id,
                code=f"CAP-{run_id}", name=f"容量授课 {scenario}", teacher_id=teacher.id,
                status="active",
            )
            db.add(offering)
            db.flush()
            # Notebook template + version + module published to the offering
            cells = [{
                "id": "c1", "type": "code", "source": 'print("capacity-ok")',
                "order": 0, "student_editable": True, "source_hidden": False,
            }]
            template = m["NotebookTemplate"](
                name=f"容量模板 {run_id}", description="capacity", status="published",
                owner_id=teacher.id, draft_cells=cells, draft_revision=1,
            )
            db.add(template)
            db.flush()
            version = m["NotebookTemplateVersion"](
                template_id=template.id, version_number=1,
                sha256=hashlib.sha256(json.dumps(cells, sort_keys=True).encode()).hexdigest(),
                cells=cells, cell_order=["c1"], published_by_id=teacher.id,
                environment_version_id=basic.id, import_policy_mode="unrestricted",
                allowed_imports=[], cell_timeout_seconds=120, kernel_idle_seconds=900,
            )
            db.add(version)
            db.flush()
            template.current_version_id = version.id
            module = m["ExperimentModule"](
                name=f"容量实验 {run_id}", description="capacity", template_id=template.id,
                owner_id=teacher.id, status="published",
            )
            db.add(module)
            db.flush()
            db.add(m["OfferingExperiment"](
                offering_id=offering.id, entry_kind="module", entry_id=module.id,
                template_version_id=version.id, status="published",
            ))
            # Deterministic assignment task for formal submit load
            assignment = m["Assignment"](
                course_id=course.id, offering_id=offering.id,
                title=f"容量作业 {run_id}", description="capacity",
                status="published", created_by_id=teacher.id,
                environment_version_id=basic.id, import_policy_mode="unrestricted",
                allowed_imports=[], audience_mode="course", published_at=now,
            )
            db.add(assignment)
            db.flush()
            question = m["JudgeQuestion"](
                assignment_id=assignment.id, title="容量题目", description="",
                function_name="solve", public_cases=[], hidden_tests="assert True",
                time_limit_ms=10000, memory_limit_mb=256, grading_mode="legacy",
                teacher_constraints={}, test_groups=[], score_cap_rules=[],
                import_policy_mode="unrestricted", allowed_imports=[],
            )
            db.add(question)
            # Accounts and records
            for index in range(students):
                username = f"cap_{run_id}_{index+1:04d}"
                user = m["User"](
                    username=username, real_name=f"容量学生 {index+1}",
                    role="student", status="active", password_hash=password_hash,
                    must_change_password=False, session_version=1, credential_version=1,
                )
                db.add(user)
                db.flush()
                klass = classes[index % len(classes)]
                db.add(m["TeachingClassStudent"](
                    teaching_class_id=klass.id, student_id=user.id, status="active",
                ))
                db.add(m["OfferingEnrollment"](
                    offering_id=offering.id, student_id=user.id, status="active",
                    origin="class", active_scope_key=f"{course.id}:{term.id}:{user.id}",
                ))
                record = m["ExperimentRecord"](
                    module_id=module.id, offering_id=offering.id,
                    scope_key=f"offering:{offering.id}", template_version_id=version.id,
                    student_id=user.id, status="started", started_at=now,
                    cells_sources={"c1": 'print("capacity-ok")'},
                    environment_version_id=basic.id,
                )
                db.add(record)
                db.flush()
                manifest_students.append({
                    "username": username, "password": password,
                    "course_id": course.id, "offering_id": offering.id,
                    "record_id": record.id, "cell_id": "c1",
                })
            db.commit()
            course_id = int(course.id)
            offering_ids = [int(offering.id)]
            errors = validate_manifest_against_db(db, manifest_students, expected_offering_ids=offering_ids)
    finally:
        engine.dispose()
    manifest = {
        "base_url": base_url.rstrip("/"),
        "allowed_offering_ids": offering_ids or [],
        "students": manifest_students,
    }
    report = {
        "run_id": run_id,
        "scenario": scenario,
        "student_count": students,
        "class_count": max(1, (students + _class_size(scenario) - 1) // _class_size(scenario)),
        "course_id": course_id,
        "offering_ids": offering_ids,
        "record_count": len(manifest_students),
        "task_set": {"notebook_module": True, "assignment": True, "cell_id": "c1"},
        "random_seed": seed,
        "dataset_digest": hashlib.sha256(b"capacity-ok").hexdigest(),
        "image_refs": {k: os.environ.get(k, "") for k in ("DAI_JUDGE_IMAGE", "DAI_KERNEL_IMAGE", "DAI_BACKEND_IMAGE")},
        "environment_version_id": None,
        "resource_budget": {
            k: os.environ.get(k) for k in (
                "DAI_LAB_TOTAL_CPUS", "DAI_LAB_TOTAL_MEMORY_MB", "DAI_LAB_MAX_KERNELS",
                "DAI_LAB_TRAINING_CONCURRENCY", "DAI_LAB_INTERACTIVE_RESERVED_MEMORY_MB",
            ) if os.environ.get(k) is not None
        },
        "machine_class": {
            "platform": platform.system(), "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
        "preflight_errors": errors,
        "ok": not errors,
    }
    return manifest, report, errors


def validate_manifest_against_db(db, students: list[dict], *, expected_offering_ids: list[int]) -> list[str]:
    m = _model_imports()
    errors: list[str] = []
    if not students:
        return ["场景缺少学生账号"]
    for row in students:
        username = row.get("username")
        user = db.query(m["User"]).filter_by(username=username).first()
        if user is None or user.role != "student" or user.status != "active" or user.must_change_password:
            errors.append(f"账号不可用: {username}")
            continue
        if user.temporary_password_expires_at is not None and user.temporary_password_expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
            errors.append(f"临时密码已过期: {username}")
            continue
        offering = db.get(m["CourseOffering"], row.get("offering_id"))
        if offering is None or offering.status != "active" or int(offering.id) not in expected_offering_ids:
            errors.append(f"授课范围不符: {username}")
            continue
        enroll = db.query(m["OfferingEnrollment"]).filter_by(
            offering_id=offering.id, student_id=user.id, status="active").first()
        if enroll is None:
            errors.append(f"缺少有效选课: {username}")
            continue
        record = db.get(m["ExperimentRecord"], row.get("record_id"))
        if (record is None or record.student_id != user.id or record.offering_id != offering.id
                or record.template_version_id is None):
            errors.append(f"实验记录归属不符: {username}")
            continue
        version = db.get(m["NotebookTemplateVersion"], record.template_version_id)
        env = db.get(m["EnvironmentVersion"], version.environment_version_id) if version else None
        if env is None or env.status != "available" or not env.image_digest:
            errors.append(f"环境版本不可用: {username}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DAI_DATABASE_URL", ""))
    parser.add_argument("--students", type=int, default=40)
    parser.add_argument("--scenario", choices=["single", "multi", "concentrated"], default="single")
    parser.add_argument("--seed", type=int, default=20261229)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--out", type=Path, required=True, help="私有身份清单（含凭据，权限 0600）")
    parser.add_argument("--report", type=Path, default=None, help="脱敏报告（不含凭据）")
    parser.add_argument("--allow-disposable-database", action="store_true")
    parser.add_argument("--validate-only", type=Path, default=None, help="只对现有清单执行预检")
    args = parser.parse_args(argv)
    run_id = args.run_id or f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
    if args.validate_only:
        safe, reason = _safe_target(args.database_url, args.allow_disposable_database)
        if not safe:
            print(json.dumps({"ok": False, "errors": [reason]}, ensure_ascii=False))
            return 2
        manifest = json.loads(args.validate_only.read_text(encoding="utf-8"))
        m = _model_imports()
        engine = m["create_engine_from_url"](args.database_url)
        Session = m["sessionmaker_for_engine"](engine)
        try:
            with Session() as db:
                errors = validate_manifest_against_db(
                    db, manifest.get("students") or [],
                    expected_offering_ids=manifest.get("allowed_offering_ids") or [],
                )
        finally:
            engine.dispose()
        print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=False, indent=2))
        return 0 if not errors else 1
    safe, reason = _safe_target(args.database_url, args.allow_disposable_database)
    if not safe:
        print(json.dumps({"ok": False, "errors": [reason]}, ensure_ascii=False))
        return 2
    try:
        manifest, report, errors = prepare_scenario(
            args.database_url, students=args.students, scenario=args.scenario,
            seed=args.seed, run_id=run_id, base_url=args.base_url,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}, ensure_ascii=False))
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(args.out, 0o600)
    except OSError:
        pass
    report_path = args.report or args.out.with_name(args.out.stem + "-report.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "run_id": run_id, "students": len(manifest["students"]),
                      "report": str(report_path), "errors": errors}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
