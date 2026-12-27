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
  await expect(chat.getByText("Lovely shot!")).toHaveCount(1);
  sockets.at(-1)!.send(JSON.stringify({ type: "chat", match_id: "demo", source_id: 2 }));
  await expect(chat.getByText("Lovely shot!")).toHaveCount(1);

  messages.push({ id: 3, user_id: 3, text: "What a catch!", created_at: "2026-01-01T00:00:02Z" });
  await expect.poll(() => sockets.at(-1)?.url().includes("matchId=demo")).toBe(true);
  sockets.at(-1)!.send(JSON.stringify({ type: "chat", match_id: "demo", source_id: 3 }));
  await expect(chat.getByText("What a catch!")).toBeVisible();
});

test("Ask the Match submits a question and displays the grounded API answer", async ({ page }) => {
  let submittedQuestion = "";
  await page.route("**/api/matches/demo/ask", async route => {
    submittedQuestion = route.request().postDataJSON().question as string;
    await route.fulfill({ json: { answer: "The stored delivery data shows 42 runs." } });
  });
  await openChat(page);
  await page.getByLabel("Question").fill("How many runs are recorded?");
  await page.getByRole("button", { name: "Ask", exact: true }).click({ force: true });
  await expect(page.getByText("The stored delivery data shows 42 runs.", { exact: true })).toBeVisible();
  expect(submittedQuestion).toBe("How many runs are recorded?");
});


async function openChat(page: import("@playwright/test").Page,
                        onSocket?: (socket: WebSocketRoute) => void) {
  await page.route("**/api/matches", route => route.fulfill({ json: [
    { id: "demo", team_a: "Royals", team_b: "Strikers", status: "live", is_demo: true },
  ] }));
  await page.route("**/api/matches/demo/history?*", route => route.fulfill({ json: { balls: [], has_older: false } }));
  await page.route("**/api/matches/demo/score", route => route.fulfill({ json: { ball: null } }));
  await page.route("**/api/matches/demo/prediction-options", route => route.fulfill({ json: { buckets: ["0-5", "6-10", "11+"], target: null } }));
  await page.route("**/api/matches/demo/leaderboard", route => route.fulfill({ json: [] }));
  await page.route("**/api/auth/login", route => route.fulfill({ json: {
    token: "test-session", user: { id: 1, name: "Fan", email: "fan@example.com", role: "fan" },
  } }));
  await page.routeWebSocket("**/ws?*", ws => {
    onSocket?.(ws);
    ws.onMessage(message => {
      if (typeof message === "string" && JSON.parse(message).type === "auth") ws.send(JSON.stringify({ type: "ready" }));
    });
  });
  await page.goto("/login");
  await page.getByLabel("Email address").fill("fan@example.com");
  await page.getByLabel("Password").fill("test-password");
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.getByRole("link", { name: "Open match chat" }).click();
  return page.getByRole("region", { name: "Match chat" });
}

test("chat initially shows the latest 50 messages in chronological order", async ({ page }) => {
  const sockets: WebSocketRoute[] = [];
  const rows = Array.from({ length: 60 }, (_, index) => ({
    id: index + 1, user_id: 2, text: `Chat message ${index + 1}`,
    created_at: `2026-01-01T00:${String(index).padStart(2, "0")}:00Z`,
  }));
  await page.route("**/api/matches/demo/chat*", route => {
    const after = new URL(route.request().url()).searchParams.get("after_id");
    return route.fulfill({ json: after === null ? rows.slice(-50) : rows.filter(row => row.id > Number(after)) });
  });
  const chat = await openChat(page, socket => sockets.push(socket));
  const items = chat.locator(".chat-list li");
  await expect(items).toHaveCount(50);
  await expect(items.first()).toContainText("Chat message 11");
  await expect(items.last()).toContainText("Chat message 60");

  rows.push({ id: 61, user_id: 3, text: "Chat message 61", created_at: "2026-01-01T01:00:00Z" });
  sockets.at(-1)!.send(JSON.stringify({ type: "chat", match_id: "demo", source_id: 61 }));
  await expect(items).toHaveCount(51);
  await expect(items.first()).toContainText("Chat message 11");
  await expect(items.last()).toContainText("Chat message 61");
  await expect(chat.getByLabel("Message")).toBeVisible();
  await expect(chat.getByRole("button", { name: "Send" })).toBeVisible();
});

