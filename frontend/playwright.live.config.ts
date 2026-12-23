import { defineConfig, devices } from "@playwright/test";
import process from "node:process";

const baseURL = process.env.E2E_BASE_URL;
if (!baseURL || new URL(baseURL).protocol !== "https:") {
  throw new Error("Set E2E_BASE_URL to the deployed playground HTTPS URL.");
}

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.live.ts",
  outputDir: "live-test-results",
  reporter: [["list"]],
  fullyParallel: true,
  workers: 1,
  timeout: 240_000,
  retries: 0,
  forbidOnly: true,
  // CI runs memory-reset as its own step before acceptance; no dependency, so shards stay independent.
  projects: [
    { name: "memory-reset", testMatch: "memory-reset.live.ts" },
    { name: "acceptance", testIgnore: "memory-reset.live.ts" },
  ],
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    baseURL,
    // Live sessions contain Cognito credentials and JWTs. Capture only explicit proof screenshots.
    trace: "off",
    screenshot: "off",
    video: "off",
  },
});
