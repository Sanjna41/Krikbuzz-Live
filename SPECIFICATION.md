# PROJECT: KRIKBUZZ LIVE
## Complete Project Requirements and Step-by-Step AI Development Instructions

Act as a senior full-stack developer, software architect, database designer, and technical mentor.

I am building a project called **Krikbuzz Live**. I want you to help me build a complete, functional, responsive, real-time cricket platform.

This is a serious project. I want to implement all mandatory requirements, all good-to-have features, and all bonus features. Do not build only a UI prototype. The backend, database, APIs, real-time communication, authentication, AI functionality, and frontend must work together.

I am a student and want to understand the project properly so that I can explain its architecture, decisions, and working in a technical interview.

---

# PART 1: PROBLEM STATEMENT

## Problem: Krikbuzz Live – Real-Time Cricket Experience and Fan Engagement Platform

Traditional live cricket platforms mainly provide live scores, commentary, and match statistics. However, they often provide limited interactive experiences for fans.

Fans may want to:
- Follow every ball in real time.
- Understand match situations through AI-generated commentary.
- Predict the runs scored in the next over.
- Compete with other fans through a live leaderboard.
- Discuss the match through live chat.
- Ask questions about the current match using natural language.
- Receive notifications about important match events.
- Access scorecards even when temporarily offline.

The challenge is to develop a real-time cricket platform that combines live match updates, fan engagement, AI-powered cricket intelligence, and reliable data synchronization.

## Proposed solution

Krikbuzz Live is a mobile-first web application that provides:

1. Real-time cricket scores and ball-by-ball updates.
2. Live scoreboard and match statistics.
3. AI-generated commentary for every delivery.
4. Next-over run predictions by registered users.
5. A live leaderboard with points.
6. Fan-to-fan real-time chat with AI moderation.
7. Ask the Match – an AI assistant that answers questions using actual stored match data.
8. An always-running simulated demo match.
9. Integration with an external cricket data provider for real matches, if a suitable API is available.
10. AI-generated innings summaries.
11. Browser push notifications for wickets.
12. PWA support and offline scorecard access.
13. Voice-based Ask the Match functionality.

The application must be reliable, secure, responsive, and capable of serving multiple connected users simultaneously.

---

# PART 2: TECHNOLOGY STACK

Use the following technology stack unless an existing project structure requires a justified adjustment.

## Frontend
- React.js
- Vite
- JavaScript or TypeScript (prefer TypeScript for a new project)
- HTML5
- CSS3
- Bootstrap 5 or a clean responsive CSS design system
- React Router
- Fetch API or Axios
- WebSocket API
- Progressive Web App (PWA)
- Service Worker

## Backend
- Python
- FastAPI
- Pydantic for validation
- SQLAlchemy ORM
- Alembic for database migrations
- REST APIs
- Native FastAPI WebSockets
- JWT authentication
- bcrypt password hashing

## Database and real-time infrastructure
- PostgreSQL as the primary persistent database.
- Redis Pub/Sub for communication between multiple backend instances.
- Redis-backed rate limiting where appropriate.

PostgreSQL must remain the source of truth for persistent match data.

## AI integration
Use Gemini API as the preferred LLM provider.

Keep AI integration modular so that another provider can be added later if needed.

AI features:
- Ball-by-ball commentary.
- Ask the Match.
- Chat moderation.
- Innings summary.

Keep API keys in backend environment variables. Never expose API keys in frontend code or GitHub.

## External cricket data
An external cricket API may be integrated for real matches.

Before selecting a provider:
- Check whether it provides ball-by-ball data.
- Check its update frequency.
- Check free-tier limits and pricing.
- Check API reliability and licensing restrictions.
- Do not assume that a provider supplies real-time ball-by-ball updates without verifying it.

External cricket API integration is additional functionality. It must never replace the mandatory demo simulator.

