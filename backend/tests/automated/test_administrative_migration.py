"""Exercise the real migration chain; no inferred administrative assignment."""
import sqlalchemy as sa

from migration_stage_support import historical_schema, migrate_file, assert_head_metadata


def test_upgrade_preserves_existing_users_and_does_not_guess_membership(tmp_path):
    path = tmp_path / 'administrative.db'
    historical_schema(path, '20261014_0002')
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.begin() as db:
        db.execute(sa.text("""INSERT INTO users
            (id, username, real_name, password_hash, role, status, session_version, must_change_password,
             credential_version)
            VALUES (41, 'legacy-student', '原学生', 'unchanged-hash', 'student', 'active', 3, 0, 2)"""))
        before = dict(db.execute(sa.text('SELECT * FROM users WHERE id=41')).mappings().one())
    engine.dispose()
    migrate_file(path, 'upgrade', 'head')
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.connect() as db:
        assert dict(db.execute(sa.text('SELECT * FROM users WHERE id=41')).mappings().one()) == before
        for table in ['majors', 'administrative_classes', 'administrative_class_memberships']:
            assert db.scalar(sa.text(f'SELECT COUNT(*) FROM {table}')) == 0
        assert_head_metadata(db)
    engine.dispose()


def _legacy_offering_database(path):
    from datetime import date
    from test_teaching_migration import _insert
    historical_schema(path, '20261019_0001')
    engine = sa.create_engine(f'sqlite:///{path}')
    metadata = sa.MetaData()
    with engine.begin() as db:
        metadata.reflect(db)
        t = metadata.tables
        for ident, role in [(1, 'teacher'), (2, 'student'), (3, 'admin')]:
            _insert(db, t['users'], id=ident, username=f'migrate-{role}', real_name=role,
                    role=role, status='active', password_hash='keep-hash')
        _insert(db, t['academic_terms'], id=11, code='TERM', name='学期', status='active',
                start_date=date(2026, 9, 1), end_date=date(2027, 1, 1))
        _insert(db, t['teaching_classes'], id=12, academic_term_id=11, code='OLD', name='已归档旧班', status='archived')
        _insert(db, t['courses'], id=13, teacher_id=1, title='共享课程', status='published')
        _insert(db, t['course_offerings'], id=14, course_id=13, academic_term_id=11, teaching_class_id=12,
                teacher_id=1, status='active', leaderboard_named=False)
        _insert(db, t['offering_enrollments'], id=15, offering_id=14, student_id=2,
                status='active', origin='class', active_scope_key='13:11:2')
        _insert(db, t['gradebooks'], id=16, offering_id=14, revision=2)
        _insert(db, t['gradebook_snapshots'], id='preserved-publication', gradebook_id=16,
                revision=2, kind='published', payload={'rows': [{'student_id': 2, 'total': 91}]},
                payload_hash='preserve-snapshot-hash', actor_id=1, reason='原成绩发布')
    engine.dispose()


def test_independent_offering_migration_preserves_ids_snapshot_and_readonly(tmp_path):
    path = tmp_path / 'legacy-offering.db'
    _legacy_offering_database(path)
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.connect() as db:
        before = dict(db.execute(sa.text('SELECT * FROM gradebook_snapshots')).mappings().one())
    engine.dispose()
    migrate_file(path, 'upgrade', 'head')
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.connect() as db:
        assert dict(db.execute(sa.text('SELECT * FROM gradebook_snapshots')).mappings().one()) == before
        row = db.execute(sa.text('SELECT * FROM course_offerings WHERE id=14')).mappings().one()
        assert row['code'] == 'LEGACY-14' and row['name'] == '已归档旧班'
        assert row['status'] == 'archived' and row['teaching_class_id'] == 12
        member = db.execute(sa.text('SELECT * FROM offering_enrollments WHERE id=15')).mappings().one()
        assert member['student_id'] == 2 and member['offering_id'] == 14
        assert member['active_scope_key'] is None
        assert db.scalar(sa.text('SELECT COUNT(*) FROM administrative_class_memberships')) == 0
        assert_head_metadata(db)
    engine.dispose()


def test_independent_offering_migration_blocks_running_legacy_import(tmp_path):
    import pytest
    from test_teaching_migration import _insert
    path = tmp_path / 'pending-import.db'
    _legacy_offering_database(path)
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.begin() as db:
        table = sa.Table('admin_batches', sa.MetaData(), autoload_with=db)
        _insert(db, table, id='old-running-batch', actor_id=3, kind='class_students', status='applying',
                scope={}, summary={}, preview_digest='original-digest', policy_version=1)
    engine.dispose()
    with pytest.raises(AssertionError, match='Finish confirmed legacy roster batches'):
        migrate_file(path, 'upgrade', 'head')
    engine = sa.create_engine(f'sqlite:///{path}')
    with engine.connect() as db:
        assert db.scalar(sa.text("SELECT status FROM admin_batches WHERE id='old-running-batch'")) == 'applying'
        assert 'code' not in [c['name'] for c in sa.inspect(db).get_columns('course_offerings')]
        assert db.scalar(sa.text('SELECT COUNT(*) FROM gradebook_snapshots')) == 1
    engine.dispose()
