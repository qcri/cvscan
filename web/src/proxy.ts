// Every page and the API proxy sit behind the sign-in when CVSCAN_UI_PASSWORD is set. Unset, the
// app is open: fine on loopback, which is how compose binds it.
import { NextResponse, type NextRequest } from "next/server";
import { authConfig } from "@/lib/server/config";
import { changeAllowed } from "@/lib/server/origin";
import { SESSION_COOKIE, verifySession } from "@/lib/server/session";

/** Reachable without a session: the sign-in page and the route it posts to. */
const PUBLIC = new Set(["/signin", "/api/session"]);

export async function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  // Before anything else, signed in or not, open mode included: a change from another site's page.
  if (!changeAllowed(request)) {
    return NextResponse.json({ detail: "Refused: this came from another site." }, { status: 403 });
  }
  const auth = authConfig();
  if (auth.mode === "open" || PUBLIC.has(pathname)) return NextResponse.next();

  const signedIn =
    auth.mode === "password" &&
    (await verifySession(auth.secret, request.cookies.get(SESSION_COOKIE)?.value));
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
