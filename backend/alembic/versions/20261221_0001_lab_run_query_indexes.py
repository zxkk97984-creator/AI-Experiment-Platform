"""补充 lab_runs / lab_submissions 高频关联列索引。

Revision ID: 20261221_0001
Revises: 20261217_0001
Create Date: 2026-12-21

- ``lab_runs.record_id`` -> ``ix_lab_runs_record_id``
- ``lab_runs.submission_id`` -> ``ix_lab_runs_submission_id``
- ``lab_submissions.current_run_id`` -> ``ix_lab_submissions_current_run_id``
"""

from alembic import op
import sqlalchemy as sa


revision = "20261221_0001"
down_revision = "20261217_0001"
branch_labels = None
depends_on = None

_INDEXES = (
    ("lab_runs", "ix_lab_runs_record_id", ["record_id"]),
    ("lab_runs", "ix_lab_runs_submission_id", ["submission_id"]),
    ("lab_submissions", "ix_lab_submissions_current_run_id", ["current_run_id"]),
)


def _legacy_names(table: str, column: str) -> tuple[str, str]:
    # Before this revision InnoDB named these unnamed FK indexes after the column.
    return column, f"ix_{table}_{column}_fk"


def _rename(bind, table: str, old: str, new: str) -> None:
    quote = bind.dialect.identifier_preparer.quote
    # RENAME INDEX changes metadata only and keeps the FK indexed at every instant.
    op.execute(f"ALTER TABLE {quote(table)} RENAME INDEX {quote(old)} TO {quote(new)}")


def _plain_index(index, columns) -> bool:
    return (
        index["column_names"] == columns
        and not index["unique"]
        and not index.get("dialect_options")
    )


def _check_named_indexes(bind) -> None:
    # MySQL commits each DDL individually: a later name conflict must be
    # found before an earlier CREATE, RENAME or DROP has been executed.
    inspector = sa.inspect(bind)
    for table, name, columns in _INDEXES:
        index = next((i for i in inspector.get_indexes(table) if i["name"] == name), None)
        if index is not None and not _plain_index(index, columns):
            raise RuntimeError(
                f"Unexpected definition of {table}.{name}; expected a non-unique "
                f"full index on {', '.join(columns)}. Inspect the existing index before retrying."
            )


def upgrade() -> None:
    bind = op.get_bind()
    _check_named_indexes(bind)
    for table, name, columns in _INDEXES:
        indexes = {i["name"]: i for i in sa.inspect(bind).get_indexes(table)}
        if name in indexes:
            continue
        if bind.dialect.name == "mysql" and table == "lab_runs":
            for old in _legacy_names(table, columns[0]):
                index = indexes.get(old)
                if index and _plain_index(index, columns):
                    _rename(bind, table, old, name)
                    break
            else:
                op.create_index(name, table, columns)
        else:
            op.create_index(name, table, columns)


def downgrade() -> None:
    bind = op.get_bind()
    _check_named_indexes(bind)
    for table, name, columns in reversed(_INDEXES):
        indexes = {i["name"]: i for i in sa.inspect(bind).get_indexes(table)}
        if name not in indexes:
            continue
        if bind.dialect.name == "mysql" and table == "lab_runs":
            # Creating the new index may have removed the old implicit InnoDB index
            # on databases already upgraded by the original revision (MySQL 1553).
            if not any(i["column_names"][:1] == columns for n, i in indexes.items() if n != name):
                for old in _legacy_names(table, columns[0]):
                    if old not in indexes:
                        _rename(bind, table, name, old)
                        break
                else:
                    raise RuntimeError(f"No free legacy FK index name for {table}.{columns[0]}")
                continue
        op.drop_index(name, table_name=table)
