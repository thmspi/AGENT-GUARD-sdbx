import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { Auth, SessionExpired } from "./auth";
import userEvent from "@testing-library/user-event";
const identityResponse = () => ({
  ok: true,
  status: 200,
  json: async () => ({ id: "test-user" }),
});
let historyData: unknown[] = [];
const historyResponse = () => ({
  ok: true,
  status: 200,
  json: async () => historyData,
});
beforeEach(() => {
  historyData = [];
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockImplementation((url) =>
        Promise.resolve(
          url === "/api/v1/me" ? identityResponse() : historyResponse(),
        ),
      ),
  );
});

async function openSidebar() {
  await screen.findByRole("textbox", { name: "Your message" });
  const trigger = screen.queryByRole("button", { name: "Open sidebar" });
  if (trigger) await userEvent.click(trigger);
}

const service = (signedIn = true) =>
  ({
    token: vi
      .fn()
      .mockImplementation(() =>
        signedIn
          ? Promise.resolve("token")
          : Promise.reject(new SessionExpired()),
      ),
    logout: vi.fn(),
    login: vi.fn().mockResolvedValue("ready"),
  }) as unknown as Auth;
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it("shows login and initial password replacement", async () => {
  const auth = service(false);
  vi.mocked(auth.login).mockResolvedValue("password");
  render(<App auth={auth} />);
  await screen.findByText("Welcome back");
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: "user@example.invalid" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "temporary" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByText("Make it yours");
});
it("grows and shrinks the composer as its content changes", async () => {
  render(<App auth={service()} />);
  const input = (await screen.findByLabelText(
    "Your message",
  )) as HTMLTextAreaElement;
  Object.defineProperty(input, "scrollHeight", {
    configurable: true,
    get: () => (input.value ? 96 : 24),
  });
  fireEvent.change(input, { target: { value: "A longer message" } });
  expect(input.style.height).toBe("96px");
  fireEvent.change(input, { target: { value: "" } });
  expect(input.style.height).toBe("24px");
});
it("generates the same account avatar for the same user", async () => {
  const first = render(<App auth={service()} />);
  await screen.findByRole("heading", { name: "Start with a question" });
  await openSidebar();
  await waitFor(() =>
    expect(
      screen
        .getByRole("button", { name: "Account menu" })
        .querySelector("svg metadata"),
    ).toBeTruthy(),
  );
  const avatar = screen.getByRole("button", { name: "Account menu" }).innerHTML;
  expect(
    screen
      .getByRole("button", { name: "Account menu" })
      .querySelector("svg [style]"),
  ).toBeNull();
  first.unmount();
  render(<App auth={service()} />);
  await screen.findByRole("heading", { name: "Start with a question" });
  await openSidebar();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Account menu" }).innerHTML).toBe(
      avatar,
    ),
  );
});
it("renders assistant Markdown safely, clears conversations, and logs out", async () => {
  const auth = service();
  const reply = [
    "## Reply heading",
    "First paragraph.",
    "Second paragraph.",
    "- **Formatting**",
    "```text\na line of code\n```",
    "[Documentation](https://example.com) [Blocked](javascript:alert%281%29)",
    '<img src="https://example.com/html.png">',
    "![External image](https://example.com/markdown.png)",
  ].join("\n\n");
  const bytes = new TextEncoder().encode(
    `event: delta\ndata: ${JSON.stringify({ text: reply })}\n\nevent: done\ndata: {}\n\n`,
  );
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url) =>
      url === "/api/v1/me"
        ? Promise.resolve(identityResponse())
        : url === "/api/v1/chat/history"
          ? Promise.resolve(historyResponse())
          : Promise.resolve({
              ok: true,
              status: 200,
              headers: new Headers({ "content-type": "text/event-stream" }),
              body: new ReadableStream({
                start(c) {
                  c.enqueue(bytes);
                  c.close();
                },
              }),
            }),
    ),
  );
  const { container } = render(<App auth={auth} />);
  await screen.findByRole("heading", { name: "Start with a question" });
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.anything(),
    ),
  );
  fireEvent.change(screen.getByLabelText("Your message"), {
    target: { value: "**hello**" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
  await screen.findByRole("heading", { name: "Reply heading" });
  const replyParagraphs = container.querySelectorAll(".assistant-markdown > p");
  expect(replyParagraphs[0]?.textContent).toBe("First paragraph.");
  expect(replyParagraphs[1]?.textContent).toBe("Second paragraph.");
  expect(
    container.querySelector(".assistant-markdown pre code")?.textContent,
  ).toBe("a line of code\n");
  expect(screen.getByText("Formatting").tagName).toBe("STRONG");
  expect(container.querySelector(".message.user p")?.textContent).toBe(
    "**hello**",
  );
  expect(
    screen.getByRole("link", { name: "Documentation" }).getAttribute("href"),
  ).toBe("https://example.com");
  expect(screen.queryByRole("link", { name: "Blocked" })).toBeNull();
  expect(container.querySelector(".message.assistant img")).toBeNull();
  expect(screen.getByRole("heading", { name: "Response" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: /AGENT-GUARD/ })).toBeNull();
  await openSidebar();
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  expect(
    screen.getByRole("heading", { name: "Start with a question" }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "**hello**" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Account menu" }));
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Log out" }),
  );
  await screen.findByText("Welcome back");
  expect(auth.logout).toHaveBeenCalled();
});
it("warns only above 48 KiB, preserves pasted drafts, and stops generation", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url, options) =>
      url === "/api/v1/me"
        ? Promise.resolve(identityResponse())
        : url === "/api/v1/chat/history"
          ? Promise.resolve(historyResponse())
          : new Promise((_resolve, reject) =>
              options.signal.addEventListener("abort", () =>
                reject(new DOMException("Aborted", "AbortError")),
              ),
            ),
    ),
  );
  render(<App auth={service()} />);
  await screen.findByRole("heading", { name: "Start with a question" });
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.anything(),
    ),
  );
  const user = userEvent.setup();
  const input = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "Your message",
  });
  const send = screen.getByRole<HTMLButtonElement>("button", {
    name: "Send message",
  });
  const maxDraft = "a".repeat(49_152);
  fireEvent.change(input, { target: { value: maxDraft } });
  expect(send.disabled).toBe(false);
  expect(screen.queryByRole("alert")).toBeNull();

  fireEvent.change(input, { target: { value: maxDraft + "b" } });
  expect(send.disabled).toBe(true);
  expect(screen.getByRole("alert").textContent).toBe(
    "Remove 1 byte to send your message.",
  );
  expect(input.getAttribute("aria-describedby")).toBe("message-limit");
  fireEvent.keyDown(input, { key: "Enter" });
  if (!input.form) throw new Error("Message form missing");
  fireEvent.submit(input.form);
  expect(input.value).toBe(maxDraft + "b");
  expect(fetch).not.toHaveBeenCalledWith(
    "/api/v1/chat/messages/stream",
    expect.anything(),
  );

  const pasted = "😀".repeat(12_289);
  await user.clear(input);
  await user.paste(pasted);
  expect(input.value).toBe(pasted);
  expect(send.disabled).toBe(true);
  expect(screen.getByRole("alert").textContent).toBe(
    "Remove 4 bytes to send your message.",
  );

  fireEvent.change(input, { target: { value: pasted.slice(0, -2) } });
  expect(send.disabled).toBe(false);
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/messages/stream",
      expect.objectContaining({
        body: expect.stringContaining(JSON.stringify(pasted.slice(0, -2))),
      }),
    ),
  );
  const streamCall = vi
    .mocked(fetch)
    .mock.calls.find(([url]) => url === "/api/v1/chat/messages/stream");
  const savedCall = vi
    .mocked(fetch)
    .mock.calls.find(
      ([url, init]) =>
        url === "/api/v1/chat/history" && init?.method === "POST",
    );
  const savedBody = savedCall?.[1]?.body;
  const streamBody = streamCall?.[1]?.body;
  if (typeof savedBody !== "string" || typeof streamBody !== "string")
    throw new Error("Expected history and stream requests");
  const saved = JSON.parse(savedBody);
  expect(JSON.parse(streamBody)).toEqual({
    message: pasted.slice(0, -2),
    conversationId: saved.conversation.id,
  });
  await screen.findByRole("button", { name: "Stop generation" });
  fireEvent.click(screen.getByRole("button", { name: "Stop generation" }));
  expect(
    (await screen.findAllByText("Generation stopped.")).length,
  ).toBeGreaterThan(0);
});
it("keeps the 3×3 dot-matrix loader visible while each request is active", async () => {
  const streams: ReadableStreamDefaultController<Uint8Array>[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url) =>
      url === "/api/v1/me"
        ? Promise.resolve(identityResponse())
        : url === "/api/v1/chat/history"
          ? Promise.resolve(historyResponse())
          : Promise.resolve(
              new Response(
                new ReadableStream<Uint8Array>({
                  start(controller) {
                    streams.push(controller);
                  },
                }),
                { headers: { "content-type": "text/event-stream" } },
              ),
            ),
    ),
  );
  render(<App auth={service()} />);
  const input = await screen.findByLabelText("Your message");
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.anything(),
    ),
  );
  const encoder = new TextEncoder();
  for (const turn of [1, 2]) {
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    const loader = await screen.findByRole("status", {
      name: "Preparing reply",
    });
    expect(loader.querySelector(".dmx-center-ripple-3")).toBeTruthy();
    expect(document.querySelector(".thinking")?.textContent).toBe(
      "Waiting for activity",
    );
    await waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.filter(([url]) => url === "/api/v1/chat/messages/stream"),
      ).toHaveLength(turn),
    );
    const stream = streams.at(-1);
    if (!stream) throw new Error("Reply stream missing");
    stream.enqueue(
      encoder.encode(
        `event: delta\ndata: ${JSON.stringify({ text: `**Reply ${turn}**` })}\n\n`,
      ),
    );
    expect((await screen.findByText(`Reply ${turn}`)).tagName).toBe("STRONG");
    expect(document.querySelector(".stream-status")).toBeNull();
    expect(
      screen.getByRole("status", { name: "Preparing reply" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Stop generation" }),
    ).toBeTruthy();
    const activity = screen
      .getAllByRole("button", { name: "View activity" })
      .at(-1);
    activity?.focus();
    stream.enqueue(encoder.encode("event: done\ndata: {}\n\n"));
    stream.close();
    await screen.findByRole("button", { name: "Send message" });
    expect(document.activeElement).toBe(activity);
  }
});
it("fades only transcript edges with hidden content as the viewport changes", async () => {
  const resizeCallbacks: Array<() => void> = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private readonly resize: () => void) {}
      observe(target: Element) {
        if (target.matches(".conversation")) resizeCallbacks.push(this.resize);
      }
      disconnect() {}
    },
  );
  render(<App auth={service()} />);
  const transcript = await screen.findByRole("region", {
    name: "Conversation",
  });
  let scrollHeight = 300;
  let clientHeight = 300;
  let scrollTop = 0;
  Object.defineProperties(transcript, {
    scrollHeight: { get: () => scrollHeight },
    clientHeight: { get: () => clientHeight },
    scrollTop: {
      get: () => scrollTop,
      set: (position: number) => {
        scrollTop = Math.min(position, scrollHeight - clientHeight);
      },
    },
  });
  const fades = () => [
    transcript.hasAttribute("data-more-above"),
    transcript.hasAttribute("data-more-below"),
  ];
  const resizeTranscript = resizeCallbacks.at(-1);
  if (!resizeTranscript) throw new Error("Transcript resize observer missing");
  resizeTranscript();
  expect(fades()).toEqual([false, false]);

  scrollHeight = 520;
  resizeTranscript();
  expect(transcript.scrollTop).toBe(220);
  expect(fades()).toEqual([true, false]);

  transcript.scrollTop = 60;
  fireEvent.scroll(transcript);
  expect(fades()).toEqual([true, true]);

  clientHeight = 360;
  resizeTranscript();
  expect(transcript.scrollTop).toBe(60);
  expect(fades()).toEqual([true, true]);

  transcript.scrollTop = 0;
  fireEvent.scroll(transcript);
  expect(fades()).toEqual([false, true]);
});
it.each([401, 403])(
  "handles a reply request rejected with %i",
  async (status) => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementation((url) =>
          Promise.resolve(
            url === "/api/v1/me"
              ? identityResponse()
              : url === "/api/v1/chat/history"
                ? historyResponse()
                : { status },
          ),
        ),
    );
    render(<App auth={service()} />);
    await screen.findByRole("heading", { name: "Start with a question" });
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        "/api/v1/chat/history",
        expect.anything(),
      ),
    );
    fireEvent.change(screen.getByLabelText("Your message"), {
      target: { value: "hello" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    if (status === 401) {
      await screen.findByText(
        "Your session has expired. Please sign in again.",
      );
      expect(screen.queryByText("hello")).toBeNull();
    } else {
      await screen.findByText("Response interrupted. Please try again.");
      expect(screen.getAllByText("hello").length).toBeGreaterThan(0);
    }
  },
);

it("shows a fixed retry message when the stream is rate limited", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url) => {
      if (url === "/api/v1/me") return Promise.resolve(identityResponse());
      if (url === "/api/v1/chat/history") {
        return Promise.resolve(historyResponse());
      }
      return Promise.resolve(
        new Response(
          'event: error\ndata: {"code":"rate_limited","message":"private"}\n\n',
          { headers: { "content-type": "text/event-stream" } },
        ),
      );
    }),
  );
  render(<App auth={service()} />);
  const input = await screen.findByLabelText("Your message");
  fireEvent.change(input, { target: { value: "hello" } });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
  await screen.findByText("Too many requests. Please try again later.");
  expect(screen.queryByText("private")).toBeNull();
});

