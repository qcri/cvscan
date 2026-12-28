// Accounts in the web app: whether the install uses them, the cookie that holds a person's API
// session, and calls the server makes to the API on someone's behalf.
//
// The API is the authority: it checks every session and refuses what a role may not see. What the
// web app decides here (which sign-in form, whether to redirect) is for people, not protection.
import { apiBaseUrl, apiToken } from "@/lib/server/config";

/** Holds the API session token. httpOnly, so script never reads it. */
export const USER_COOKIE = "cvscan_user";
/** How long the cookie lives; the API's session ends at the same time. */
export const USER_SECONDS = 7 * 24 * 60 * 60;

export type Role = "admin" | "staff" | "member";
export type User = { id: string; email: string; name: string; role: Role; active: boolean };

/** Headers for a call to the API from this server: the token, and that it comes from the web app. */
export function apiHeaders(session?: string, extra: Record<string, string> = {}): Headers {
  const headers = new Headers(extra);
  const token = apiToken();
  if (token) headers.set("authorization", `Bearer ${token}`);
  // Tells the API this is a browser's request, so a missing session means "not signed in" rather
  // than "the service". The browser cannot set it: the backend proxy forwards only listed headers.
  headers.set("x-cvscan-via", "web");
  if (session) headers.set("x-cvscan-session", session);
  return headers;
}

/** Call the API from this server. Throws only when the API cannot be reached. */
export async function callApi(
  path: string,
  init: { method?: string; body?: unknown; session?: string } = {},
): Promise<Response> {
  return fetch(`${apiBaseUrl()}${path}`, {
    method: init.method ?? "GET",
    headers: apiHeaders(
      init.session,
      init.body === undefined ? {} : { "content-type": "application/json" },
    ),
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
    cache: "no-store",
  });
}

// Switching to accounts is one-way (accounts are switched off, never deleted), so once seen it is
// remembered; "not yet" is asked again after a few seconds, so creating the first admin takes
// effect without a restart.
let known = false;
let checkedAt = 0;
const RECHECK_MS = 5_000;

/** Whether the install uses accounts. When the API cannot be asked, the last answer stands. */
export async function accountsOn(): Promise<boolean> {
  if (known) return true;
  if (Date.now() - checkedAt < RECHECK_MS) return false;
  try {
    const response = await callApi("/auth/status");
    if (response.ok) known = Boolean(((await response.json()) as { accounts?: boolean }).accounts);
    checkedAt = Date.now();
  } catch {
    // Unreachable: keep the last answer. The API enforces accounts itself either way.
  }
  return known;
}

/** For tests: forget what was learned. */
export function resetAccountsForTests(): void {
  known = false;
  checkedAt = 0;
}

/** The cookie's settings: Secure whenever the request came over HTTPS. */
export function userCookie(secure: boolean, value: string, maxAge = USER_SECONDS) {
  return {
    name: USER_COOKIE,
    value,
    httpOnly: true,
    sameSite: "lax" as const,
    secure,
    path: "/",
    maxAge,
  };
}

export function cameOverHttps(url: URL, headers: Headers): boolean {
  return url.protocol === "https:" || headers.get("x-forwarded-proto") === "https";
}

/**
 * What the single sign-on button names ("Continue with …"), or null when the API has none set up
 * or accounts are off. Asked per request: it costs one local call and changes only with a restart.
 */
export async function ssoLabel(): Promise<string | null> {
  try {
    const response = await callApi("/auth/status");
    if (!response.ok) return null;
    const body = (await response.json()) as { sso?: unknown };
    return typeof body.sso === "string" && body.sso ? body.sso : null;
  } catch {
    return null;
  }
}