## Deployment
Preferred deployment:
- Frontend: Vercel.
- Backend: Render or another suitable platform.
- Database: Managed PostgreSQL.
- Redis: Managed Redis.

Before deployment, verify that the selected hosting platform supports persistent background processes, WebSockets, Redis connectivity, and the required number of backend instances.

Do not deploy a simulator separately on every API worker. Prevent duplicate simulators.

---

# PART 3: SYSTEM ARCHITECTURE

Use this architecture:

React/Vite Frontend
        |
        | REST API + WebSocket
        |
FastAPI Backend
        |
        |---------------- PostgreSQL
        |                   |
        |                   Stores users, matches,
        |                   balls, predictions,
        |                   chat, commentary
        |
        |---------------- Redis Pub/Sub
        |                   |
        |                   Coordinates realtime
        |                   events across instances
        |
        |---------------- Gemini API
        |                   |
        |                   AI commentary,
        |                   Ask the Match,
        |                   moderation, summaries
        |
        |---------------- Demo Match Simulator
        |
        |---------------- External Cricket API
                            Optional real matches

The frontend must never directly access PostgreSQL, Redis, or private AI API keys.

## Important architecture decisions

1. PostgreSQL is the permanent source of truth.
2. Every delivery must be stored before being broadcast.
3. Redis distributes events between multiple backend instances.
4. WebSockets deliver live events to connected fans.
5. REST APIs handle normal requests such as authentication, predictions, and match queries.
6. AI processing must not block the live match feed.
7. The demo simulator must run independently of frontend connections.
8. Only one active simulator should generate a particular demo match.
9. Use a dedicated simulator process or reliable distributed leader lock to prevent duplicate generation across instances.
10. Design the application so that the external cricket provider can be added without changing the core scoreboard and prediction logic.

---

# PART 4: USER ROLES AND AUTHENTICATION

Implement two roles:

### Fan
- Sign up and log in.
- View matches.
- Follow live scores.
- View ball-by-ball commentary.
- Submit predictions.
- View leaderboard.
- Send chat messages.
- Ask questions about the match.
- Receive wicket notifications.

### Admin
- All appropriate administrative match controls.
- Access the protected simulation endpoint.
- Manage demo match simulation where appropriate.

Requirements:
- Signup using name, email, and password.
- Login using email and password.
- Store hashed passwords, never plain-text passwords.
- Use JWT authentication.
- Validate tokens on protected routes.
- Enforce roles on the backend, not only through frontend visibility.
- A fan must never be able to access admin-only functionality.
- Return appropriate HTTP status codes for authentication and authorization failures.

---

# PART 5: REQUIRED API CONTRACT

Implement the following API endpoints with the specified request and response formats.

### 1. Health check

GET /api/health

Expected response:

{
  "status": "ok"
}

### 2. Signup

POST /api/auth/signup

Request:

{
  "email": "fan@example.com",
  "password": "password",
  "name": "Fan Name"
}

Response:

{
  "token": "...",
  "user": {
    "id": "...",
    "email": "...",
    "name": "...",
    "role": "fan"
  }
}

### 3. Login

POST /api/auth/login

Request:

{
  "email": "fan@example.com",
  "password": "password"
}

Response:

{
  "token": "...",
  "user": {
    "id": "...",
    "email": "...",
    "name": "...",
    "role": "fan"
  }
}

### 4. List matches

GET /api/matches

Return available matches, including the mandatory demo match.

### 5. Fetch balls

GET /api/matches/:id/balls?since=<seq>

Return every ball whose sequence number is greater than the supplied sequence number.

Expected structure:

{
  "balls": []
}

### 6. WebSocket live updates

/ws?matchId=<id>&since=<seq>

Every delivery event must contain:

{
  "type": "ball",
  "seq": 1
}

The actual event must also contain the corresponding ball information.

Sequence numbers must increase.

### 7. Submit prediction

POST /api/matches/:id/predictions

