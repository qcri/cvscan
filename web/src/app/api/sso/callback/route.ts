// Where the single sign-on provider sends the browser back. The API checks everything; this passes
// it the code, the state and this browser's binding, then signs the browser in (or, for a link,
// returns to the account page). Failures go back to the page the attempt started from with a code
// that page words; nothing the provider wrote reaches a page.
import { NextResponse, type NextRequest } from "next/server";
import { callApi, cameOverHttps, userCookie } from "@/lib/server/accounts";
import { failureCode, ssoCookie, ssoCookieName, unpackAttempt } from "@/lib/server/sso";
import { safeNext } from "@/lib/sso";

/**
 * A redirect to a path on this site. The Location is relative, so the browser resolves it against
 * the address it opened, whatever Host a proxy passed along. 303: the page that follows is fetched
 * with GET, and the provider's URL (with its code) is not what the browser keeps in its history.
 */
function to(request: NextRequest, path: string, params: Record<string, string> = {}) {
  const origin = request.nextUrl.origin;
  const url = new URL(safeNext(path, origin), origin);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
  return new NextResponse(null, {
    status: 303,
    headers: { location: url.pathname + url.search + url.hash },
  });
}

export async function GET(request: NextRequest) {
  const secure = cameOverHttps(request.nextUrl, request.headers);
  const query = request.nextUrl.searchParams;
  const state = (query.get("state") ?? "").slice(0, 200);
  const cookie = state ? ssoCookieName(state) : null;
  const attempt = cookie ? unpackAttempt(request.cookies.get(cookie)?.value) : null;
  let response: NextResponse;
  if (!attempt || !state) {
    response = to(request, attempt?.back ?? "/signin", { sso: "expired" });
  } else {
    let upstream: Response | null = null;
    try {
      upstream = await callApi("/auth/sso/finish", {
        method: "POST",
        body: {
          state,
          code: query.get("code")?.slice(0, 4096) ?? null,
          error: query.get("error")?.slice(0, 200) ?? null,
          binding: attempt.binding,
        },
      });
    } catch {
      upstream = null;
    }
    const body = (await upstream?.json().catch(() => ({}))) as {
      outcome?: string;
      token?: string;
      login?: string;
      next?: string;
    } | null;
    // The API checked `next` is a path on this site; `to` checks again, as it becomes a redirect.
    const next = body?.next ?? "/";
    // A failed sign-in returns to the sign-in page still on its way to where it was going.
    const going = safeNext(attempt.next, request.nextUrl.origin);
    const failed = (code: string) =>
      to(request, attempt.back, {
        sso: code,
        ...(attempt.back === "/signin" && going !== "/" ? { next: going } : {}),
      });
    if (!upstream) {
      response = failed("provider_unreachable");
    } else if (!upstream.ok || !body) {
      response = failed(failureCode(body));
    } else if (body.outcome === "signed_in" && body.token) {
      response = to(request, next);
      response.cookies.set(userCookie(secure, body.token));
    } else if (body.outcome === "linked") {
      // Which login was linked, so the account page confirms it rather than any login it shows.
      const login =
        typeof body.login === "string" && /^[a-f0-9]{32}$/.test(body.login) ? body.login : "";
      response = to(request, "/account", { sso: "linked", login });
    } else {
      response = failed("failed");
    }
  }
  // Used once, whatever happened; other attempts' cookies are left alone.
  if (cookie) response.cookies.set(ssoCookie(cookie, secure, "", 0));
  return response;
}
