// Single sign-on in the browser: starting an attempt, and the words for what can go wrong. The
// server sends only a fixed code; what people read is chosen here.

/**
 * Only a place on this site, so a crafted link cannot send someone elsewhere after signing in.
 * Parsed the way the browser will parse it, against this origin; anything with control characters
 * or a backslash (which URL parsing drops or turns into "/") is refused outright.
 */
export function safeNext(next: string | null, origin: string): string {
  if (!next || !next.startsWith("/") || /[\u0000-\u001f\u007f\\]/.test(next)) return "/";
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return "/";
  }
  if (url.origin !== new URL(origin).origin) return "/";
  // Dot segments can collapse into "//host" ("/a/..//evil.example"), which the router would
  // read as another site: what is returned must itself be a plain path.
  if (url.pathname.startsWith("//") || url.pathname.startsWith("/\\")) return "/";
  return url.pathname + url.search + url.hash;
}

export type SsoPurpose = "signin" | "link" | "invite";

const MESSAGES: Record<string, string> = {
  not_linked:
    "That login is not linked to a cvscan account. Sign in with your password and link it from Your account, or ask an admin for an invite link.",
  account_off: "Your cvscan account is switched off. Ask an admin to switch it back on.",
  linked_elsewhere: "That login is already linked to another cvscan account.",
  already_linked:
    "Your account already has a different login from this provider. Unlink it first on Your account.",
  expired: "That sign-in took too long or was opened in another browser. Try again.",
  signed_out: "You were signed out while linking, so nothing was linked. Sign in and try again.",
  linked_other:
    "That login was linked to the account that started linking, not the one signed in here now.",
  link_unusable:
    "This link has been used, withdrawn or has expired. Ask whoever sent it for a new one.",
  email_taken: "That email already has an account. Sign in instead.",
  no_admin: "This install has no admin yet.",
  busy: "Too many sign-ins are in progress. Wait a minute and try again.",
  provider_cancelled: "Signing in at the provider was cancelled.",
  provider_refused: "The sign-in provider did not accept that sign-in. Try again.",
  provider_unreachable: "The sign-in provider is not answering. Try again, or use your password.",
  token_invalid: "The sign-in provider's answer could not be verified, so it was not used.",
  sso_unavailable: "Single sign-on is not set up on this install.",
  incomplete: "Sign in first to link a login.",
};

/** Words for a failure code; anything unknown gets a plain fallback, never the code's own text. */
export function ssoMessage(code: string | null | undefined): string | null {
  if (!code || code === "linked") return null;
  // Own keys only: "__proto__" from an address bar must not come back as an object.
  return Object.hasOwn(MESSAGES, code) ? MESSAGES[code] : "Single sign-on did not work. Try again.";
}

/**
 * Begin at the provider: the server keeps the attempt's binding in a cookie of this browser, and the
 * browser goes to the provider. Resolves with an error message if it could not start.
 */
export async function startSso(
  purpose: SsoPurpose,
  options: { next?: string | null; token?: string } = {},
): Promise<string> {
  try {
    const response = await fetch("/api/sso/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        purpose,
        next: safeNext(options.next ?? null, window.location.origin),
        token: options.token,
      }),
    });
    const body = (await response.json().catch(() => ({}))) as { url?: string; code?: string };
    if (response.ok && body.url) {
      window.location.assign(body.url);
      // The page is leaving; nothing to say.
      return "";
    }
    return ssoMessage(body.code ?? "failed") ?? "";
  } catch {
    return "The server could not be reached.";
  }
}
