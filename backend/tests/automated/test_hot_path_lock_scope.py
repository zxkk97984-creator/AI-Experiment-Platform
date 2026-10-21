"""Teaching hot paths must not serialize on the global account policy row."""
from app.models import User
from app.services import account_service
from app.services.teaching_query_policy import lock_current_actor
from conftest import create_user


def test_hot_path_actor_lock_never_takes_global_policy_lock(
    db_session_factory, monkeypatch
):
    created = create_user(db_session_factory, "lock-scope-student", "student")
    with db_session_factory() as db:
        user = db.get(User, created.id)

        def fail_lock_policy(_db):
            raise AssertionError("teaching hot path must not lock the global policy row")

        monkeypatch.setattr(account_service, "lock_policy", fail_lock_policy)
        current = lock_current_actor(db, user)
        assert current.id == user.id
