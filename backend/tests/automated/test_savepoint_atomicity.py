"""Nested service writes belong to their caller, even before its first DML."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import Notification, User
from app.models.practice import PracticeBadgeAward
from app.services.notification_service import sync_student_notifications
from app.services.practice_badge_service import award_missing
from conftest import make_student


@pytest.mark.parametrize("finish", ["rollback", "close", "commit"])
def test_first_write_in_savepoint_waits_for_outer_transaction(db_session_factory, finish):
    student = make_student(db_session_factory)
    badges = select(PracticeBadgeAward.badge_key).where(PracticeBadgeAward.student_id == student.id)
    with db_session_factory() as db:
        granted = award_missing(db, student_id=student.id, solved_count=10, streak_days=1)
        assert set(granted) == {"first_solved", "solved_10"}
        assert set(db.scalars(badges)) == set(granted)
        with db_session_factory() as reader:
            assert reader.scalars(badges).all() == []
        if finish == "commit":
            db.commit()
        elif finish == "rollback":
            db.rollback()
        # Without a commit, closing the session must also discard both writes.

    with db_session_factory() as reader:
        assert set(reader.scalars(badges)) == (set(granted) if finish == "commit" else set())


def test_notification_sync_without_commit_can_be_rolled_back(db_session_factory):
    student = make_student(db_session_factory)
    with db_session_factory.begin() as db:
        db.add(Notification(recipient_id=student.id, dedupe_key="stale", type="grading", title="Old grade"))

    visible = select(Notification.visible).where(Notification.recipient_id == student.id)
    with db_session_factory() as db:
        sync_student_notifications(db, db.get(User, student.id), commit=False)
        assert db.scalar(visible) is False
        db.rollback()

    with db_session_factory() as reader:
        assert reader.scalar(visible) is True


def test_failed_inner_write_preserves_existing_outer_transaction(db_session_factory):
    student = make_student(db_session_factory)
    with db_session_factory.begin() as db:
        db.get(User, student.id).nickname = "outer write"
        db.flush()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(User(username=student.username, real_name="Duplicate", role="student", password_hash="unused"))
            db.flush()
        assert award_missing(db, student_id=student.id, solved_count=1, streak_days=1) == ["first_solved"]

    with db_session_factory() as reader:
        assert reader.get(User, student.id).nickname == "outer write"
        assert reader.scalar(
            select(PracticeBadgeAward.badge_key).where(PracticeBadgeAward.student_id == student.id)
        ) == "first_solved"
