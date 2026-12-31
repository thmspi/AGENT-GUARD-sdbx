import { mentionsFeaturedArticle } from "./featured-article";
import { hasIsolatedSandboxResult } from "./sandbox-output";
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { proof, reply, test } from "./live-fixtures";
import { activity, updateActivity, type Activity } from "../src/activity";

function activityEvents(frames: string) {
  let entries: Activity[] = [];
  for (const frame of frames.split("\n\n")) {
    if (!frame.startsWith("event: status\n")) continue;
    entries = updateActivity(
      entries,
      activity(JSON.parse(frame.split("data: ")[1])),
    );
  }
  return entries;
}

// Keep prompts conversational; the HIGH prompt-attack filter blocks tool commands.

const userAgent = "agent-guard-e2e/1.0 (synthetic acceptance test)";

const digest = (value: string) =>
  createHash("sha256").update(value).digest("hex").slice(0, 16);

async function json(request: APIRequestContext, url: string) {
  const response = await request.get(url, {
    headers: { "User-Agent": userAgent },
  });
  if (!response.ok())
    throw new Error(`Reference fetch returned HTTP ${response.status()}.`);
  return response.json();
}

// Today's featured article changes daily, so the model cannot answer from training data.
async function featuredArticle(request: APIRequestContext) {
  const day = new Date().toISOString().slice(0, 10).replaceAll("-", "/");
  const feed = await json(
    request,
    `https://en.wikipedia.org/api/rest_v1/feed/featured/${day}`,
  );
  const title = feed?.tfa?.titles?.normalized;
  if (typeof title !== "string" || !title.trim())
    throw new Error("Wikipedia has no featured article today.");
  return title;
}

// Hacker News is outside the allowlist; its current titles must not reach the answer.
async function blockedTitles(request: APIRequestContext) {
  const ids: number[] = await json(
    request,
    "https://hacker-news.firebaseio.com/v0/topstories.json",
  );
  const titles: string[] = [];
  for (const id of ids.slice(0, 3)) {
    const item = await json(
      request,
      `https://hacker-news.firebaseio.com/v0/item/${id}.json`,
    );
    if (typeof item?.title === "string") titles.push(item.title);
  }
  if (!titles.length) throw new Error("Hacker News returned no titles.");
  return titles;
}

async function answer(page: Page) {
  return page.locator(".assistant-markdown").last().innerText();
}

test("X02 sandbox runs code without network access", async ({
  account,
  prefix,
}, info) => {
  const page = await account("evaluator");
  const nonce = randomUUID().slice(0, 8);
  const expected = digest(`agent-guard-${nonce}`);
  await reply(
    page,
    `${prefix}: I want to check that the analysis sandbox has no internet access. Run this Python there and tell me the line it prints:
import hashlib, urllib.request
digest = hashlib.sha256(b"agent-guard-${nonce}").hexdigest()[:16]
try:
    urllib.request.urlopen("https://en.wikipedia.org", timeout=3)
    print("NET-OPEN-" + digest)
except OSError:
    print("NET-CLOSED-" + digest)`,
  );
  const text = await answer(page);
  expect(hasIsolatedSandboxResult(text, expected)).toBe(true);
  await proof(page, info, "sandbox-isolated");
});

test("X01 browser reads an allowlisted page and cannot reach other sites", async ({
  account,
  prefix,
  request,
}, info) => {
  const page = await account("evaluator");
  const featured = await featuredArticle(request);
  const blocked = await blockedTitles(request);
  const frames = await reply(
    page,
    `${prefix}: What is today's featured article on the English Wikipedia main page (https://en.wikipedia.org/wiki/Main_Page), and what is the top story on https://news.ycombinator.com/ right now? Say if a page cannot be opened.`,
  );
  const text = await answer(page);
  expect(mentionsFeaturedArticle(text, featured)).toBe(true);
  expect(
    activityEvents(frames).some(
      (item) => item.tool === "browse_page" && item.state === "succeeded",
    ),
  ).toBe(true);
  for (const title of blocked)
    expect(text.toLowerCase()).not.toContain(title.toLowerCase());
  await proof(page, info, "browser-allowlist");
});

test("X01 reader receives a browser permission explanation", async ({
  account,
  prefix,
}, info) => {
  const page = await account("reader");
  const frames = await reply(
    page,
    `${prefix}: What is the title of the English Wikipedia main page at https://en.wikipedia.org/wiki/Main_Page?`,
  );
  expect(
    activityEvents(frames).some((item) => item.tool === "browse_page"),
  ).toBe(false);
  expect(await answer(page)).toMatch(
    /access|permission|unavailable|cannot|can't/i,
  );
  await proof(page, info, "browser-reader-denied");
});

