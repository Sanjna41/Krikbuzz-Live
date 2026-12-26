"""Track delivery mutations for safe summary reconciliation."""
from alembic import op
import sqlalchemy as sa

revision = "011_innings_history_watermark"
down_revision = "010_summary_scan_index"
branch_labels = None
depends_on = None


def upgrade():
    # Serialize trigger installation with delivery writes so no committed ball
    # mutation can slip through before the watermark trigger becomes active.
    op.execute("LOCK TABLE balls IN SHARE ROW EXCLUSIVE MODE")
    op.add_column(
        "innings_summaries",
        sa.Column("source_version", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_table(
        "innings_history_versions",
        sa.Column("match_id", sa.String(64), sa.ForeignKey("matches.id"), primary_key=True),
        sa.Column("innings", sa.Integer(), primary_key=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"),
        sa.CheckConstraint("innings > 0 AND version > 0", name="ck_history_version_positive"),
    )
    # Baseline existing history while the table lock prevents delivery writes
    # from crossing the snapshot/trigger-installation boundary. Existing
    # summaries were added before source_version existed and therefore have
    # the default 0; watermark 1 makes every one eligible for revalidation.
    op.execute("""
        INSERT INTO innings_history_versions(match_id, innings, version)
        SELECT match_id, innings, 1
          FROM balls
        UNION
        SELECT match_id, innings, 1
          FROM innings_summaries
        ON CONFLICT (match_id, innings) DO NOTHING
    """)
    op.execute("""
        CREATE FUNCTION bump_innings_history_version() RETURNS trigger
        LANGUAGE plpgsql AS $history_version$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                INSERT INTO innings_history_versions(match_id, innings, version)
                VALUES (OLD.match_id, OLD.innings, 1)
                ON CONFLICT (match_id, innings) DO UPDATE
                    SET version = innings_history_versions.version + 1;
                RETURN OLD;
            ELSIF TG_OP = 'UPDATE' THEN
                INSERT INTO innings_history_versions(match_id, innings, version)
                VALUES (OLD.match_id, OLD.innings, 1)
                ON CONFLICT (match_id, innings) DO UPDATE
                    SET version = innings_history_versions.version + 1;
                IF (OLD.match_id, OLD.innings) IS DISTINCT FROM (NEW.match_id, NEW.innings) THEN
                    INSERT INTO innings_history_versions(match_id, innings, version)
                    VALUES (NEW.match_id, NEW.innings, 1)
                    ON CONFLICT (match_id, innings) DO UPDATE
                        SET version = innings_history_versions.version + 1;
                END IF;
                RETURN NEW;
            ELSE
                INSERT INTO innings_history_versions(match_id, innings, version)
                VALUES (NEW.match_id, NEW.innings, 1)
                ON CONFLICT (match_id, innings) DO UPDATE
                    SET version = innings_history_versions.version + 1;
                RETURN NEW;
            END IF;
        END;
        $history_version$;
    """)
    op.execute("""
        CREATE TRIGGER trg_balls_innings_history_version
        AFTER INSERT OR UPDATE OR DELETE ON balls
        FOR EACH ROW EXECUTE FUNCTION bump_innings_history_version()
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_balls_innings_history_version ON balls")
    op.execute("DROP FUNCTION IF EXISTS bump_innings_history_version()")
    op.drop_table("innings_history_versions")
    op.drop_column("innings_summaries", "source_version")
