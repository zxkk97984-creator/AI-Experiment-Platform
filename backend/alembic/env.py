import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, make_url, pool

from app.config import get_settings
from app.database import Base
from app.database_schema import include_object
from app import models  # noqa: F401

config = context.config
if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

database_url = config.attributes.get("database_url") or get_settings().database_url
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _check_sqlite_foreign_keys(*, ctx, step, **_) -> None:
    # Batch rebuilds must be able to replace referenced tables. Validate the
    # finished schema before committing the revision, not during the copy.
    if not step.is_migration:
        return
    violation = ctx.connection.exec_driver_sql("PRAGMA foreign_key_check").first()
    if violation is not None:
        table, rowid, parent, constraint = violation
        raise RuntimeError(
            f"SQLite foreign key violation: {table} (rowid={rowid}, fk={constraint}) -> {parent}"
        )


def run_migrations_online() -> None:
    sqlite = make_url(database_url).get_backend_name() == "sqlite"
    # Python 3.12 sqlite3 legacy mode starts a transaction on DML, too late
    # to roll back CREATE TABLE _alembic_tmp_* when copying rows fails.
    connectable = create_engine(
        database_url,
        poolclass=pool.NullPool,
        connect_args={"autocommit": False} if sqlite else {},
    )
    try:
        with connectable.connect() as connection:
            options = {}
            if sqlite:
                options.update(
                    transactional_ddl=True,
                    transaction_per_migration=True,
                    on_version_apply=_check_sqlite_foreign_keys,
                )
            context.configure(
                connection=connection,
                **options,
                target_metadata=target_metadata,
                include_object=include_object,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
