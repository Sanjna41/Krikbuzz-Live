"""Invalidate pre-watermark summaries and baseline existing delivery history.

Revision 011 was already deployed before the first-history baseline was added.
This follow-up is intentionally data-preserving and makes all saved summaries
stale so workers revalidate them against the complete persisted history.
"""
from alembic import op

revision = "012_summary_watermark_baseline"
down_revision = "011_innings_history_watermark"
branch_labels = None
depends_on = None


def upgrade():
    # Keep the snapshot stable while delivery triggers and workers are stopped
    # for migration. The summary lock also prevents a concurrent result write.
    op.execute("LOCK TABLE balls IN SHARE ROW EXCLUSIVE MODE")
    op.execute("LOCK TABLE innings_summaries IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        WITH keys AS (
            SELECT match_id, innings FROM balls
            UNION
            SELECT match_id, innings FROM innings_summaries
        ), saved AS (
            SELECT match_id, innings, max(source_version) AS source_version
              FROM innings_summaries
             GROUP BY match_id, innings
        ), baseline AS (
            SELECT keys.match_id, keys.innings,
                   greatest(coalesce(history_version.version, 0),
                            coalesce(saved.source_version, 0)) + 1 AS version
              FROM keys
              LEFT JOIN innings_history_versions AS history_version
                ON history_version.match_id = keys.match_id
               AND history_version.innings = keys.innings
              LEFT JOIN saved
                ON saved.match_id = keys.match_id AND saved.innings = keys.innings
        )
        INSERT INTO innings_history_versions(match_id, innings, version)
        SELECT match_id, innings, version FROM baseline
        ON CONFLICT (match_id, innings) DO UPDATE
            SET version = greatest(innings_history_versions.version, EXCLUDED.version) + 1
    """)


def downgrade():
    # This is an invalidation/baseline data migration. Keep monotonic watermarks
    # when rolling back to 011; revision 011 owns their eventual removal.
    pass
