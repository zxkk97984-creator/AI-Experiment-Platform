"""A rollback must not erase a teacher's grade-change history or its retry receipt."""
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.database import create_engine_from_url
from app.models import (
    ExperimentModule, ExperimentRecord, ExperimentReviewHistory, ExperimentSubmission,
    NotebookTemplate, NotebookTemplateVersion, User,
)
from migration_stage_support import BACKEND, historical_schema

CURRENT = "20261217_0001"
PREVIOUS = "20261214_0002"


def test_review_history_blocks_downgrade_before_any_data_is_lost(tmp_path):
    path = tmp_path / "grading.db"
    historical_schema(path, CURRENT)
    url = f"sqlite:///{path}"
    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.attributes["database_url"] = url
    # A newly migrated installation with no grading events still supports
    # the original downgrade/upgrade path.
    command.downgrade(config, PREVIOUS)
    command.upgrade(config, CURRENT)
    engine = create_engine_from_url(url)
    try:
        with Session(engine) as db, db.begin():
            teacher = User(username="teacher", password_hash="x", real_name="Teacher", role="teacher")
            student = User(username="student", password_hash="x", real_name="Student", role="student")
            db.add_all([teacher, student])
            db.flush()
            template = NotebookTemplate(name="Lab", owner_id=teacher.id, draft_environment_version_id=1)
            db.add(template)
            db.flush()
            version = NotebookTemplateVersion(template_id=template.id, version_number=1, sha256="a" * 64,
                                              published_by_id=teacher.id, environment_version_id=1)
            module = ExperimentModule(name="Lab", owner_id=teacher.id, template_id=template.id)
            db.add_all([version, module])
            db.flush()
            record = ExperimentRecord(module_id=module.id, student_id=student.id,
                                      template_version_id=version.id, environment_version_id=1)
            db.add(record)
            db.flush()
            submission = ExperimentSubmission(record_id=record.id, score=85, review_revision=3)
            db.add(submission)
            db.flush()
            db.add_all([
                ExperimentReviewHistory(submission_id=submission.id, revision=2, action="first_score",
                                        score_after=70, actor_id=teacher.id, actor_role="teacher",
                                        operation_id="grade-first"),
                ExperimentReviewHistory(submission_id=submission.id, revision=3, action="score_changed",
                                        score_before=70, score_after=85, actor_id=teacher.id,
                                        actor_role="teacher", reason="Correction", operation_id="grade-change"),
            ])

        with pytest.raises(RuntimeError, match="review history"):
            command.downgrade(config, PREVIOUS)
        # A fresh connection also verifies Alembic didn't advance its revision.
        with engine.connect() as conn:
            assert conn.scalar(sa.text("SELECT version_num FROM alembic_version")) == CURRENT
            assert conn.execute(sa.text("SELECT score, review_revision FROM experiment_submissions")).one() == (85, 3)
            assert conn.execute(sa.text(
                "SELECT revision, score_before, score_after, reason, operation_id "
                "FROM experiment_review_histories ORDER BY revision"
            )).all() == [(2, None, 70, None, "grade-first"), (3, 70, 85, "Correction", "grade-change")]
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        engine.dispose()
