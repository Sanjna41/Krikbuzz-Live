# Krikbuzz Live Architecture

This document describes the checked-in implementation. It keeps the synthetic demo match separate from SportScore's read-only live/fixture/detail data, which is proxied through FastAPI and is not written into the demo database.

## System architecture

```mermaid
flowchart LR
        Browser[React + TypeScript frontend]
        API[FastAPI REST API]
        WS[FastAPI WebSocket endpoint]
        PG[(PostgreSQL)]
        SIM[Demo simulator worker]
        CW[Commentary worker]
        SW[Innings summary worker]
        Relay[Outbox relay]
        Redis[(Optional Redis Pub/Sub)]
        Gemini[Google Gemini API]
        SportScore[SportScore public cricket API]

        Browser -->|HTTP: auth, scores, predictions, chat, AI, cricket proxy| API
        Browser -->|ordered replay + live events| WS
        API -->|SQLAlchemy transactions| PG
        WS -->|replay and poll committed records| PG
        SIM -->|demo-only ball + outbox writes| PG
        CW -->|stored commentary and budgets| PG
        SW -->|summary claims, summaries and budgets| PG
        API -->|Ask and moderation requests| Gemini
        API -->|cached read-only live, fixtures and match detail| SportScore
        CW -->|constrained commentary wording| Gemini
        SW -->|verified candidate selection| Gemini
        PG -->|leased outbox rows| Relay
        Relay -->|only when Redis is configured: wake notifications| Redis
        Redis -.->|optional cross-instance wake hint| WS

```

PostgreSQL is the durable source for matches, deliveries, predictions, chat and generated commentary/summary records. Redis, when configured, transports wake notifications; it is not the source of truth. WebSocket handlers can discover committed database rows through polling even if Redis is absent.

## Technology stack

| Component | Responsibility |
| --- | --- |
| React 19, TypeScript, React Router | Browser UI, navigation, state and API/WebSocket clients. |
| Vite, Tailwind CSS, Lucide | Development/build server, styling and icons. Vercel SPA rewrite is configured in frontend/vercel.json. |
| Playwright | Browser tests; existing tests stub service traffic and do not establish deployment health. |
| FastAPI, Pydantic | HTTP/WebSocket routing, request validation, response schemas and the read-only SportScore proxy. |
| HTTPX | Bounded-timeout server-to-server requests to SportScore and Gemini. |
| SQLAlchemy 2, psycopg, Alembic | Database access, transaction logic and versioned PostgreSQL schema migrations. |
| PostgreSQL | Persistent match, user, ball, prediction, chat, outbox, budget, commentary and summary state; constraints coordinate key invariants. |
| Redis (optional) | Pub/Sub wake hints to reduce cross-instance delivery latency. PostgreSQL polling is the fallback. No Redis multi-instance deployment is asserted here. |
| Google Gemini API (optional) | Moderation classification and constrained AI wording/selection. Configuration is through server-side settings. |

## Data model

