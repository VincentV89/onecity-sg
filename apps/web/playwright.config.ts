import { defineConfig, devices } from "@playwright/test";

// E2E runs against the API process serving the static export with labelled MOCK adapters (dev only).
// The deployed URL is exercised by the post-deploy job with PLAYWRIGHT_BASE_URL set (no webServer).
const deployed = process.env.PLAYWRIGHT_BASE_URL;

export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["json", { outputFile: "test-results/results.json" }], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: { baseURL: deployed ?? "http://127.0.0.1:8765", trace: deployed ? "off" : "retain-on-failure", screenshot: deployed ? "off" : "only-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } }, testIgnore: deployed ? /mock-only/ : undefined },
    { name: "mobile", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, isMobile: false }, testMatch: /a11y|responsive/ },
  ],
  webServer: deployed
    ? undefined
    : { command: process.env.E2E_SERVER_CMD ?? "bash ../../scripts/e2e_server.sh", url: "http://127.0.0.1:8765/api/v1/health", reuseExistingServer: !process.env.CI, timeout: 120_000 },
});
