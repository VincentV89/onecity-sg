import { expect, type Page } from "@playwright/test";

export const DEPLOYED = !!process.env.PLAYWRIGHT_BASE_URL;

/** Dev builds use MOCK dev tokens; the deployed run signs in through Cognito with out-of-band credentials. */
export async function signIn(page: Page, user = "analyst"): Promise<void> {
  await page.goto("/login/");
  await page.getByTestId("login-user").fill(DEPLOYED ? process.env.E2E_USER ?? "" : user);
  if (DEPLOYED) await page.getByTestId("login-password").fill(process.env.E2E_PASSWORD ?? "");
  await page.getByTestId("login-submit").click();
  await expect(page.getByTestId("mode-switches")).toBeVisible();
}

export async function screenshot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: `test-results/screenshots/${name}.png`, fullPage: true });
}
