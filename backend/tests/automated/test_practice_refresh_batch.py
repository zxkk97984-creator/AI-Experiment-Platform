"""Practice recalculation must not rescan both complete grading histories per student."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import event, select

from app.models import User
from app.models.practice import PracticeStudentStat, PracticeSubmission
from app.services import practice_recalc_job, practice_stats_service as stats
from practice_test_support import as_admin, create_and_publish, make_teacher
from test_practice_social_board import _make_offering


def _seed(client, factory, size):
    _, header = as_admin(client, factory)
    teacher = make_teacher(factory)
    problem, version = create_and_publish(client, header)
    ids = []
    with factory.begin() as db:
        for i in range(size):
            student = User(username=f"refresh-{i}", password_hash="unused",
                           role="student", real_name=f"学生{i}", status="active")
            db.add(student)
            db.flush()
            ids.append(student.id)
            for attempt, score in enumerate((0, i % 2 * 100, 100)):
                db.add(PracticeSubmission(
                    problem_id=problem["id"], student_id=student.id, code="pass",
                    client_request_id=f"refresh-{i}-{attempt}", request_digest=str(attempt),
                    grading_version_id=version["grading_version_id"], grading_status="completed",
                    counted_for_rank=attempt != 2, score=score,
                    finished_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                ))
    offering = _make_offering(factory, teacher_id=teacher.id, student_ids=ids)
    return ids, problem["id"], offering


def _count(factory, problem_id):
    selects = []
    with factory() as db:
        bind = db.get_bind()

        def collect(_conn, _cursor, sql, *_args):
            if sql.lstrip().upper().startswith("SELECT"):
                selects.append(sql)

        event.listen(bind, "before_cursor_execute", collect)
        try:
            if problem_id is None:
                result = stats.recompute_all(db)
            else:
                result = practice_recalc_job.recalc_after_problem_change(db, problem_id=problem_id)
        finally:
            event.remove(bind, "before_cursor_execute", collect)
    return result, len(selects), sum("judge_grading_versions" in sql for sql in selects)


@pytest.mark.parametrize("size", [1, 24, 65])
def test_full_and_problem_refresh_use_bounded_queries(client, db_session_factory, size):
    ids, problem_id, offering = _seed(client, db_session_factory, size)
    initial, first_reads, first_versions = _count(db_session_factory, None)
    repeated, next_reads, next_versions = _count(db_session_factory, problem_id)
    assert initial == {"students": size, "platform_rows": 2 * size, "offering_rows": 2 * size}
    assert repeated == {"problem_id": problem_id, "students": size}
    with db_session_factory() as db:
        rows = list(db.scalars(select(PracticeStudentStat)))
        assert len(rows) == 4 * size
        expected = {ident: i % 2 * 100 for i, ident in enumerate(ids)}
        for row in rows:
            assert row.scope_id == (offering if row.scope_kind == "offering" else 0)
            if row.board_kind == "ai":
                assert row.avg_score is None and row.total_score == row.solved_count == 0
            else:
                assert row.total_score == row.avg_score == expected[row.student_id]
                assert row.solved_count == row.accuracy == int(row.total_score == 100)
    assert (first_versions, next_versions) == (2, 2), (first_reads, next_reads)
    assert first_reads <= 10 and next_reads <= 9


def test_targeted_refresh_leaves_other_students_alone_and_full_refresh_can_rollback(
    client, db_session_factory,
):
    ids, problem_id, _ = _seed(client, db_session_factory, 2)
    with db_session_factory.begin() as db:
        other = User(username="stored-only", password_hash="unused", real_name="旧记录",
                     role="student", status="active")
        db.add(other)
        db.flush()
        tracked = PracticeStudentStat(student_id=other.id, scope_kind="platform", scope_id=0,
                                      board_kind="deterministic", total_score=80)
        db.add(tracked)
        db.flush()
        tracked_id = tracked.id

    with db_session_factory() as db:
        assert practice_recalc_job.recalc_after_problem_change(
            db, problem_id=problem_id)["students"] == len(ids)
    with db_session_factory() as db:
        assert db.get(PracticeStudentStat, tracked_id).total_score == 80
        assert stats.recompute_all(db, commit=False)["students"] == 3
        db.flush()
        assert db.get(PracticeStudentStat, tracked_id).total_score == 0
        db.rollback()
    with db_session_factory() as db:
        assert db.get(PracticeStudentStat, tracked_id).total_score == 80
