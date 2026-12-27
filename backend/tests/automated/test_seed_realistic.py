"""仿真数据生成器（seed-realistic）隔离测试。

使用 conftest 的临时 SQLite 库与预置 basic 环境版本，不连接真实 MySQL、Redis、
外部 AI 或判题 Worker。覆盖：dry-run 不写入、small 生成与校验、幂等重跑、
不同参数冲突、清理保护（外部引用阻断）与只清理本工具数据。
"""
from __future__ import annotations

import tempfile

import pytest
from sqlalchemy import select, text

from app.database import create_engine_from_url, sessionmaker_for_engine
from app.models import Announcement, Major, User


@pytest.fixture
def db_session_factory(sqlite_db_path, tmp_path, monkeypatch):
    """仿真数据生成和重置只允许使用本测试的临时库，不能继承 CI 的共享 MySQL 连接。"""
    # 文件目录也要独立，避免并行测试按相同种子生成相同的批次目录。
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    engine = create_engine_from_url(f"sqlite:///{sqlite_db_path.as_posix()}")
    try:
        assert engine.dialect.name == "sqlite"
        assert sqlite_db_path.samefile(engine.url.database)
        yield sessionmaker_for_engine(engine)
    finally:
        engine.dispose()


def _run(db_session_factory, **kwargs):
    from app.seed_realistic import run_realistic_seed
    with db_session_factory() as db:
        return run_realistic_seed(db, **kwargs)


def _count(db_session_factory, model):
    from sqlalchemy import func
    with db_session_factory() as db:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)


def test_realistic_dry_run_writes_nothing(db_session_factory, sqlite_db_path):
    preview = _run(
        db_session_factory, scale="small", seed=20261223,
        reference_date="2026-12-23", dry_run=True,
    )
    assert preview["dry_run"] is True
    assert preview["safety"]["database"] == sqlite_db_path.name
    assert preview["plan"]["planned"]["students"] == 100
    assert preview["plan"]["planned"]["offerings"] >= 10
    with db_session_factory() as db:
        # 登记表/业务数据均未写入
        tables = set(db.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars().all())
        assert "users" in tables
        assert db.scalar(text("SELECT COUNT(*) FROM users")) == 0
        assert "realistic_seed_batches" not in tables


