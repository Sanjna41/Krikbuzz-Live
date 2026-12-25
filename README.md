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
