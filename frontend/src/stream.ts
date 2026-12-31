import { activity, updateActivity, type Activity } from "./activity";

const errors: Record<string, string> = {
  tool_denied:
    "Tool access denied. Ask an administrator to check your account permissions.",
  input_blocked:
    "This message was blocked by the content safety policy. Try rephrasing it.",
  output_blocked:
    "The answer was blocked by the content safety policy. Try a narrower question.",
  safety_unavailable:
    "The safety service is unavailable. Please try again shortly.",
  configuration_unavailable:
    "The assistant configuration is unavailable. Please try again shortly.",
  memory_unavailable:
    "Conversation memory is unavailable. Please try again shortly.",
  conversation_unavailable:
    "This conversation is unavailable. Start a new conversation.",
};

export class RateLimited extends Error {}
export class ResponseError extends Error {}

export async function readEvents(
  body: ReadableStream<Uint8Array>,
  delta: (text: string) => void,
  status?: (value: Activity) => void,
) {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const encoder = new TextEncoder();
  let entries: Activity[] = [];
  let answerBytes = 0,
    frames = 0;
  let buffer = "",
    done = false;
  const consume = () => {
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      if (end > 16384 || ++frames > 10000)
        throw new Error("Invalid response. Please try again.");
      const frame = buffer.slice(0, end);
      if (encoder.encode(frame).length + 2 > 16384)
        throw new Error("Invalid response. Please try again.");
      buffer = buffer.slice(end + 2);
      const lines = frame.split("\n");
      const name = lines
        .find((line) => line.startsWith("event:"))
        ?.slice(6)
        .trim();
      const value = lines
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (!value) continue;
      const data = JSON.parse(value);
      if (name === "error" && data?.code === "rate_limited")
        throw new RateLimited();
      if (name === "error") {
        if (typeof data?.code === "string" && Object.hasOwn(errors, data.code))
          throw new ResponseError(errors[data.code]);
        throw new Error("Response interrupted. Please try again.");
      }
      if (name === "done") {
        if (
          !data ||
          typeof data !== "object" ||
          Array.isArray(data) ||
          Object.keys(data).length ||
          !answerBytes
        )
          throw new Error("Invalid response. Please try again.");
        done = true;
        return;
      }
      if (name === "status") {
        const value = activity(data);
        entries = updateActivity(entries, value);
        status?.(value);
      } else if (
        name === "delta" &&
        typeof data?.text === "string" &&
        data.text.length > 0 &&
        Object.keys(data).length === 1 &&
        !/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(^|[^\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(
          data.text,
        )
      ) {
        answerBytes += encoder.encode(data.text).length;
        if (answerBytes > 200 * 1024)
          throw new Error("Invalid response. Please try again.");
        delta(data.text);
      } else throw new Error("Invalid response. Please try again.");
    }
  };
  try {
    while (!done) {
      const chunk = await reader.read();
      buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      // Normalize after decoding so a CR/LF split across network chunks stays intact.
      buffer = buffer.replace(/\r\n/g, "\n");
      consume();
      if (buffer.length > 16384)
        throw new Error("Invalid response. Please try again.");
      if (chunk.done) break;
    }
    if (!done) throw new Error("Response interrupted. Please try again.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
