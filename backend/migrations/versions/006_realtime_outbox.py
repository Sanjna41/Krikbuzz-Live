"""Add transactional publication outbox."""
from alembic import op
import sqlalchemy as sa

revision = "006_realtime_outbox"
down_revision = "005_commentary"
branch_labels = None
depends_on = None


def upgrade():
    # Chat recovery uses an increasing ID within each match. Writers hold the
    # match row lock through insertion and commit; cached sequence blocks would
    # allow different database sessions to allocate IDs out of order.
    cache = op.get_bind().execute(sa.text(
        "SELECT seqcache FROM pg_sequence "
        "WHERE seqrelid = pg_get_serial_sequence('chat_messages', 'id')::regclass"
    )).scalar_one()
    if cache != 1:
        raise RuntimeError("Chat ID sequence must use CACHE 1 for ordered recovery")
    op.create_table(
        "realtime_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("match_id", sa.String(255), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("kind", "match_id", "source_id", name="uq_realtime_source"),
    )
    op.create_index("ix_realtime_pending", "realtime_outbox", ["published_at", "next_attempt_at"])


def downgrade():
    op.drop_table("realtime_outbox")
