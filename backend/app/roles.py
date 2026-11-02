from typing import Final, Literal, TypeAlias


UserRole: TypeAlias = Literal["student", "teacher", "admin"]
SUPPORTED_ROLES: Final[tuple[str, ...]] = ("student", "teacher", "admin")
VALID_ROLES: Final[frozenset[str]] = frozenset(SUPPORTED_ROLES)

# Delegated account managers. Teachers and administrators may operate on
# platform-wide student accounts for password resets and credentials;
# teaching-bound operations (account creation, roster add/remove/transfer) stay
# scoped to the actor's own writable offerings.
ACCOUNT_MANAGER_ROLES: Final[tuple[str, ...]] = ("admin", "teacher")


def is_supported_role(role: str | None) -> bool:
    """Return whether a persisted/token role is supported by the application."""

    return role in VALID_ROLES
