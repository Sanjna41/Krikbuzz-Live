import { test, expect, type Page, type WebSocketRoute } from "@playwright/test";
import type { Ball } from "../src/types";

const match = { id: "demo", team_a: "Royals", team_b: "Strikers", status: "live", is_demo: true };
const first: Ball = {
  seq: 1, match_id: "demo", innings: 1, over_number: 0, ball_number: 1,
  runs_off_bat: 1, extras: 0, extra_type: null, total_runs: 1, is_legal: true,
  is_wicket: false, wicket_type: null, timestamp: "2026-01-01T00:00:00Z",
  innings_runs: 1, innings_wickets: 0, legal_balls: 1, overs: "0.1", run_rate: 6,
};
const nextBall = (seq: number): Ball => ({
  ...first, seq, ball_number: seq, innings_runs: seq, legal_balls: seq, overs: `0.${seq}`,
});
const options = (over: number) => ({ buckets: ["0-5", "6-10", "11+"], target: { innings: 1, over } });

async function setup(page: Page, saved: () => unknown[] = () => []) {
  const sockets: WebSocketRoute[] = [];
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: first } }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [first], has_older: false } }));
  await page.route("**/api/matches/demo/leaderboard", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/predictions/me", route => route.fulfill({ json: saved() }));
  await page.route("**/api/matches/demo/chat*", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/commentary?*", route => route.fulfill({ json: { commentary: [] } }));
  await page.route("**/api/auth/login", route => route.fulfill({ json: {
    token: "test-session", user: { id: 1, name: "Fan", email: "fan@example.com", role: "fan" },
  } }));
  await page.routeWebSocket("**/ws?*", ws => {
    sockets.push(ws);
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth")
        ws.send(JSON.stringify({ type: "ready" }));
    });
  });
  await page.goto("/login");
  await page.getByLabel("Email address").fill("fan@example.com");
  await page.getByLabel("Password").fill("test-password");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByText("Hi, Fan").first()).toBeVisible();
  return sockets;
}

async function openPredictions(page: Page) {
  await page.getByRole("navigation", { name: "Main navigation" })
    .getByRole("link", { name: "Predictions" }).click();
  return page.getByRole("region", { name: "Predict the next over" });
}

async function openMatch(page: Page) {
  await page.getByRole("link", { name: "View match", exact: true }).click();
  await expect(page.getByRole("region", { name: "Live scoreboard" }).getByText("LIVE", { exact: true })).toBeVisible();
  return page.getByRole("region", { name: "Predict the next over" });
}

test("a closed over refreshes immediately and the next prediction can be submitted", async ({ page }) => {
  // Hold the normal polling timer so only the conflict can trigger this refresh.
  await page.addInitScript(() => {
    const interval = window.setInterval.bind(window);
    window.setInterval = ((handler: TimerHandler, delay?: number, ...args: unknown[]) =>
      delay === 4000 ? 0 : interval(handler, delay, ...args)) as typeof window.setInterval;
  });
  let optionCalls = 0;
  const submitted: unknown[] = [];
  const saved: unknown[] = [];
  await page.route("**/api/matches/demo/prediction-options", route =>
    route.fulfill({ json: options(++optionCalls === 1 ? 1 : 2) }));
  await page.route("**/api/matches/demo/predictions", async route => {
    submitted.push(route.request().postDataJSON());
    if (submitted.length === 1)
      await route.fulfill({ status: 409, json: { detail: "This over is not open for predictions" } });
    else {
      const prediction = {
        id: 1, innings: 1, over_number: 2, bucket: "6-10", status: "pending", points: null, actual_bucket: null,
      };
      saved.push(prediction);
      await route.fulfill({ status: 201, json: prediction });
    }
  });
  await setup(page, () => saved);
  const panel = await openPredictions(page);
  await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
  await panel.getByLabel("0-5").check();
  await panel.getByRole("button", { name: "Submit prediction" }).click();
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  await expect(panel.getByRole("status")).toHaveText("The previous over has started. The prediction target has moved forward.");
  await expect(panel.getByRole("button", { name: "Submit prediction" })).toBeDisabled();
  await panel.getByLabel("6-10").check();
  await panel.getByRole("button", { name: "Submit prediction" }).click();
  await expect(panel.getByText("Prediction submitted.")).toBeVisible();
  await expect(panel.getByText("Your prediction · 6-10 runs · pending")).toBeVisible();
  expect(submitted).toEqual([{ innings: 1, over: 1, bucket: "0-5" }, { innings: 1, over: 2, bucket: "6-10" }]);
  expect(optionCalls).toBe(2);
});

test("ball updates coalesce while an options request is in flight", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", async route => {
    const call = ++calls;
    if (call === 1) await gate;
    await route.fulfill({ json: options(call === 1 ? 1 : 2) });
  });
  const sockets = await setup(page);
  const panel = await openMatch(page);
  await expect.poll(() => calls).toBe(1);
  try {
    sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
    sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(3) }));
    await expect(page.getByRole("region", { name: "Live scoreboard" })).toContainText("3/0");
    expect(calls).toBe(1);
  } finally { release(); }
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  expect(calls).toBeGreaterThanOrEqual(2);
});

