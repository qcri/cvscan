import { NextRequest } from "next/server";
import { afterAll, beforeAll, expect, it } from "vitest";
import { POST } from "./route";

const HOST = "cvscan.local:3000";
const signIn = (password: string, headers: Record<string, string> = {}) =>
  POST(
    new NextRequest(`http://${HOST}/api/session`, {
      method: "POST",
      headers: {
        host: HOST,
        origin: `http://${HOST}`,
        "x-forwarded-for": "198.51.100.7",
        ...headers,
      },
      body: JSON.stringify({ password }),
    }),
  );

beforeAll(() => {
  process.env.CVSCAN_UI_PASSWORD = "right-password";
  process.env.CVSCAN_WEB_SECRET = "a-test-secret-of-enough-length";
});
afterAll(() => {
  delete process.env.CVSCAN_UI_PASSWORD;
  delete process.env.CVSCAN_WEB_SECRET;
});

it("refuses a sign-in posted from another site", async () => {
  expect((await signIn("right-password", { origin: "https://evil.example" })).status).toBe(403);
});

it("stops comparing after repeated failures from one address", async () => {
  const statuses: number[] = [];
  for (let i = 0; i < 7; i++) statuses.push((await signIn("wrong")).status);
  // Five failures are free; the sixth makes the next try wait.
  expect(statuses.slice(0, 6)).toEqual([401, 401, 401, 401, 401, 401]);
  expect(statuses[6]).toBe(429);
  // Even the right password waits its turn: nothing is compared while the address is held back.
  const held = await signIn("right-password");
  expect(held.status).toBe(429);
  expect(held.headers.get("retry-after")).toBe("1");
  // Another address is not held back.
  expect((await signIn("right-password", { "x-forwarded-for": "203.0.113.1" })).status).toBe(200);
}, 15_000);
