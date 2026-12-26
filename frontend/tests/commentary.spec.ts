import { test, expect, type WebSocketRoute } from "@playwright/test";
import type { Ball } from "../src/types";

const match = { id: "demo", team_a: "Royals", team_b: "Strikers", status: "live", is_demo: true };
const first: Ball = { seq: 1, match_id: "demo", innings: 1, over_number: 0, ball_number: 1,
  runs_off_bat: 4, extras: 0, extra_type: null, total_runs: 4, is_legal: true, is_wicket: false,
  wicket_type: null, timestamp: "2026-01-01T00:00:00Z", innings_runs: 4, innings_wickets: 0,
  legal_balls: 1, overs: "0.1", run_rate: 24 };
const second: Ball = { ...first, seq: 2, ball_number: 2, runs_off_bat: 1, total_runs: 1,
  innings_runs: 5, legal_balls: 2, overs: "0.2", run_rate: 15 };

test("homepage loads ordered stored commentary and refreshes after a delivery", async ({ page }) => {
  await page.clock.install();
  const sockets: WebSocketRoute[] = [];
  let balls = [first, second];
  let rows = [
    { seq: 1, innings: 1, text: "Four runs.", source: "ai" },
    { seq: 2, innings: 1, text: "One run.", source: "ai" },
  ];
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls, has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: balls.at(-1) } }));
  await page.route("**/api/matches/demo/commentary?*", async route => {
    await gate;
    await route.fulfill({ json: { commentary: rows } });
  });
  await page.routeWebSocket("**/ws?*", ws => {
    sockets.push(ws);
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
    });
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  await expect(panel.getByText("Loading commentary…")).toBeVisible();
  release();
  await expect(panel.getByRole("listitem")).toHaveCount(2);
  await expect(panel.getByRole("listitem").nth(0)).toContainText("Four runs.");
  await expect(panel.getByRole("listitem").nth(1)).toContainText("One run.");

  const third: Ball = { ...second, seq: 3, ball_number: 3, innings_runs: 6, legal_balls: 3, overs: "0.3" };
  balls = [...balls, third];
  for (const socket of sockets) socket.send(JSON.stringify({ type: "ball", ...third }));
  rows = [...rows, { seq: 3, innings: 1, text: "Another single.", source: "ai" }];
  await page.clock.fastForward(16000);
  await expect(panel.getByRole("listitem")).toHaveCount(3);
  await expect(panel.getByRole("listitem").nth(2)).toContainText("Another single.");
  await page.clock.fastForward(16000);
  await expect(panel.getByRole("listitem")).toHaveCount(3);
});

test("commentary shows empty and retry states without blocking the score", async ({ page }) => {
  let response = "error";
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [first], has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: first } }));
  await page.route("**/api/matches/demo/commentary?*", route => response === "error"
    ? route.fulfill({ status: 500 }) : route.fulfill({ json: { commentary: [] } }));
  await page.routeWebSocket("**/ws?*", () => {});
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  await expect(panel.getByRole("alert")).toBeVisible();
  await expect(page.getByText("4/0", { exact: true }).first()).toBeVisible();
  response = "empty";
  await panel.getByRole("button", { name: "Retry commentary" }).click();
  await expect(panel.getByText("No recent commentary is available for this innings yet.")).toBeVisible();
});

test("shows the latest available commentary in the current innings when generation lags", async ({ page }) => {
  await page.clock.install();
  const latest: Ball = { ...second, seq: 1001, innings: 2 };
  let rows = [
    { seq: 450, innings: 1, text: "Previous innings.", source: "ai" },
    ...Array.from({ length: 7 }, (_, i) => ({
      seq: 490 + i, innings: 2, text: `Delivery text ${490 + i}`, source: i === 6 ? "fallback" : "ai",
    })),
  ];
  const ranges: number[][] = [];
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [latest], has_older: true } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: latest } }));
  await page.route("**/api/matches/demo/commentary?*", route => {
    const params = new URL(route.request().url()).searchParams;
    const since = Number(params.get("since"));
    const through = Number(params.get("through"));
    ranges.push([since, through]);
    const pageRows = rows.filter(row => row.seq > since && row.seq <= through);
    return route.fulfill({ json: { commentary: [...pageRows, ...pageRows] } });
  });
  await page.routeWebSocket("**/ws?*", ws => {
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
    });
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  const items = panel.getByRole("listitem");
  await expect(items).toHaveCount(6);
  await expect(items.nth(0)).toContainText("Delivery text 491");
  await expect(items.nth(5)).toContainText("Delivery text 496");
  await expect(items.nth(0)).toContainText("AI commentary");
  await expect(items.nth(5)).toContainText("Match commentary (fallback)");
  await expect(panel.getByText("Previous innings.")).toHaveCount(0);
  expect(ranges).toEqual([[501, 1001], [1, 501]]);
  rows = [...rows, { seq: 497, innings: 2, text: "Delivery text 497", source: "ai" }];
  await page.clock.fastForward(16000);
  await expect(items).toHaveCount(6);
  await expect(items.nth(0)).toContainText("Delivery text 492");
  await expect(items.nth(5)).toContainText("Delivery text 497");
});


