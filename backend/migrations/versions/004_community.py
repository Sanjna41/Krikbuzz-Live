"""Store moderated chat and rate-limit attempts."""
from alembic import op
import sqlalchemy as sa

revision = "004_community"
down_revision = "003_predictions"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("chat_messages", "chat_attempts"):
        columns = [
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        ]
        if table == "chat_messages":
            columns.append(sa.Column("text", sa.String(500), nullable=False))
        op.create_table(table, *columns)
    op.create_index("ix_chat_messages_match_id", "chat_messages", ["match_id"])
    op.create_index("ix_chat_match_user_time", "chat_messages", ["match_id", "user_id", "created_at"])
    op.create_index("ix_chat_attempt_window", "chat_attempts", ["match_id", "user_id", "created_at"])


def downgrade():
    op.drop_table("chat_attempts")
    op.drop_table("chat_messages")