def test_realistic_small_generate_verify_idempotent_and_reset(db_session_factory, tmp_path):
    from app.seed_realistic import RealisticSeedError, reset_realistic_data, verify_existing
    from app.seed_realistic.registry import MARKS_TABLE

    first = _run(
        db_session_factory, scale="small", seed=20261223,
        reference_date="2026-12-23", force_fixture=True,
    )
    assert first["batch_id"]
    assert first["counts"]["users"] >= 100
    assert first["counts"]["course_offerings"] >= 10
    assert first["checks_passed"] == first["checks_total"] and not first["failures"]
    assert first["counts"]["submissions"] > 1000
    assert first["counts"]["practice_submissions"] > 1000
    assert first["counts"]["exam_submissions"] > 100
    assert first["counts"]["experiment_records"] > 100
    assert first["counts"]["gradebook_snapshots"] >= 1
    assert first["counts"]["grade_appeals"] >= 4
    assert first["counts"]["announcements"] >= 10
    assert first["counts"]["announcement_reads"] > 100
    assert first["counts"]["notifications"] > 100
    assert first["counts"]["audit_events"] > 10
    assert first["counts"]["admin_batches"] >= 3
    # 课程资料：真实文件、元数据与 marks 一致（small 24 项）
    assert first["counts"]["course_materials"] == 24
    assert first["counts"]["storage_objects"] == 24
    assert first["stats"]["materials"]["files"] == 24
    from pathlib import Path
    material_root = Path(first["material_root"])
    assert material_root.is_relative_to(tmp_path)
    assert material_root.is_dir()
    material_files = [p for p in material_root.rglob("*") if p.is_file()]
    assert len(material_files) == 24
    assert {p.suffix for p in material_files} == {".md", ".csv", ".py"}
    # 所有拥有的表与 marks 行数一致
    with db_session_factory() as db:
        marks = int(db.execute(text(f"SELECT COUNT(*) FROM {MARKS_TABLE}")).scalar() or 0)
        assert marks > 1000
        from app.models import Chapter, Course, Lesson, NotebookTemplate, NotebookTemplateVersion
        from app.services.studio_service import _draft_missing_packages
        lessons = db.execute(
            select(Lesson, Course, NotebookTemplate, NotebookTemplateVersion)
            .join(Chapter, Chapter.id == Lesson.chapter_id)
            .join(Course, Course.id == Chapter.course_id)
            .join(NotebookTemplate, NotebookTemplate.id == Lesson.template_id)
            .join(NotebookTemplateVersion, NotebookTemplateVersion.id == NotebookTemplate.current_version_id)
            .where(Lesson.content_type == "notebook")
        ).all()
        assert lessons and len({row[0].template_id for row in lessons}) == len(lessons)
        for lesson, course, template, version in lessons:
            assert template.owner_id == course.teacher_id
            assert template.draft_cells == version.cells
            assert template.draft_environment_version_id == version.environment_version_id
            assert _draft_missing_packages(db, template, template.draft_cells) == []
            if "缺失值" in lesson.title:
                assert "缺失值" in version.cells[0]["source"]
                assert "sklearn" not in str(version.cells)
        from app.models import ExperimentRecord
        cell_outputs = [cell for outputs in db.scalars(select(ExperimentRecord.cells_outputs))
                        for cell in outputs.values()]
        assert cell_outputs and all(isinstance(cell, dict) and isinstance(cell["outputs"], list)
                                    for cell in cell_outputs)
        # 关键数据特征：并非所有学生分数相同，存在未提交/缺交/多选题型等
        counts = db.execute(text("SELECT COUNT(DISTINCT score) FROM submissions WHERE score IS NOT NULL")).scalar()
        assert counts and counts > 5
        # 零学习记录账号：仅账号/行政班归属，不因选课或通知同步产生额外学习/通知行
        zero = db.scalar(select(User).where(User.username == "demo_zero_qi"))
        if zero is not None:  # small 档若未包含该重点人物则跳过；standard/large 必定覆盖
            for table, column in (
                ("offering_enrollments", "student_id"), ("lesson_progress", "student_id"),
                ("submissions", "student_id"), ("practice_submissions", "student_id"),
                ("announcement_reads", "user_id"), ("notifications", "recipient_id"),
                ("notification_reads", "user_id"),
            ):
                assert int(db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {column}=:u"), {"u": zero.id}).scalar() or 0) == 0, table
        # 通知由正式通知服务预先物化：真实 API 触发同账号同步不应懒插入新行
        from app.services.notification_service import sync_user_notifications
        elite = db.scalar(select(User).where(User.username == "demo_elite_star"))
        assert elite is not None
        before = int(db.execute(text("SELECT COUNT(*) FROM notifications WHERE recipient_id=:u"), {"u": elite.id}).scalar() or 0)
        sync_user_notifications(db, elite, commit=False)
        db.flush()
        after = int(db.execute(text("SELECT COUNT(*) FROM notifications WHERE recipient_id=:u"), {"u": elite.id}).scalar() or 0)
        assert before > 0 and after == before

    # 相同参数重跑：幂等 noop
    second = _run(
        db_session_factory, scale="small", seed=20261223,
        reference_date="2026-12-23", force_fixture=True,
    )
    assert second.get("noop") is True
    assert second["batch_id"] == first["batch_id"]

    # 只读校验（独立调用）
    with db_session_factory() as db:
        report = verify_existing(db)
    assert report["passed"] is True, [c for c in report["checks"] if not c["passed"]]

    # 不同参数且不重置：明确拒绝，不覆盖
    with pytest.raises(RealisticSeedError) as exc:
        _run(db_session_factory, scale="small", seed=999, reference_date="2026-12-23", force_fixture=True)
    assert "已存在 realistic 批次" in str(exc.value)

    # 外部引用保护：往 owned 题目下插入一条未登记的提交所关联的独立新用户不作为引用；
    # 这里创建未登记课程无法引用 owned 用户（外键方向），用未登记 Announcement? 改为直接插入未登记
    # 的 code grade? 最直接：新增一条未登记的用户，再新增一条引用 owned assignment 的 Submission。
    with db_session_factory() as db:
        outsider = User(username="outsider_reset_test", real_name="外部用户", role="student",
                        status="active", password_hash="x")
        db.add(outsider)
        db.flush()
        q = db.execute(text("SELECT id FROM judge_questions LIMIT 1")).scalar()
        db.execute(text(
            "INSERT INTO submissions (question_id, student_id, code, status, grading_status, attempt_count, "
            "result_revision, environment_version_id, import_policy_mode_snapshot, allowed_imports_snapshot, "
            "client_request_id, created_at, updated_at) VALUES (:q, :s, 'x', 'queued', 'pending', 0, 0, "
            "(SELECT id FROM environment_versions LIMIT 1), 'restricted', '[]', 'external-ref-1', "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"), {"q": q, "s": outsider.id})
        db.commit()
    with db_session_factory() as db:
        with pytest.raises(RuntimeError) as blocked:
            reset_realistic_data(db, dry_run=False)
        assert "引用" in str(blocked.value) or "拒绝" in str(blocked.value)
    # 清除外部引用后重置成功，且保留未登记的独立用户/专业
    with db_session_factory() as db:
        ext_user = db.scalar(select(User).where(User.username == "outsider_reset_test"))
        db.execute(text("DELETE FROM submissions WHERE student_id = :s"), {"s": ext_user.id})
        db.add(Major(code="EXTERNAL", name="外部保留专业", status="active"))
        db.commit()
    with db_session_factory() as db:
        result = reset_realistic_data(db, dry_run=False)
    assert result["deleted"] > 1000
    assert result.get("files_removed") == 24
    assert not any(p.is_file() for p in material_root.rglob("*"))
    with db_session_factory() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM users")) == 1  # 仅未登记的外部用户保留
        assert db.scalar(select(User).where(User.username == "outsider_reset_test")) is not None
        assert db.scalar(select(Major).where(Major.code == "EXTERNAL")) is not None
        assert db.scalar(text("SELECT COUNT(*) FROM courses")) == 0
        assert db.scalar(text("SELECT COUNT(*) FROM announcements")) == 0
        assert db.scalar(text(f"SELECT COUNT(*) FROM {MARKS_TABLE}")) == 0


def test_realistic_safety_guard_rejects_production_and_unscoped_db(monkeypatch):
    from types import SimpleNamespace
    from app.seed_realistic.config import SafetyError, assert_safe_target

    monkeypatch.delenv("DAI_SEED_REALISTIC_ALLOW_DB", raising=False)
    monkeypatch.delenv("DAI_SEED_REALISTIC_ALLOW_REMOTE", raising=False)
    with pytest.raises(SafetyError):
        assert_safe_target(SimpleNamespace(
            environment="production",
            database_url="mysql+pymysql://u:p@localhost:3306/dai_realistic_demo",
        ))
    with pytest.raises(SafetyError):
        assert_safe_target(SimpleNamespace(
            environment="development",
            database_url="mysql+pymysql://u:p@localhost:3306/dai_platform",
        ))
    with pytest.raises(SafetyError):
        assert_safe_target(SimpleNamespace(
            environment="development",
            database_url="mysql+pymysql://u:p@remote.example:3306/dai_realistic_demo",
        ))
    ok = assert_safe_target(SimpleNamespace(
        environment="development",
        database_url="mysql+pymysql://u:p@localhost:3306/dai_realistic_demo",
    ))
    assert ok["database"] == "dai_realistic_demo"
    monkeypatch.setenv("DAI_SEED_REALISTIC_ALLOW_DB", "dai_platform")
    allowed = assert_safe_target(SimpleNamespace(
        environment="development",
        database_url="mysql+pymysql://u:p@localhost:3306/dai_platform",
    ))
    assert allowed["database"] == "dai_platform"


@pytest.mark.parametrize("entrypoint", ["direct", "reset_only", "reset_preview"])
def test_reset_checks_target_before_database_access(monkeypatch, entrypoint):
    from types import SimpleNamespace
    from sqlalchemy.engine import make_url
    from app.seed_realistic import reset_realistic_data, run_realistic_seed
    from app.seed_realistic.config import SafetyError

    # No engine or network connection: only the environment and bound URL may be read.
    monkeypatch.setenv("DAI_ENVIRONMENT", "production")
    monkeypatch.setattr("app.seed_realistic.get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr("app.seed_realistic.list_batches", lambda _: pytest.fail("read batches before checking target"))
    db = SimpleNamespace(get_bind=lambda: SimpleNamespace(url=make_url("sqlite:///:memory:")))
    with pytest.raises(SafetyError, match="production"):
        if entrypoint == "direct":
            reset_realistic_data(db)
        else:
            run_realistic_seed(db, reset_only=True, dry_run=entrypoint == "reset_preview")


def test_realistic_profile_and_catalog_ranges():
    from app.seed_realistic.config import SCALE_PROFILES
    from app.seed_realistic.tasks import TASKS
    from app.seed_realistic.content_experiments import QUESTION_BANK
    assert SCALE_PROFILES["small"]["students"] == 100
    assert SCALE_PROFILES["standard"]["students"] == 600
    assert 250 <= len(TASKS) <= 400
    assert all(t["variants"][0]["kind"] == "accepted" for t in TASKS)
    assert len(QUESTION_BANK) >= 30
