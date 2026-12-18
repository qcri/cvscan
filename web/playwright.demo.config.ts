import { defineConfig, devices } from "@playwright/test";

// The read-only demo, against a demo that is already running -- the Hugging Face image, usually:
//
//   docker run --rm -p 7860:7860 cvscan-demo
//   E2E_DEMO_URL=http://127.0.0.1:7860 npx playwright test -c playwright.demo.config.ts
//
// Set DEMO_SHOTS to a directory to keep a screenshot of each page, at both widths.
export default defineConfig({
  testDir: "./e2e",
  testMatch: /readonly-demo\.spec\.ts/,
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: { baseURL: process.env.E2E_DEMO_URL ?? "http://127.0.0.1:7860" },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 1000 } },
    },
    {
      name: "mobile",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 390, height: 844 },
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
});
