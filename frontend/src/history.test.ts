import { afterEach, expect, it, vi } from "vitest";
import { loadHistory } from "./history";

afterEach(() => vi.unstubAllGlobals());
it("loads authenticated history and marks interrupted work stopped", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        {
          id: "c1",
          title: "Hello",
          turns: [
            {
              id: "t1",
              prompt: "Hello",
              reply: "Hi",
              state: "generating",
              stage: 3,
            },
          ],
        },
      ],
    }),
  );
  expect((await loadHistory("token"))[0].turns[0].state).toBe("stopped");
  expect(fetch).toHaveBeenCalledWith(
    "/api/v1/chat/history",
    expect.objectContaining({ headers: { Authorization: "token" } }),
  );
});
it("rejects invalid history", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }),
  );
  await expect(loadHistory("token")).rejects.toThrow("Invalid saved history");
});

it("reports forbidden history as unavailable", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 403 }));
  await expect(loadHistory("token")).rejects.toThrow("History unavailable");
});

it("restores saved activity and cancels interrupted entries", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        {
          id: "c1",
          title: "Hello",
          turns: [
            {
              id: "t1",
              prompt: "Hello",
              reply: "",
              state: "generating",
              stage: 2,
              activity: [
                {
                  id: "a1",
                  kind: "generation",
                  state: "running",
                  elapsedMs: 0,
                },
              ],
            },
          ],
        },
      ],
    }),
  );
  const turn = (await loadHistory("token"))[0].turns[0];
  expect(turn.state).toBe("stopped");
  expect(turn.activity?.[0].state).toBe("cancelled");
});

it("rejects activity containing unexpected private data", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        {
          id: "c1",
          title: "Hello",
          turns: [
            {
              id: "t1",
              prompt: "Hello",
              reply: "",
              state: "complete",
              stage: 3,
              activity: [
                {
                  id: "a1",
                  kind: "model",
                  state: "succeeded",
                  elapsedMs: 1,
                  content: "private",
                },
              ],
            },
          ],
        },
      ],
    }),
  );
  await expect(loadHistory("token")).rejects.toThrow("Invalid saved history");
});