it("supports keyboard access to login fields and submission", async () => {
  const auth = service(false);
  const user = userEvent.setup();
  render(<App auth={auth} />);
  await screen.findByText("Welcome back");
  await user.tab();
  await user.tab();
  expect(document.activeElement).toBe(screen.getByLabelText("Email address"));
  await user.type(
    screen.getByLabelText("Email address"),
    "user@example.invalid",
  );
  await user.tab();
  expect(document.activeElement).toBe(screen.getByLabelText("Password"));
  vi.mocked(auth.token).mockResolvedValue("token");
  await user.type(screen.getByLabelText("Password"), "temporary{Enter}");
  await screen.findByRole("heading", { name: "Start with a question" });
});

it("keeps sign-in fields stable and validates before enabling submit", async () => {
  render(<App auth={service(false)} />);
  await screen.findByText("Welcome back");
  const email = screen.getByLabelText("Email address");
  const password = screen.getByLabelText("Password") as HTMLInputElement;
  const submit = screen.getByRole<HTMLButtonElement>("button", {
    name: "Sign in",
  });
  expect(password.disabled).toBe(false);
  expect(submit.disabled).toBe(true);
  fireEvent.change(password, { target: { value: "secret" } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(email, { target: { value: "user@example.invalid" } });
  expect(submit.disabled).toBe(false);
  fireEvent.change(email, { target: { value: "incomplete" } });
  expect(submit.disabled).toBe(true);
  expect(password.value).toBe("secret");
});

it("keeps password recovery available before entering an email", async () => {
  render(<App auth={service(false)} />);
  await screen.findByText("Welcome back");
  fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));
  expect(screen.getByText("Reset your password")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Send reset code" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Back to sign in" }));
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Sign in" }).disabled,
  ).toBe(true);
});

