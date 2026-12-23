"""Store deliveries and persistent demo controls."""
from alembic import op
import sqlalchemy as sa

revision = "002_ball_storage"
down_revision = "ab27669af6ea"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("matches", sa.Column("simulation_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE matches SET simulation_enabled = true WHERE id = 'demo' AND is_demo = true")
    op.create_table(
        "balls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("innings", sa.Integer(), nullable=False),
        sa.Column("over_number", sa.Integer(), nullable=False),
        sa.Column("ball_number", sa.Integer(), nullable=False),
        sa.Column("runs_off_bat", sa.Integer(), nullable=False),
        sa.Column("extras", sa.Integer(), nullable=False),
        sa.Column("extra_type", sa.String(16)),
        sa.Column("total_runs", sa.Integer(), nullable=False),
        sa.Column("is_legal", sa.Boolean(), nullable=False),
        sa.Column("is_wicket", sa.Boolean(), nullable=False),
        sa.Column("wicket_type", sa.String(32)),
        sa.Column("innings_runs", sa.Integer(), nullable=False),
        sa.Column("innings_wickets", sa.Integer(), nullable=False),
        sa.Column("legal_balls", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("match_id", "seq", name="uq_balls_match_seq"),
        sa.CheckConstraint("seq > 0 AND innings > 0", name="ck_balls_sequence"),
        sa.CheckConstraint("over_number BETWEEN 0 AND 19 AND ball_number BETWEEN 1 AND 6", name="ck_balls_position"),
        sa.CheckConstraint("runs_off_bat >= 0 AND extras >= 0 AND total_runs = runs_off_bat + extras", name="ck_balls_runs"),
        sa.CheckConstraint(
            "(extra_type IS NULL AND extras = 0 AND is_legal) OR "
            "(extra_type IS NOT NULL AND extra_type IN ('wide', 'no_ball') AND extras > 0 AND NOT is_legal) OR "
            "(extra_type IS NOT NULL AND extra_type IN ('bye', 'leg_bye') AND extras > 0 AND is_legal)",
            name="ck_balls_extras",
        ),
        sa.CheckConstraint("(is_wicket AND wicket_type IS NOT NULL) OR (NOT is_wicket AND wicket_type IS NULL)", name="ck_balls_wicket"),
        sa.CheckConstraint("innings_runs >= 0 AND innings_wickets BETWEEN 0 AND 10 AND legal_balls BETWEEN 0 AND 120", name="ck_balls_snapshot"),
    )


def downgrade():
    op.drop_table("balls")
    op.drop_column("matches", "simulation_enabled")
