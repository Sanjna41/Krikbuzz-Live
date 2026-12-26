# Krikbuzz Live

Step 1 provides the FastAPI backend foundation, PostgreSQL connection, and match listing. The seeded `demo` match is a labelled placeholder. Continuous delivery generation comes in Step 3.

## Local setup (PowerShell)

Install Python and PostgreSQL, or use Docker Compose for PostgreSQL. The Compose credentials are for local development only.

```powershell
docker compose up -d postgres
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

If using an existing PostgreSQL server, create a database named `krikbuzz` and set `DATABASE_URL` in `backend/.env` to its connection URL before running the migration. Environment variables override the file.

Open [health](http://127.0.0.1:8000/api/health), [matches](http://127.0.0.1:8000/api/matches), or [interactive API documentation](http://127.0.0.1:8000/docs). Health reports that the HTTP process is running. The matches endpoint queries PostgreSQL.

After running migrations, run `..\.venv\Scripts\python.exe -m pytest` from the `backend` directory. The match test requires the configured PostgreSQL database.

## How it works

`app/config.py` loads configuration. `app/database.py` creates the SQLAlchemy engine and provides a request-scoped session. `app/models.py` defines the match table, and `app/schemas.py` defines the public response. `app/main.py` handles requests. Alembic migrations create and version the database schema and seed the demo match.


## Step 3 — Demo simulator

Apply migrations from the backend directory before starting the worker.

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.simulation
```

Run the worker as a dedicated, supervised process alongside the API. It generates
one delivery approximately every two seconds while enabled, even without clients.
The PostgreSQL advisory lock permits only one worker at a time. If the worker
exits after a database error, the process supervisor should restart it.
Do not start a worker inside each API process.

The seeded `demo` match is simulated. The existing admin simulation endpoint
accepts `{"action":"start"}` and `{"action":"stop"}` to enable or pause delivery
generation. The worker remains running while paused. A stopped worker must be
started separately before enabling generation.

Read stored deliveries with `GET /api/matches/demo/balls?since=0`. Sequences
increase across innings. Over numbers are zero-based and ball numbers are
one-based legal-ball slots. Wides and no-balls repeat the slot. An innings
ends after 120 legal balls or 10 wickets, and the next innings starts with
fresh totals. Innings numbers continue increasing across simulation cycles.
Each response includes the score snapshot, overs, and run rate.

To run the PostgreSQL-backed Step 3 tests, set `TEST_DATABASE_URL` to a
disposable PostgreSQL database and run `python -m pytest tests` from `backend`.
The tests create and remove isolated schemas in that database.


## Step 4 — Live WebSockets

Run the API and the dedicated simulator as described above. Connect to
`ws://127.0.0.1:8000/ws?matchId=demo&since=0` to receive ball events.
Each event contains `type: "ball"`, its sequence number, and the stored
delivery and score snapshot. Save the last received sequence and reconnect
with it as `since` to replay missed deliveries.

Each API process polls PostgreSQL for committed balls approximately every
250 milliseconds while it has subscribers. Connections buffer live events
during replay. Slow clients catch up from storage if their buffer fills.
Redis Pub/Sub remains a later step.

The PostgreSQL-backed tests use `TEST_DATABASE_URL` as described above.
The WebSocket tests also open a temporary local API listener for the
50-client delivery check.


## Step 5 — Web interface

The frontend uses React, TypeScript, Vite, and React Router. Install Node.js
and run these commands from the project folder.

```powershell
Set-Location frontend
npm.cmd ci
Copy-Item .env.example .env
npm.cmd run dev
```

Open http://127.0.0.1:5173. The development proxy forwards `/api` and
`/ws` to `BACKEND_URL` in `frontend/.env`, which defaults to
`http://127.0.0.1:8000`. This setting is read by Vite on the server.
Do not put credentials or private keys in frontend environment files.