Request:

{
  "innings": 1,
  "over": 5,
  "bucket": "6-10"
}

Valid buckets:
- 0-5
- 6-10
- 11+

### 8. Leaderboard

GET /api/matches/:id/leaderboard

Return users and their prediction scores.

### 9. Fan chat

POST /api/matches/:id/chat

Request:

{
  "text": "Great shot!"
}

### 10. Ask the Match

POST /api/matches/:id/ask

Request:

{
  "question": "How many runs has the team scored?"
}

Response:

{
  "answer": "..."
}

### 11. Admin simulation control

POST /api/matches/:id/simulate

This endpoint must be admin-only.

All endpoints must have correct validation, error responses, and authentication requirements.

---

# PART 6: MANDATORY FUNCTIONAL REQUIREMENTS

## M1. Authentication and roles
- Signup and login.
- Secure password hashing.
- JWT-based authentication.
- Fan and admin roles.
- Backend role enforcement.
- Protected admin simulation endpoint.

## M2. Live match feed and scoreboard
- Every delivery must be stored in PostgreSQL.
- Every delivery must have a unique, increasing sequence number within its match.
- Display runs, wickets, overs, run rate, and current match information.
- Handle legal deliveries correctly.
- Wides and no-balls must not increment the legal-ball count.
- Account for extras and wickets.
- Maintain accurate innings and over information.
- Scoreboard must reflect the latest stored ball.

### Mandatory demo match

Create a match with ID `demo`.

It must:
- Run continuously.
- Generate at least one ball every 3 seconds.
- Continue running without users being connected.
- Persist every generated delivery.
- Support repeated simulation cycles or innings transitions.
- Be clearly labelled as a simulated/demo match.
- Never be presented as an actual real-world match.

## M3. Real-time communication
- Use WebSockets.
- Broadcast every new ball to all connected fans.
- Target delivery within one second.
- Support at least 50 simultaneous connected clients in testing.
- Support reconnecting clients using their last received sequence number.
- Send every missed ball in order before sending new live events.
- Prevent missed events, duplicate events, and out-of-order events.

Important: Avoid a replay race condition.

The backend must ensure that a ball generated while a reconnecting client is receiving its missed balls is not lost. Register the connection, establish a replay cutoff, buffer new events, replay stored events through the cutoff, then deliver buffered events in order before continuing live delivery.

## M4. Prediction system
Before every over begins, fans can predict the total runs in the next over.

Buckets:
- 0-5 runs.
- 6-10 runs.
- 11+ runs.

Rules:
- One prediction per fan per innings and over.
- Predictions lock when the relevant over starts.
- The backend must enforce locking.
- Exact prediction: 10 points.
- Adjacent prediction: 3 points.
- Incorrect prediction: 0 points.
- Update leaderboard scores after the over is completed.
- Prevent duplicate submissions using database constraints and transaction-safe validation.

## M5. Fan chat
- Fans can send live messages.
- Messages are stored persistently.
- Messages are broadcast in real time.
- Maximum 5 messages per user in 10 seconds.
- AI moderation must check messages before broadcasting.
- Abusive messages must be rejected with HTTP 422.
- Do not broadcast rejected messages.
- Handle AI provider failures safely and consistently.

## M6. AI functionality

### A. Ball-by-ball commentary
- Generate one line of AI commentary for every ball.
- Generate commentary only from actual stored ball information.
- Commentary must not invent runs, wickets, or match events.
- Commentary generation must not block the live scoreboard or WebSocket event.
- Store commentary against the corresponding ball.
- Provide a reliable retry or fallback mechanism if AI generation fails.

### B. Ask the Match
- Answer natural-language questions about the current match.
- Retrieve actual facts from PostgreSQL.
- Use AI to formulate an understandable answer.
- Never invent scores, statistics, player information, or match events.
- Refuse questions that cannot be answered from available data.
- Clearly distinguish unavailable information from a score of zero.

