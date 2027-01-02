import { afterEach, expect, test, vi } from "vitest";
import { credentials } from "./live-credentials";

afterEach(() => vi.unstubAllEnvs());

test("ordinary evaluator credentials stay ordinary across shards one to three", () => {
  for (const shard of ["1", "2", "3"]) {
    vi.stubEnv("E2E_SHARD", shard);
    const email = `e2e-evaluator${shard === "1" ? "" : `-${shard}`}@example.invalid`;
    vi.stubEnv(
      "E2E_EVALUATOR_CREDENTIALS",
      JSON.stringify({ email, password: "synthetic" }),
    );
    expect(credentials("evaluator").email).toBe(email);
    expect(() => credentials("elevated")).toThrow("Shard 4");
  }
});

test("shard four explicitly uses elevated access through its existing synthetic account", () => {
  vi.stubEnv("E2E_SHARD", "4");
  vi.stubEnv(
    "E2E_EVALUATOR_CREDENTIALS",
    JSON.stringify({
      email: "e2e-evaluator-4@example.invalid",
      password: "synthetic",
    }),
  );
  expect(credentials("elevated").email).toBe("e2e-evaluator-4@example.invalid");
  expect(() => credentials("evaluator")).toThrow("Shard 4");
});

test("readers retain their own account on every shard", () => {
  for (const shard of ["1", "2", "3", "4"]) {
    vi.stubEnv("E2E_SHARD", shard);
    const email = `e2e-reader${shard === "1" ? "" : `-${shard}`}@example.invalid`;
    vi.stubEnv(
      "E2E_READER_CREDENTIALS",
      JSON.stringify({ email, password: "synthetic" }),
    );
    expect(credentials("reader").email).toBe(email);
  }
});

test("live credentials reject real accounts, missing values and empty passwords", () => {
  vi.stubEnv("E2E_SHARD", "1");
  vi.stubEnv("E2E_READER_CREDENTIALS", "");
  expect(() => credentials("reader")).toThrow("Missing dedicated");
  for (const value of [
    { email: "real@example.com", password: "synthetic" },
    { email: "e2e-reader@example.invalid", password: "" },
    { email: "e2e-reader@example.invalid", password: 1 },
  ]) {
    vi.stubEnv("E2E_READER_CREDENTIALS", JSON.stringify(value));
    expect(() => credentials("reader")).toThrow(
      "Terraform-managed synthetic account",
    );
  }
});
