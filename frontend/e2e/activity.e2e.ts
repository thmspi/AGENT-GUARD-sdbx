import { test, login, send, sidebar, accountAction } from "./fixtures";
import type { Activity } from "../src/activity";
import { expect, type Page } from "@playwright/test";

type ControlledWindow = Window & {
  activityController?: ReadableStreamDefaultController<Uint8Array>;
};

async function controlled(page: Page) {
  await page.addInitScript(() => {
    const original = window.fetch;
    window.fetch = (input, init) => {
      if (input === "/api/v1/chat/messages/stream") {
        return Promise.resolve(
          new Response(
            new ReadableStream({
              start(controller) {
                (window as ControlledWindow).activityController = controller;
              },
            }),
            { headers: { "Content-Type": "text/event-stream" } },
          ),
        );
      }
      return original(input, init);
    };
  });
}

async function emit(page: Page, name: string, value: unknown) {
  await page.waitForFunction(() =>
    Boolean((window as ControlledWindow).activityController),
  );
  await page.evaluate(
    ({ name, value }) => {
      (window as ControlledWindow).activityController?.enqueue(
        new TextEncoder().encode(
          `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`,
        ),
      );
    },
    { name, value },
  );
}

// Wait for the reveal and step entrance transitions; the busy indicator loops indefinitely.
async function settled(page: Page) {
  await page.waitForFunction(() =>
    document
      .querySelector(".activity")
      ?.getAnimations({ subtree: true })
      .every((item) => item.effect?.getTiming().iterations === Infinity),
  );
}

const delegation: Activity = {
  id: "a1",
  kind: "delegation",
  state: "running",
  agent: "research",
  elapsedMs: 0,
};
const model: Activity = {
  id: "a2",
  parentId: "a1",
  kind: "model",
  state: "running",
  agent: "research",
  elapsedMs: 0,
};
const tool: Activity = {
  id: "a3",
  parentId: "a1",
  kind: "tool",
  state: "running",
  agent: "research",
  tool: "read_document",
  elapsedMs: 0,
};

test("activity appears before approved text and survives a reload", async ({
  page,
  api,
}, info) => {
  await controlled(page);
  await login(page);
  await send(page, "Synthetic activity question");
  await expect(
    page.getByRole("button", { name: "Stop generation" }),
  ).toBeVisible();
  await emit(page, "status", delegation);
  await emit(page, "status", model);
  await expect(page.locator(".thinking")).toHaveText("Research agent thinking");
  await expect(page.locator(".stream-status")).toHaveCount(0);
  await expect(page.locator(".assistant-markdown")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "View activity" }),
  ).toHaveAttribute("aria-expanded", "false");
  await expect(
    page.getByRole("list", { name: "Agent activity timeline" }),
  ).not.toBeVisible();
  await page.getByRole("button", { name: "View activity" }).click();
  await expect(
    page.getByRole("list", { name: "Agent activity timeline" }),
  ).toBeVisible();
  const first = page.locator('[data-activity-id="a1"] .activity-step');
  await settled(page);
  const before = await first.boundingBox();
  const panel = await page.locator(".activity").boundingBox();
  await emit(page, "status", { ...model, state: "succeeded", elapsedMs: 150 });
  await emit(page, "status", tool);
  await expect(page.locator(".thinking")).toHaveText("Calling document reader");
  await expect(page.locator('[data-activity-id="a3"]')).toHaveAttribute(
    "data-parent-id",
    "a1",
  );
  await settled(page);
  expect(await first.boundingBox()).toEqual(before);
  expect(await page.locator(".activity").boundingBox()).toEqual(panel);
  await emit(page, "status", { ...tool, state: "succeeded", elapsedMs: 250 });
  await emit(page, "status", {
    ...delegation,
    state: "succeeded",
    elapsedMs: 450,
  });
  await emit(page, "status", {
    id: "a4",
    kind: "safety_output",
    state: "running",
    elapsedMs: 0,
  });
  await expect(page.locator(".thinking")).toHaveText("Checking answer safety");
  await emit(page, "status", {
    id: "a4",
    kind: "safety_output",
    state: "succeeded",
    elapsedMs: 100,
  });
  await emit(page, "delta", { text: "Approved 😀" });
  await expect(page.locator(".assistant-markdown")).toHaveText("Approved 😀");
  await expect(
    page.getByRole("button", { name: "Stop generation" }),
  ).toBeVisible();
  await emit(page, "delta", { text: " answer" });
  await emit(page, "done", {});
  await expect(page.locator(".assistant-markdown")).toHaveText(
    "Approved 😀 answer",
  );
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("complete");
  expect(JSON.stringify(api.writes)).toContain("elapsedMs");
  await expect(
    page.getByRole("button", { name: "View activity" }),
  ).toHaveAttribute("aria-expanded", "true");
  await page
    .getByRole("button", { name: /Calling document reader Complete/ })
    .focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".step-detail")).toContainText("0.3s");
  await page.screenshot({
    path: info.outputPath("live-activity.png"),
    animations: "disabled",
  });
  await page.getByRole("button", { name: "View activity" }).click();
  await sidebar(page);
  await page
    .getByRole("button", { name: "New conversation", exact: true })
    .first()
    .click();
  await page
    .getByRole("button", { name: "Synthetic activity question", exact: true })
    .click();
  await page.getByRole("button", { name: "View activity" }).click();
  await expect(page.locator('[data-activity-id="a3"]')).toBeVisible();
  await page.reload();
  await sidebar(page);
  await page
    .getByRole("button", { name: "Synthetic activity question", exact: true })
    .click();
  await page.getByRole("button", { name: "View activity" }).click();
  await expect(page.locator('[data-activity-id="a3"]')).toBeVisible();
});

