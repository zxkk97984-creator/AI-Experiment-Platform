"""评分修订与历史迁移：线性 head、历史基线初始化、时间列与可回滚。"""
from datetime import datetime, timezone
from pathlib import Path

from alembic.script import ScriptDirectory
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from sqlalchemy.orm import Session

from app.models import (
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    NotebookTemplate,
    NotebookTemplateVersion,
    User,
)
from migration_stage_support import (
    BACKEND,
    assert_head_metadata,
    historical_schema,
    load_revision,
    migrate_file,
)

NEW_REVISION = "20261217_0001"
PREV_REVISION = "20261214_0002"


def test_review_revision_migration_chain_and_historical_baseline(tmp_path):
    migration = load_revision(NEW_REVISION)
    assert migration.revision == NEW_REVISION
    assert migration.down_revision == PREV_REVISION

    database_path = tmp_path / "experiment_review_revisions.db"
    historical_schema(database_path, "head")
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with Session(engine) as db:
            teacher = User(
                username="mig_t", password_hash="x", real_name="迁移教师", role="teacher",
            )
            student = User(
                username="mig_s", password_hash="x", real_name="迁移学生", role="student",
            )
            db.add_all([teacher, student])
            db.flush()
            template = NotebookTemplate(
                name="迁移模板", owner_id=teacher.id, draft_cells=[],
                draft_revision=1, draft_environment_version_id=1,
            )
            db.add(template)
            db.flush()
            version = NotebookTemplateVersion(
                template_id=template.id, version_number=1, sha256="a" * 64,
                cells=[], cell_order=[], environment_version_id=1,
                published_by_id=teacher.id,
            )
            db.add(version)
            db.flush()
            template.current_version_id = version.id
            module = ExperimentModule(
                name="迁移实验", owner_id=teacher.id, template_id=template.id,
                status="published",
            )
            db.add(module)
            db.flush()
            record = ExperimentRecord(
                module_id=module.id, template_version_id=version.id,
                student_id=student.id, environment_version_id=1,
                scope_key="legacy", status="submitted",
            )
            db.add(record)
            db.flush()
            reviewed_at = datetime(2026, 6, 1, 8, 0, tzinfo=timezone.utc)
            submissions = [
                ExperimentSubmission(record_id=record.id, attempt_number=1, cells_snapshot={}),
                ExperimentSubmission(
                    record_id=record.id, attempt_number=2, cells_snapshot={},
                    score=0, reviewed_at=reviewed_at, reviewed_by_id=teacher.id,
                ),
                ExperimentSubmission(
                    record_id=record.id, attempt_number=3, cells_snapshot={},
                    score=88.3, feedback="历史非半步成绩", reviewed_at=reviewed_at,
                    reviewed_by_id=teacher.id,
                ),
                ExperimentSubmission(
                    record_id=record.id, attempt_number=4, cells_snapshot={},
                    feedback="历史仅反馈",
                ),
            ]
            db.add_all(submissions)
            db.commit()
    finally:
        engine.dispose()

    # 回滚到上一 revision：新表/新列消失，提交数据原样保留。
    migrate_file(database_path, "downgrade", PREV_REVISION)
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            tables = set(sa.inspect(connection).get_table_names())
            assert "experiment_review_histories" not in tables
            columns = {
                c["name"] for c in sa.inspect(connection).get_columns("experiment_submissions")
            }
            assert "review_revision" not in columns
            assert connection.execute(
                sa.text("SELECT COUNT(*) FROM experiment_submissions")
            ).scalar() == 4
    finally:
        engine.dispose()

    # 重新升级：未评分历史=1；已有评分（含 0 分与非半步历史分）或已有反馈=2。
    migrate_file(database_path, "upgrade", NEW_REVISION)
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            tables = set(sa.inspect(connection).get_table_names())
            assert "experiment_review_histories" in tables
            columns = {
                c["name"] for c in sa.inspect(connection).get_columns("experiment_submissions")
            }
            assert "review_revision" in columns
            rows = connection.execute(sa.text(
                "SELECT attempt_number, score, review_revision "
                "FROM experiment_submissions ORDER BY attempt_number"
            )).all()
            assert rows == [
                (1, None, 1),
                (2, 0.0, 2),
                (3, 88.3, 2),
                (4, None, 2),
            ]
            history_columns = {
                c["name"] for c in sa.inspect(connection).get_columns("experiment_review_histories")
            }
            assert {
                "submission_id", "revision", "action", "score_before", "score_after",
                "feedback_before", "feedback_after", "reason", "actor_id", "actor_role",
                "reviewed_by_id", "reviewed_at", "operation_id",
            } <= history_columns
            assert connection.execute(sa.text("PRAGMA foreign_key_check")).all() == []
            assert connection.execute(sa.text("PRAGMA index_list('experiment_review_histories')")).all()
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar()
            scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
            assert version == scripts.get_current_head()
            assert NEW_REVISION in {r.revision for r in scripts.walk_revisions()}
    finally:
        engine.dispose()

    # 业务迁移的精确 revision 与部署时的当前 head 是两个不同的断言。
    # 到达独立的最新阶段后才比较 ORM 元数据；后续迁移也必须保留回填结果。
    migrate_file(database_path, "upgrade", "head")
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.connect() as connection:
            current_head = ScriptDirectory(str(BACKEND / "alembic")).get_current_head()
            assert current_head is not None
            assert connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalars().all() == [current_head]
            assert_head_metadata(connection)
            assert connection.execute(sa.text(
                "SELECT attempt_number, score, review_revision "
                "FROM experiment_submissions ORDER BY attempt_number"
            )).all() == rows
    finally:
        engine.dispose()
