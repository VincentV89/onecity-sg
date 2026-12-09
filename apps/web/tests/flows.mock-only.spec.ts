// End-to-end flows over the labelled MOCK API: streaming, evidence, abstention, compare, performance,
// failure display, and first-feedback latency (nfr-ui-feedback-latency). Never run against the deployed URL.
import { expect, test } from "@playwright/test";
import { screenshot, signIn } from "./helpers";

const Q = "How many bus trips were recorded on weekday morning peak periods in 2026-10?";

test("fixture banner is visible in dev", async ({ page }) => {
  await signIn(page);
  await expect(page.getByTestId("fixture-banner")).toContainText("MOCK");
  await expect(page.getByTestId("coverage-badge")).toContainText("SYNTHETIC");
});

test("single run streams phases and shows SQL, query id and effective engine", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("question-input").fill(Q);
  await page.getByTestId("run-button").click();
  await expect(page.getByTestId("run-status")).toHaveText("COMPLETED", { timeout: 30_000 });
  await expect(page.getByTestId("kpi-card").first()).toBeVisible();
  await page.getByTestId("tab-sql").click();
  await expect(page.getByTestId("query-id").first()).toContainText("MOCK-");
  await expect(page.getByTestId("effective-engine").first()).toHaveText("DuckDB");
  await page.getByTestId("tab-timeline").click();
  await expect(page.getByTestId("event-timeline").locator("li")).not.toHaveCount(0);
  await expect(page.getByTestId("event-timeline")).toContainText("completed on DuckDB (verified)");
  await screenshot(page, "analyst-completed-desktop");
});

test("first UI feedback within 1 s of the 202 response (10 trials)", async ({ page }) => {
  await signIn(page);
  const samples: number[] = [];
  for (let i = 0; i < 10; i++) {
    await page.getByTestId("question-input").fill(`${Q} (trial ${i})`);
    const responsePromise = page.waitForResponse((r) => r.url().endsWith("/api/v1/runs") && r.status() === 202);
    await page.getByTestId("run-button").click();
    await responsePromise;
    const t0 = Date.now();
    await expect(page.getByTestId("submit-status")).toContainText(`Accepted run`, { timeout: 1000 });
    samples.push(Date.now() - t0);
    await expect(page.getByTestId("run-status")).not.toHaveText(/QUEUED|ACCEPTED|DISCOVERING|PLANNING|QUERYING|SYNTHESIZING/, { timeout: 30_000 });
  }
  test.info().annotations.push({ type: "feedback_ms", description: JSON.stringify(samples) });
  expect(Math.max(...samples)).toBeLessThanOrEqual(1000);
});

test("unsupported question abstains with reason and no KPI", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("question-input").fill("How many unique individuals took a train in 2026-10?");
  await page.getByTestId("run-button").click();
  await expect(page.getByTestId("run-status")).toHaveText("ABSTAINED", { timeout: 30_000 });
  await expect(page.getByTestId("abstention")).toContainText("Try instead");
  await expect(page.getByTestId("kpi-card")).toHaveCount(0);
});

test("compare shows four independent cards with requested == actual mode and not-evaluated scores", async ({ page }) => {
  await signIn(page);
  await page.goto(`/compare/?q=${encodeURIComponent(Q)}`);
  await page.getByTestId("compare-run").click();
  for (const m of ["A", "B", "C", "D"]) {
    await expect(page.getByTestId(`compare-status-${m}`)).toHaveText("COMPLETED", { timeout: 60_000 });
    await expect(page.getByTestId(`compare-actual-${m}`)).toHaveText(m);
    await expect(page.getByTestId(`compare-score-${m}`)).toHaveText("not evaluated");
  }
  await expect(page.getByTestId("compare-summary")).toContainText("not an engine-only comparison");
  await screenshot(page, "compare-desktop");
});

test("performance smoke shows both engine cards and the hash match without claiming a speedup", async ({ page }) => {
  await signIn(page);
  await page.goto("/performance/");
  await page.getByTestId("perf-run").click();
  await expect(page.getByTestId("perf-status")).toHaveText(/completed/, { timeout: 60_000 });
  await expect(page.getByTestId("perf-hash-match")).toContainText("MATCH");
  await expect(page.getByTestId("perf-speedup")).toContainText("none");
  await expect(page.getByTestId("perf-engine-v3")).toBeVisible();
  await expect(page.getByTestId("perf-engine-duckdb")).toBeVisible();
  await screenshot(page, "performance-desktop");
});

test("benchmark mode is admin-only and the error is shown, not hidden", async ({ page }) => {
  await signIn(page);
  await page.goto("/performance/");
  await page.getByTestId("perf-reps").selectOption("10");
  await page.getByTestId("perf-run").click();
  await expect(page.getByTestId("perf-error")).toContainText("FORBIDDEN");
});

test("datasets page renders release facts and evaluation page states missing report honestly", async ({ page }) => {
  await signIn(page);
  await page.goto("/datasets/");
  await expect(page.getByTestId("release-hash")).toContainText("dataset hash");
  await expect(page.getByTestId("tables-table")).toContainText("fact_od");
  await page.goto("/evaluation/");
  await expect(page.getByTestId("evaluation-missing")).toBeVisible();
});

test("run page deep link renders evidence", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("question-input").fill(Q);
  const [resp] = await Promise.all([page.waitForResponse((r) => r.url().endsWith("/api/v1/runs")), page.getByTestId("run-button").click()]);
  const runId = (await resp.json()).run_id;
  await expect(page.getByTestId("run-status")).toHaveText("COMPLETED", { timeout: 30_000 });
  await page.goto(`/runs/${runId}/`);
  await expect(page.getByTestId("run-detail")).toContainText(runId.slice(0, 8));
});
