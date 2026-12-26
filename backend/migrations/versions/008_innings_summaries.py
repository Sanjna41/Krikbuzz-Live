"""Persist verified innings summaries."""
from alembic import op
import sqlalchemy as sa

revision = "008_innings_summaries"
down_revision = "007_gemini_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_gemini_reservation_kind", "gemini_reservations", type_="check")
    op.create_check_constraint("ck_gemini_reservation_kind", "gemini_reservations",
                               "kind IN ('commentary', 'summary', 'interactive', 'ask')")
    op.create_table(
        "innings_summaries",
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), primary_key=True),
        sa.Column("innings", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("statistics", sa.JSON(), nullable=False),
        sa.Column("highlights", sa.JSON(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("innings > 0", name="ck_summary_innings"),
        sa.CheckConstraint("status IN ('ready', 'fallback', 'insufficient')", name="ck_summary_status"),
        sa.CheckConstraint("attempts > 0", name="ck_summary_attempts"),
    )


def downgrade():
    op.drop_table("innings_summaries")
    op.execute("UPDATE gemini_reservations SET kind = 'commentary' WHERE kind = 'summary'")
    op.drop_constraint("ck_gemini_reservation_kind", "gemini_reservations", type_="check")
    op.create_check_constraint("ck_gemini_reservation_kind", "gemini_reservations",
                               "kind IN ('commentary', 'interactive', 'ask')")
