"""Shared Gemini request budget and cooldown."""
from alembic import op
import sqlalchemy as sa

revision = "007_gemini_budget"
down_revision = "006_realtime_outbox"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("gemini_budget_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("cooldown_until", sa.DateTime(timezone=True)),
        sa.Column("last_throttle_at", sa.DateTime(timezone=True)),
        sa.Column("throttle_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_gemini_budget_singleton"))
    op.create_table("gemini_reservations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('commentary', 'interactive', 'ask')", name="ck_gemini_reservation_kind"))
    op.create_index("ix_gemini_reservations_created_at", "gemini_reservations", ["created_at"])


def downgrade():
    op.drop_index("ix_gemini_reservations_created_at", table_name="gemini_reservations")
    op.drop_table("gemini_reservations")
    op.drop_table("gemini_budget_state")