SQLAlchemy models live in backend/app/*_models.py and backend/app/models.py; schema history is in backend/migrations/versions/.

| Entity | Important fields and relationships |
| --- | --- |
| matches (Match) | String primary key, team_a, team_b, status, is_demo, simulation_enabled, created_at. SportScore matches are not persisted as Match rows and the model has no scheduled date, venue, provider ID or external-score fields. Migration 001_matches seeds demo as Demo Royals vs Demo Strikers; 002_ball_storage enables its simulator flag. |
| users (User) | Integer ID, name, unique indexed email, password hash, role constrained to fan or admin, created_at. Signup creates fans. |
| balls (Ball) | Match FK, per-match positive seq, innings/over/ball position, batter runs, extras/type, total runs, legal/wicket flags and type, innings run/wicket/legal-ball snapshots, timestamp, nullable striker/non-striker/bowler/dismissed-player IDs, batter-faced and bowler-credited-wicket flags. Unique (match_id, seq), range/check constraints and match/innings/sequence index preserve core data shape. Player attribution is nullable to preserve unknown legacy facts. |
| teams (Team) | Stable string ID, unique team name and fictional marker. The migration seeds fictional demo teams only when the demo match exists. |
| players (Player) | Stable string ID, team FK, name, fictional marker, unique team/name and composite team/player identity. Demo players are explicitly labelled fictional. |
| match_players (MatchPlayer) | Stable string ID, match/team/player FKs, team side, optional batting/bowling order. Unique player-per-match and order constraints; player rows must belong to the referenced team. |
| predictions (Prediction) | Match and user FKs, innings, over, bucket, status, points, actual bucket and time. Unique (match_id,user_id,innings,over_number); checks constrain bucket/status/points. |
| over_results (OverResult) | Match FK, innings, over, runs and creation time; unique match/innings/over. Used to score predictions. |
| chat_messages (ChatMessage) | Match and user FKs, text up to 500 chars and timestamp. Indexed by match/user/time. |
| chat_attempts (ChatAttempt) | Match/user FKs and attempt timestamp; indexed for rate-window counting. |
| ball_commentary (BallCommentary) | One row per ball (ball_id primary/FK), text, ai/fallback source, attempt count and retry timestamps. |
| realtime_outbox (RealtimeOutbox) | Event kind, match/source IDs, attempts, retry/lease/published timestamps and lease token. Unique (kind, match_id, source_id) plus pending index. Writers insert an outbox record in the source transaction. |
| gemini_budget_state, gemini_reservations | Singleton cooldown/throttle state plus timestamped request reservations by kind, enforcing shared global and feature budgets across processes. |
| innings_summaries (InningsSummary) | Composite (match_id, innings) key, status, JSON statistics/highlights, attempt/retry state, updated time and source_version. |
| innings_summary_claims (InningsSummaryClaim) | Composite match/innings key, owner and expiry for recoverable work claims. |
| innings_history_versions (InningsHistoryVersion) | Composite match/innings key and monotonic version updated transactionally when ball history changes. Summary readers compare this watermark with saved source_version. |

Migrations build the schema progressively: match/user and ball storage, predictions, community, commentary, realtime outbox, Gemini budgets, summaries, summary claims, a summary scan index, history watermarks/baselines and player attribution. The latest migration in the checked-in source is 013_player_statistics, following 012_summary_watermark_baseline, 011_innings_history_watermark and 010_summary_scan_index. The applied revision of a deployed database is not verified here. Downgrading the summary table migration deletes saved summaries.

## Core workflows

### Authentication and role enforcement

POST /api/auth/signup validates an account, hashes its password with Argon2 via pwdlib, persists it as fan, then returns a signed access token. POST /api/auth/login verifies the hash and returns a token. get_current_user validates token signature/expiry and loads the user from PostgreSQL. Protected routes use this database-backed identity; require_admin checks the stored role server-side. Signup cannot create an administrator. The interactive backend/create_admin.py script can provision one only when run by a trusted operator against the intended database.

### Demo delivery generation and score calculation

The demo match is the only simulated match. backend/app/simulation.py creates synthetic deliveries while simulation_enabled is true, at roughly two-second intervals. A delivery transaction serializes match updates, computes legal-ball position and innings totals, inserts a Ball snapshot and prediction/outbox consequences, then commits. A wide/no-ball does not consume a legal-ball slot; byes/leg-byes do. An innings closes after the configured T20 limit (120 legal balls) or ten wickets. Sequence numbers continue across innings/cycles. API score endpoints read stored snapshots rather than recalculating a score from client state.

The simulator can be a standalone process or enabled under the API supervisor. It requires SIMULATOR_DATABASE_URL, a direct session-stable PostgreSQL connection to the same database/schema as DATABASE_URL; it probes database identity and session advisory locks. PostgreSQL advisory locks and the worker supervisor coordinate processes and retry failures. These safeguards do not prove a production worker is running.

### SportScore match discovery and detail

The browser calls `GET /api/cricket/live`, `GET /api/cricket/fixtures?date=YYYY-MM-DD` and `GET /api/cricket/match?slug=...` through the configured FastAPI base URL. FastAPI makes read-only requests to SportScore's public cricket live, fixtures and match endpoints. Process-local TTLs are 60 seconds, 5 minutes and 30 seconds respectively; concurrent cache misses for one key share a fetch. On provider errors the API serves a bounded-age cached response with `X-SportScore-Stale` and `X-SportScore-Fetched-At`, or a generic unavailable response with short failure coalescing. It does not require a provider key and does not save aggregate provider scores into PostgreSQL. Fixtures are requested for the selected date. Provider status is classified in the frontend; ambiguous statuses remain in the provider-status section. The current frontend mapper displays aggregate score/innings fields and does not render provider player scorecards, squads or delivery commentary; it reports these as unavailable.

### WebSocket replay and live delivery

A client connects to /ws?matchId=<id>&since=<last-seq>, sends the public protocol auth frame {"type":"auth"} (a token is optional for public ball events), then receives ready, ordered ball replay and live ball events. Optional authenticated chat streaming uses the krikbuzz.chat.v1 WebSocket subprotocol. The API captures a replay cutoff, buffers subscriber events, fetches stored rows in ascending sequence order, and catches up again when a queue overflows or a gap is detected. Reconnect with the last accepted seq to replay missed deliveries.

Each API process polls PostgreSQL for committed event rows while subscribers exist. Writers add outbox rows transactionally; a relay leases and publishes wake hints through optional Redis. Publication may repeat after lease expiry, so clients suppress duplicates by sequence/ID. PostgreSQL polling remains the recovery path for missing Redis notifications. This design is database-backed and is not a guarantee of multi-instance Redis fanout in a particular deployment.

### Predictions and leaderboard

Prediction options determine the next open innings/over. An authenticated fan can submit one bucket (0-5, 6-10, 11+) for that slot. Match-row locking and unique constraints prevent duplicate or late submissions racing the delivery writer. Completed overs produce OverResult; prediction scoring records pending/scored/void and points. Leaderboard aggregates points and correct picks from persisted results. One API caveat: GET /api/matches/{id}/prediction-results invokes result backfill and commits it, so this endpoint has a write side effect.

### Chat and moderation

Chat history is readable publicly, while posting requires an authenticated fan. Text is trimmed and limited to 1–500 characters. The backend counts attempts and rejects more than five attempts per user/match in ten seconds. It sends chat text to the Gemini moderation classifier; only accepted messages are stored, and message plus outbox row commit together. Provider failure can prevent posting. Chat history supports latest-50 and ID-based pages; WebSocket chat is opt-in via subprotocol.

### AI commentary, Ask the Match and summaries

backend/app/ai_service.py calls Google Gemini using server-side GEMINI_API_KEY and GEMINI_MODEL. Requests use constrained JSON/choice contracts. PostgreSQL-backed daily budgets, Ask reservation, per-minute throttle and cooldown are shared across processes.

- **Commentary:** an independent DB-polling worker selects committed deliveries without AI commentary in sequence order and attempts constrained Gemini wording for each one. It uses stored delivery facts and accepts only one of the verified options. It saves a clearly marked factual fallback when configuration, daily budget, throttle, provider or output validation prevents AI wording, and schedules retries. Simulator persistence and WebSocket fanout do not await this worker. Budgets and provider outages mean immediate AI wording cannot be guaranteed for every delivery.
- **Ask the Match:** the application derives supported answers from persisted delivery facts. Known questions can be answered locally; Gemini classifies/selects wording only from verified candidate answers. The submitted question is part of provider context. Unsupported stats return unavailable instead of fabricated player/fixture data.
- **Innings summaries:** worker detects completed innings, derives statistics and candidate highlights from ball history, and asks Gemini to select from those candidates. Summary claims have an expiry and can be reclaimed after a worker crash. Stored source-version watermarks invalidate a summary when ball history changes. Insufficient history and fallback statuses are explicit.

AI provider availability and successful generation are runtime properties and are not established merely by these source paths.

## Verification evidence

- Full backend suite against a disposable local PostgreSQL 18 cluster: **161 passed, 2 skipped**. The cluster was migrated to `013_player_statistics (head)` before the run. The 50-client ordered WebSocket test and simulator, player-statistics, auth, prediction, chat, worker and migration tests passed. Two Redis-dependent tests were skipped because no disposable Redis service was configured.
- Frontend Playwright suite: **43 passed**. SportScore fixtures/navigation/proxy-path tests use controlled responses; they establish client behavior, not external provider availability.
- Frontend TypeScript production build: **passed**, with two non-blocking React Router `use client` warnings.
- Unmocked local browser check: the frontend called only the local FastAPI proxy, which returned 503 because this environment could not open TCP 443 to `sportscore.com`. Real provider data display remains unverified here; this was a network limitation, not CORS.
- No production database, deployment or mutation was used for these checks.

## API structure

All REST routes are under /api; FastAPI interactive documentation is at /docs in a running environment.

| Route | Purpose / access |
| --- | --- |
| GET /api/health | HTTP process liveness response; does not verify database or workers. |
| GET /api/matches | List persisted match records. |
| POST /api/auth/signup, POST /api/auth/login | Create fan account / authenticate. |
| POST /api/matches/{id}/simulate | Admin-only simulator start/stop; demo match only. |
| POST /api/matches/{id}/finalize | Admin-only successful-chase finalization after stored history proves it; demo is rejected. |
| GET /api/matches/{id}/score | Latest stored score snapshot. |
| GET /api/matches/{id}/balls?since= | Ball rows after a sequence. |
| GET /api/matches/{id}/history?before=&limit= | Ascending page of older ball history. |
| GET /api/matches/{id}/prediction-options | Current prediction slot and bucket options. |
| POST /api/matches/{id}/predictions, GET /api/matches/{id}/predictions/me | Submit/read authenticated fan picks. |
| GET /api/matches/{id}/prediction-results | Read results; currently backfills and commits rows. |
| GET /api/matches/{id}/leaderboard | Aggregate standings. |
| GET /api/matches/{id}/chat, POST /api/matches/{id}/chat | Read chat / authenticated moderated post. |
| POST /api/matches/{id}/ask | Ask the Match; accepts a question in the request body. |
| GET /api/matches/{id}/commentary?since=&through= | Read stored ball commentary. |
| GET /api/matches/{id}/innings-summaries | Page completed-innings summaries. |
| GET /api/matches/{id}/innings/{innings}/summary | Read one innings summary. |
| GET /api/cricket/live | Cached read-only SportScore live feed. |
| GET /api/cricket/fixtures?date=YYYY-MM-DD | Cached read-only SportScore fixtures for the requested date. |
| GET /api/cricket/match?slug=... | Cached read-only SportScore match overview for the selected provider slug. |
| WS /ws?matchId=&since= | Ordered ball replay and live stream; optional chat subprotocol. |

There is no public endpoint to ingest a real-world scorecard or external ball feed.

## Security and reliability

- Passwords are hashed; tokens have expiry and are checked against current database user records. Admin actions check the stored role on the server.
- Pydantic request models reject invalid or extra fields for relevant write endpoints; database checks and uniqueness constraints enforce core invariants.
- Chat is length-limited, fan-authenticated and rate-limited before moderation. Moderation provider failure does not silently pass content.
- CORS and WebSocket origins use explicit configured origins; wildcard CORS is rejected.
- Demo and AI workers use PostgreSQL transactions/locks and supervised retries. Simulator direct-connection preflight checks database/schema identity and session lock behavior.
- Realtime outbox events are written with source changes. PostgreSQL replay/polling is durable; Redis is optional notification transport.
- AI prompts use stored delivery facts, user questions or chat text as described above. AI output is constrained for these features, but provider content and availability still require runtime verification.
- Simulator failure diagnostics log phase, exception type and SQLSTATE without raw driver messages, SQL, parameters or connection details.

## Trade-offs, limits and future work

### Current choices and limits

- PostgreSQL is durable storage and recovery log. This simplifies replay and scoring but puts polling, transaction locks, outbox relay and workers on the database; database capacity and connection pool sizing limit scale.
- SportScore integration is a server-side, read-only proxy with process-local caching. It keeps provider traffic out of the browser and does not create provider-backed database records. Cache entries are not shared across API instances.
- Sequence-based replay gives clients an ordered cursor and recovers missed events. It is scoped to each API process's subscriber queues; Redis sends wake hints, not ball payloads. Outbox retention and operating policy are still needed.
- The simulator is confined to demo; synthetic random deliveries demonstrate the feature without implying live coverage. Continuity depends on host uptime and correct worker/direct-database configuration.
- AI is an optional enhancement. Budgets and fallback records limit Gemini dependency, but provider quotas, cost, latency and output quality remain operational concerns.
- Only simulator deliveries created after migration 013 carry fictional demo batter/bowler attribution. Existing rows remain unattributed, and no real SportScore player stats or scorecard are imported.
- The prediction-results GET endpoint backfill write is a REST semantics concern and should move to a controlled scoring workflow or become read-only.

### Completed in source

- Fan login/signup and server-enforced admin checks.
- Persistent demo deliveries, score snapshots, predictions/results, chat, commentary and innings summaries.
- SportScore read-only live/fixture/match proxy and browser match discovery/detail using provider slugs.
- Fictional player attribution for demo deliveries and grounded top scorer, top wicket-taker, strike-rate and partnership answers when sufficient attributed history exists.
- Per-delivery AI commentary attempts through a separate background worker, with labelled factual fallback and retry scheduling.
- Ordered WebSocket replay/reconnect, transactional outbox and optional Redis wake notifications.
- Gemini-backed moderation and constrained AI features with budgets/fallback behavior.

### Planned or not verified

- Real-world SportScore fixture/live/detail reads are implemented through a proxy; persistence, player scorecards, squads and delivery-level commentary imports are not implemented.
- Production account provisioning and role verification: no usable test credentials were verified; public signup produces fans only.
- Current production AI calls, worker uptime, Redis topology and multi-instance behavior: not verified by source inspection.
- Full production end-to-end/accessibility audit and backend pytest run: not established by frontend tests/build.
- Real provider player statistics, player scorecards, squads and delivery-level commentary: unavailable in the mapped responses and not implemented. Demo player statistics use explicitly fictional identities.
