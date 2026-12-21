import { expect, test as base, type Page, type Route } from "@playwright/test";
import { Buffer } from "node:buffer";
import type { Conversation, Turn } from "../src/history";

const clientId = "synthetice2eclient";
const email = "reader@example.test";
const password = "Synthetic-password-123!";
const now = Math.floor(Date.now() / 1000);
const jwt = `${Buffer.from('{"alg":"none"}').toString("base64url")}.${Buffer.from(JSON.stringify({ sub: "reader", iat: now, exp: now + 3600 })).toString("base64url")}.synthetic`;

export const delta = (text: string) =>
  `event: delta\ndata: ${JSON.stringify({ text })}\n\n`;
export const done = "event: done\ndata: {}\n\n";
export const error = (message: string) =>
  `event: error\ndata: ${JSON.stringify({ message })}\n\n`;

type HistoryWrite =
  | { action: "save"; conversation: Omit<Conversation, "turns">; turn: Turn }
  | { action: "rename"; id: string; title: string }
  | { action: "delete"; id: string }
  | { action: "forget" | "cleanup" };

type Api = {
  history: Conversation[];
  writes: HistoryWrite[];
  messages: { message: string; conversationId: string }[];
  stream: (route: Route) => Promise<void>;
  failLogin: boolean;
  requireNewPassword: boolean;
  expire: boolean;
  unavailable: boolean;
  failAction?: HistoryWrite["action"];
};

export const test = base.extend<{ api: Api }>({
  api: async ({ page }, runFixture) => {
    const api: Api = {
      history: [],
      writes: [],
      messages: [],
      stream: (route) =>
        route.fulfill({
          contentType: "text/event-stream",
          body: delta("**Synthetic answer**") + done,
        }),
      failLogin: false,
      requireNewPassword: false,
      expire: false,
      unavailable: false,
    };
    await page.route("**/runtime-config.json", (route) =>
      route.fulfill({
        json: {
          region: "eu-west-3",
          userPoolId: "eu-west-3_synthetic",
          clientId,
        },
      }),
    );
    await page.route(
      "https://cognito-idp.eu-west-3.amazonaws.com/**",
      async (route) => {
        const headers = route.request().headers();
        const target = headers["x-amz-target"]?.split(".").at(-1);
        if (target === "InitiateAuth") {
          if (api.failLogin)
            return route.fulfill({
              status: 400,
              json: {
                __type: "NotAuthorizedException",
                message: "Synthetic denial",
              },
            });
          return route.fulfill({
            json: {
              ChallengeName: "PASSWORD_VERIFIER",
              ChallengeParameters: {
                USER_ID_FOR_SRP: email,
                SRP_B: "2",
                SALT: "1",
                SECRET_BLOCK: "c3ludGhldGlj",
              },
              Session: "synthetic-session",
            },
          });
        }
        if (
          target === "RespondToAuthChallenge" &&
          api.requireNewPassword &&
          route.request().postDataJSON().ChallengeName === "PASSWORD_VERIFIER"
        ) {
          return route.fulfill({
            json: {
              ChallengeName: "NEW_PASSWORD_REQUIRED",
              ChallengeParameters: {
                userAttributes: "{}",
                requiredAttributes: "[]",
              },
              Session: "synthetic-session",
            },
          });
        }
        if (target === "RespondToAuthChallenge")
          return route.fulfill({
            json: {
              AuthenticationResult: {
                IdToken: jwt,
                AccessToken: jwt,
                RefreshToken: "synthetic-refresh",
              },
            },
          });
        if (target === "ForgotPassword" || target === "ConfirmForgotPassword")
          return route.fulfill({ json: {} });
        throw new Error(`Unexpected Cognito operation ${target}`);
      },
    );
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      if (api.expire || request.headers().authorization !== jwt)
        return route.fulfill({ status: 401, json: {} });
      const path = new URL(request.url()).pathname;
      if (path === "/api/v1/me")
        return route.fulfill({ json: { id: "reader" } });
      if (path === "/api/v1/chat/messages/stream") {
        const body = request.postDataJSON();
        api.messages.push(body);
        expect(
          api.history.some(
            (entry) =>
              entry.id === body.conversationId &&
              entry.turns.at(-1)?.state === "pending",
          ),
        ).toBe(true);
        return api.stream(route);
      }
      expect(path).toBe("/api/v1/chat/history");
      if (request.method() === "GET")
        return route.fulfill(
          api.unavailable ? { status: 503, json: {} } : { json: api.history },
        );
      const write: HistoryWrite = request.postDataJSON();
      api.writes.push(write);
      if (api.failAction === write.action)
        return route.fulfill({ status: 503, json: {} });
      if (write.action === "save") {
        let entry = api.history.find(
          (item) => item.id === write.conversation.id,
        );
        if (!entry) {
          entry = { ...write.conversation, turns: [] };
          api.history.unshift(entry);
        }
        const index = entry.turns.findIndex(
          (turn) => turn.id === write.turn.id,
        );
        if (index < 0) entry.turns.push(write.turn);
        else entry.turns[index] = write.turn;
      } else if (write.action === "rename") {
        api.history.find((item) => item.id === write.id)!.title = write.title;
      } else if (write.action === "delete") {
        api.history = api.history.filter((item) => item.id !== write.id);
      }
      return route.fulfill({ json: { ok: true } });
    });
    await runFixture(api);
  },
});

export async function login(page: Page, address = email, secret = password) {
  await page.goto("/");
  await page.getByLabel("Email address").fill(address);
  await page.getByLabel("Password", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

export async function send(page: Page, prompt: string) {
  await page.getByRole("textbox", { name: "Your message" }).fill(prompt);
  await page.getByRole("button", { name: "Send message" }).click();
}

export async function sidebar(page: Page) {
  await page.getByRole("button", { name: "Open sidebar" }).click();
}

export async function accountAction(page: Page, name: string) {
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name, exact: true }).click();
}

type StreamCapture = Window & { e2eStream?: Promise<string> };

// Capture the SSE response before the application cancels its reader on completion.
export async function observeStream(page: Page) {
  await page.addInitScript(() => {
    const originalFetch = window.fetch;
    window.fetch = (...args) => {
      const response = originalFetch(...args);
      if (args[0] === "/api/v1/chat/messages/stream") {
        (window as StreamCapture).e2eStream = response
          .then((value) => value.clone().text())
          .catch(() => "");
      }
      return response;
    };
  });
}

export async function streamFrames(page: Page) {
  return page.evaluate(() => (window as StreamCapture).e2eStream);
}
