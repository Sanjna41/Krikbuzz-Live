"""Add expiring, fenced claims for innings summary generation."""
from alembic import op
import sqlalchemy as sa

revision = "009_summary_claims"
down_revision = "008_innings_summaries"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "innings_summary_claims",
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), primary_key=True),
        sa.Column("innings", sa.Integer(), primary_key=True),
        sa.Column("owner", sa.String(36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("innings > 0", name="ck_summary_claim_innings"),
    )


def downgrade():
    op.drop_table("innings_summary_claims")
