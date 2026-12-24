# Over predictions

Apply the new migration with `alembic upgrade head` from the backend directory.
The API uses innings numbered from 1 and overs numbered from 0, matching stored
deliveries. The interface displays overs starting from 1.

Fans can predict the next unstarted over using `0-5`, `6-10`, or `11+`.
Before the first delivery, the first over is open. A wide or no-ball starts
an over and locks it even though it does not count as a legal ball.
An innings ending early scores its final partial over and voids predictions
for any unplayed overs in that innings.

The submission and delivery paths lock the same match row. Completed-over
results and points are saved in the delivery transaction. An exact bucket earns
10 points, an adjacent bucket earns 3, and the remaining bucket earns 0.
Leaderboard ties share a rank, with subsequent ranks following competition
ranking (1, 1, 3). Results from before the migration can be populated through
the prediction-results endpoint.

Public endpoints under `/api/matches/{id}` are `prediction-options`,
`prediction-results`, and `leaderboard`. Fans submit with
`POST /predictions` using `{"innings":1,"over":0,"bucket":"6-10"}` and
view their own entries with `GET /predictions/me`. Both require the existing
bearer authentication.
