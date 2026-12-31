import { describe, expect, it } from "vitest";
import { RateLimited, readEvents } from "./stream";
function body(chunks: string[]) {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}
describe("SSE reader", () => {
  it("recognizes rate limits without exposing server-supplied messages", async () => {
    await expect(
      readEvents(
        body([
          'event: error\ndata: {"code":"rate_limited","message":"private"}\n\n',
        ]),
        () => {},
      ),
    ).rejects.toBeInstanceOf(RateLimited);
  });
  it("handles split frames and CRLF chunks", async () => {
    let text = "";
    await readEvents(
      body([
        "event: del",
        'ta\r\ndata: {"text":"hello"}\r',
        "\n\r",
        "\nevent: done\r\ndata: {}\r\n\r\n",
      ]),
      (value) => {
        text += value;
      },
    );
    expect(text).toBe("hello");
  });
  it("ignores keepalive comments sent while the answer is pending", async () => {
    let text = "";
    await readEvents(
      body([
        ": keepalive\n\n",
        ": keepalive\n\n",
        'event: delta\ndata: {"text":"late"}\n\nevent: done\ndata: {}\n\n',
      ]),
      (value) => {
        text += value;
      },
    );
    expect(text).toBe("late");
  });
  it("handles multibyte UTF-8 split inside a character", async () => {
    const bytes = new TextEncoder().encode(
      'event: delta\ndata: {"text":"😀"}\n\nevent: done\ndata: {}\n\n',
    );
    let text = "";
    const input = new ReadableStream<Uint8Array>({
      start(c) {
        for (const byte of bytes) c.enqueue(new Uint8Array([byte]));
        c.close();
      },
    });
    await readEvents(input, (value) => {
      text += value;
    });
    expect(text).toBe("😀");
  });
  it("rejects interrupted streams, malformed frames, and sanitized server errors", async () => {
    await expect(
      readEvents(
        body(['event: delta\ndata: {"text":"partial"}\n\n']),
        () => {},
      ),
    ).rejects.toThrow("interrupted");
    await expect(
      readEvents(
        body(['event: error\ndata: {"message":"private"}\n\n']),
        () => {},
      ),
    ).rejects.toThrow("Response interrupted. Please try again.");
    await expect(
      readEvents(body(['event: delta\ndata: {"text":42}\n\n']), () => {}),
    ).rejects.toThrow("Invalid response");
  });
});

it("validates status metadata and delivers activity before answer text", async () => {
  const events: unknown[] = [];
  const activity = {
    id: "a1",
    kind: "model",
    state: "running",
    agent: "research",
    elapsedMs: 0,
  };
  await readEvents(
    body([
      `event: status\ndata: ${JSON.stringify(activity)}\n\n`,
      'event: delta\ndata: {"text":"approved"}\n\nevent: done\ndata: {}\n\n',
    ]),
    (text) => events.push(text),
    (value) => events.push(value),
  );
  expect(events).toEqual([activity, "approved"]);
});

it.each([
  {
    id: "a1",
    kind: "model",
    state: "running",
    elapsedMs: 0,
    prompt: "private",
  },
  { id: "a1", kind: "model", state: "running", elapsedMs: -1 },
  { id: "a1", kind: "tool", state: "running", elapsedMs: 0, tool: "unknown" },
  { id: "a1", kind: "model", state: "running", elapsedMs: 0, agent: "unknown" },
])("rejects malformed or unsafe activity %j", async (activity) => {
  await expect(
    readEvents(
      body([`event: status\ndata: ${JSON.stringify(activity)}\n\n`]),
      () => {},
      () => {},
    ),
  ).rejects.toThrow();
});

it.each([
  "event: done\ndata: {}\n\n",
  'event: delta\ndata: {"text":"\\ud800"}\n\n',
  'event: delta\ndata: {"text":"ok","private":"data"}\n\n',
  `event: delta\ndata: ${JSON.stringify({ text: "x".repeat(16400) })}\n\n`,
  `${'event: delta\ndata: {"text":"' + "x".repeat(1024) + '"}\n\n'}`.repeat(
    201,
  ),
  ": heartbeat\n\n".repeat(10001),
])("rejects malformed or oversized streams", async (input) => {
  await expect(readEvents(body([input]), () => {})).rejects.toThrow();
});

it.each([
  [
    "tool_denied",
    "Tool access denied. Ask an administrator to check your account permissions.",
  ],
  [
    "input_blocked",
    "This message was blocked by the content safety policy. Try rephrasing it.",
  ],
  [
    "output_blocked",
    "The answer was blocked by the content safety policy. Try a narrower question.",
  ],
  [
    "safety_unavailable",
    "The safety service is unavailable. Please try again shortly.",
  ],
  [
    "configuration_unavailable",
    "The assistant configuration is unavailable. Please try again shortly.",
  ],
  [
    "memory_unavailable",
    "Conversation memory is unavailable. Please try again shortly.",
  ],
  [
    "conversation_unavailable",
    "This conversation is unavailable. Start a new conversation.",
  ],
  ["toString", "Response interrupted. Please try again."],
])("shows a fixed safe explanation for %s", async (code, message) => {
  await expect(
    readEvents(
      body([
        `event: error\ndata: ${JSON.stringify({ code, message: "Private provider details" })}\n\n`,
      ]),
      () => {},
    ),
  ).rejects.toThrow(message);
});
