"""Compare old aggregation and bounded seeks on a disposable local PostgreSQL DB.

Run from backend as python -m benchmarks.innings_summary_scan URL with a local disposable URL.
Creates and removes only a uniquely named benchmark schema.
"""
import json
import sys
import time
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.innings_summary import scan_innings
from app.innings_summary_models import InningsSummary
from app.models import Match


OLD = """
SELECT g.match_id, g.innings
FROM (SELECT match_id, innings, max(legal_balls) AS legal,
             max(innings_wickets) AS wickets
      FROM balls GROUP BY match_id, innings) g
JOIN matches m ON m.id = g.match_id
LEFT JOIN innings_summaries s ON s.match_id = g.match_id AND s.innings = g.innings
WHERE (s.match_id IS NULL OR (s.status = 'fallback' AND s.next_attempt_at <= now()))
AND (g.legal >= 120 OR g.wickets >= 10 OR m.status IN ('completed', 'finished')
   OR EXISTS (SELECT 1 FROM balls b WHERE b.match_id = g.match_id AND b.innings > g.innings))
ORDER BY g.match_id, g.innings LIMIT 8
"""


def explain(conn, sql):
    doc = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql).scalar_one()[0]
    root = doc["Plan"]
    nodes = []
    def visit(node):
        if node.get("Relation Name") == "balls" or "Aggregate" in node["Node Type"]:
            nodes.append({k: node[k] for k in ("Node Type", "Index Name", "Actual Rows",
                         "Actual Loops") if k in node})
        for child in node.get("Plans", []):
            visit(child)
    visit(root)
    return {"ms": round(doc["Execution Time"], 3),
            "blocks": root.get("Shared Hit Blocks", 0) + root.get("Shared Read Blocks", 0),
            "nodes": nodes}


def main():
    url = sys.argv[1]
    if make_url(url).host not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("A disposable local PostgreSQL URL is required")
    root = create_engine(url)
    schema = "bench_summary_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = create_engine(url, connect_args={"options": "-csearch_path=" + schema})
    try:
        with engine.begin() as conn:
            Match.__table__.create(conn)
            Ball.__table__.create(conn)
            InningsSummary.__table__.create(conn)
        previous = 0
        for matches in (20, 200, 600):
            with engine.begin() as conn:
                conn.execute(text("""
                    INSERT INTO matches(id, team_a, team_b, status, is_demo, simulation_enabled)
                    SELECT 'bench-' || lpad(m::text, 6, '0'), 'A', 'B', 'live', false, false
                    FROM generate_series(CAST(:lo AS integer), CAST(:hi AS integer)) m
                """), {"lo": previous + 1, "hi": matches})
                conn.execute(text("""
                    INSERT INTO balls(match_id, seq, innings, over_number, ball_number,
                        runs_off_bat, extras, total_runs, is_legal, is_wicket,
                        innings_runs, innings_wickets, legal_balls)
                    SELECT 'bench-' || lpad(m::text, 6, '0'), (i - 1) * 120 + b, i,
                        (b - 1) / 6, (b - 1) % 6 + 1, 1, 0, 1, true, false, b, 0, b
                    FROM generate_series(CAST(:lo AS integer), CAST(:hi AS integer)) m
                    CROSS JOIN generate_series(1, 4) i CROSS JOIN generate_series(1, 120) b
                """), {"lo": previous + 1, "hi": matches})
            # Simulate a mature installation where all but eight matches have
            # already been summarized. The old worker must find the missing tail.
            with engine.begin() as conn:
                conn.execute(text("""
                    INSERT INTO innings_summaries(match_id, innings, status, statistics, highlights, attempts)
                    SELECT 'bench-' || lpad(m::text, 6, '0'), i, 'ready', '{}'::json, '[]'::json, 1
                    FROM generate_series(1, CAST(:hi AS integer)) m CROSS JOIN generate_series(1, 4) i
                    ON CONFLICT DO NOTHING
                """), {"hi": matches - 8})
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.exec_driver_sql("VACUUM ANALYZE innings_summaries")
                conn.exec_driver_sql("VACUUM ANALYZE balls")
                conn.exec_driver_sql("ANALYZE matches")
            new = str(scan_innings(limit=64).compile(dialect=engine.dialect,
                      compile_kwargs={"literal_binds": True}))
            late = str(scan_innings(after=(f"bench-{matches - 8:06}", 4), limit=64)
                       .compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True}))
            idle = str(scan_innings(after=(f"bench-{matches:06}", 4), limit=64)
                       .compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True}))
            with engine.connect() as conn:
                # Warm each query once before recording the measured plan.
                for sql in (OLD, new, late, idle):
                    explain(conn, sql)
                old_plan, first_plan, late_plan = (explain(conn, q) for q in (OLD, new, late))
                cursor, pages = None, 0
                start = time.perf_counter()
                while True:
                    page = conn.execute(scan_innings(after=cursor, limit=64)).mappings().all()
                    pages += 1
                    if len(page) < 64:
                        break
                    cursor = (page[-1]["match_id"], page[-1]["innings"])
                sweep_ms = round((time.perf_counter() - start) * 1000, 3)
                print(json.dumps({"matches": matches, "innings": matches * 4,
                    "balls": matches * 480, "old_global": old_plan,
                    "new_first_page": first_plan, "new_late_page": late_plan,
                    "new_idle_tail": explain(conn, idle), "new_scan_only_sweep": {"pages": pages, "ms": sweep_ms}}, ensure_ascii=True))
            previous = matches
    finally:
        engine.dispose()
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


if __name__ == "__main__":
    main()

