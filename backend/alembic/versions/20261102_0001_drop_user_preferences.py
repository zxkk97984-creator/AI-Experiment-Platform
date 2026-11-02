"""删除用户偏好表。

侧栏折叠改为纯浏览器本地状态，个人中心不再提供界面偏好，服务端不再保存
用户展示偏好。
"""

import sqlalchemy as sa
from alembic import op

revision = "20261102_0001"
down_revision = "20261025_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("user_preferences")


def downgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("preferences", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