In separate terminals, start the backend and simulator from the project root
after applying the database migrations.

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m app.simulation
```

The frontend uses the match list, the read-only
`GET /api/matches/{match_id}/score` snapshot endpoint, the ball history
endpoint, and the WebSocket feed. It reconnects using the last received
sequence. Score values come from stored backend snapshots.

Run `npm.cmd run build` for a production build and `npm.cmd test` for
browser tests. The tests use the installed Microsoft Edge channel by default.
Set `PLAYWRIGHT_BROWSER_CHANNEL` to another installed Playwright channel
if needed. Browser tests use controlled API and WebSocket responses.

For production, serve the built files with an SPA fallback and route `/api`
and `/ws` to the backend on the same origin, including WebSocket upgrades.


The match page loads the most recent 120 deliveries first. Use **Load earlier
deliveries** to fetch older pages. The additive
`GET /api/matches/{match_id}/history?before=<seq>&limit=120` endpoint
returns balls in ascending order and a `has_older` flag.


## Professional interface

The frontend uses React, TypeScript, Vite, React Router, Tailwind CSS and Lucide
icons. The home page includes a featured live match, match categories, coverage
features and a getting-started guide. Predictions and leaderboard are labelled
coming soon. Account controls are unavailable in this interface.

The Vite proxy uses `BACKEND_URL` for development. Optionally set
`VITE_API_BASE_URL` to a public API origin and `VITE_WS_BASE_URL` to a public
WebSocket endpoint such as `wss://example.com/ws`. Separate API origins require
the backend to allow the frontend origin. Leave these empty for same-origin
routing. Frontend environment variables are public.

# Step 8 — Match intelligence

