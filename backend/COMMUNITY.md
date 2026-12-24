# Chat and Ask the Match

Apply the database migration with `alembic upgrade head` before starting the
updated backend. Set `GEMINI_API_KEY` in the backend environment to enable
moderation and question classification. `GEMINI_MODEL` can override the
default model. Keep the key out of frontend settings and source control.

Chat submissions use the existing Bearer authentication. Each user may make
five attempts per match in ten seconds. Messages are saved only after Gemini
approves them. If the provider is unavailable or unconfigured, the submission
returns 503 and is not published.

Ask the Match classifies the question, then builds its answer from stored
delivery data. Player statistics are unavailable because deliveries do not
record player identities. The service reports unavailable statistics rather
than estimating them.

The public WebSocket endpoint streams score data without an authentication
message. It still sends the existing ready message before replay and live
ball events.
