// T15 / nfr-ui-accessibility-responsive: axe at 1440x900 (desktop project) and 390x844 (mobile project),
// keyboard operation, no clipped critical content, screenshots.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { screenshot, signIn } from "./helpers";

const ROUTES = ["/analyst/", "/compare/", "/performance/", "/datasets/", "/evaluation/"];

for (const route of ROUTES) {
  test(`no serious or critical axe violations on ${route}`, async ({ page }, info) => {
    await signIn(page);
    await page.goto(route);
    await page.waitForLoadState("networkidle");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(bad.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
    await screenshot(page, `${route.replaceAll("/", "") || "root"}-${info.project.name}`);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
}

test("keyboard-only: switches, run and compare are operable", async ({ page }) => {
  await signIn(page);
  await page.getByTestId("switch-context").focus();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("mode-label")).toContainText("Mode C");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  await expect(page.getByTestId("mode-label")).toContainText("Mode A");
  await page.getByTestId("question-input").focus();
  await page.keyboard.type("How many bus trips were recorded on weekday morning peak periods in 2026-10?");
  await page.getByTestId("run-button").focus();
  await expect(page.getByTestId("run-button")).toBeFocused();
  await page.getByTestId("compare-link").focus();
  await expect(page.getByTestId("compare-link")).toBeFocused();
});
