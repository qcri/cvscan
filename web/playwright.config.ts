import { defineConfig, devices } from "@playwright/test";

// Three servers: the API on a database seeded from samples/, the web app in front of it with a
// password, and a second web app with no password whose API is not running -- which is how the
// "API down" state and open (password-less) mode are tested against the real proxy.
const API_PORT = Number(process.env.E2E_API_PORT ?? 18511);
const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 18512);
const DOWN_PORT = Number(process.env.E2E_DOWN_PORT ?? 18513);
/** A port nothing listens on. */
const DEAD_PORT = Number(process.env.E2E_DEAD_PORT ?? 18519);

export const PASSWORD = "e2e-password";
export const API_TOKEN = "e2e-api-token";
export const DOWN_URL = `http://127.0.0.1:${DOWN_PORT}`;

const shared = { CVSCAN_WEB_SECRET: "e2e-secret-0123456789abcdef", NODE_ENV: "production" };
// `next start` serves the production build; `npm run build` first (CI does, and so does `npm run e2e`
// locally if you build before it).
const start = (port: number) => `npx next start -p ${port} -H 127.0.0.1`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 1000 },
        storageState: "e2e/.auth/session.json",
      },
      dependencies: ["setup"],
      // The read-only demo has a config of its own, against a running demo image.
      testIgnore: [/auth\.setup\.ts/, /readonly-demo\.spec\.ts/],
    },
  ],
  webServer: [
    {
      command: "bash e2e/start-api.sh",
      url: `http://127.0.0.1:${API_PORT}/health`,
      env: { E2E_API_PORT: String(API_PORT), E2E_API_TOKEN: API_TOKEN },
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: start(WEB_PORT),
      url: `http://127.0.0.1:${WEB_PORT}/signin`,
      env: {
        ...shared,
        CVSCAN_API_URL: `http://127.0.0.1:${API_PORT}`,
        CVSCAN_API_TOKEN: API_TOKEN,
        CVSCAN_UI_PASSWORD: PASSWORD,
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: start(DOWN_PORT),
      url: `${DOWN_URL}/signin`,
      env: { ...shared, CVSCAN_API_URL: `http://127.0.0.1:${DEAD_PORT}` },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
