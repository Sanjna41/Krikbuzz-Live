import { test, expect, type Page, type WebSocketRoute } from "@playwright/test";
import type { Ball, Match } from "../src/types";

const match: Match = { id: "demo", team_a: "Demo Royals", team_b: "Demo Strikers",
  status: "live", is_demo: true };
const first: Ball = {
  seq: 1, match_id: "demo", innings: 1, over_number: 0, ball_number: 1,
  runs_off_bat: 4, extras: 0, extra_type: null, total_runs: 4, is_legal: true,
  is_wicket: false, wicket_type: null, timestamp: "2026-01-01T00:00:00Z",
  innings_runs: 4, innings_wickets: 0, legal_balls: 1, overs: "0.1", run_rate: 24,
};
const second: Ball = { ...first, seq: 2, ball_number: 2, runs_off_bat: 1,
  total_runs: 1, innings_runs: 5, legal_balls: 2, overs: "0.2", run_rate: 15 };

async function mockApi(page: Page, matches: Match[] = [match]) {
  await page.route("**/api/matches", route => route.fulfill({ json: matches }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: first } }));
  await page.route("**/api/matches/demo/history?limit=120", route =>
    route.fulfill({ json: { balls: [first], has_older: false } }));
  await page.route("**/api/matches/demo/prediction-options", route =>
    route.fulfill({ json: { buckets: ["0-5", "6-10", "11+"], target: { innings: 1, over: 1 } } }));
  await page.route("**/api/matches/demo/leaderboard", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/chat*", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/commentary?*", route => route.fulfill({ json: { commentary: [] } }));
}

async function mockSocket(page: Page, onConnect?: (ws: WebSocketRoute) => void) {
  await page.routeWebSocket("**/ws?*", ws => {
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") {
        ws.send(JSON.stringify({ type: "ready" }));
      }
    });
    onConnect?.(ws);
  });
}

test("home loads real response scores and labels simulated matches", async ({ page }) => {
  await mockApi(page);
  await mockSocket(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /EVERY BALL/ })).toBeVisible();
  await expect(page.getByText("SIMULATED DEMO", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("4/0", { exact: true }).first()).toBeVisible();
  await page.getByRole("link", { name: "View details" }).click();
  await expect(page.getByRole("heading", { name: "Demo Royals vs Demo Strikers" })).toBeVisible();
  await expect(page.getByText("FOUR", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Live scoreboard" })).toContainText("24.00");
});

test("live events update snapshots, ignore duplicates, and resume after disconnect", async ({ page }) => {
  await mockApi(page);
  const sockets: WebSocketRoute[] = [];
  const urls: string[] = [];
  await mockSocket(page, ws => { sockets.push(ws); urls.push(ws.url()); });
  await page.goto("/matches/demo");
  await expect(page.getByRole("status").filter({ hasText: /^LIVE$/ })).toBeVisible();
  expect(new URL(urls[0]).searchParams.get("since")).toBe("1");
  sockets[0].send(JSON.stringify({ type: "ball", ...second }));
  sockets[0].send(JSON.stringify({ type: "ball", ...second }));
  await expect(page.getByRole("region", { name: "Live scoreboard" })).toContainText("5/0");
  await expect(page.getByText("1 run", { exact: true })).toHaveCount(1);
  await sockets[0].close();
  await expect(page.getByText("RECONNECTING", { exact: true })).toBeVisible();
  await expect.poll(() => urls.length).toBeGreaterThan(1);
  expect(new URL(urls[1]).searchParams.get("since")).toBe("2");
  sockets[1].send(JSON.stringify({ type: "ball", ...second }));
  await expect(page.getByText("1 run", { exact: true })).toHaveCount(1);
});

test("loading, error, retry and empty states", async ({ page }) => {
  let resolveRequest!: () => void;
  const gate = new Promise<void>(resolve => { resolveRequest = resolve; });
  let calls = 0;
  await page.route("**/api/matches", async route => {
    calls++;
    if (calls === 1) { await gate; await route.fulfill({ status: 500 }); }
    else await route.fulfill({ json: [] });
  });
  await page.goto("/");
  await expect(page.getByText("Loading matches…")).toBeVisible();
  resolveRequest();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("region", { name: "The Match Centre" })
    .getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("No matches available")).toBeVisible();
});

test("mobile navigation and match layout stay within viewport", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await mockApi(page);
  await mockSocket(page);
  await page.goto("/");
  await expect(page.getByText("SIMULATED DEMO", { exact: true }).first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: testInfo.outputPath("mobile-home.png"), fullPage: true });
  await page.getByRole("link", { name: "View details" }).click();
  await expect(page.getByRole("heading", { name: "Ball-by-ball feed" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: testInfo.outputPath("mobile-match.png"), fullPage: true });
});

test("offline status changes and the feed reconnects when online", async ({ page, context }) => {
  await mockApi(page);
  const urls: string[] = [];
  await mockSocket(page, ws => { urls.push(ws.url()); });
  await page.goto("/matches/demo");
  await expect(page.getByRole("status").filter({ hasText: /^LIVE$/ })).toBeVisible();
  await context.setOffline(true);
  await expect(page.getByText("DISCONNECTED", { exact: true })).toBeVisible();
  await context.setOffline(false);
  await expect.poll(() => urls.length).toBeGreaterThan(1);
  await expect(page.getByRole("status").filter({ hasText: /^LIVE$/ })).toBeVisible();
  expect(new URL(urls.at(-1)!).searchParams.get("since")).toBe("1");
});

test("earlier score history loads without losing live deliveries", async ({ page }) => {
  await mockApi(page);
  await page.route("**/api/matches/demo/history?limit=120*", route => {
    const url = new URL(route.request().url());
    return route.fulfill({ json: url.searchParams.has("before")
      ? { balls: [first], has_older: false }
      : { balls: [second], has_older: true } });
  });
  await mockSocket(page);
  await page.goto("/matches/demo");
  await expect(page.getByText("1 run", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Load earlier deliveries" }).click();
  await expect(page.getByText("FOUR", { exact: true })).toBeVisible();
  await expect(page.getByText("1 run", { exact: true })).toBeVisible();
});

test("mobile menu and coming-soon navigation work", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await mockSocket(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Open menu" }).click();
  await page.getByRole("navigation", { name: "Mobile navigation" })
    .getByRole("link", { name: /Predictions/ }).click();
  await expect(page.getByRole("heading", { name: "Predictions" })).toBeVisible();
  const panel = page.getByRole("region", { name: "Predict the next over" });
  await expect(panel.getByRole("heading", { name: "Predict the next over" })).toBeVisible();
  await expect(panel.getByRole("link", { name: "Sign in to predict" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Leaderboard" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
});
