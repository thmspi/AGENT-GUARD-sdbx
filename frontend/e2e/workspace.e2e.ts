import { expect } from "@playwright/test";
import {
  accountAction,
  delta,
  done,
  login,
  observeStream,
  streamFrames,
  send,
  sidebar,
  test,
} from "./fixtures";

const answer = "Synthetic answer";

// Clicking the composer padding focuses the input, whose text is centered in the container.
test("composer: the whole container focuses the input and the text is centered", async ({
  page,
  api,
}) => {
  expect(api.messages).toEqual([]);
  await login(page);
  const box = await page.locator(".composer").boundingBox();
  if (!box) throw new Error("Composer missing");
  await page.mouse.click(box.x + 6, box.y + box.height - 4);
  await expect(page.locator("#message")).toBeFocused();
  const field = await page.locator("#message").boundingBox();
  if (!field) throw new Error("Message input missing");
  expect(
    Math.abs(field.y + field.height / 2 - (box.y + box.height / 2)),
  ).toBeLessThanOrEqual(1);
});

// The conversation actions trigger hides again after a pointer closes its menu.
test("conversation actions trigger does not stay visible after the menu closes", async ({
  page,
  api,
}) => {
  expect(api.messages).toEqual([]);
  await login(page);
  await send(page, "hello");
  const row = page.locator(".history-row").first();
  const trigger = row.locator(".conversation-menu-trigger");
  await row.hover();
  await trigger.click();
  await expect(page.getByRole("menu")).toBeVisible();
  await page.mouse.click(700, 300);
  await expect(page.getByRole("menu")).toBeHidden();
  await expect(trigger).toHaveCSS("opacity", "0");
});

test.afterEach(async ({ page }, info) => {
  if (info.status === "passed") {
    const path = info.outputPath("proof.png");
    await page.screenshot({ path, animations: "disabled" });
    await info.attach("Browser proof", { path, contentType: "image/png" });
  }
});

test("authentication: sign-in failure, password reset and logout", async ({
  page,
  api,
}) => {
  api.failLogin = true;
  await login(page);
  await expect(page.getByRole("alert")).toHaveText(
    "Sign-in failed. Check your email and password.",
  );
  await page.getByRole("button", { name: "Forgot password?" }).click();
  await page.getByRole("button", { name: "Send reset code" }).click();
  await expect(
    page.getByRole("heading", { name: "Check your inbox" }),
  ).toBeVisible();
  await page.getByLabel("Verification code").fill("123456");
  await page.getByLabel("New password").fill("Synthetic-password-456!");
  await page.getByRole("button", { name: "Reset password" }).click();
  await expect(
    page.getByRole("heading", { name: "Welcome back" }),
  ).toBeVisible();
  api.failLogin = false;
  await login(page);
  await expect(
    page.getByRole("heading", { name: "Start with a question" }),
  ).toBeVisible();
  await sidebar(page);
  await accountAction(page, "Log out");
  await expect(page.getByText("You have been signed out.")).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Welcome back" }),
  ).toBeVisible();
});

test("C01/C04: authenticated streaming sends owned conversation and restores ordered turns", async ({
  page,
  api,
}, info) => {
  await observeStream(page);
  await login(page);
  await send(page, "Synthetic first turn");
  await expect(page.getByText(answer, { exact: true })).toBeVisible();
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("complete");
  expect(await streamFrames(page)).toContain(done);
  const id = api.history[0].id;
  api.stream = (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: delta("Second ") + delta("reply") + done,
    });
  await send(page, "Synthetic follow-up");
  await expect(page.getByText("Second reply", { exact: true })).toBeVisible();
  await expect
    .poll(() => api.history[0]?.turns.map((turn) => turn.state))
    .toEqual(["complete", "complete"]);
  expect(api.messages.map((message) => message.conversationId)).toEqual([
    id,
    id,
  ]);
  await page.reload();
  await sidebar(page);
  await page
    .getByRole("button", { name: "Synthetic first turn", exact: true })
    .click();
  await expect(page.locator(".message.user").locator("p")).toHaveText([
    "Synthetic first turn",
    "Synthetic follow-up",
  ]);
  await expect(page.locator(".assistant-markdown")).toHaveText([
    answer,
    "Second reply",
  ]);
  await page.getByRole("button", { name: "View activity" }).first().click();
  await expect(
    page
      .locator(".activity")
      .first()
      .getByText("No activity received", { exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: info.outputPath("restored-conversation.png"),
    animations: "disabled",
  });
});

