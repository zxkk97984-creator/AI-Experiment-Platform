"""Validate Lab and School migrations against their actual historical phases."""

from shutil import copyfile

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

import app.models  # noqa: F401
from migration_stage_support import (
    assert_head_metadata,
    assert_historical_integer_types,
    historical_schema,
    load_revision,
    migrate_file,
    upgrade_to_current_head,
)

# 20260926_0001 创建的历史 Lab 表。后续迁移新增的 Lab 表（如 20261102_0002 分关学习
# 契约的 lab_stage_* / lab_recoveries）不属于这一历史阶段，因此这里断言固定集合的
# 存在性，而不是与「当前 ORM metadata 的 lab_ 表全集」比较——否则任何新增 Lab 表
# 都会让历史阶段断言失效。
HISTORICAL_LAB_TABLES = frozenset({
    'lab_assessments',
    'lab_records',
    'lab_runs',
    'lab_submissions',
    'lab_grade_revisions',
    'lab_regrade_batches',
    'lab_resource_leases',
    'lab_dataset_versions',
    'lab_artifacts',
    'lab_files',
})


def test_lab_migration_is_additive_and_matches_metadata(tmp_path, monkeypatch):
    path = tmp_path / 'migration.db'
    historical_schema(path, '20260921_0001')
    # Alembic's SQLite batch rebuilds operate with foreign_keys disabled; inspect
    # referential integrity explicitly after rebuilding instead of using latest
    # ORM metadata as a pretend pre-Lab schema.
    engine = create_engine(f'sqlite:///{path}')
    migration = load_revision('20260926_0001')
    teaching = load_revision('20261003_0001')
    with engine.begin() as conn:
        assert_historical_integer_types(conn)
        assert not any(t.startswith('lab_') for t in inspect(conn).get_table_names())
        conn.execute(text("INSERT INTO users (id,username,password_hash,role,real_name,status,session_version,credential_version,must_change_password) VALUES (999,'migration-user','unchanged','student','Migration','active',1,1,0)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        assert conn.execute(text('SELECT password_hash FROM users WHERE id=999')).scalar() == 'unchanged'
        assert HISTORICAL_LAB_TABLES <= set(
            t for t in inspect(conn).get_table_names() if t.startswith('lab_')
        )
        assert 'offering_id' not in {c['name'] for c in inspect(conn).get_columns('lab_regrade_batches')}
        assert 'course_offerings' not in inspect(conn).get_table_names()
        with Operations.context(MigrationContext.configure(conn)):
            teaching.upgrade()
        assert 'offering_id' in {c['name'] for c in inspect(conn).get_columns('lab_regrade_batches')}
    engine.dispose()

    # 历史阶段手动应用完成后，用 Alembic 自身收敛到当前 head：后续新增迁移
    # （认领代次、结果修订号等）自动纳入，不再硬编码某一个 revision 号。
    # Exercise the two historical downgrades on their own schema. Later exam
    # generated columns cannot be copied by these older SQLite batch rebuilds.
    old_path = tmp_path / 'teaching-stage.db'
    copyfile(path, old_path)
    upgrade_to_current_head(path, stamped_at='20261003_0001')

    engine = create_engine(f'sqlite:///{path}')
    with engine.begin() as conn:
        assert_head_metadata(conn)
        assert conn.execute(text('PRAGMA foreign_key_check')).all() == []
        assert conn.execute(text('SELECT password_hash FROM users WHERE id=999')).scalar() == 'unchanged'
        wizard = load_revision('20261214_0001')
        with Operations.context(MigrationContext.configure(conn)):
            wizard.downgrade()
            assert 'lab_wizard_drafts' not in inspect(conn).get_table_names()
            wizard.upgrade()
        assert_head_metadata(conn)
    engine.dispose()

    engine = create_engine(f'sqlite:///{old_path}')
    with engine.begin() as conn:
        monkeypatch.setenv('DAI_ALLOW_TEACHING_DOWNGRADE','1')
        monkeypatch.setenv('DAI_ALLOW_LAB_DOWNGRADE','true')
        monkeypatch.setenv('DAI_ENVIRONMENT','development')
        with Operations.context(MigrationContext.configure(conn)):
            teaching.downgrade()
        assert 'offering_id' not in {c['name'] for c in inspect(conn).get_columns('lab_regrade_batches')}
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        # 旧 Lab 迁移 downgrade 只删除它创建的表；20261102_0002 新增的 Lab 表
        # 由该迁移自己的 downgrade 负责，此处只断言历史表已消失。
        assert not (HISTORICAL_LAB_TABLES & set(inspect(conn).get_table_names()))
        assert conn.execute(text('SELECT username FROM users WHERE id=999')).scalar() == 'migration-user'
    engine.dispose()


def test_lab_run_query_indexes_roundtrip(tmp_path):
    """Exercise real Alembic DDL, not just ORM-created SQLite tables."""
    path = tmp_path / "lab_run_indexes.db"
    previous, target = "20261217_0001", "20261221_0001"
    historical_schema(path, previous)
    engine = create_engine(f"sqlite:///{path}")

    def indexes():
        with engine.connect() as conn:
            inspector = inspect(conn)
            return {
                (table, idx["name"], tuple(idx["column_names"]), bool(idx["unique"]))
                for table in ("lab_runs", "lab_submissions")
                for idx in inspector.get_indexes(table)
            }

    added = {
        ("lab_runs", "ix_lab_runs_record_id", ("record_id",), False),
        ("lab_runs", "ix_lab_runs_submission_id", ("submission_id",), False),
        ("lab_submissions", "ix_lab_submissions_current_run_id", ("current_run_id",), False),
    }
    try:
        before = indexes()
        assert not before & added
        migrate_file(path, "upgrade", target)
        assert indexes() == before | added
        migrate_file(path, "downgrade", previous)
        assert indexes() == before
        migrate_file(path, "upgrade", target)
        assert indexes() == before | added
    finally:
        engine.dispose()
