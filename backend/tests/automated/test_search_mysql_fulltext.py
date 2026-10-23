"""MySQL ngram FULLTEXT proofs for the global search service.

Opt in with DAI_TEST_SEARCH_MYSQL_URL. Only the explicitly reserved empty
schema dai_search_verify is accepted; application databases are never used.
"""
from datetime import date, datetime
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
from types import SimpleNamespace

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import make_url

from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.models import (
    AcademicTerm, Assignment, Course, EnvironmentProfile, EnvironmentVersion, Exam,
    TeachingClass, User,
)
from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.search_service import search_all

pytestmark = pytest.mark.no_auto_env_seed

SCHEMA = 'dai_search_verify'
FULLTEXT_INDEXES = {
    ('courses', 'ft_courses_title'),
    ('users', 'ft_users_real_name'),
    ('assignments', 'ft_assignments_title'),
    ('exams', 'ft_exams_title'),
}


@pytest.fixture()
def mysql_engine():
    raw = os.environ.get('DAI_TEST_SEARCH_MYSQL_URL')
    if not raw:
        pytest.skip('Requires dedicated empty dai_search_verify MySQL schema')
    url = make_url(raw)
    if url.get_backend_name() != 'mysql' or url.database != SCHEMA:
        pytest.fail('Refusing search FULLTEXT tests outside reserved disposable schema')
    engine = create_engine_from_url(raw)
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail('Refusing to modify nonempty search verification schema')
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        with engine.begin() as connection:
            connection.execute(text('UPDATE notebook_templates SET current_version_id = NULL'))
            connection.execute(text('UPDATE environment_profiles SET current_version_id = NULL'))
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def case(mysql_engine):
    factory = sessionmaker_for_engine(mysql_engine)
    with factory() as db:
        teacher = User(username='teacher-zhang', real_name='张老师', role='teacher',
                       status='active', password_hash='non-login-fixture')
        student = User(username='li-ming', real_name='李小明', student_no='S2026001', role='student',
                       status='active', password_hash='non-login-fixture')
        outsider = User(username='wang-wu', real_name='王五', student_no='S2099001', role='student',
                        status='active', password_hash='non-login-fixture')
        db.add_all([teacher, student, outsider])
        db.flush()
        term = AcademicTerm(code='2026F', name='2026 秋', start_date=date(2026, 9, 1),
                            end_date=date(2027, 1, 10), status='active')
        db.add(term)
        db.flush()
        profile = EnvironmentProfile(slug='search-fixture', display_name='Search fixture', status='active')
        db.add(profile)
        db.flush()
        environment = EnvironmentVersion(
            profile_id=profile.id, version_number=1, status='available',
            base_image_ref='registry.invalid/fixture@sha256:' + 'a' * 64,
            image_digest='registry.invalid/fixture@sha256:' + 'a' * 64,
            minimum_memory_mb=512, manifest_sha256='a' * 64,
        )
        db.add(environment)
        db.flush()
        course = Course(title='机器学习导论 Machine Learning', code='ML-101', status='published',
                        teacher_id=teacher.id, academic_term_id=term.id)
        db.add(course)
        db.flush()
        klass = TeachingClass(academic_term_id=term.id, code='ML-1', name='机器学习1班', status='active')
        db.add(klass)
        db.flush()
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id,
                                  teaching_class_id=klass.id, teacher_id=teacher.id, status='active')
        db.add(offering)
        db.flush()
        db.add(OfferingEnrollment(offering_id=offering.id, student_id=student.id, status='active',
                                  active_scope_key=f'{course.id}:{term.id}:{student.id}'))
        assignment = Assignment(course_id=course.id, offering_id=offering.id, title='决策树实验',
                                status='published', published_at=datetime(2026, 10, 1),
                                environment_version_id=environment.id)
        exam = Exam(course_id=course.id, offering_id=offering.id, title='期中机器学习考试',
                    status='published', start_at=datetime(2026, 10, 20))
        db.add_all([assignment, exam])
        db.commit()
        ids = SimpleNamespace(teacher=teacher.id, student=student.id, course=course.id,
                              assignment=assignment.id, exam=exam.id)
    return ids


