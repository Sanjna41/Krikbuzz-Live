"""Store one recoverable commentary record per delivery."""
from alembic import op
import sqlalchemy as sa

revision = "005_commentary"
down_revision = "004_community"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ball_commentary",
        sa.Column("ball_id", sa.Integer(), sa.ForeignKey("balls.id"), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("source IN ('ai', 'fallback')", name="ck_commentary_source"),
        sa.CheckConstraint("attempts > 0", name="ck_commentary_attempts"),
    )


def downgrade():
    op.drop_table("ball_commentary")