test("Stop and conversation switching ignore late activity and answer updates", async ({
  page,
  api,
}) => {
  await controlled(page);
  await login(page);
  await send(page, "First activity");
  await emit(page, "status", delegation);
  await expect(page.locator(".thinking")).toHaveText("Invoking research agent");
  await page.getByRole("button", { name: "Stop generation" }).click();
  await emit(page, "status", model);
  await emit(page, "delta", { text: "Late unchecked update" });
  await expect(page.locator(".assistant-markdown")).toHaveCount(0);
  await page.getByRole("button", { name: "View activity" }).click();
  await expect(
    page.getByRole("button", { name: /Invoking research agent Cancelled/ }),
  ).toBeVisible();
  await expect(page.locator('[data-activity-id="a2"]')).toHaveCount(0);
  await page.getByRole("button", { name: "View activity" }).click();
  await sidebar(page);
  await page
    .getByRole("button", { name: "New conversation", exact: true })
    .first()
    .click();
  await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("stopped");
  await expect(page.locator(".thinking")).toHaveCount(0);
  await accountAction(page, "Log out");
  await expect(page.getByText("You have been signed out.")).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Agent activity timeline" }),
  ).toHaveCount(0);
});

test("mobile activity remains usable with reduced motion and keyboard expansion", async ({
  page,
  api,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await controlled(page);
  await login(page);
  await send(page, "Mobile activity");
  await expect.poll(() => api.history.length).toBe(1);
  await emit(page, "status", delegation);
  await emit(page, "status", tool);
  await expect(
    page.getByRole("button", { name: "View activity" }),
  ).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "View activity" }).click();
  await expect(page.locator('[data-activity-id="a3"]')).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page
    .getByRole("button", { name: /Calling document reader In progress/ })
    .focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".step-detail")).toContainText(
    "Calling document reader",
  );
  const summary = page.getByRole("button", { name: "View activity" });
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(summary).toHaveAttribute("aria-expanded", "false");
  await expect(
    page.getByRole("list", { name: "Agent activity timeline" }),
  ).not.toBeVisible();
});

for (const [kind, state, code, label] of [
  ["tool", "denied", "tool_denied", "Denied"],
  ["safety_output", "blocked", "output_blocked", "Blocked"],
  ["model", "timed_out", "generation_unavailable", "Timed out"],
] as const) {
  test(`${state} activity is visible and ends without answer text`, async ({
    page,
    api,
  }) => {
    await controlled(page);
    await login(page);
    await send(page, `Synthetic ${state}`);
    const value: Activity = {
      id: "a1",
      kind,
      state: "running",
      elapsedMs: 0,
      ...(kind === "tool" ? { agent: "research", tool: "read_document" } : {}),
    };
    await emit(page, "status", value);
    await emit(page, "status", { ...value, state, elapsedMs: 50 });
    await emit(page, "error", { code, message: "Private provider details" });
    await expect.poll(() => api.history[0]?.turns[0]?.state).toBe("failed");
    await expect(page.locator(".assistant-markdown")).toHaveCount(0);
    await expect(page.getByText("Private provider details")).toHaveCount(0);
    await page.getByRole("button", { name: "View activity" }).click();
    await expect(
      page.getByRole("button", { name: new RegExp(label) }),
    ).toBeVisible();
  });
}
