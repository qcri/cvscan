import { NextRequest } from "next/server";
import { afterEach, expect, it, vi } from "vitest";
import { ssoCookieName, unpackAttempt } from "@/lib/server/sso";
import { POST } from "./route";

const HOST = "cvscan.local:3000";
const start = (body: string, origin = `http://${HOST}`) =>
  POST(
    new NextRequest(`http://${HOST}/api/sso/start`, {
      method: "POST",
      headers: { host: HOST, origin, "content-type": "application/json" },
      body,
    }),
  );

afterEach(() => vi.unstubAllGlobals());

it("refuses a start from another site", async () => {
  expect((await start("{}", "https://evil.example")).status).toBe(403);
});

it("refuses a body that is not an object", async () => {
  for (const body of ["null", "[]", "3", "not json"]) expect((await start(body)).status).toBe(400);
});

it("keeps the attempt in a cookie named after its state", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            url: "https://idp.example/authorize?state=abc&x=1",
            binding: "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde",
          }),
        ),
    ),
  );
  const response = await start(JSON.stringify({ purpose: "signin", next: "/cases/1" }));
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ url: "https://idp.example/authorize?state=abc&x=1" });
  const cookie = response.headers.getSetCookie().join("\n");
  const value = new RegExp(`${ssoCookieName("abc")}=([^;]+)`).exec(cookie)?.[1];
  expect(unpackAttempt(value)).toEqual({
    binding: "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde",
    back: "/signin",
    next: "/cases/1",
  });
  expect(cookie).toMatch(/HttpOnly/i);
  expect(cookie).toMatch(/Path=\/api\/sso/);
});
