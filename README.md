# Krikbuzz Live

Krikbuzz Live is a cricket match centre for following live cricket information, a persistent demo scoreboard, over-run predictions, fan chat, and AI-assisted commentary and innings summaries. SportScore match discovery and match details are requested through a read-only FastAPI proxy. The separate Demo Royals vs Demo Strikers match remains simulated and is the only match that accepts generated ball events.

## Features and technology

- React 19, TypeScript, Vite, React Router, Tailwind CSS and Playwright frontend.
- FastAPI and Pydantic REST API, SQLAlchemy 2, Alembic and PostgreSQL backend.
- Ordered WebSocket replay and live updates, with optional Redis Pub/Sub wake notifications and PostgreSQL polling fallback.
- JWT authentication, fan/admin roles, over-run predictions and leaderboard, match chat with AI moderation, AI commentary, Ask the Match and innings summaries.
- PostgreSQL-backed demo simulator that generates deliveries for the demo match only.
- SportScore live matches, date-based fixtures and match overviews through a cached backend proxy; player scorecards, squads and delivery commentary are not implemented by the current match-centre mapper and are reported as unavailable.
- Fictional player attribution and grounded batter/bowler statistics for newly generated demo deliveries; legacy balls remain unattributed.

## Live links

- Frontend: [krikbuzz-live-xi-vert.vercel.app](https://krikbuzz-live-xi-vert.vercel.app/)
- Backend: [krikbuzz-live-pkuz.onrender.com](https://krikbuzz-live-pkuz.onrender.com/)
- Source repository: [Sanjna41/Krikbuzz-Live](https://github.com/Sanjna41/Krikbuzz-Live)

These are the intended submission links. Their current deployment settings and all production behaviors are not independently verified by this document.

## Local setup

### Prerequisites

- Python 3.10 or newer is the source syntax minimum. The repository does not declare or verify a minimum Python version for the complete dependency set.
- Node.js with npm.
- PostgreSQL. Docker Compose is also provided for local PostgreSQL and optional Redis.
- Git.

### Backend

From the repository root, create a virtual environment and install dependencies:

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
    Copy-Item backend\.env.example backend\.env

Set DATABASE_URL to a local PostgreSQL database and set a new local JWT_SECRET_KEY in backend/.env. Do not copy production values into local files. To use the supplied Compose PostgreSQL service, start it with docker compose up -d postgres and configure the local database target to match that service.

Apply the schema and start the API:

    Set-Location backend
    ..\.venv\Scripts\python.exe -m alembic upgrade head
    ..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload

The API is available at http://127.0.0.1:8000; interactive docs are at /docs. The health endpoint checks that the HTTP process is running, not database or worker health.

### Frontend

In another terminal:

    Set-Location frontend
    npm.cmd ci
    Copy-Item .env.example .env
    npm.cmd run dev

Open http://127.0.0.1:5173. The Vite development proxy forwards API and WebSocket paths to BACKEND_URL (local backend by default). SportScore browser requests use the same configured FastAPI base URL and do not call SportScore directly.

To run the demo simulator locally, start a separate process from backend after the database schema is ready. Set JWT_SECRET_KEY, SIMULATOR_DATABASE_URL to a direct, session-stable endpoint, and DATABASE_URL so both database URLs point to the same database and schema:

    ..\.venv\Scripts\python.exe -m app.simulation

The worker must pass its database identity and session-lock preflight. It generates deliveries only while demo simulation is enabled. Do not normally run standalone and API-embedded copies of the same worker together. PostgreSQL advisory locks provide coordination, but choose one deliberate process topology.

## Environment configuration

Use backend/.env.example and frontend/.env.example as templates. They contain names/placeholders, not deployment credentials. Process environment variables override backend/.env. Do not put secrets in frontend variables: VITE_* values are bundled for browsers.

### Backend settings

Required for the API:

| Variable | Purpose |
| --- | --- |
| DATABASE_URL | SQLAlchemy PostgreSQL connection used by API requests and workers. Point local development and tests only at intended local/test databases. |
| JWT_SECRET_KEY | Secret used to sign access tokens. Generate a unique value per environment and store it in a secret manager. |

Optional settings implemented by backend/app/config.py or backend/app/main.py:

| Variable | Purpose / default |
| --- | --- |
| JWT_ALGORITHM | JWT signing algorithm; defaults to HS256. |
| ACCESS_TOKEN_EXPIRE_MINUTES | Token lifetime; defaults to 30 minutes. |
| CORS_ALLOWED_ORIGINS | Comma-separated explicit browser origins; defaults to the two local Vite origins. Wildcards are rejected. Set the deployed frontend origin for cross-origin access. |
| SIMULATOR_DATABASE_URL | Direct, session-stable PostgreSQL URL for advisory-lock workers, targeting the same database and schema as DATABASE_URL. Required to run the simulator worker. Do not use a transaction pooler. |
| RUN_SIMULATOR_IN_API | Controls whether the API worker supervisor starts the demo simulator; defaults to false. It does not control standalone simulator startup. |
| RUN_COMMENTARY_IN_API | Start AI commentary worker in the API process; defaults to false. |
| RUN_INNINGS_SUMMARIES_IN_API | Start innings-summary worker in the API process; defaults to false. |
| WORKER_RETRY_SECONDS, WORKER_SHUTDOWN_SECONDS | Worker retry and shutdown limits. |
| DB_POOL_SIZE, DB_MAX_OVERFLOW | SQLAlchemy connection-pool sizing. |
| GEMINI_API_KEY | Optional Google Gemini credential. Without a usable key, Gemini-backed generation/moderation is unavailable and feature-specific fallback/error behavior applies. |
| GEMINI_MODEL | Gemini model name; source default is gemini-3.5-flash-lite. |
| GEMINI_DAILY_REQUEST_BUDGET, GEMINI_COMMENTARY_DAILY_BUDGET, GEMINI_ASK_RESERVED_REQUESTS, GEMINI_SUMMARY_DAILY_BUDGET | Shared daily request budgets and protected Ask allocation. Defaults are defined in backend/app/config.py. |
| GEMINI_REQUESTS_PER_MINUTE | Shared request throttle; source default is 12. |
| GEMINI_BACKOFF_BASE_SECONDS, GEMINI_BACKOFF_MAX_SECONDS | Retry backoff bounds. |
| REDIS_URL | Optional Redis Pub/Sub connection for realtime wake notifications. PostgreSQL polling remains the fallback. |
| REDIS_CHANNEL | Pub/Sub channel; source default is krikbuzz:realtime:v1. |

SportScore uses its public documented cricket endpoints through the backend proxy and does not require a provider key in this implementation. The API applies a 60-second live cache, 5-minute fixture cache and 30-second match-detail cache, coalesces concurrent misses per endpoint, and serves bounded stale data on provider failure. No provider response is stored in the Krikbuzz database.

The backend example file does not list every optional source setting, including JWT_ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES, CORS_ALLOWED_ORIGINS, GEMINI_API_KEY, GEMINI_MODEL, GEMINI_SUMMARY_DAILY_BUDGET and REDIS_CHANNEL. BACKEND_URL appears in that example but is not a backend Settings field; the Vite proxy setting belongs to the frontend.

### Frontend settings

| Variable | Purpose |
| --- | --- |
| BACKEND_URL | Vite development-server proxy target for /api and /ws; not a browser secret. |
| VITE_API_BASE_URL | Optional public API base URL. Empty uses same-origin paths. |
| VITE_WS_BASE_URL | Optional public WebSocket URL. Empty uses same-origin WebSocket paths. |

See frontend/.env.example for the frontend template. frontend/vercel.json provides an SPA rewrite; it does not itself configure a backend proxy.

## Accounts and roles

No usable demo/test login or pre-provisioned account was verified. Public signup creates a fan role only. Fan/admin authorization is enforced by the API. There is no public admin bootstrap endpoint. For a local installation, backend/create_admin.py is the source-provided interactive provisioning script. From backend, run:

    ..\.venv\Scripts\python.exe create_admin.py

The script does not confirm or validate the database target. Verify DATABASE_URL points to the intended local database before running it, and apply migrations first. It prompts for a name, email and password (minimum 12 characters), checks the confirmation and whether the email already exists, and stores a password hash. Do not run it against production or publish account credentials.

## Feature status

Status is based on checked-in source, not on screenshots or assumptions about deployed behavior.

| Feature | Source status | Notes |
| --- | --- | --- |
| Authentication and roles | Implemented | Signup/login, JWT validation, database-backed users and fan/admin role checks. A usable submission login was not verified. |
| Persistent scoreboard and ball history | Implemented for demo simulator | PostgreSQL stores demo deliveries and score snapshots with sequence uniqueness and validation. SportScore aggregate scores never enter the demo ball sequence. |
| WebSocket replay/live delivery | Implemented in source | Ordered replay by sequence, live polling, reconnect cursor and optional Redis wakeups. Multi-instance production configuration is unverified. |
| Predictions and leaderboard | Implemented | One prediction per fan, match, innings and over; locked-over rejection and points/results. GET /prediction-results currently backfills and commits results, so it has a database side effect despite its GET method. |
| Chat and moderation | Implemented | Authenticated fan messages, bounded text, per-user/match attempt rate limit and Gemini moderation path. Provider availability in production is unverified. |
| AI commentary | Implemented with fallback | Background worker attempts constrained Gemini commentary for every persisted delivery and stores labelled factual fallback with retry scheduling when generation is unavailable. Shared budgets, provider health and worker runtime can delay or prevent AI wording. |
| Ask the Match | Implemented with limits | Answers derive from stored delivery facts; Gemini selects wording from verified choices. Unsupported facts are reported unavailable. |
| AI innings summaries | Implemented with fallback | Completed innings are summarized from stored deliveries; summaries can have insufficient or fallback status when data/provider is unavailable. |
| Responsive/accessibility states | Partially implemented | Frontend includes loading, error and empty states and responsive layouts, but automated tests do not constitute a full accessibility/mobile audit. |
| SportScore live/fixture discovery and match overview | Implemented in source via FastAPI proxy | Live feed refreshes on a 60-second client interval; fixtures are date-based; match detail uses the selected provider slug. Provider scores are separate from demo persistence. The current mapper does not render provider scorecards, squads or delivery-level commentary. |
| Player-level statistics | Implemented for attributed demo deliveries | Migration 013 adds Team, Player, MatchPlayer and nullable delivery attribution. Demo identities are explicitly fictional; historical unattributed balls are not backfilled. Real provider player data is not imported. |

## Testing record

Latest verified checks:

- Backend: **161 passed, 2 skipped** on a disposable local PostgreSQL 18 cluster. Migration head verified as `013_player_statistics`. The skips are Redis Pub/Sub tests; no disposable Redis service was available.
- Frontend: `npm.cmd test` - Playwright **43 passed**. UI/provider contract tests use controlled responses; they do not verify live provider availability.
- Frontend: `npm.cmd run build` - **passed**. Vite emitted two non-blocking React Router `use client` directive warnings.
- Real provider browser check: **blocked** in this environment. DNS resolved, but TCP 443 to `sportscore.com` failed; the local UI consequently received proxy HTTP 503. This is not a CORS result.

## AI usage and data handling

The implemented provider integration is Google Gemini through backend/app/ai_service.py, using the configured model and GEMINI_API_KEY. The repository does not establish that a provider request succeeds in the current deployment.

- **Ball commentary:** a database-polling background worker attempts Gemini for each persisted delivery, using stored ball facts (innings/over/ball position, runs, extras and wicket status) to choose short wording from constrained verified options. The worker does not block delivery persistence or WebSocket broadcast. Budget/provider failures store clearly labelled factual fallback and retry; an AI result is not guaranteed while budgets or provider service defer requests.
- **Ask the Match:** the user question and relevant stored delivery facts are used to classify/word an answer. Final wording is selected from database-derived verified answer options. Unsupported statistics return an unavailable response; wording-generation failure can fall back to a verified local answer.
- **Innings summaries:** completed-innings statistics and candidate highlights are computed from stored ball records. Gemini selects from supplied verified candidates; it is not given an external scorecard. Insufficient history and provider failures have explicit stored statuses/fallback behavior.
- **Chat moderation:** submitted chat text is sent to the moderation classifier. Attempts are rate-limited and counted even when moderation rejects a message or the provider is unavailable. Provider errors do not establish that a message was accepted.

The application has shared PostgreSQL-backed Gemini budgets, request throttling and retry cooldowns. No player identities, partnerships or external match feed are modeled in the ball records, so AI features cannot reliably provide those facts. Avoid putting sensitive personal information in chat or Ask prompts.

## Known limitations and unverified behavior

- demo is a synthetic simulator match; generated deliveries are random and are not real cricket events. The simulator only accepts demo matches.
- SportScore data is read through a backend proxy and is not persisted. The current UI mapper does not include player scorecards, squads or provider delivery commentary, so those are shown as unavailable.
- Player statistics are grounded only for fictional demo players assigned to new demo deliveries. Old deliveries remain unattributed, and real provider matches have no player statistics.
- The proxy cache is process-local, so multiple API instances do not share cache entries. Each instance can make its own provider request after cache expiry.
- A running simulator depends on database configuration, direct session-stable SIMULATOR_DATABASE_URL, worker flags and process availability. Production worker health and long-term uptime are not guaranteed by the source.
- Production AI provider success, moderation behavior, embedded-worker state, Redis availability and multi-instance fanout were not verified here.
- The scoreboard only has team-level stored ball facts; batter/bowler cards, partnerships and real player attribution are unavailable from the current data model.
- Prediction-results GET performs result backfill writes. Treat it as state-changing until that API design changes.
- No usable test account was verified. Signup is fan-only; admin provisioning requires a trusted operator process.
- Frontend automated tests use mocked service responses and do not replace deployed end-to-end verification.

See [ARCHITECTURE.md](ARCHITECTURE.md) for data model, workflows, API and reliability details.
