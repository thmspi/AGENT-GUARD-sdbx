import {
  expect,
  test as base,
  type Page,
  type TestInfo,
} from "@playwright/test";
import { randomUUID } from "node:crypto";
import process from "node:process";
import type { Conversation } from "../src/history";
import { login, observeStream, send, streamFrames } from "./fixtures";

// Shared live-suite helpers: dedicated synthetic accounts, authenticated API calls and cleanup.
type Role = "reader" | "evaluator";

function credentials(role: Role): { email: string; password: string } {
  const value = process.env[`E2E_${role.toUpperCase()}_CREDENTIALS`];
  if (!value) throw new Error(`Missing dedicated ${role} credentials.`);
  const parsed = JSON.parse(value);
  const shard = process.env.E2E_SHARD ?? "1";
  const suffix = shard === "1" ? "" : `-${shard}`;
  if (
    parsed.email !== `e2e-${role}${suffix}@example.invalid` ||
    typeof parsed.password !== "string" ||
    !parsed.password
  ) {
    throw new Error(
      "Live tests require the Terraform-managed synthetic account.",
    );
  }
  return parsed;
}

export async function authenticatedRequest(
  page: Page,
  path: string,
  data?: object,
) {
  try {
    return await page.evaluate(
      async ({ path, data }) => {
        const key = Object.keys(sessionStorage).find((key) =>
          key.endsWith(".idToken"),
        );
        const token = key ? sessionStorage.getItem(key) : null;
        if (!token) throw new Error("Synthetic account session missing.");
        const response = await fetch(path, {
          method: data ? "POST" : "GET",
          headers: { Authorization: token, "Content-Type": "application/json" },
          ...(data ? { body: JSON.stringify(data) } : {}),
        });
        return {
          status: response.status,
          body: response.ok ? await response.json() : null,
        };
      },
      { path, data },
    );
  } catch {
    throw new Error(`Synthetic account API request failed for ${path}.`);
  }
}

export async function history(page: Page): Promise<Conversation[]> {
  const response = await authenticatedRequest(page, "/api/v1/chat/history");
  if (response.status !== 200)
    throw new Error(`History read returned HTTP ${response.status}.`);
  return response.body;
}

export async function reply(
  page: Page,
  prompt: string,
  outcome: "done" | "error" = "done",
) {
  const stream = page.waitForResponse(
    (response) => response.url().endsWith("/api/v1/chat/messages/stream"),
    { timeout: 60_000 },
  );
  await send(page, prompt);
  const response = await stream;
  expect(response.status()).toBe(200);
  // The Runtime may take up to 90 seconds; keepalives hold the stream open meanwhile.
  await expect(page.getByRole("button", { name: "Send message" })).toBeVisible({
    timeout: 120_000,
  });
  const frames = await streamFrames(page);
  const errorCode = frames?.match(
    /"code":\s*"(configuration_unavailable|tool_denied|input_blocked|output_blocked|safety_unavailable|conversation_unavailable|memory_unavailable|generation_unavailable)"/,
  )?.[1];
  expect(
    Boolean(frames?.includes(`event: ${outcome}`)),
    `Expected ${outcome}; observed error code: ${errorCode ?? "none"}`,
  ).toBe(true);
  if (outcome === "error") {
    expect(Boolean(frames?.includes("event: delta"))).toBe(false);
    await expect(
      page.getByText("Response interrupted. Please try again.", {
        exact: true,
      }),
    ).toBeVisible();
  }
  return frames ?? "";
}

export async function proof(page: Page, info: TestInfo, name: string) {
  await page.screenshot({
    path: info.outputPath(`${name}.png`),
    animations: "disabled",
  });
}

export const test = base.extend<{
  account: (role: Role) => Promise<Page>;
  prefix: string;
}>({
  // Playwright fixture callbacks require object destructuring even with no dependencies.
  // eslint-disable-next-line no-empty-pattern
  prefix: async ({}, runFixture) => {
    await runFixture(`E2E ${randomUUID().slice(0, 8)}`);
  },
  account: async ({ browser, prefix }, runFixture, info) => {
    const pages: { page: Page; savedIds: Set<string> }[] = [];
    await runFixture(async (role) => {
      const page = await browser.newPage({
        baseURL: process.env.E2E_BASE_URL,
        viewport: { width: 1440, height: 900 },
      });
      const { email, password } = credentials(role);
      const savedIds = new Set<string>();
      page.on("request", (request) => {
        if (
          request.method() !== "POST" ||
          !request.url().endsWith("/api/v1/chat/history")
        )
          return;
        const body = request.postDataJSON();
        if (
          body?.action === "save" &&
          typeof body.conversation?.id === "string"
        )
          savedIds.add(body.conversation.id);
      });
      await observeStream(page);
      try {
        await login(page, email, password);
        await expect(
          page.getByRole("textbox", { name: "Your message" }),
        ).toBeVisible({ timeout: 30_000 });
      } catch {
        await page.close();
        throw new Error(`Unable to sign in as the dedicated ${role} account.`);
      }
      pages.push({ page, savedIds });
      // A failed previous run may have left extraction work; revoke its namespace before this case.
      const reset = await authenticatedRequest(page, "/api/v1/chat/history", {
        action: "forget",
      });
      expect(reset.status).toBe(200);
      expect(typeof reset.body?.jobId).toBe("string");
      return page;
    });
    // Only delete conversations created by this invocation, even after a failed assertion.
    info.setTimeout(info.timeout + pages.length * 950_000);
    const failures: string[] = [];
    for (const [index, { page, savedIds }] of pages.entries()) {
      try {
        if (
          info.status !== info.expectedStatus &&
          (await page
            .getByRole("textbox", { name: "Your message" })
            .isVisible())
        ) {
          await proof(page, info, `failed-workspace-${index}`);
        }
      } catch {
        // A failed screenshot must not prevent account cleanup.
      }
      try {
        for (const conversation of await history(page)) {
          if (
            !conversation.title.startsWith(prefix) &&
            !savedIds.has(conversation.id)
          )
            continue;
          const response = await authenticatedRequest(
            page,
            "/api/v1/chat/history",
            { action: "delete", id: conversation.id },
          );
          if (response.status !== 200)
            failures.push(`delete HTTP ${response.status}`);
        }
      } catch (error) {
        failures.push(
          error instanceof Error ? error.message : "history cleanup failed",
        );
      }
      try {
        // Revocation is immediate; require the queued physical cleanup to finish as well.
        const response = await authenticatedRequest(
          page,
          "/api/v1/chat/history",
          { action: "forget" },
        );
        if (response.status !== 200) {
          failures.push(`forget HTTP ${response.status}`);
        } else {
          expect(typeof response.body?.jobId).toBe("string");
          await expect
            .poll(
              async () => {
                const result = await authenticatedRequest(
                  page,
                  "/api/v1/chat/history",
                  {
                    action: "cleanup_status",
                    jobId: response.body.jobId,
                  },
                );
                return result.status === 200
                  ? result.body?.state
                  : `HTTP ${result.status}`;
              },
              { timeout: 900_000, intervals: [5_000] },
            )
            .toBe("complete");
        }
      } catch {
        failures.push("forget or cleanup completion failed");
      }
      await page.close();
    }
    if (failures.length)
      throw new Error(`Synthetic cleanup failed: ${failures.join(", ")}`);
  },
});