test("recent commentary search stops after two pages and excludes older innings", async ({ page }) => {
  await page.clock.install();
  const latest: Ball = { ...second, seq: 10755, innings: 96 };
  const ranges: number[][] = [];
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [latest], has_older: true } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: latest } }));
  await page.route("**/api/matches/demo/commentary?*", route => {
    const params = new URL(route.request().url()).searchParams;
    ranges.push([Number(params.get("since")), Number(params.get("through"))]);
    return route.fulfill({ json: { commentary: [
      { seq: 10400, innings: 95, text: "Previous innings only.", source: "ai" },
    ].filter(row => row.seq > Number(params.get("since")) && row.seq <= Number(params.get("through"))) } });
  });
  await page.routeWebSocket("**/ws?*", ws => ws.onMessage(message => {
    if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
  }));
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  await expect(panel.getByText("No recent commentary is available for this innings yet.")).toBeVisible();
  await expect(panel.getByText("Previous innings only.")).toHaveCount(0);
  expect(ranges).toEqual([[10255, 10755], [9755, 10255]]);
  await panel.getByRole("button", { name: "Retry commentary" }).click();
  await expect.poll(() => ranges.length).toBe(4);
});

test("a timed out commentary request can be retried", async ({ page }) => {
  await page.clock.install();
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [first], has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: first } }));
  await page.route("**/api/matches/demo/commentary?*", async route => {
    if (++calls === 1) {
      await gate;
      try { await route.fulfill({ json: { commentary: [] } }); } catch { /* request timed out */ }
    } else {
      await route.fulfill({ json: { commentary: [{ seq: 1, innings: 1, text: "Four runs.", source: "ai" }] } });
    }
  });
  await page.routeWebSocket("**/ws?*", ws => ws.onMessage(message => {
    if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
  }));
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  try {
    await expect.poll(() => calls).toBe(1);
    await page.clock.fastForward(6500);
    await expect(panel.getByRole("alert")).toContainText("Commentary took too long");
    await panel.getByRole("button", { name: "Retry commentary" }).click();
    await expect(panel.getByText(/Four runs\./)).toBeVisible();
  } finally { release(); }
});


test("a previous innings response cannot replace newer commentary", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let calls = 0;
  const sockets: WebSocketRoute[] = [];
  let ready = 0;
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [first], has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: first } }));
  await page.route("**/api/matches/demo/commentary?*", async route => {
    if (++calls === 1) {
      await gate;
      try { await route.fulfill({ json: { commentary: [{ seq: 1, innings: 1, text: "Old innings.", source: "ai" }] } }); } catch { /* cancelled */ }
    } else {
      await route.fulfill({ json: { commentary: [{ seq: 2, innings: 2, text: "New innings.", source: "ai" }] } });
    }
  });
  await page.routeWebSocket("**/ws?*", ws => {
    sockets.push(ws);
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") { ready++; ws.send(JSON.stringify({ type: "ready" })); }
    });
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "AI Commentary" });
  try {
    await expect.poll(() => calls).toBe(1);
    await expect.poll(() => ready).toBeGreaterThanOrEqual(2);
    for (const socket of sockets) socket.send(JSON.stringify({ type: "ball", ...second, innings: 2 }));
    await expect(panel.getByText(/New innings/)).toBeVisible();
  } finally { release(); }
  await expect(panel.getByText(/Old innings/)).toHaveCount(0);
});