for (const [label, event, message] of [
  [
    "C02: tool denial",
    'event: error\ndata: {"code":"tool_denied"}\n\n',
    "Tool access denied. Ask an administrator to check your account permissions.",
  ],
  [
    "C03: safety block",
    'event: error\ndata: {"code":"input_blocked"}\n\n',
    "This message was blocked by the content safety policy. Try rephrasing it.",
  ],
  [
    "C07: configuration unavailable",
    'event: error\ndata: {"code":"configuration_unavailable"}\n\n',
    "The assistant configuration is unavailable. Please try again shortly.",
  ],
  [
    "stream ends without done",
    delta("Partial response"),
    "Response interrupted. Please try again.",
  ],
] as const) {
  test(`${label} displays interruption and persists failed state`, async ({
    page,
    api,
  }) => {
    api.stream = (route) =>
      route.fulfill({ contentType: "text/event-stream", body: event });
    await login(page);
    await send(page, label);
    await expect(page.getByText(message, { exact: true })).toBeVisible();
    await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("failed");
    expect(api.history[0].turns[0].reply).toBe(
      event.startsWith("event: delta") ? "Partial response" : "",
    );
    await page.getByRole("button", { name: "View activity" }).click();
    await expect(
      page.getByText("No activity received", { exact: true }),
    ).toBeVisible();
  });
}

test("C06: rename, confirmed reset, cleanup retry, delete and reload", async ({
  page,
  api,
}, info) => {
  await login(page);
  await send(page, "Synthetic archive");
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("complete");
  await sidebar(page);
  await expect(page.getByText("History expires after 365 days")).toBeVisible();
  await page
    .getByRole("button", { name: "Actions for Synthetic archive" })
    .click();
  await page.getByRole("menuitem", { name: "Rename" }).click();
  await page
    .getByRole("textbox", { name: "Conversation name" })
    .fill("Renamed synthetic archive");
  await page.getByRole("textbox", { name: "Conversation name" }).press("Enter");
  await expect
    .poll(() => api.history[0]?.title)
    .toBe("Renamed synthetic archive");
  page.once("dialog", (dialog) => dialog.dismiss());
  await accountAction(page, "Forget learned memory");
  expect(api.writes.filter((write) => write.action === "forget")).toHaveLength(
    0,
  );
  page.once("dialog", (dialog) => dialog.accept());
  await accountAction(page, "Forget learned memory");
  await expect(page.getByText(/Learned memory reset/)).toBeVisible();
  expect(api.writes.at(-1)).toEqual({ action: "forget" });
  await expect(
    page.getByRole("button", {
      name: "Renamed synthetic archive",
      exact: true,
    }),
  ).toBeVisible();
  api.failAction = "cleanup";
  await accountAction(page, "Retry memory cleanup");
  await expect(
    page.getByText(/Memory cleanup could not be completed/),
  ).toBeVisible();
  api.failAction = undefined;
  await accountAction(page, "Retry memory cleanup");
  await expect(page.getByText(/Memory cleanup retried/)).toBeVisible();
  expect(api.writes.at(-1)).toEqual({ action: "cleanup" });
  await page.screenshot({
    path: info.outputPath("memory-cleanup.png"),
    animations: "disabled",
  });
  await page
    .getByRole("button", { name: "Actions for Renamed synthetic archive" })
    .click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await expect(page.getByText(/Conversation deleted/)).toBeVisible();
  expect(api.history).toEqual([]);
  await page.reload();
  await sidebar(page);
  await expect(
    page.getByText("Your conversations will appear here."),
  ).toBeVisible();
});

