"""Index innings-key seeks and latest delivery snapshots."""
from alembic import op

revision = "010_summary_scan_index"
down_revision = "009_summary_claims"
branch_labels = None
depends_on = None


def upgrade():
    # Concurrent creation avoids blocking ordinary ball writes on large tables.
    with op.get_context().autocommit_block():
        op.create_index("ix_balls_match_innings_seq", "balls", ["match_id", "innings", "seq"],
                        postgresql_include=["legal_balls", "innings_wickets"],
                        postgresql_concurrently=True)


def downgrade():
    with op.get_context().autocommit_block():
        op.drop_index("ix_balls_match_innings_seq", table_name="balls", postgresql_concurrently=True)
