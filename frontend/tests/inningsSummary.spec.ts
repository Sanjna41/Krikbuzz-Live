import { test, expect, type Page } from "@playwright/test";

async function openMatch(page: Page) {
  await page.route("**/api/matches", route => route.fulfill({ json: [
    { id: "demo", team_a: "Royals", team_b: "Strikers", status: "live", is_demo: true },
  ] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [], has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: null } }));
  await page.route("**/api/matches/demo/prediction-options", route => route.fulfill({ json: { buckets: ["0-5", "6-10", "11+"], target: null } }));
  await page.route("**/api/matches/demo/leaderboard", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/chat*", route => route.fulfill({ json: [] }));
  await page.routeWebSocket("**/ws?*", ws => ws.onMessage(message => {
    if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
  }));
  await page.goto("/matches/demo");
  return page.getByRole("region", { name: "AI innings summary" });
}

test("shows persisted highlights and distinguishes fallback and insufficient data", async ({ page }) => {
  await page.route("**/api/matches/demo/innings-summaries", route => route.fulfill({ json: { summaries: [
    { match_id: "demo", innings: 2, status: "insufficient", statistics: null, highlights: [] },
    { match_id: "demo", innings: 1, status: "fallback",
      statistics: { runs: 42, wickets: 2, overs: "6.0", run_rate: 7 },
      highlights: [{ over: 1, text: "Over 1 produced 12 runs." },
        { over: 3, text: "Over 3 produced 8 runs and 1 wicket." },
        { over: 6, text: "Over 6 produced 10 runs." }] },
  ] } }));
  const panel = await openMatch(page);
  await expect(panel.getByText("Three verified highlights are not yet available.")).toBeVisible();
  await panel.getByLabel("Innings").selectOption("1");
  await expect(panel.getByText("42/2 · 6.0 overs · RR 7.00")).toBeVisible();
  await expect(panel.getByText(/AI selection will be retried/)).toBeVisible();
  await expect(panel.getByRole("listitem")).toHaveCount(3);
});

test("summary API errors can be retried without blocking the scoreboard", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/matches/demo/innings-summaries", route => ++calls === 1
    ? route.fulfill({ status: 503 }) : route.fulfill({ json: { summaries: [] } }));
  const panel = await openMatch(page);
  await expect(panel.getByRole("alert")).toBeVisible();
  await expect(page.getByRole("region", { name: "Live scoreboard" })).toBeVisible();
  await panel.getByRole("button", { name: "Retry" }).click();
  await expect(panel.getByText("Summaries appear after an innings is completed.")).toBeVisible();
});

test("older summary pages remain accessible after refresh", async ({ page }) => {
  const summaries = Array.from({ length: 50 }, (_, i) => ({
    match_id: "demo", innings: 55 - i, status: "insufficient", statistics: null, highlights: [],
  }));
  await page.route("**/api/matches/demo/innings-summaries*", route => {
    const before = new URL(route.request().url()).searchParams.get("before");
    return route.fulfill({ json: { summaries: before
      ? Array.from({ length: 5 }, (_, i) => ({ ...summaries[0], innings: 5 - i }))
      : summaries } });
  });
  const panel = await openMatch(page);
  await panel.getByRole("button", { name: "Load older innings" }).click();
  await panel.getByLabel("Innings").selectOption("1");
  await expect(panel.getByText("Three verified highlights are not yet available.")).toBeVisible();
});