test("message size limit and stopped requests are preserved", async ({
  page,
  api,
}) => {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  api.stream = async (route) => {
    await wait;
    await route.abort();
  };
  try {
    await login(page);
    const input = page.getByRole("textbox", { name: "Your message" });
    await input.fill("é".repeat(24577));
    await expect(page.getByRole("alert")).toHaveText(
      "Remove 2 bytes to send your message.",
    );
    await expect(
      page.getByRole("button", { name: "Send message" }),
    ).toBeDisabled();
    await send(page, "Stop this synthetic request");
    await expect.poll(() => api.messages.length).toBe(1);
    await page.getByRole("button", { name: "Stop generation" }).click();
    await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("stopped");
    await expect(page.getByText("Generation stopped.").first()).toBeVisible();
    await page.getByRole("button", { name: "View activity" }).click();
    await expect(
      page.getByText("No activity received", { exact: true }),
    ).toBeVisible();
  } finally {
    release();
  }
});

test("expired session returns to sign in", async ({ page, api }) => {
  await login(page);
  await expect(
    page.getByRole("heading", { name: "Start with a question" }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "Your message" })
    .fill("Synthetic expired session");
  const submit = page.getByRole("button", { name: "Send message" });
  await expect(submit).toBeEnabled();
  api.expire = true;
  await submit.click();
  await expect(
    page.getByText("Your session has expired. Please sign in again."),
  ).toBeVisible();
  expect(api.messages).toEqual([]);
});

test("history outage is surfaced and generation cannot bypass a failed save", async ({
  page,
  api,
}) => {
  api.unavailable = true;
  api.failAction = "save";
  await login(page);
  await expect(page.getByText(/History is unavailable/)).toBeVisible();
  await send(page, "Synthetic unavailable history");
  await expect(page.getByText(/History could not be saved/)).toBeVisible();
  await expect(
    page.getByText("Response interrupted. Please try again.", { exact: true }),
  ).toBeVisible();
  expect(api.messages).toEqual([]);
});

test("mobile: history is keyboard dismissible and activity expands inline", async ({
  page,
  api,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  await send(page, "Synthetic mobile request");
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("complete");
  await sidebar(page);
  await expect(
    page.getByRole("navigation", { name: "Conversations" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("button", { name: "Open sidebar" }),
  ).toBeVisible();
  const activity = page.getByRole("button", { name: "View activity" });
  await activity.focus();
  await page.keyboard.press("Enter");
  await expect(activity).toHaveAttribute("aria-expanded", "true");
  await expect(
    page.getByText("No activity received", { exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(activity).toHaveAttribute("aria-expanded", "false");
});

test("first sign-in requires replacement of the invited password", async ({
  page,
  api,
}) => {
  api.requireNewPassword = true;
  await login(page);
  await expect(
    page.getByRole("heading", { name: "Make it yours" }),
  ).toBeVisible();
  await page.getByLabel("New password").fill("Synthetic-password-456!");
  await page.getByRole("button", { name: "Set password & continue" }).click();
  await expect(
    page.getByRole("textbox", { name: "Your message" }),
  ).toBeVisible();
});

test("assistant markdown exposes safe formatting and suppresses active content", async ({
  page,
  api,
}) => {
  api.stream = (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body:
        delta(
          "**Synthetic evidence**\n\n[Read documentation](https://example.test)\n\n<img src='https://example.test/private.png'>\n\n<script>alert(1)</script>",
        ) + done,
    });
  await login(page);
  await send(page, "Render synthetic Markdown");
  await expect(
    page.getByText("Synthetic evidence", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Read documentation" }),
  ).toHaveAttribute("href", "https://example.test");
  await expect(
    page.locator(".assistant-markdown img, .assistant-markdown script"),
  ).toHaveCount(0);
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("complete");
});