it("restores history and shows unavailable activity for an earlier turn", async () => {
  historyData = [
    {
      id: "c1",
      title: "Previous chat",
      turns: [
        {
          id: "t1",
          prompt: "Earlier prompt",
          reply: "**Earlier reply**",
          state: "complete",
          stage: 3,
        },
      ],
    },
  ];
  render(<App auth={service()} />);
  await openSidebar();
  fireEvent.click(await screen.findByRole("button", { name: "Previous chat" }));
  expect(screen.getByText("Earlier reply").tagName).toBe("STRONG");
  fireEvent.click(screen.getByRole("button", { name: "View activity" }));
  expect(screen.getByText("Activity unavailable")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Open prompt monitor" }),
  ).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Previous chat" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Delete" }),
  );
  expect(screen.queryByText("Earlier reply")).toBeNull();
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "delete", id: "c1" }),
      }),
    ),
  );
});

it("renames conversations and preserves the saved title when editing is cancelled or empty", async () => {
  historyData = [{ id: "c1", title: "Previous chat", turns: [] }];
  const user = userEvent.setup();
  render(<App auth={service()} />);
  await openSidebar();
  await user.click(
    await screen.findByRole("button", { name: "Previous chat" }),
  );
  await user.click(
    screen.getByRole("button", { name: "Actions for Previous chat" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const name = screen.getByRole("textbox", { name: "Conversation name" });
  await user.clear(name);
  await user.type(name, "  Project notes  {Enter}");
  expect(screen.getByRole("button", { name: "Project notes" })).toBeTruthy();

  await user.click(
    screen.getByRole("button", { name: "Actions for Project notes" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  await user.clear(screen.getByRole("textbox", { name: "Conversation name" }));
  await user.keyboard("{Enter}");
  expect(screen.getByRole("button", { name: "Project notes" })).toBeTruthy();
  await user.click(
    screen.getByRole("button", { name: "Actions for Project notes" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  await user.clear(screen.getByRole("textbox", { name: "Conversation name" }));
  await user.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Project notes" })).toBeTruthy();
});

it.each([403, 500])(
  "reports a failed history write (%i) and keeps the prompt visible",
  async (status) => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementation((url, options) =>
          Promise.resolve(
            url === "/api/v1/me"
              ? identityResponse()
              : options?.method === "POST"
                ? { ok: false, status }
                : historyResponse(),
          ),
        ),
    );
    render(<App auth={service()} />);
    await screen.findByRole("heading", { name: "Start with a question" });
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        "/api/v1/chat/history",
        expect.objectContaining({ headers: { Authorization: "token" } }),
      ),
    );
    fireEvent.change(screen.getByLabelText("Your message"), {
      target: { value: "hello" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText(/History could not be saved/)).toBeTruthy();
    expect(screen.getAllByText("hello").length).toBeGreaterThan(0);
  },
);

it("saves both versions of a turn and restores a prompt with an emoji at the title cutoff", async () => {
  const title = `${"a".repeat(47)}🌱`;
  const prompt = `${title} garden notes`;
  const saved: {
    id: string;
    title: string;
    turns: { id: string; createdAt: number }[];
  }[] = [];
  const writes: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url, options) => {
      if (url === "/api/v1/me") return Promise.resolve(identityResponse());
      if (url === "/api/v1/chat/history" && options?.method === "POST") {
        const data = JSON.parse(options.body);
        if (data.action === "save") {
          writes.push(data);
          if (data.conversation.title !== title) {
            return Promise.resolve({ ok: false, status: 400 });
          }
          const existing = saved.find(
            (item) => item.id === data.conversation.id,
          );
          const conversation: (typeof saved)[number] = existing ?? {
            ...data.conversation,
            turns: [],
          };
          if (!existing) saved.push(conversation);
          const index = conversation.turns.findIndex(
            (turn) =>
              turn.id === data.turn.id &&
              turn.createdAt === data.turn.createdAt,
          );
          if (index < 0) conversation.turns.push(data.turn);
          else conversation.turns[index] = data.turn;
        }
        return Promise.resolve({ ok: true, status: 200 });
      }
      if (url === "/api/v1/chat/history")
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => saved,
        });
      return Promise.resolve({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "text/event-stream" }),
        body: new ReadableStream({
          start(c) {
            c.enqueue(
              new TextEncoder().encode(
                'event: delta\ndata: {"text":"answer"}\n\nevent: done\ndata: {}\n\n',
              ),
            );
            c.close();
          },
        }),
      });
    }),
  );
  const auth = service();
  const view = render(<App auth={auth} />);
  await screen.findByRole("heading", { name: "Start with a question" });
  await waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.objectContaining({ headers: { Authorization: "token" } }),
    ),
  );
  fireEvent.change(screen.getByLabelText("Your message"), {
    target: { value: prompt },
  });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() =>
    expect(writes).toEqual([
      {
        action: "save",
        conversation: { id: expect.any(String), title },
        turn: {
          id: expect.any(String),
          createdAt: expect.any(Number),
          prompt,
          reply: "",
          state: "pending",
          stage: 0,
          activity: [],
        },
      },
      {
        action: "save",
        conversation: { id: saved[0]?.id, title },
        turn: {
          id: saved[0]?.turns[0]?.id,
          createdAt: saved[0]?.turns[0]?.createdAt,
          prompt,
          reply: "answer",
          state: "complete",
          stage: 3,
          activity: [],
        },
      },
    ]),
  );
  expect(saved).toHaveLength(1);
  expect(saved[0].turns).toHaveLength(1);
  view.unmount();
  render(<App auth={auth} />);
  await openSidebar();
  fireEvent.click(await screen.findByRole("button", { name: title }));
  expect(screen.getByText(prompt)).toBeTruthy();
  expect(screen.getByText("answer")).toBeTruthy();
});

