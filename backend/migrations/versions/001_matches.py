"""Create matches and seed the simulated demo match."""
from alembic import op
import sqlalchemy as sa

revision = "001_matches"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    matches = op.create_table(
        "matches",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("team_a", sa.String(100), nullable=False),
        sa.Column("team_b", sa.String(100), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.bulk_insert(matches, [{"id": "demo", "team_a": "Demo Royals", "team_b": "Demo Strikers", "status": "scheduled", "is_demo": True}])


def downgrade():
    op.drop_table("matches")