def test_ngram_fulltext_returns_chinese_and_english_matches(mysql_engine, case):
    factory = sessionmaker_for_engine(mysql_engine)
    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), '机器学习')
        assert [item.id for item in result.courses] == [case.course]
        assert [item.id for item in result.exams] == [case.exam]

    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), '决策树')
        assert [item.id for item in result.assignments] == [case.assignment]

    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), '李小明')
        assert [item.id for item in result.students] == [case.student]

    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), 'Machine')
        assert [item.id for item in result.courses] == [case.course]


def test_prefix_like_still_finds_codes_usernames_and_student_numbers(mysql_engine, case):
    factory = sessionmaker_for_engine(mysql_engine)
    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), 'ML-1')
        assert [item.id for item in result.courses] == [case.course]
    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), 'li-mi')
        assert [item.id for item in result.students] == [case.student]
    with factory() as db:
        result = search_all(db, db.get(User, case.teacher), 'S2026')
        assert [item.id for item in result.students] == [case.student]


def test_service_emits_match_against_and_prefix_like(mysql_engine, case):
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(mysql_engine, 'before_cursor_execute', capture)
    try:
        with sessionmaker_for_engine(mysql_engine)() as db:
            search_all(db, db.get(User, case.teacher), '机器学习')
    finally:
        event.remove(mysql_engine, 'before_cursor_execute', capture)
    matches = [sql for sql in statements if 'MATCH' in sql and 'AGAINST' in sql]
    assert len(matches) >= 3
    course_sql = [sql for sql in statements if sql.startswith('SELECT courses.id, courses.code,')]
    assert course_sql
    assert all('MATCH' in sql and 'LIKE' in sql for sql in course_sql), '\n'.join(course_sql)


@pytest.mark.parametrize(('table', 'column', 'index', 'query'), [
    ('courses', 'title', 'ft_courses_title', '机器学习'),
    ('users', 'real_name', 'ft_users_real_name', '李小明'),
    ('assignments', 'title', 'ft_assignments_title', '决策树'),
    ('exams', 'title', 'ft_exams_title', '期中'),
])
def test_explain_uses_fulltext_indexes(mysql_engine, table, column, index, query):
    with mysql_engine.connect() as connection:
        row = connection.execute(
            text(f'EXPLAIN SELECT id FROM {table} WHERE MATCH({column}) AGAINST (:q)'),
            {'q': query},
        ).mappings().one()
    assert row['type'] == 'fulltext'
    assert row['key'] == index


def _fulltext_indexes(engine):
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT table_name, index_name FROM information_schema.statistics"
            " WHERE table_schema = DATABASE() AND index_type = 'FULLTEXT'"
        )).all()
    return {(row[0], row[1]) for row in rows}


def test_migration_upgrade_downgrade_upgrade_is_idempotent(mysql_engine):
    path = Path(__file__).resolve().parents[2] / 'alembic' / 'versions' / '20261023_0004_search_fulltext.py'
    spec = spec_from_file_location('search_fulltext_migration', path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert _fulltext_indexes(mysql_engine) == FULLTEXT_INDEXES
    with mysql_engine.begin() as connection:
        for table, name in FULLTEXT_INDEXES:
            connection.execute(text(f'ALTER TABLE `{table}` DROP INDEX `{name}`'))
    assert _fulltext_indexes(mysql_engine) == set()

    steps = (
        (migration.upgrade, FULLTEXT_INDEXES),
        (migration.downgrade, set()),
        (migration.upgrade, FULLTEXT_INDEXES),
        (migration.upgrade, FULLTEXT_INDEXES),
    )
    for apply, expected in steps:
        with mysql_engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                apply()
        assert _fulltext_indexes(mysql_engine) == expected
