"""Store fan predictions and completed-over results."""
from alembic import op
import sqlalchemy as sa

revision = "003_predictions"
down_revision = "002_ball_storage"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "predictions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("innings", sa.Integer(), nullable=False),
        sa.Column("over_number", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("points", sa.Integer()),
        sa.Column("actual_bucket", sa.String(8)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("match_id", "user_id", "innings", "over_number", name="uq_prediction_fan_over"),
        sa.CheckConstraint("innings > 0 AND over_number BETWEEN 0 AND 19", name="ck_prediction_position"),
        sa.CheckConstraint("bucket IN ('0-5', '6-10', '11+')", name="ck_prediction_bucket"),
        sa.CheckConstraint("status IN ('pending', 'scored', 'void')", name="ck_prediction_status"),
        sa.CheckConstraint("points IS NULL OR points IN (0, 3, 10)", name="ck_prediction_points"),
    )
    op.create_index("ix_predictions_match_id", "predictions", ["match_id"])
    op.create_index("ix_predictions_user_id", "predictions", ["user_id"])
    op.create_table(
        "over_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), nullable=False),
        sa.Column("innings", sa.Integer(), nullable=False),
        sa.Column("over_number", sa.Integer(), nullable=False),
        sa.Column("runs", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("match_id", "innings", "over_number", name="uq_result_over"),
        sa.CheckConstraint("innings > 0 AND over_number BETWEEN 0 AND 19", name="ck_result_position"),
        sa.CheckConstraint("runs >= 0", name="ck_result_runs"),
    )
    op.create_index("ix_over_results_match_id", "over_results", ["match_id"])


def downgrade():
    op.drop_table("over_results")
    op.drop_table("predictions")
