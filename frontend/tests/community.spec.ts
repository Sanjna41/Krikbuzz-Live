import { test, expect, type WebSocketRoute } from "@playwright/test";

test("fans can open match chat, send and receive messages", async ({ page }) => {
  const match = { id: "demo", team_a: "Royals", team_b: "Strikers", status: "live", is_demo: true };
  const messages = [{ id: 1, user_id: 2, text: "Great boundary!", created_at: "2026-01-01T00:00:00Z" }];
  const sockets: WebSocketRoute[] = [];
  await page.route("**/api/matches", route => route.fulfill({ json: [match] }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: null } }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [], has_older: false } }));
  await page.route("**/api/matches/demo/prediction-options", route => route.fulfill({ json: { buckets: ["0-5", "6-10", "11+"], target: null } }));
  await page.route("**/api/matches/demo/leaderboard", route => route.fulfill({ json: [] }));
  await page.route("**/api/matches/demo/chat*", async route => {
    if (route.request().method() === "POST") {
      const message = { id: 2, user_id: 1, text: route.request().postDataJSON().text as string, created_at: "2026-01-01T00:00:01Z" };
      messages.push(message);
      await route.fulfill({ status: 201, json: message });
    } else {
      const after = new URL(route.request().url()).searchParams.get("after_id");
      await route.fulfill({ json: after === null ? messages : messages.filter(m => m.id > Number(after)) });
    }
  });
  await page.route("**/api/auth/login", route => route.fulfill({ json: {
    token: "test-session", user: { id: 1, name: "Fan", email: "fan@example.com", role: "fan" },
  } }));
  await page.routeWebSocket("**/ws?*", ws => {
    sockets.push(ws);
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
    });
  });

  await page.goto("/login");
  await page.getByLabel("Email address").fill("fan@example.com");
  await page.getByLabel("Password").fill("test-password");
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.getByRole("link", { name: "Open match chat" }).click();
  const chat = page.getByRole("region", { name: "Match chat" });
  await expect(chat.getByText("Great boundary!")).toBeVisible();
  await chat.getByLabel("Message").fill("Lovely shot!");
  await chat.getByRole("button", { name: "Send" }).click();
  await expect(chat.getByText("Lovely shot!")).toBeVisible();

  messages.push({ id: 3, user_id: 3, text: "What a catch!", created_at: "2026-01-01T00:00:02Z" });
  await expect.poll(() => sockets.at(-1)?.url().includes("matchId=demo")).toBe(true);
  sockets.at(-1)!.send(JSON.stringify({ type: "chat", match_id: "demo", source_id: 3 }));
  await expect(chat.getByText("What a catch!")).toBeVisible();
});
