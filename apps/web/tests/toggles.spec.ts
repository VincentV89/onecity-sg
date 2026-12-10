// T01: toggle matrix in a real browser.
import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

const STATES = [
  { context: false, duckdb: false, mode: "A" },
  { context: true, duckdb: false, mode: "B" },
  { context: false, duckdb: true, mode: "C" },
  { context: true, duckdb: true, mode: "D" },
];

test("defaults to both ON (mode D) and each switch flips independently", async ({ page }) => {
  await signIn(page);
  const ctx = page.getByTestId("switch-context");
  const duck = page.getByTestId("switch-duckdb");
  await expect(ctx).toBeChecked();
  await expect(duck).toBeChecked();
  await expect(page.getByTestId("mode-label")).toContainText("Mode D");
  const runRequests: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().includes("/api/v1/runs")) runRequests.push(r.url()); });
  for (const s of STATES) {
    if ((await ctx.isChecked()) !== s.context) {
      const duckBefore = await duck.isChecked();
      await ctx.click();
      await expect(duck).toBeChecked({ checked: duckBefore });
    }
    if ((await duck.isChecked()) !== s.duckdb) {
      const ctxBefore = await ctx.isChecked();
      await duck.click();
      await expect(ctx).toBeChecked({ checked: ctxBefore });
    }
    await expect(ctx).toBeChecked({ checked: s.context });
    await expect(duck).toBeChecked({ checked: s.duckdb });
    await expect(page.getByTestId("mode-label")).toContainText(`Mode ${s.mode}`);
  }
  // Flipping one never changes the other.
  const before = await duck.isChecked();
  await ctx.click();
  await expect(duck).toBeChecked({ checked: before });
  expect(runRequests).toHaveLength(0); // no automatic run on toggle
});

test("submitted JSON carries both flags as real booleans in all four states", async ({ page }) => {
  test.skip(!!process.env.PLAYWRIGHT_BASE_URL, "request capture uses intercepted submissions (mock API only)");
  await signIn(page);
  const ctx = page.getByTestId("switch-context");
  const duck = page.getByTestId("switch-duckdb");
  await page.route("**/api/v1/runs", async (route) => {
    // Capture without executing: respond 409 so the UI stays idle between states.
    await route.fulfill({ status: 409, contentType: "application/json", body: JSON.stringify({ code: "IDEMPOTENCY_CONFLICT", message: "captured" }) });
  });
  await page.getByTestId("question-input").fill("How many bus trips were recorded on weekday morning peak periods in 2026-10?");
  for (const s of STATES) {
    if ((await ctx.isChecked()) !== s.context) await ctx.click();
    if ((await duck.isChecked()) !== s.duckdb) await duck.click();
    const [req] = await Promise.all([page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/api/v1/runs")), page.getByTestId("run-button").click()]);
    const body = req.postDataJSON();
    expect(typeof body.context_enabled).toBe("boolean");
    expect(typeof body.duckdb_enabled).toBe("boolean");
    expect(body.context_enabled).toBe(s.context);
    expect(body.duckdb_enabled).toBe(s.duckdb);
  }
});

test("reload persists only the browser-local selection", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("switch-context").click();
  await expect(page.getByTestId("mode-label")).toContainText("Mode C");
  await page.reload();
  await expect(page.getByTestId("mode-label")).toContainText("Mode C");
  await expect(page.getByTestId("switch-context")).not.toBeChecked();
  await expect(page.getByTestId("switch-duckdb")).toBeChecked();
  // A fresh browser context (another user/session) still defaults to D: no global backend default changed.
  const other = await page.context().browser()!.newContext();
  const p2 = await other.newPage();
  await signIn(p2, "second");
  await expect(p2.getByTestId("mode-label")).toContainText("Mode D");
  await other.close();
});