test("chat preserves scroll position and offers new messages while reading history", async ({ page }) => {
  const rows = Array.from({ length: 20 }, (_, index) => ({
    id: index + 1, user_id: 2, text: `Older chat message ${index + 1}`,
    created_at: "2026-01-01T00:00:00Z",
  }));
  const sockets: WebSocketRoute[] = [];
  await page.route("**/api/matches/demo/chat*", route => {
    const after = new URL(route.request().url()).searchParams.get("after_id");
    return route.fulfill({ json: after === null ? rows : rows.filter(row => row.id > Number(after)) });
  });
  const chat = await openChat(page, socket => sockets.push(socket));
  const scroller = chat.getByRole("region", { name: "Conversation history" });
  await expect(chat.locator(".chat-list li")).toHaveCount(20);
  await scroller.evaluate(element => {
    element.scrollTop = 0;
    element.dispatchEvent(new Event("scroll", { bubbles: true }));
  });
  await page.waitForTimeout(20);
  const before = await scroller.evaluate(element => element.scrollTop);

  rows.push({ id: 21, user_id: 3, text: "A new delivery update", created_at: "2026-01-01T00:01:00Z" });
  sockets.at(-1)!.send(JSON.stringify({ type: "chat", match_id: "demo", source_id: 21 }));
  await expect(chat.getByText("A new delivery update")).toBeVisible();
  const newMessages = chat.getByRole("button", { name: "New messages" });
  await expect(newMessages).toBeVisible();
  await expect.poll(() => scroller.evaluate(element => element.scrollTop)).toBe(before);
  await expect(chat.locator(".chat-list li")).toHaveCount(21);

  await newMessages.click();
  await expect(newMessages).toHaveCount(0);
  await expect.poll(() => scroller.evaluate(element =>
    element.scrollHeight - element.scrollTop - element.clientHeight)).toBeLessThan(48);
  await expect(chat.getByLabel("Message")).toBeVisible();
});

test("mobile chat keeps the composer accessible beside a touch-scrollable history", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const rows = Array.from({ length: 18 }, (_, index) => ({
    id: index + 1, user_id: 2, text: `Mobile chat message ${index + 1}`,
    created_at: "2026-01-01T00:00:00Z",
  }));
  await page.route("**/api/matches/demo/chat*", route => route.fulfill({ json: rows }));
  const chat = await openChat(page);
  const scroller = chat.getByRole("region", { name: "Conversation history" });
  await expect(chat.locator(".chat-list li")).toHaveCount(18);
  const scrollStyles = await scroller.evaluate(element => ({
    overflowY: getComputedStyle(element).overflowY,
    touchAction: getComputedStyle(element).touchAction,
    height: element.getBoundingClientRect().height,
  }));
  expect(scrollStyles.overflowY).toBe("auto");
  expect(scrollStyles.touchAction).toBe("pan-y");
  expect(scrollStyles.height).toBeLessThanOrEqual(280);
  await expect(chat.getByLabel("Message")).toBeVisible();
  await expect(chat.getByRole("button", { name: "Send" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("chat shows empty and retryable history error states", async ({ page }) => {
  let fail = true;
  await page.route("**/api/matches/demo/chat*", route => {
    if (fail) return route.fulfill({ status: 503, json: { detail: "Unavailable" } });
    return route.fulfill({ json: [] });
  });
  const chat = await openChat(page);
  await expect(chat.getByRole("alert")).toContainText("Unavailable");
  fail = false;
  await chat.getByRole("button", { name: "Retry chat" }).click();
  await expect(chat.getByText("No messages yet. Start the conversation.")).toBeVisible();
});

test("chat restores history on reload with sender labels and timestamps", async ({ page }) => {
  const rows = [
    { id: 1, user_id: 2, text: "First message", created_at: "2026-01-01T00:00:00Z" },
    { id: 2, user_id: 1, text: "Second message", created_at: "2026-01-01T00:01:00Z" },
  ];
  await page.route("**/api/matches/demo/chat*", route => route.fulfill({ json: rows }));
  const chat = await openChat(page);
  await expect(chat.getByText("Fan #2")).toBeVisible();
  await expect(chat.getByText("Fan (you)")).toBeVisible();
  await expect(chat.locator("time")).toHaveCount(2);
  await page.reload();
  await expect(chat.getByText("First message")).toBeVisible();
  await expect(chat.getByText("Second message")).toBeVisible();
  await expect(chat.locator("li")).toHaveCount(2);
});

for (const [status, message] of [
  [422, "Your message did not pass moderation"],
  [429, "You are sending messages too quickly"],
  [503, "Chat moderation is temporarily unavailable"],
] as const) {
  test("chat explains HTTP " + status, async ({ page }) => {
    await page.route("**/api/matches/demo/chat*", route => route.request().method() === "POST"
      ? route.fulfill({ status, json: { detail: "Request failed" } }) : route.fulfill({ json: [] }));
    const chat = await openChat(page);
    await chat.getByLabel("Message").fill("Good innings");
    await chat.getByRole("button", { name: "Send" }).click();
    await expect(chat.getByRole("alert")).toContainText(message);
    await expect(chat.getByLabel("Message")).toHaveValue("Good innings");
  });
}

test("chat prevents duplicate sends while a request is pending", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let posts = 0;
  await page.route("**/api/matches/demo/chat*", async route => {
    if (route.request().method() !== "POST") return route.fulfill({ json: [] });
    posts++;
    await gate;
    await route.fulfill({ status: 201, json: { id: 1, user_id: 1, text: "Nice shot", created_at: "2026-01-01T00:00:00Z" } });
  });
  const chat = await openChat(page);
  await chat.getByLabel("Message").fill("Nice shot");
  await chat.getByRole("button", { name: "Send" }).click();
  try {
    await expect(chat.getByRole("button", { name: "Sending…" })).toBeDisabled();
    await chat.locator("form").evaluate(form => (form as HTMLFormElement).requestSubmit());
    expect(posts).toBe(1);
  } finally { release(); }
  await expect(chat.getByLabel("Message")).toHaveValue("");
});
