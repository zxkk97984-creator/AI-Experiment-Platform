"""Add MySQL ngram FULLTEXT indexes for global search.

SQLite keeps the LIKE fallback and has no FULLTEXT support, so it receives
plain indexes with the same names.  That mirrors ``Base.metadata.create_all``
(SQLAlchemy drops the MySQL-only prefix on other dialects) and keeps Alembic's
metadata comparison clean.  MySQL index creation is guarded by
information_schema so a partially applied migration can be re-run safely.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261023_0004'
down_revision = '20261019_0003'
branch_labels = None
depends_on = None

_INDEXES = (
    ('ft_courses_title', 'courses', 'title'),
    ('ft_users_real_name', 'users', 'real_name'),
    ('ft_assignments_title', 'assignments', 'title'),
    ('ft_exams_title', 'exams', 'title'),
)


def _fulltext_index_exists(connection, table, name):
    return connection.execute(
        sa.text(
            "SELECT 1 FROM information_schema.statistics"
            " WHERE table_schema = DATABASE() AND table_name = :table"
            " AND index_name = :name AND index_type = 'FULLTEXT'"
        ),
        {'table': table, 'name': name},
    ).first() is not None


def _index_exists(connection, table, name):
    return any(index['name'] == name for index in sa.inspect(connection).get_indexes(table))


def upgrade():
    connection = op.get_bind()
    dialect = connection.dialect.name
    if dialect == 'mysql':
        for name, table, column in _INDEXES:
            if _fulltext_index_exists(connection, table, name):
                continue
            op.execute(
                f'ALTER TABLE `{table}` ADD FULLTEXT INDEX `{name}` (`{column}`) WITH PARSER ngram'
            )
    elif dialect == 'sqlite':
        for name, table, column in _INDEXES:
            if _index_exists(connection, table, name):
                continue
            op.create_index(name, table, [column])


def downgrade():
    connection = op.get_bind()
    dialect = connection.dialect.name
    if dialect == 'mysql':
        for name, table, column in reversed(_INDEXES):
            if not _fulltext_index_exists(connection, table, name):
                continue
            op.execute(f'ALTER TABLE `{table}` DROP INDEX `{name}`')
    elif dialect == 'sqlite':
        for name, table, column in reversed(_INDEXES):
            if not _index_exists(connection, table, name):
                continue
            op.drop_index(name, table_name=table)
