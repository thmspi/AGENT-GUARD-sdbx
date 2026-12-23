import { describe, expect, it } from "vitest";
import { readEvents } from "./stream";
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
  it("handles split frames and CRLF chunks", async () => {
    let text = "";
    await readEvents(
      body([
        "event: del",
        'ta\r\ndata: {"text":"hello"}\r',
        "\n\r",
        '\nevent: done\r\ndata: {"demo":true}\r\n\r\n',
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
