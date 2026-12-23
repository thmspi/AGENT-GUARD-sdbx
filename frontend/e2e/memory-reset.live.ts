import { test } from "@playwright/test";
import { confirmCleanup, forget, signIn } from "./live-fixtures";

// Runs before the acceptance step, so cases never wait for the shared cleanup worker.

// Each shard's synthetic accounts start with revoked recall and confirmed physical cleanup.
test("reset synthetic account memory and confirm physical cleanup", async ({
  browser,
}) => {
  test.setTimeout(960_000);
  const accounts = await Promise.all(
    (["reader", "evaluator"] as const).map((role) => signIn(browser, role)),
  );
  try {
    await Promise.all(
      accounts.map(async ({ page }) =>
        confirmCleanup(page, await forget(page)),
      ),
    );
  } finally {
    await Promise.all(accounts.map(({ page }) => page.close()));
  }
});
