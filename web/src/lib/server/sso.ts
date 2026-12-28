import { createHash } from "node:crypto";

// The cookie that ties a single sign-on attempt to the browser that started it, one per attempt
// (named after its state), so attempts in two tabs do not undo each other. It holds the
// binding the API gave (a secret, so a callback URL planted in another browser does nothing) and the
// page to return to if the attempt fails. httpOnly, SameSite=Lax (sent on the provider's redirect
// back, a top-level GET), scoped to /api/sso, and gone after ten minutes or one use.

const SSO_COOKIE_PREFIX = "cvscan_sso_";

/** The cookie of the attempt whose provider round trip carries `state`. */
export function ssoCookieName(state: string): string {
  return SSO_COOKIE_PREFIX + createHash("sha256").update(state).digest("hex").slice(0, 24);
}
export const SSO_SECONDS = 10 * 60;

/** Pages a failed attempt can return to. Anything else returns to the sign-in page. */
const BACK = /^\/(signin|account|invite\/[A-Za-z0-9_-]{1,200})$/;

export function ssoCookie(name: string, secure: boolean, value: string, maxAge = SSO_SECONDS) {
  return {
    name,
    value,
    httpOnly: true,
    sameSite: "lax" as const,
    secure,
    path: "/api/sso",
    maxAge,
  };
}

type Attempt = { binding: string; back: string; next: string | null };

/** The cookie's value: the binding, the page a failure returns to, and where a sign-in was going. */
export function packAttempt(binding: string, back: string, next: string | null = null): string {
  const value: Attempt = { binding, back: BACK.test(back) ? back : "/signin", next };
  return Buffer.from(JSON.stringify(value)).toString("base64url");
}

/** What `packAttempt` packed, or null when the cookie is missing or not ours. */
export function unpackAttempt(value: string | undefined): Attempt | null {
  if (!value || value.length > 4000) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(Buffer.from(value, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  const { binding, back, next } = (parsed ?? {}) as Partial<Record<keyof Attempt, unknown>>;
  if (typeof binding !== "string" || !/^[A-Za-z0-9_-]{16,200}$/.test(binding)) return null;
  return {
    binding,
    back: typeof back === "string" && BACK.test(back) ? back : "/signin",
    next: typeof next === "string" ? next : null,
  };
}

/** A failure code from the API, if it is one of ours: only those reach a page, as words it chooses. */
export function failureCode(body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  const code = (detail as { code?: unknown } | null)?.code;
  return typeof code === "string" && /^[a-z_]{1,40}$/.test(code) ? code : "failed";
}
