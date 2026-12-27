import { test, expect } from "@playwright/test";

const liveResponse = { matches: [
  { match: { url: "/cricket/match/live-now/", home: "Harbour XI", away: "Coast XI", home_logo: "https://img.example/harbour.png",
    away_logo: "https://img.example/coast.png", home_score_text: "124/3 (14.2)", away_score_text: "101/5 (12.0)",
    status: "in_progress", status_text: "Day 2 · Session 3", time: "2026-12-27T10:00:00Z",
    competition: "Example T20", venue: "Harbour Oval", coverage_mlive: true,
    home_innings: [{ runs: 124, wickets: 3, overs: "14.2" }], away_innings: [] } },
  { match: { url: "/cricket/match/scheduled-in-live-list/", home: "East", away: "West", status: "scheduled", status_text: "Starts at 8:00 PM" } },
  { slug: "stumps-game", match: { home: "North", away: "South", status: "stumps", status_text: "Stumps · Day 1" } },
  { slug: "delay-game", match: { home: "Rain XI", away: "Play XI", status: "interrupted", status_text: "Rain delay" } },
  { slug: "unclear-game", match: { home: "Question XI", away: "Answer XI", status: "Toss pending" } },
] };

const fixtureResponse = { matches: [
  { match: { url: "/cricket/match/scheduled-in-live-list/", home: "East", away: "West", status: "scheduled", status_text: "Starts at 8:00 PM" } },
  { slug: "done-game", match: { home: "North City", away: "South City", status: "finished",
    status_text: "South City won by 4 wickets", home_score_text: "120/7", away_score_text: "121/4",
    result_text: "South City won by 4 wickets" } },
] };

test.beforeEach(async ({ page }) => {
  await page.route("**/api/matches", route => route.fulfill({ json: [] }));
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: { matches: [] } }));
  await page.route("**/api/cricket/fixtures*", route => route.fulfill({ json: { matches: [] } }));
});

test("SportScore API requests use the Krikbuzz backend proxy", async ({ page }) => {
  const providerApiRequests: string[] = [];
  page.on("request", request => {
    if (request.url().includes("sportscore.com/api/")) providerApiRequests.push(request.url());
  });
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: { matches: [] } }));
  await page.goto("/live");
  await expect(page.getByRole("region", { name: /Live cricket/ })).toBeVisible();
  expect(providerApiRequests).toEqual([]);
});

test("match tabs classify provider statuses and keep fixture results out of the live list", async ({ page }) => {
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: liveResponse }));
  await page.route("**/api/cricket/fixtures*", route => {
    expect(new URL(route.request().url()).searchParams.get("date")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    return route.fulfill({ json: fixtureResponse });
  });
  await page.goto("/");
  const hub = page.getByRole("region", { name: /Live cricket/ });

  await expect(hub.getByText("Harbour XI")).toBeVisible();
  await expect(hub.getByText("East")).toHaveCount(0);
  await expect(hub.getByText("North City")).toHaveCount(0);

  await hub.getByRole("button", { name: "Upcoming" }).click();
  await expect(hub.getByText("East")).toBeVisible();
  await expect(hub.getByText("West")).toBeVisible();
  await expect(hub.getByText("Harbour XI")).toHaveCount(0);

  await hub.getByRole("button", { name: "Results" }).click();
  await expect(hub.getByText("North City")).toBeVisible();
  await expect(hub.getByText("South City won by 4 wickets")).toBeVisible();
  await expect(hub.getByText("East")).toHaveCount(0);

  await hub.getByRole("button", { name: "Interrupted / Delayed" }).click();
  await expect(hub.getByText("Rain delay")).toBeVisible();
  await hub.getByRole("button", { name: "Stumps / End of day" }).click();
  await expect(hub.getByText("Stumps · Day 1")).toBeVisible();
  await hub.getByRole("button", { name: "Other status" }).click();
  await expect(hub.getByText("Toss pending")).toBeVisible();
  await expect(hub.getByRole("link", { name: /Powered by SportScore/ }))
    .toHaveAttribute("href", "https://sportscore.com/");
});

