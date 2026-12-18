export async function readEvents(
  body: ReadableStream<Uint8Array>,
  delta: (text: string) => void,
) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "",
    done = false;
  const consume = () => {
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, end);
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
      if (name === "error")
        throw new Error("Response interrupted. Please try again.");
      if (name === "done") {
        done = true;
        return;
      }
      if (name === "delta" && typeof data.text === "string") delta(data.text);
      else throw new Error("Invalid response. Please try again.");
    }
  };
  try {
    while (!done) {
      const chunk = await reader.read();
      buffer += decoder.decode(chunk.value, { stream: !chunk.done });
      // Normalize after decoding so a CR/LF split across network chunks stays intact.
      buffer = buffer.replace(/\r\n/g, "\n");
      if (buffer.length > 64000)
        throw new Error("Invalid response. Please try again.");
      consume();
      if (chunk.done) break;
    }
    if (!done) throw new Error("Response interrupted. Please try again.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
