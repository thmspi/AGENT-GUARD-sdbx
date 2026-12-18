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
