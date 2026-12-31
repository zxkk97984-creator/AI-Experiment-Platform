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
        and not index.get("column_sorting")
        and not index.get("expressions")
        and not index.get("include_columns")
    )


def _sqlite_indexes(bind, table: str) -> dict[str, dict]:
    quote = bind.dialect.identifier_preparer.quote
    entries = {}
    for row in bind.exec_driver_sql(f"PRAGMA index_list({quote(table)})").all():
        name, unique, origin, partial = row[1], bool(row[2]), row[3], bool(row[4])
        xinfo = bind.exec_driver_sql(f"PRAGMA index_xinfo({quote(name)})").all()
        key_rows = sorted((r for r in xinfo if r[5] == 1), key=lambda r: r[0])
        has_expr = any(r[1] < 0 or r[2] is None for r in key_rows)
        has_desc = any(r[3] != 0 for r in key_rows)
        has_custom_coll = any(str(r[4]).upper() != "BINARY" for r in key_rows)
        dialect_options = {}
        if partial:
            dialect_options["sqlite_where"] = True
        if origin != "c":
            dialect_options["sqlite_origin"] = origin
        if has_custom_coll:
            dialect_options["sqlite_collation"] = True
        entries[name] = {
            "name": name,
            "column_names": [r[2] for r in key_rows],
            "unique": unique,
            "dialect_options": dialect_options,
            "column_sorting": {"desc": True} if has_desc else {},
            "expressions": [True] if has_expr else [],
        }
    return entries


def _mysql_indexes(bind, table: str) -> dict[str, dict]:
    quote = bind.dialect.identifier_preparer.quote
    grouped: dict[str, list] = {}
    for row in bind.exec_driver_sql(f"SHOW INDEX FROM {quote(table)}").mappings().all():
        grouped.setdefault(row["Key_name"], []).append(row)
    entries = {}
    for name, rows in grouped.items():
        rows.sort(key=lambda r: r["Seq_in_index"])
        unique = any(r["Non_unique"] == 0 for r in rows)
        has_expr = any(r["Column_name"] is None or r.get("Expression") is not None for r in rows)
        has_desc = any(r["Collation"] != "A" for r in rows)
        has_prefix = any(r["Sub_part"] is not None for r in rows)
        non_btree = any(str(r["Index_type"]).upper() != "BTREE" for r in rows)
        invisible = any(str(r.get("Visible", "YES")).upper() != "YES" for r in rows)
        dialect_options = {}
        if has_prefix:
            dialect_options["mysql_length"] = True
        if non_btree:
            dialect_options["mysql_using"] = True
        if invisible:
            dialect_options["mysql_invisible"] = True
        entries[name] = {
            "name": name,
            "column_names": [r["Column_name"] for r in rows],
            "unique": unique,
            "dialect_options": dialect_options,
            "column_sorting": {"desc": True} if has_desc else {},
            "expressions": [True] if has_expr else [],
            "_supports_fk_col": (
                rows[0]["Column_name"]
                if rows
                and rows[0]["Column_name"] is not None
                and rows[0].get("Expression") is None
                and rows[0]["Sub_part"] is None
                and str(rows[0]["Index_type"]).upper() == "BTREE"
                and rows[0]["Collation"] == "A"
                else None
            ),
        }
    return entries


def _table_indexes(bind, table: str) -> dict[str, dict]:
    if bind.dialect.name == "sqlite":
        return _sqlite_indexes(bind, table)
    if bind.dialect.name == "mysql":
        return _mysql_indexes(bind, table)
    return {i["name"]: i for i in sa.inspect(bind).get_indexes(table)}


def _check_named_indexes(bind, *, direction: str) -> None:
    # MySQL commits each DDL individually, and SQLite index names are schema-wide:
    # every name or definition conflict must be found before any DDL executes.
    sqlite_owners = None
    if bind.dialect.name == "sqlite":
        sqlite_owners = dict(
            bind.exec_driver_sql("SELECT name, tbl_name FROM sqlite_master WHERE type='index'").all()
        )

    table_cache: dict[str, dict[str, dict]] = {}
    for table, name, columns in _INDEXES:
        if sqlite_owners is not None:
            owner = sqlite_owners.get(name)
            if owner is not None and owner != table:
                raise RuntimeError(
                    f"Unexpected definition of {table}.{name}; index name already exists "
                    f"on {owner}. Inspect the existing index before retrying."
                )
        indexes = table_cache.setdefault(table, _table_indexes(bind, table))
        index = indexes.get(name)
        if index is not None and not _plain_index(index, columns):
            raise RuntimeError(
                f"Unexpected definition of {table}.{name}; expected a non-unique "
                f"full index on {', '.join(columns)}. Inspect the existing index before retrying."
            )

    if direction == "downgrade" and bind.dialect.name == "mysql":
        for table, name, columns in reversed(_INDEXES):
            if table != "lab_runs":
                continue
            indexes = table_cache.setdefault(table, _table_indexes(bind, table))
            if name not in indexes:
                continue
            if not any(
                i.get("_supports_fk_col") == columns[0]
                for other, i in indexes.items()
                if other != name
            ):
                if not any(old not in indexes for old in _legacy_names(table, columns[0])):
                    raise RuntimeError(f"No free legacy FK index name for {table}.{columns[0]}")


def upgrade() -> None:
    bind = op.get_bind()
    _check_named_indexes(bind, direction="upgrade")
    for table, name, columns in _INDEXES:
        indexes = _table_indexes(bind, table)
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
    _check_named_indexes(bind, direction="downgrade")
    for table, name, columns in reversed(_INDEXES):
        indexes = _table_indexes(bind, table)
        if name not in indexes:
            continue
        if bind.dialect.name == "mysql" and table == "lab_runs":
            # Creating the new index may have removed the old implicit InnoDB index
            # on databases already upgraded by the original revision (MySQL 1553).
            if not any(
                i.get("_supports_fk_col") == columns[0]
                for other, i in indexes.items()
                if other != name
            ):
                for old in _legacy_names(table, columns[0]):
                    if old not in indexes:
                        _rename(bind, table, name, old)
                        break
                else:
                    raise RuntimeError(f"No free legacy FK index name for {table}.{columns[0]}")
                continue
        op.drop_index(name, table_name=table)
