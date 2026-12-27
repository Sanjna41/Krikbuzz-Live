"""Watermark migration behavior using an isolated disposable PostgreSQL schema."""
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.innings_summary_models import InningsHistoryVersion, InningsSummary
from app.models import Match


def test_summary_watermark_migrations_invalidate_existing_rows_and_round_trip():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_summary_watermark_" + uuid4().hex
    backend = Path(__file__).resolve().parents[1]
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"}) \
        .execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-csearch_path={schema}",
               PYTHONDONTWRITEBYTECODE="1")

    def migrate(action, revision):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", action, revision], cwd=backend,
            env=env, capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == 0, (
            f"Alembic {action} {revision} failed: {result.stdout}\n{result.stderr}"
        )

    try:
        migrate("upgrade", "010_summary_scan_index")
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO matches (id, team_a, team_b, status, is_demo, simulation_enabled)
                VALUES ('old-summary', 'A', 'B', 'completed', false, false)
            """))
            # Exercise the 010 schema before later migrations add attribution columns.
            conn.execute(text("""
                INSERT INTO balls (match_id, seq, innings, over_number, ball_number,
                    runs_off_bat, extras, extra_type, total_runs, is_legal, is_wicket,
                    wicket_type, innings_runs, innings_wickets, legal_balls)
                VALUES ('old-summary', 1, 1, 0, 1, 1, 0, NULL, 1, true, false, NULL, 1, 0, 1)
            """))
        # Simulate the persistent result created before source_version existed.
        with engine.begin() as conn:
            conn.execute(text(f"""
                INSERT INTO "{schema}".innings_summaries
                    (match_id, innings, status, statistics, highlights, attempts)
                VALUES ('old-summary', 1, 'insufficient', '{{}}'::json, '[]'::json, 1)
            """))

        migrate("upgrade", "011_innings_history_watermark")
        with sessions() as db:
            old = db.get(InningsSummary, ("old-summary", 1))
            baseline = db.get(InningsHistoryVersion, ("old-summary", 1))
            assert (old.source_version, baseline.version) == (0, 1)
            assert old.source_version != baseline.version

        # Model the state of a database where revision 011 had already been
        # applied and an old summary was stamped current before revision 012.
        with sessions.begin() as db:
            old = db.get(InningsSummary, ("old-summary", 1))
            version = db.get(InningsHistoryVersion, ("old-summary", 1))
            old.source_version = version.version
        migrate("upgrade", "head")
        with sessions() as db:
            old = db.get(InningsSummary, ("old-summary", 1))
            version = db.get(InningsHistoryVersion, ("old-summary", 1))
            assert old.source_version != version.version
            prior_version = version.version

        # Delivery mutations and baseline invalidation remain transactional.
        with sessions.begin() as db:
            db.execute(text("""
                INSERT INTO balls (match_id, seq, innings, over_number, ball_number,
                    runs_off_bat, extras, extra_type, total_runs, is_legal, is_wicket,
                    wicket_type, innings_runs, innings_wickets, legal_balls)
                VALUES ('old-summary', 2, 1, 0, 2, 0, 0, NULL, 0, true, false, NULL, 1, 0, 2)
            """))
        with sessions() as db:
            assert db.get(InningsHistoryVersion, ("old-summary", 1)).version == prior_version + 1
        with sessions.begin() as db:
            second = db.scalar(select(Ball).where(Ball.match_id == "old-summary", Ball.seq == 2))
            second.runs_off_bat = 1
            second.total_runs = 1
            second.innings_runs = 2
        with sessions() as db:
            assert db.get(InningsHistoryVersion, ("old-summary", 1)).version == prior_version + 2
        with sessions.begin() as db:
            second = db.scalar(select(Ball).where(Ball.match_id == "old-summary", Ball.seq == 2))
            db.delete(second)
        with sessions() as db:
            assert db.get(InningsHistoryVersion, ("old-summary", 1)).version == prior_version + 3

        # 012 is a data-preserving downgrade; 011 owns removal of the watermark.
        migrate("downgrade", "011_innings_history_watermark")
        with sessions() as db:
            assert db.get(InningsSummary, ("old-summary", 1)) is not None
            assert db.get(InningsHistoryVersion, ("old-summary", 1)) is not None
        migrate("upgrade", "head")
        with sessions() as db:
            assert db.get(InningsSummary, ("old-summary", 1)) is not None
            assert db.get(InningsSummary, ("old-summary", 1)).source_version != \
                db.get(InningsHistoryVersion, ("old-summary", 1)).version

        migrate("downgrade", "010_summary_scan_index")
        with engine.connect() as conn:
            assert not conn.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM information_schema.tables
                 WHERE table_schema = :schema
                   AND table_name = 'innings_history_versions')
            """), {"schema": schema})
            assert not conn.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM information_schema.columns
                 WHERE table_schema = :schema
                   AND table_name = 'innings_summaries'
                   AND column_name = 'source_version')
            """), {"schema": schema})
            assert conn.scalar(text(f"""
                SELECT EXISTS (SELECT 1 FROM "{schema}".innings_summaries
                 WHERE match_id = 'old-summary' AND innings = 1)
            """))
        migrate("upgrade", "head")
        with sessions() as db:
            summary = db.get(InningsSummary, ("old-summary", 1))
            watermark = db.get(InningsHistoryVersion, ("old-summary", 1))
            assert summary is not None and summary.source_version != watermark.version
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()
