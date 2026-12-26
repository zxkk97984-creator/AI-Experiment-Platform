"""Database synchronization points for two-request integration tests."""


def is_first_write_boundary(engine, statement, *, sqlite_dml):
    """Pause before acquiring any lock that might block the other request.

    SQLite omits row-lock clauses; there the first actual write is the
    interleaving point. MySQL takes shared/exclusive scope locks before the
    business entity lock, so waiting for a specific table is already too late.
    """
    if engine.dialect.name == "sqlite":
        return statement.lstrip().startswith(sqlite_dml)
    sql = statement.strip().upper()
    return sql.startswith("SELECT ") and sql.endswith(("FOR UPDATE", "FOR SHARE", "LOCK IN SHARE MODE"))