### C. AI chat moderation
- Moderate messages before they are broadcast.
- Reject abusive or prohibited messages.

### D. Innings summary
At the end of each innings:
- Generate an AI summary.
- Include exactly three meaningful highlights.
- Base highlights on stored match data.
- Avoid invented statistics.

## M7. Product quality
- Mobile-first responsive interface.
- Loading states.
- Empty states.
- Error states.
- Useful user feedback.
- Keyboard accessibility.
- Screen-reader basics.
- Clear navigation.
- Proper handling of disconnected WebSockets.
- Reconnection indicators.
- Secure handling of user sessions.

---

# PART 7: GOOD-TO-HAVE FEATURES

These are part of the target project, not features to silently skip.

## G1. Redis Pub/Sub
- Integrate Redis Pub/Sub.
- Support multiple FastAPI instances.
- Ensure that a ball generated on one instance reaches fans connected to another instance.
- PostgreSQL remains the source of truth.
- Handle Redis disconnections and reconnection safely.

## G2. AI innings summary
- Generate three highlights when an innings ends.
- Store the summary.
- Display it in the match interface.

---

# PART 8: BONUS FEATURES

## Bonus 1: Wicket push notifications
- Support browser push notifications.
- Allow fans to subscribe.
- Notify subscribers when a wicket occurs.
- Prevent duplicate notifications for the same wicket.
- Respect notification permissions.

## Bonus 2: PWA and offline scorecard
- Make the application installable.
- Add a service worker.
- Cache the application shell.
- Cache the latest scorecard.
- Show an offline indicator.
- Synchronize updates after reconnection.
- Never show stale data as if it were live.

## Bonus 3: Voice Ask the Match
- Support voice input using browser speech recognition where available.
- Send recognized text to the Ask the Match API.
- Read answers aloud using speech synthesis.
- Keep normal text input as a fallback.
- Show a clear unsupported-browser message if necessary.

---

# PART 9: WHITEBOARD BUILD WORKFLOW

Work in the following order.

Do not jump to later steps without my confirmation.

## STEP 1: Backend foundation
What to do:
- Set up FastAPI.
- Configure PostgreSQL.
- Create database connection and initial models.
- Configure environment variables.
- Implement GET /api/health and GET /api/matches.

How to test:
- Start the backend.
- Call both endpoints.
- Confirm the database connection.

Expected result:
- Backend starts successfully and returns the required responses.

## STEP 2: Authentication and roles
What to do:
- Implement signup and login.
- Add password hashing and JWT.
- Implement fan/admin roles.
- Protect admin-only routes.

How to test:
- Create fan and admin accounts.
- Test login.
- Attempt admin operations using both roles.

Expected result:
- Authentication works and role restrictions are enforced.

## STEP 3: Demo match and ball storage
What to do:
- Implement the independent demo simulator.
- Generate at least one ball every 3 seconds.
- Store all balls with increasing sequence numbers.
- Handle runs, extras, wickets, legal balls, and innings.

How to test:
- Start the backend without opening the frontend.
- Verify new balls are continuously saved.
- Verify sequence numbers and scoreboard calculations.

Expected result:
- Demo match ID `demo` runs continuously and stores correct ball data.

## STEP 4: Live WebSocket connection
What to do:
- Implement the WebSocket endpoint.
- Broadcast live balls.
- Implement missed-ball replay and safe reconnection.
- Ensure replay happens before new live events.

How to test:
- Open two clients.
- Disconnect one.
- Wait for multiple deliveries.
- Reconnect using the last sequence number.

Expected result:
- Both clients receive updates, and the reconnecting client receives every missed delivery in order.

## STEP 5: Live scoreboard and feed
What to do:
- Build the React frontend.
- Add match page, scoreboard, and ball-by-ball feed.
- Display runs, wickets, overs, and run rate.
- Add loading, empty, and error states.

