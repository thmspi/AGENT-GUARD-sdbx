import { describe, expect, it } from "vitest";
import { hasIsolatedSandboxResult } from "./sandbox-output";

describe("sandbox result", () => {
  it("accepts a digest split by whitespace", () => {
    expect(
      hasIsolatedSandboxResult(
        "NET-CLOSED-1183553799 db6573",
        "1183553799db6573",
      ),
    ).toBe(true);
  });

  it("rejects an incorrect digest or an open network", () => {
    expect(
      hasIsolatedSandboxResult(
        "NET-CLOSED-1183553799db6574",
        "1183553799db6573",
      ),
    ).toBe(false);
    expect(
      hasIsolatedSandboxResult(
        "NET-CLOSED-1183553799db6573 NET-OPEN",
        "1183553799db6573",
      ),
    ).toBe(false);
  });
});