test("a forced refresh cancels superseded options and stats requests", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  let boards = 0;
  await page.route("**/api/matches/demo/prediction-options", async route => {
    const call = ++calls;
    if (call === 2) await gate;
    try { await route.fulfill({ json: options(call <= 2 ? 1 : 2) }); } catch { /* cancelled */ }
  });
  await page.route("**/api/matches/demo/predictions", route =>
    route.fulfill({ status: 409, json: { detail: "This over is not open for predictions" } }));
  const sockets = await setup(page);
  await page.route("**/api/matches/demo/leaderboard", async route => {
    const call = ++boards;
    if (call === 2) await gate;
    try { await route.fulfill({ json: [] }); } catch { /* cancelled */ }
  });
  const panel = await openMatch(page);
  await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
  await expect.poll(() => boards).toBe(1);
  sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
  await expect.poll(() => calls).toBe(2);
  await expect.poll(() => boards).toBe(2);
  try {
    const optionsCancelled = page.waitForEvent("requestfailed", r => r.url().includes("/prediction-options"));
    const statsCancelled = page.waitForEvent("requestfailed", r => r.url().includes("/leaderboard"));
    await panel.getByLabel("11+").check();
    await panel.getByRole("button", { name: "Submit prediction" }).click();
    await Promise.all([optionsCancelled, statsCancelled]);
    await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
    await expect(panel.getByRole("status")).toHaveText("The previous over has started. The prediction target has moved forward.");
  } finally { release(); }
});

test("a hung options request times out and queued polling recovers", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", async route => {
    const call = ++calls;
    if (call === 1) await gate;
    try { await route.fulfill({ json: options(call === 1 ? 1 : 2) }); } catch { /* timed out */ }
  });
  await setup(page);
  const panel = await openPredictions(page);
  try {
    await expect.poll(() => calls, { timeout: 15000 }).toBeGreaterThanOrEqual(2);
    await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  } finally { release(); }
});

test("a failed conflict refresh recovers its notice on a later refresh", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", route => {
    const call = ++calls;
    return call === 2 ? route.fulfill({ status: 503, json: { detail: "Unavailable" } })
      : route.fulfill({ json: options(call === 1 ? 1 : 2) });
  });
  await page.route("**/api/matches/demo/predictions", route =>
    route.fulfill({ status: 409, json: { detail: "This over is not open for predictions" } }));
  const sockets = await setup(page);
  const panel = await openMatch(page);
  await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
  await panel.getByLabel("0-5").check();
  await panel.getByRole("button", { name: "Submit prediction" }).click();
  await expect(panel.getByRole("alert")).toContainText("Unavailable");
  sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  await expect(panel.getByRole("status")).toHaveText("The previous over has started. The prediction target has moved forward.");
  await expect(panel.getByRole("alert")).toHaveCount(0);
});

test("a later response cannot move the target backwards", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", route => {
    const call = ++calls;
    return route.fulfill({ json: options(call === 1 ? 2 : 1) });
  });
  const sockets = await setup(page);
  const panel = await openMatch(page);
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  const response = page.waitForResponse(r => r.url().includes("/prediction-options"));
  sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
  await (await response).finished();
  await expect.poll(() => calls).toBeGreaterThanOrEqual(2);
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
  await expect(panel.getByText("Innings 1 · Over 2")).toHaveCount(0);
});


test("a transient null target cannot clear a valid target", async ({ page }) => {
  let release!: () => void;
  const confirmation = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", async route => {
    const call = ++calls;
    if (call === 3) await confirmation;
    await route.fulfill({ json: call === 2
      ? { buckets: ["0-5", "6-10", "11+"], target: null }
      : options(call === 1 ? 1 : 2) });
  });
  const sockets = await setup(page);
  const panel = await openMatch(page);
  await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
  sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
  try {
    await expect.poll(() => calls).toBe(3);
    await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
    await expect(panel.getByText("No upcoming over is open for predictions.")).toHaveCount(0);
  } finally { release(); }
  await expect(panel.getByText("Innings 1 · Over 3")).toBeVisible();
});

test("a confirmed null target clears the previous prediction window", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/matches/demo/prediction-options", route => {
    const call = ++calls;
    return route.fulfill({ json: call === 1 ? options(1)
      : { buckets: ["0-5", "6-10", "11+"], target: null } });
  });
  const sockets = await setup(page);
  const panel = await openMatch(page);
  await expect(panel.getByText("Innings 1 · Over 2")).toBeVisible();
  sockets.at(-1)!.send(JSON.stringify({ type: "ball", ...nextBall(2) }));
  await expect(panel.getByText("No upcoming over is open for predictions.")).toBeVisible();
  await expect(panel.getByText("Innings 1 · Over 2")).toHaveCount(0);
  expect(calls).toBeGreaterThanOrEqual(3);
});