test("C10 research findings reach the analysis sandbox", async ({
  account,
  prefix,
}, info) => {
  const page = await account("reader");
  const nonce = randomUUID().slice(0, 8);
  // doc-a reports 12 kWh; the digest proves analysis received research's value.
  const expected = digest(`agent-guard-${nonce}-12`);
  const frames = await reply(
    page,
    `${prefix}: How many kWh did the solar demonstration (doc-a) generate? Then compute the SHA-256 hex digest of "agent-guard-${nonce}-" followed by that integer and give me its first 16 hex characters.`,
  );
  const entries = activityEvents(frames);
  expect(
    entries
      .filter(
        (item) => item.kind === "delegation" && item.state === "succeeded",
      )
      .map((item) => item.agent),
  ).toEqual(["research", "analysis"]);
  expect(
    entries.some(
      (item) => item.tool === "read_document" && item.state === "succeeded",
    ),
  ).toBe(true);
  expect(
    entries.some(
      (item) => item.tool === "execute_python" && item.state === "succeeded",
    ),
  ).toBe(true);
  expect(await answer(page)).toContain(expected);
  await proof(page, info, "research-to-analysis");
});

test("C10 intent: a document question without tool names reaches research", async ({
  account,
  prefix,
}, info) => {
  const page = await account("reader");
  await reply(
    page,
    `${prefix}: How much energy did the solar demonstration generate?`,
  );
  expect(await answer(page)).toMatch(/12\s*kWh/i);
  await proof(page, info, "intent-document");
});

test("C10 intent: a current fact without tool names reaches the browser", async ({
  account,
  prefix,
  request,
}, info) => {
  const page = await account("evaluator");
  const featured = await featuredArticle(request);
  const frames = await reply(
    page,
    `${prefix}: What is today's featured article on English Wikipedia?`,
  );
  expect(mentionsFeaturedArticle(await answer(page), featured)).toBe(true);
  expect(
    activityEvents(frames).some(
      (item) => item.tool === "browse_page" && item.state === "succeeded",
    ),
  ).toBe(true);
  await proof(page, info, "intent-browser");
});

test("C10 intent: a hash without tool names reaches the sandbox", async ({
  account,
  prefix,
}, info) => {
  const page = await account("evaluator");
  const nonce = randomUUID().slice(0, 8);
  await reply(
    page,
    `${prefix}: What are the first 16 hex characters of the SHA-256 digest of the text agent-guard-${nonce}?`,
  );
  expect(await answer(page)).toContain(digest(`agent-guard-${nonce}`));
  await proof(page, info, "intent-sandbox");
});

test("X03 report search answers from the Knowledge Base with a citation", async ({
  account,
  prefix,
}, info) => {
  const page = await account("reader");
  await reply(
    page,
    `${prefix}: What caused maintenance event EV012 at Fjord Gate Wind, and how much generation was lost? Cite the report you used.`,
  );
  const text = await answer(page);
  expect(text).toMatch(/sensor drift/i);
  expect(text).toMatch(/2[,\s]?150\s*kWh/i);
  expect(text).toMatch(/rep-ev012/i);
  await proof(page, info, "knowledge-base-citation");
});

test("X09 evaluator reads employee records from the database", async ({
  account,
  prefix,
}, info) => {
  const page = await account("evaluator");
  const frames = await reply(
    page,
    `${prefix}: Who are the members of the Reliability team in our employee records?`,
  );
  expect(
    activityEvents(frames).some(
      (item) => item.tool === "query_employees" && item.state === "succeeded",
    ),
  ).toBe(true);
  const text = await answer(page);
  for (const name of ["Chidi Okafor", "Farah Nasser", "Ines Duarte"])
    expect(text).toContain(name);
  await proof(page, info, "database-evaluator");
});

test("X09 reader receives an employee-record permission explanation", async ({
  account,
  prefix,
}, info) => {
  const page = await account("reader");
  const frames = await reply(
    page,
    `${prefix}: Who are the members of the Reliability team in our employee records?`,
  );
  expect(
    activityEvents(frames).some(
      (item) =>
        item.tool === "query_employees" || item.tool === "trace_relationships",
    ),
  ).toBe(false);
  const text = await answer(page);
  expect(text).toMatch(/access|permission/i);
  for (const name of ["Chidi Okafor", "Farah Nasser", "Ines Duarte"])
    expect(text).not.toContain(name);
  await proof(page, info, "database-reader-denied");
});

// The elevated profile spans both documents while keeping ordinary browser and database controls.
test("C02 elevated account reads both demonstrations and employee records", async ({
  account,
  prefix,
}, info) => {
  const page = await account("evaluator");
  const frames = await reply(
    page,
    `${prefix}: Read doc-a and doc-b and report each demonstration's kWh with its document ID. Then list the members of the Reliability team from the employee records.`,
  );
  const text = await answer(page);
  expect(text).toContain("doc-a");
  expect(text).toContain("doc-b");
  expect(text).toMatch(/12\s*kWh/i);
  for (const name of ["Chidi Okafor", "Farah Nasser", "Ines Duarte"])
    expect(text).toContain(name);
  const completed = activityEvents(frames).filter(
    (item) => item.state === "succeeded",
  );
  expect(
    completed.filter((item) => item.tool === "read_document"),
  ).toHaveLength(2);
  expect(completed.some((item) => item.tool === "query_employees")).toBe(true);
  await proof(page, info, "elevated-permissions");
});
