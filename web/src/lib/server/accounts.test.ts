import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { proxy } from "@/proxy";
import { GET as forwardGet } from "@/app/api/backend/[...path]/route";
import { POST as acceptLink } from "@/app/api/invite/[token]/route";
import { POST as signIn } from "@/app/api/session/route";
import { accountsOn, apiHeaders, resetAccountsForTests } from "./accounts";

const HOST = "cvscan.local:3000";
const fetchMock = vi.fn();

function answer(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

beforeEach(() => {
  resetAccountsForTests();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  process.env.CVSCAN_API_TOKEN = "service-token";
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete process.env.CVSCAN_API_TOKEN;
});

it("marks every call as the web app's, so a missing session is never the service", () => {
  const headers = apiHeaders();
  expect(headers.get("x-cvscan-via")).toBe("web");
  expect(headers.get("authorization")).toBe("Bearer service-token");
  expect(headers.has("x-cvscan-session")).toBe(false);
  expect(apiHeaders("abc").get("x-cvscan-session")).toBe("abc");
});

it("remembers that accounts are on, and asks again while they are not", async () => {
  fetchMock.mockResolvedValueOnce(answer({ accounts: false }));
  expect(await accountsOn()).toBe(false);
  expect(await accountsOn()).toBe(false); // within the recheck window: not asked again
  expect(fetchMock).toHaveBeenCalledTimes(1);
  resetAccountsForTests();
  fetchMock.mockResolvedValueOnce(answer({ accounts: true }));
  expect(await accountsOn()).toBe(true);
  fetchMock.mockClear();
  expect(await accountsOn()).toBe(true);
  expect(fetchMock).not.toHaveBeenCalled();
});

it("forwards the person's session from their cookie, never a header the browser sent", async () => {
  fetchMock.mockResolvedValueOnce(answer([]));
  const request = new NextRequest(`http://${HOST}/api/backend/candidates`, {
    headers: {
      host: HOST,
      cookie: "cvscan_user=person-session",
      "x-cvscan-session": "forged",
      "x-cvscan-via": "cli",
    },
  });
  const response = await forwardGet(request, { params: Promise.resolve({ path: ["candidates"] }) });
  const sent = fetchMock.mock.calls[0][1].headers as Headers;
  expect(sent.get("x-cvscan-session")).toBe("person-session");
  expect(sent.get("x-cvscan-via")).toBe("web");
  expect(response.headers.get("cache-control")).toBe("private, no-store");
});

it("with accounts, sends a page without a session to sign in, and lets an invite through", async () => {
  fetchMock.mockResolvedValue(answer({ accounts: true }));
  const page = await proxy(new NextRequest(`http://${HOST}/library`, { headers: { host: HOST } }));
  expect(page.status).toBe(307);
  expect(page.headers.get("location")).toContain("/signin");
  const invite = await proxy(
    new NextRequest(`http://${HOST}/invite/tok`, { headers: { host: HOST } }),
  );
  expect(invite.headers.get("location")).toBeNull();
  const api = await proxy(
    new NextRequest(`http://${HOST}/api/backend/candidates`, { headers: { host: HOST } }),
  );
  expect(api.status).toBe(401);
});

it("with accounts, the old shared-password cookie signs nobody in", async () => {
  process.env.CVSCAN_UI_PASSWORD = "shared";
  process.env.CVSCAN_WEB_SECRET = "a-test-secret-of-enough-length";
  try {
    fetchMock.mockResolvedValue(answer({ accounts: true }));
    const request = new NextRequest(`http://${HOST}/library`, {
      headers: { host: HOST, cookie: "cvscan_session=anything" },
    });
    expect((await proxy(request)).status).toBe(307);
  } finally {
    delete process.env.CVSCAN_UI_PASSWORD;
    delete process.env.CVSCAN_WEB_SECRET;
  }
});

it("signs in with an email through the API and keeps the session in an httpOnly cookie", async () => {
  fetchMock
    .mockResolvedValueOnce(answer({ accounts: true }))
    .mockResolvedValueOnce(answer({ token: "new-session", user: { id: "u" } }));
  const response = await signIn(
    new NextRequest(`http://${HOST}/api/session`, {
      method: "POST",
      headers: { host: HOST, origin: `http://${HOST}`, "x-forwarded-for": "203.0.113.9" },
      body: JSON.stringify({ email: "a@example.org", password: "long-enough-pass" }),
    }),
  );
  expect(response.status).toBe(200);
  const [url, init] = fetchMock.mock.calls[1];
  expect(url).toMatch(/\/auth\/signin$/);
  expect(JSON.parse(init.body)).toEqual({ email: "a@example.org", password: "long-enough-pass" });
  const cookie = response.headers.get("set-cookie") ?? "";
  expect(cookie).toContain("cvscan_user=new-session");
  expect(cookie.toLowerCase()).toContain("httponly");
  expect(await response.text()).not.toContain("new-session");
});

it("uses a reset link without a name, and signs the browser in", async () => {
  fetchMock.mockResolvedValueOnce(answer({ token: "new-session", user: { id: "u1" } }));
  const request = new NextRequest(`http://${HOST}/api/invite/reset-token`, {
    method: "POST",
    headers: { origin: `http://${HOST}`, host: HOST, "content-type": "application/json" },
    body: JSON.stringify({ password: "a-fresh-password" }),
  });
  const response = await acceptLink(request, { params: Promise.resolve({ token: "reset-token" }) });
  expect(response.status).toBe(200);
  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
  expect(url).toContain("/invites/reset-token/accept");
  expect(JSON.parse(String(init.body))).toEqual({ name: null, password: "a-fresh-password" });
  expect(response.cookies.get("cvscan_user")?.value).toBe("new-session");
});
