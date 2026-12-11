"""audit fixes and staged-learning closure: score publish time, offering template snapshot, grade breakdown

纯增量迁移（不改写历史行，跨 SQLite 与 MySQL 兼容）：
- ``exams.score_published_at``                记录考试成绩首次对学生公开的时间（F04 申诉期起算）
- ``course_offerings.initial_gradebook_config`` 开班时冻结课程成绩模板快照（F06）
- ``lab_grade_revisions.breakdown``           持久化分关实验必做/选做加分与封顶明细（§7.2）

Revision ID: 20261208_0001
Revises: 20261102_0002
Create Date: 2026-12-08 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208_0001"
down_revision = "20261102_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("exams") as batch_op:
        batch_op.add_column(
            sa.Column("score_published_at", sa.DateTime(timezone=True), nullable=True)
        )

    with op.batch_alter_table("course_offerings") as batch_op:
        batch_op.add_column(
            sa.Column("initial_gradebook_config", sa.JSON(), nullable=True)
        )

    with op.batch_alter_table("lab_grade_revisions") as batch_op:
        batch_op.add_column(
            sa.Column("breakdown", sa.JSON(), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("lab_grade_revisions") as batch_op:
        batch_op.drop_column("breakdown")

    with op.batch_alter_table("course_offerings") as batch_op:
        batch_op.drop_column("initial_gradebook_config")

    with op.batch_alter_table("exams") as batch_op:
        batch_op.drop_column("score_published_at")