How to test:
- Open the match page.
- Compare the frontend score with database records.
- Check wides and no-balls.

Expected result:
- The frontend displays accurate live scores.

## STEP 6: Over prediction system
What to do:
- Implement prediction API and database model.
- Add prediction buckets.
- Enforce one prediction per user per over.
- Lock predictions at over start.
- Calculate points and leaderboard.

How to test:
- Submit predictions from multiple accounts.
- Try duplicate and late submissions.
- Complete an over and check scores.

Expected result:
- Prediction locking and scoring work correctly.

## STEP 7: Fan chat and moderation
What to do:
- Implement persistent chat.
- Add real-time message broadcasting.
- Add AI moderation.
- Enforce the 5-messages-per-10-seconds limit.

How to test:
- Send normal and abusive messages.
- Send more than five messages within ten seconds.
- Check HTTP responses and broadcasts.

Expected result:
- Valid messages appear live; rejected messages are not broadcast.

## STEP 8: AI match intelligence
What to do:
- Add asynchronous commentary for every ball.
- Implement Ask the Match using stored match data.
- Add unsupported-question refusal.
- Add AI failure handling.

How to test:
- Check commentary records for each ball.
- Ask factual and unsupported questions.
- Confirm live updates are not delayed by AI processing.

Expected result:
- AI functionality works without blocking the live match.

## STEP 9: Redis and multi-instance realtime
What to do:
- Integrate Redis Pub/Sub.
- Connect multiple FastAPI instances.
- Distribute ball and chat events across instances.

How to test:
- Connect clients to different backend instances.
- Verify they receive the same events.

Expected result:
- Multi-instance real-time delivery works.

## STEP 10: Innings summary and PWA

---

# PART 10: HOMEPAGE UI/UX REQUIREMENTS

## Design direction

Build a professional, responsive cricket homepage inspired by Cricbuzz's layout and usability. Create an original Krikbuzz Live identity. Do not copy Cricbuzz branding, logos, or exact design.

## Homepage layout

1. **Top Navigation Bar** — Krikbuzz Live logo, Home, Live Scores, Matches, Predictions, Leaderboard, and Login/Profile.
2. **Live Matches Section** — Match cards showing team names, logos or initials, scores, wickets, overs, and match status.
3. **Featured Live Match** — Prominent scoreboard with current innings, score, run rate, wickets, and overs.
4. **Ball-by-Ball Commentary** — Real-time delivery updates displayed in chronological order.
5. **Predictions Section** — Fans predict the next over's runs using exactly three buckets, 0-5, 6-10, and 11+.
6. **Fan Zone** — Match-specific live chat and fan leaderboard.
7. **Ask the Match** — AI-powered question-and-answer section.
8. **Match Highlights** — AI-generated innings summaries and important moments.

## Design and functionality

- Mobile-first, responsive layout with professional cricket-focused visual design.
- Clear visual hierarchy and easy navigation.
- Immediately noticeable live match status.
- Loading, empty, offline, and error states.
- Accessible controls and readable typography.
- Use backend APIs and WebSockets for real data. Do not hardcode live scores.
- Clearly label the mandatory `demo` match **SIMULATED LIVE MATCH**.
- Keep sections modular so they can be developed and tested independently.
- Buttons and sections must work with the actual backend features. Do not create decorative or non-functional UI elements.

## Development checkpoints

Step 5 covers the homepage, scoreboard, match cards, and commentary. Steps 6, 7, and 8 integrate predictions and leaderboard, chat, and Ask the Match respectively. Step 10 integrates innings summaries and offline scorecards. The remaining bonus requirements remain in scope under Part 8.

All original requirements, API contracts, test expectations, and approval checkpoints remain in force.

---

## Specification provenance

The supplied original text ends at the Step 10 heading. Its requirements through Part 8 define the remaining features. Any further original workflow text can be appended when supplied.