it("exposes retention, confirmed memory reset and cleanup retry without deleting history", async () => {
  historyData = [{ id: "c1", title: "Retained chat", turns: [] }];
  const user = userEvent.setup();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  try {
    render(<App auth={service()} />);
    await openSidebar();
    expect(
      await screen.findByText("History expires after 365 days"),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    await user.click(
      await screen.findByRole("menuitem", { name: "Forget learned memory" }),
    );
    expect(fetch).not.toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.objectContaining({ method: "POST" }),
    );
    confirm.mockReturnValue(true);
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    await user.click(
      await screen.findByRole("menuitem", { name: "Forget learned memory" }),
    );
    expect(await screen.findByText(/Learned memory reset/)).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "forget" }),
      }),
    );
    expect(screen.getByRole("button", { name: "Retained chat" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    await user.click(
      await screen.findByRole("menuitem", { name: "Retry memory cleanup" }),
    );
    expect(await screen.findByText(/Memory cleanup retried/)).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/chat/history",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "cleanup" }),
      }),
    );
  } finally {
    confirm.mockRestore();
  }
});

it("does not send a queued history write under a later account", async () => {
  type WriteResponse = { ok: boolean; status: number };
  let releaseFirst: (response: WriteResponse) => void = () => {};
  const firstWrite = new Promise<WriteResponse>((resolve) => {
    releaseFirst = resolve;
  });
  const writes: { authorization: string; body: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(
      (
        url: string,
        options?: {
          method?: string;
          headers?: { Authorization: string };
          body?: string;
        },
      ) => {
        if (url === "/api/v1/me") return Promise.resolve(identityResponse());
        if (!options || options.method !== "POST")
          return Promise.resolve(historyResponse());
        if (!options.headers || !options.body)
          throw new Error("History request incomplete");
        writes.push({
          authorization: options.headers.Authorization,
          body: options.body,
        });
        return writes.length === 1
          ? firstWrite
          : Promise.resolve({ ok: true, status: 200 });
      },
    ),
  );
  let token = "first-user-token";
  const auth = {
    sessionGeneration: 0,
    token: vi.fn(() => Promise.resolve(token)),
    logout: vi.fn(() => {
      auth.sessionGeneration++;
    }),
    login: vi.fn(async () => {
      auth.sessionGeneration++;
      token = "second-user-token";
      return "ready" as const;
    }),
  };
  const user = userEvent.setup();
  render(<App auth={auth as unknown as Auth} />);
  await openSidebar();
  await user.click(screen.getByRole("button", { name: "Account menu" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Retry memory cleanup" }),
  );
  await waitFor(() => expect(writes).toHaveLength(1));
  await user.click(screen.getByRole("button", { name: "Account menu" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Retry memory cleanup" }),
  );
  await user.click(screen.getByRole("button", { name: "Account menu" }));
  await user.click(await screen.findByRole("menuitem", { name: "Log out" }));
  await user.type(
    await screen.findByLabelText("Email address"),
    "next@example.invalid",
  );
  await user.type(screen.getByLabelText("Password"), "next-user-password");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByRole("heading", { name: "Start with a question" });
  await act(async () => {
    releaseFirst({ ok: true, status: 200 });
    await firstWrite;
  });
  expect(writes).toEqual([
    { authorization: "first-user-token", body: '{"action":"cleanup"}' },
  ]);
});
