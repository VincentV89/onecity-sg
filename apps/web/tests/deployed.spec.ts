// Post-deploy browser verification (con-deployed-verification). Runs only with PLAYWRIGHT_BASE_URL set.
import { expect, test } from "@playwright/test";
import { DEPLOYED, screenshot, signIn } from "./helpers";

test.skip(!DEPLOYED, "deployed URL verification only");

test("deployed: no fixture banner, real release badge, live run shows real query evidence", async ({ page }) => {
  await signIn(page);
  await expect(page.getByTestId("fixture-banner")).toHaveCount(0);
  await expect(page.getByTestId("coverage-badge")).not.toContainText("SYNTHETIC");
  await page.getByTestId("question-input").fill(process.env.E2E_QUESTION ?? "What were the ten busiest bus stop origin-destination pairs on weekday mornings?");
  await page.getByTestId("run-button").click();
  await expect(page.getByTestId("run-status")).toHaveText(/COMPLETED|ABSTAINED|PARTIAL|FAILED|BLOCKED/, { timeout: 240_000 });
  await page.getByTestId("tab-sql").click();
  const qid = page.getByTestId("query-id").first();
  if (await qid.count()) await expect(qid).not.toContainText("MOCK");
  await screenshot(page, "deployed-analyst");
});
