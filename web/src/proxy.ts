// Every page and the API proxy sit behind the sign-in when CVSCAN_UI_PASSWORD is set. Unset, the
// app is open: fine on loopback, which is how compose binds it.
import { NextResponse, type NextRequest } from "next/server";
import { accountsOn, USER_COOKIE } from "@/lib/server/accounts";
import { authConfig } from "@/lib/server/config";
import { changeAllowed } from "@/lib/server/origin";
import { SESSION_COOKIE, verifySession } from "@/lib/server/session";

/**
 * Reachable without a session: the sign-in page, the route it posts to, and single sign-on's start
 * and return (linking a login checks for a session at the API).
 */
const PUBLIC = new Set(["/signin", "/api/session", "/api/sso/start", "/api/sso/callback"]);
/** With accounts, also the invite pages, which make an account and sign in. */
const INVITE = /^\/(api\/)?invite\/[^/]+$/;

export async function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  // Before anything else, signed in or not, open mode included: a change from another site's page.
  if (!changeAllowed(request)) {
    return NextResponse.json({ detail: "Refused: this came from another site." }, { status: 403 });
  }
  if (PUBLIC.has(pathname)) return NextResponse.next();

  let signedIn: boolean;
  if (await accountsOn()) {
    // Whether the session is still good is the API's to say, on every call; a page whose calls
    // come back 401 sends the person here again. The shared password no longer signs anyone in.
    if (INVITE.test(pathname)) return NextResponse.next();
    signedIn = Boolean(request.cookies.get(USER_COOKIE)?.value);
  } else {
    const auth = authConfig();
    if (auth.mode === "open") return NextResponse.next();
    signedIn =
      auth.mode === "password" &&
      (await verifySession(auth.secret, request.cookies.get(SESSION_COOKIE)?.value));
  }
  if (signedIn) return NextResponse.next();

  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  }
  const signin = new URL("/signin", request.url);
  if (pathname + search !== "/") signin.searchParams.set("next", pathname + search);
  return NextResponse.redirect(signin);
}

export const config = {
  // Everything but the build's static assets.
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