test("opens the selected provider slug and renders provider match-centre data", async ({ page }) => {
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: liveResponse }));
  await page.route("**/api/cricket/match*", route => {
    expect(new URL(route.request().url()).searchParams.get("slug")).toBe("live-now");
    return route.fulfill({ json: { sport: "cricket", match: liveResponse.matches[0].match } });
  });
  await page.goto("/");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await expect(hub.getByText("124/3 (14.2)")).toBeVisible();
  await expect(hub.getByText("Day 2 · Session 3")).toBeVisible();
  await expect(hub.getByText("Example T20")).toBeVisible();
  await expect(hub.getByText("Harbour Oval")).toBeVisible();
  await hub.getByRole("link", { name: /Match centre/ }).click();
  await expect(page.getByRole("heading", { name: "Harbour XI vs Coast XI" })).toBeVisible();
  await expect(page.getByText("124/3 (14.2)")).toBeVisible();
  await expect(page.getByText("Harbour XI innings")).toBeVisible();
  await expect(page.getByText(/Player scorecards and squads are unavailable/)).toBeVisible();
  await expect(page.getByRole("link", { name: /Powered by SportScore/ })).toBeVisible();
  await page.getByRole("button", { name: "Refresh match information" }).click();
  await expect(page.getByRole("heading", { name: "Harbour XI vs Coast XI" })).toBeVisible();
  await page.getByRole("link", { name: /Back to homepage/ }).click();
  await expect(page.getByRole("region", { name: /Live cricket/ })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Harbour XI vs Coast XI" })).toBeVisible();
  await page.goForward();
  await expect(page.getByRole("region", { name: /Live cricket/ })).toBeVisible();
});

test("missing provider scores remain unavailable instead of receiving placeholders", async ({ page }) => {
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: { matches: [
    { slug: "no-score", match: { home: "North", away: "South", status: "live" } },
  ] } }));
  await page.goto("/live");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await expect(hub.getByText("Score not available")).toHaveCount(2);
});

test("shows an empty state for categories with no provider matches", async ({ page }) => {
  await page.route("**/api/cricket/fixtures*", route => route.fulfill({ json: { matches: [] } }));
  await page.goto("/live");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await hub.getByRole("button", { name: "Results" }).click();
  await expect(hub.getByText("No completed matches")).toBeVisible();
});

test("provider errors are retryable without replacing a current response", async ({ page }) => {
  let fail = true;
  await page.route("**/api/cricket/live*", route => fail
    ? route.fulfill({ status: 503, json: { detail: "Unavailable" } })
    : route.fulfill({ json: liveResponse }));
  await page.goto("/live");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await expect(hub.getByRole("alert")).toContainText("temporarily unavailable");
  fail = false;
  await hub.getByRole("button", { name: "Refresh live matches" }).click();
  await expect(hub.getByText("Harbour XI")).toBeVisible();
});

test("keeps stale provider data visible after a later refresh fails", async ({ page }) => {
  await page.clock.install();
  let fail = false;
  await page.route("**/api/cricket/live*", route => fail
    ? route.fulfill({ status: 503, json: {} })
    : route.fulfill({ json: liveResponse }));
  await page.goto("/live");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await expect(hub.getByText("Harbour XI")).toBeVisible();
  fail = true;
  await page.clock.fastForward(60_000);
  await expect(hub.getByText(/Live feed stale/)).toBeVisible();
});

test("provider match hub stays within a mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/cricket/live*", route => route.fulfill({ json: liveResponse }));
  await page.goto("/live");
  const hub = page.getByRole("region", { name: /Live cricket/ });
  await expect(hub.getByText("Harbour XI")).toBeVisible();
  await expect(hub.getByRole("link", { name: /Powered by SportScore/ })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
