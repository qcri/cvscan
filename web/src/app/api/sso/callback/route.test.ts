import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { packAttempt, ssoCookieName } from "@/lib/server/sso";
import { GET } from "./route";

const BINDING = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde";
const attempt = (back: string, next: string | null = null) => packAttempt(BINDING, back, next);
const where = (response: Response) => new URL(response.headers.get("location")!, `http://${HOST}`);
const HOST = "cvscan.local:3000";

/** The provider coming back with `query`; `cookie`, the attempt cookie for state "s". */
const callback = (query: string, cookie?: string, extra = "") =>
  GET(
    new NextRequest(`http://${HOST}/api/sso/callback?${query}`, {
      headers: {
        host: HOST,
        cookie: [cookie ? `${ssoCookieName("s")}=${cookie}` : "", extra].filter(Boolean).join("; "),
      },
    }),
  );

let sent: unknown[] = [];
function answer(status: number, body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init: RequestInit) => {
      sent.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify(body), { status });
    }),
  );
}

beforeEach(() => {
  sent = [];
});
afterEach(() => {
  vi.unstubAllGlobals();
});

it("signs the browser in and goes where the API says, clearing the attempt", async () => {
  answer(200, { outcome: "signed_in", token: "session-token", next: "/cases/1" });
  const response = await callback("code=c&state=s", attempt("/signin"));
  expect(response.status).toBe(303);
  expect(where(response).pathname).toBe("/cases/1");
  expect(sent).toEqual([{ state: "s", code: "c", error: null, binding: BINDING }]);
  const cookies = response.headers.getSetCookie().join("\n");
  expect(cookies).toMatch(/cvscan_user=session-token/);
  expect(cookies).toContain(`${ssoCookieName("s")}=;`);
  expect(cookies).toMatch(/Max-Age=0/);
});

it("never redirects off the site, whatever comes back as next", async () => {
  answer(200, { outcome: "signed_in", token: "t", next: "//evil.example/x" });
  const location = where(await callback("code=c&state=s", attempt("/signin")));
  expect(location.host).toBe(HOST);
  expect(location.pathname).toBe("/");
});

it("returns a failure to the page it started from, as a code", async () => {
  answer(400, { detail: { code: "not_linked" } });
  const location = where(await callback("code=c&state=s", attempt("/invite/tok1")));
  expect(location.pathname).toBe("/invite/tok1");
  expect(location.searchParams.get("sso")).toBe("not_linked");
});

it("a link goes back to the account page", async () => {
  answer(200, { outcome: "linked", login: "a".repeat(32), next: "/account" });
  const location = where(await callback("code=c&state=s", attempt("/account")));
  expect(location.pathname + location.search).toBe(`/account?sso=linked&login=${"a".repeat(32)}`);
});

it("without this browser's attempt cookie, asks nothing of the API", async () => {
  answer(200, { outcome: "signed_in", token: "t", next: "/" });
  const location = where(await callback("code=c&state=s"));
  expect(location.searchParams.get("sso")).toBe("expired");
  expect(sent).toEqual([]);
});

it("an attempt in another tab keeps its own cookie", async () => {
  answer(200, { outcome: "signed_in", token: "t", next: "/" });
  const other = `${ssoCookieName("other-state")}=${attempt("/signin")}`;
  const response = await callback("code=c&state=s", attempt("/signin"), other);
  const cookies = response.headers.getSetCookie().join("\n");
  expect(cookies).not.toContain(ssoCookieName("other-state"));
  expect(sent).toEqual([{ state: "s", code: "c", error: null, binding: BINDING }]);
});

it("the redirect is relative, so a proxy's Host cannot send the browser elsewhere", async () => {
  answer(200, { outcome: "signed_in", token: "t", next: "/cases" });
  expect((await callback("code=c&state=s", attempt("/signin"))).headers.get("location")).toBe(
    "/cases",
  );
});

it("refuses dot segments that collapse into another site", async () => {
  answer(200, { outcome: "signed_in", token: "t", next: "/a/..//evil.example/x" });
  expect((await callback("code=c&state=s", attempt("/signin"))).headers.get("location")).toBe("/");
});

it("a failed sign-in keeps where it was going", async () => {
  answer(400, { detail: { code: "not_linked" } });
  const location = where(await callback("code=c&state=s", attempt("/signin", "/cases/42")));
  expect(location.pathname).toBe("/signin");
  expect(location.searchParams.get("next")).toBe("/cases/42");
  expect(location.searchParams.get("sso")).toBe("not_linked");
});
