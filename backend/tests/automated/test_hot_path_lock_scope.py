"""Teaching hot paths must not serialize on the global account policy row."""
from pathlib import Path

from app.models import User
from app.services import account_service
from app.services.teaching_query_policy import lock_current_actor
from conftest import auth_header, create_user, login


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


def test_teaching_write_endpoints_never_take_global_policy_lock(
    client, db_session_factory, monkeypatch
):
    create_user(db_session_factory, "lock-scope-teacher", "teacher")
    token, _ = login(client, "lock-scope-teacher")
    headers = auth_header(token)

    def fail_lock_policy(_db):
        raise AssertionError("teaching write path must not lock the global policy row")

    monkeypatch.setattr(account_service, "lock_policy", fail_lock_policy)
    created = client.post("/api/v1/courses", headers=headers,
                          json={"title": "锁范围课程", "description": "desc"})
    assert created.status_code == 201, created.text
    course_id = created.json()["id"]
    updated = client.patch(f"/api/v1/courses/{course_id}", headers=headers,
                           json={"description": "updated"})
    assert updated.status_code == 200, updated.text
    template = client.put(
        f"/api/v1/gradebooks/courses/{course_id}/default-config", headers=headers,
        json={"categories": [
            {"key": "regular", "title": "平时", "weight": "60", "weight_mode": "equal"},
            {"key": "final", "title": "期末", "weight": "40", "weight_mode": "equal"},
        ]})
    assert template.status_code == 200, template.text
    archived = client.delete(f"/api/v1/courses/{course_id}", headers=headers)
    assert archived.status_code == 204, archived.text


def test_offering_write_module_has_no_global_policy_lock():
    source = Path(__file__).resolve().parents[2] / "app" / "api" / "offerings.py"
    assert "lock_policy" not in source.read_text(encoding="utf-8")