Apply the latest Alembic migration before starting the commentary worker:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.commentary_worker
```

Run the worker as a separate supervised process alongside the API and demo
simulator. In a deployment, use the same PostgreSQL database and environment
configuration for all three processes. Restart the worker automatically if it
exits. The API and simulator do not wait for Gemini or require the worker to
serve scores and live balls.

Configure `GEMINI_API_KEY` and, if needed, `GEMINI_MODEL` in the environment.
The worker discovers committed balls without commentary on startup.
PostgreSQL transaction locks coordinate multiple workers. A provider failure
stores a factual fallback and schedules another attempt with increasing delay,
up to five minutes. A successful retry updates the same record.

## Step 9 — Multi-instance realtime

Start Redis with `docker compose up -d redis` and set `REDIS_URL` for
every API instance to the same Redis service. Keep the URL private and use
TLS and access controls for remote deployments. Set `REDIS_CHANNEL` if
separate environments share Redis. Do not expose Redis publicly.

Apply Alembic revision 006 before starting the updated API and simulator.
Drain older writers during rollout so every new delivery and accepted chat
message gets an outbox record. Run the API instances and the existing
simulator as separate processes against the same PostgreSQL database.
API instances relay committed outbox rows using expiring PostgreSQL leases.
The simulator only writes PostgreSQL and does not need Redis credentials.

Redis notifications wake local subscribers. The 250 ms PostgreSQL polling
continues when Redis is unavailable or notifications are lost. Publication
can repeat after a lease expires; clients receive ordered database records
with duplicate suppression. Chat-enabled clients opt in to the
`krikbuzz.chat.v1` subprotocol. Existing ball-only clients are unchanged.
Chat history without `after_id` retains its latest-50 response. The optional
`after_id` returns the next 50 messages in ascending ID order.

Monitor outbox backlog, relay errors and Redis availability. Published rows
are retained for diagnosis and should be pruned under an operational retention
policy. Never delete unpublished rows. Rollback requires draining updated
writers before downgrading revision 006.

The match feed reads commentary separately from the existing ball and WebSocket
APIs. Ask the Match uses stored delivery facts and allows Gemini to select only
verified wording. Unsupported statistics are reported as unavailable. If
question classification is unavailable, the endpoint returns a service error.

## Single-service worker hosting

For a host that permits background threads, set `RUN_SIMULATOR_IN_API=true`
and `RUN_COMMENTARY_IN_API=true` on every API instance sharing the database.
Both default to false. Start the API normally with Uvicorn. Do not use
development reload in production.

Set `SIMULATOR_DATABASE_URL` to a **direct PostgreSQL endpoint** for the
same database and schema as `DATABASE_URL`. Use a session-stable direct
connection, never a transaction pooler. Known pooler hostnames are rejected,
but a custom proxy cannot be identified reliably from its hostname. Confirm
the endpoint with your database provider. The simulator and supervisor use
dedicated, non-pooled connections for session advisory locks.

For Neon, open **Connect** in the Neon Console, select the same branch,
database and role as the application, and turn **Connection pooling** off.
Copy that direct connection string into the secret `SIMULATOR_DATABASE_URL`
setting. A Neon direct hostname has no `-pooler` suffix. Keep the provider's
TLS parameters and use the `postgresql+psycopg` SQLAlchemy driver name if
needed. Never paste the URL into logs, source control or support messages.
Keep the pooled URL in `DATABASE_URL` if desired.

The workers compare database and schema identity, probe session persistence
and lock exclusivity on two connections, and check lock ownership inside
each simulator transaction and supervisor heartbeat. A failed probe prevents
startup. These checks are diagnostics, not proof that an arbitrary proxy is
direct. Confirm the endpoint type in the provider console. A misconfigured
transaction pooler can retain a diagnostic session lock. If cleanup is
reported uncertain, have the pool operator investigate before restarting.
See [Neon's connection pooling documentation](https://neon.com/docs/connect/connection-pooling).

The standalone commands `python -m app.simulation` and
`python -m app.commentary_worker` remain available. The standalone simulator
also requires the direct URL. Avoid running standalone workers alongside
embedded workers in normal operation. The simulator lock and per-ball
commentary locks still protect against conflicting workers.

The elected supervisor starts worker threads after checking the Alembic
revision. Apply migrations separately before starting the release. It retries
failed workers and leadership acquisition with backoff. API and WebSocket
delivery remain independent of Gemini requests. The commentary thread has its
own small database pool. Budget database connections for the API pool,
leadership, simulator, commentary, and other instances.

The standalone innings-summary worker also checks that the database revision
exactly matches the current Alembic head before it creates its polling engine.
It exits if the database is behind, ahead, or the revision cannot be read. The
embedded worker continues to use the supervisor's existing startup gate.

Optional settings include `WORKER_RETRY_SECONDS`,
`WORKER_SHUTDOWN_SECONDS`, `DB_POOL_SIZE` and `DB_MAX_OVERFLOW`.
Set secrets in the host's secret manager. Use the same worker flags across
instances. Monitor worker failures, fallback rates and outbox backlog.

Shutdown signals workers and waits within the configured budget. A synchronous
worker cannot be interrupted safely from another thread. Commentary requests
have a 25-second total HTTP deadline and retain their fallback/retry behavior.
A heartbeat watchdog signals workers if the supervisor stalls. If the
budget expires, the host may terminate the process. PostgreSQL releases its
locks when connections close, and committed records are recovered on restart.

Free hosts may suspend the service or terminate processes. Simulation and
commentary pause during suspension and resume when the service wakes. Frequent
database polling can consume free compute allowances. Continuous 24-hour
operation requires an always-on host with sufficient database capacity.

Remaining project work includes G2 and bonus features. They are outside the
worker-supervisor scope.


### AI innings summaries

Completed innings are detected from 120 legal deliveries, ten wickets, a later
innings, or a confirmed completed/finished match. Pausing or abandoning a match
does not complete its current innings. Stored deliveries supply all statistics.
The current ball schema has no player identities or partnerships, so summaries
use team-level overs, wickets and scoring contributions.

Apply Alembic revision 012 (the current head) before starting the new worker. Enable
`RUN_INNINGS_SUMMARIES_IN_API=true` for the supervised background thread, or run
`python -m app.innings_summary_worker` as a separate process from backend.
Use the same database as the API. The worker uses a separate connection pool
and per-innings transaction locks. GET requests only read stored results.

`GEMINI_SUMMARY_DAILY_BUDGET` defaults to 5 requests per Pacific day. Requests
also count against the shared global and per-minute limits, and the protected
Ask allocation remains in force. Gemini selects three statements from verified
database-derived candidates. When unavailable, factual fallback highlights are
saved and AI selection is retried with backoff. Insufficient delivery history
is labelled explicitly. No provider request is made by a page refresh.

Endpoints: `GET /api/matches/{match_id}/innings-summaries` and
`GET /api/matches/{match_id}/innings/{innings}/summary`.

An admin-only `POST /api/matches/{match_id}/finalize` action closes a standard
successful chase only after stored deliveries prove that the first innings
ended by 120 legal balls or ten wickets, the second innings crossed that
stored score, and the crossing delivery is the latest persisted delivery. It
does not accept a score or target from the caller and rejects the continuous
demo match. The current application has no non-demo ball-ingestion endpoint;
an authorized match operator must invoke this action after the trusted source
has committed the terminal delivery history.

Summary workers acquire a 120-second PostgreSQL claim and commit before calling
Gemini. The final write checks the unexpired claim owner. If a worker crashes,
another worker can reclaim the innings after expiry. A crash after a provider
response may cause a second budgeted request; only one summary can be saved.

Revision 010 builds the innings lookup index concurrently. Revision 011 adds a
transactional per-innings history version that changes on delivery inserts,
updates and deletes. It baselines existing deliveries and summaries while
delivery writes are locked, so pre-011 summaries are stale and eligible for
revalidation. Revision 012 also handles databases where revision 011 was
already applied before the baseline was added: it advances watermarks for all
saved summaries and current histories. The API hides an older result until the
worker saves against the current watermark. Downgrading 012 to 011 deliberately
keeps the watermarks; downgrading 011 removes the watermark table and summary
source-version column, so a later upgrade baselines and invalidates summaries
again. Downgrading revision 008 drops `innings_summaries` and permanently
deletes saved summary rows; that is not a data-preserving rollback.

Before **any** schema migration, stop all API instances (including embedded
workers) and all standalone simulator, commentary, and innings-summary worker
processes. Apply migrations with the direct PostgreSQL endpoint, verify that
the database is at `alembic heads`, and only then start the new API/workers.
Do not run old workers against a migrating schema.

Revision 010's index build uses `CREATE INDEX CONCURRENTLY`, outside the
transaction. If it is interrupted, keep workers stopped and confirm Alembic is
still at `009_summary_claims`. Inspect the index with:

```sql
SELECT i.indisvalid, pg_get_indexdef(i.indexrelid)
FROM pg_index AS i
JOIN pg_class AS c ON c.oid = i.indexrelid
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = current_schema()
  AND c.relname = 'ix_balls_match_innings_seq';
```

If no row exists, rerun `python -m alembic upgrade head`. If the index exists
but `indisvalid` is false, drop it concurrently using its schema-qualified
name (for the default schema:
`DROP INDEX CONCURRENTLY IF EXISTS public.ix_balls_match_innings_seq;`) and
rerun the upgrade. If it is valid, compare the definition with the expected
`(match_id, innings, seq)` index including `legal_balls, innings_wickets`.
Only when it exactly matches and Alembic remains at 009, record the completed
index revision with `python -m alembic stamp 010_summary_scan_index`, then run
`python -m alembic upgrade head`. Never stamp an absent, invalid, or different
index as complete.

The summary list returns up to 50 newest completed innings. Use the optional
`before` innings number and `limit` (1–100) to retrieve older pages. The worker
scans at most 64 innings keys at a time and advances past failures.
