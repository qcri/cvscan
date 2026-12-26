// Sign in (POST) and sign out (DELETE). The cookie is httpOnly, SameSite=Lax, and Secure whenever
// the request arrived over HTTPS, so it is never readable by script and never sent cross-site.
import { NextResponse, type NextRequest } from "next/server";
import { clientOf, SignInLimiter } from "@/lib/server/attempts";
import {
  accountsOn,
  callApi,
  cameOverHttps,
  USER_COOKIE,
  userCookie,
  type User,
} from "@/lib/server/accounts";
import { authConfig } from "@/lib/server/config";
import { changeAllowed } from "@/lib/server/origin";
import {
  passwordMatches,
  SESSION_COOKIE,
  SESSION_SECONDS,
  signSession,
} from "@/lib/server/session";

const limiter = new SignInLimiter();

const refused = () =>
  NextResponse.json({ detail: "Refused: this came from another site." }, { status: 403 });

const secure = (request: NextRequest) => cameOverHttps(request.nextUrl, request.headers);

/** Sign in with an email and password: the API checks them and opens a session for this cookie. */
async function signInWithAccount(request: NextRequest): Promise<NextResponse> {
  let email = "";
  let password = "";
  try {
    const body = (await request.json()) as { email?: unknown; password?: unknown };
    email = typeof body.email === "string" ? body.email : "";
    password = typeof body.password === "string" ? body.password : "";
  } catch {
    // an unreadable body is a wrong password
  }
  const client = clientOf(request.headers);
  const wait = limiter.begin(client);
  if (wait > 0) {
    return NextResponse.json(
      { detail: `Too many tries. Wait ${wait} s and try again.` },
      { status: 429, headers: { "retry-after": String(wait) } },
    );
  }
  let upstream: Response;
  try {
    upstream = await callApi("/auth/signin", { method: "POST", body: { email, password } });
  } catch {
    limiter.release(client, false);
    return NextResponse.json({ detail: "The cvscan API is not answering." }, { status: 502 });
  }
  limiter.release(client, upstream.ok);
  const body = (await upstream.json().catch(() => ({}))) as { token?: string; detail?: unknown };
  if (!upstream.ok || !body.token) {
    const detail = typeof body.detail === "string" ? body.detail : "Signing in failed.";
    const headers = upstream.headers.get("retry-after")
      ? { "retry-after": upstream.headers.get("retry-after")! }
      : undefined;
    return NextResponse.json({ detail }, { status: upstream.ok ? 502 : upstream.status, headers });
  }
  const response = NextResponse.json({ ok: true });
  response.cookies.set(userCookie(cameOverHttps(request.nextUrl, request.headers), body.token));
  return response;
}

export async function POST(request: NextRequest) {
  if (!changeAllowed(request)) return refused();
  if (await accountsOn()) return signInWithAccount(request);
  const auth = authConfig();
  if (auth.mode === "open") return NextResponse.json({ ok: true });
  if (auth.mode === "misconfigured") {
    return NextResponse.json({ detail: auth.reason }, { status: 500 });
  }
  let password = "";
  try {
    const body = (await request.json()) as { password?: unknown };
    password = typeof body.password === "string" ? body.password : "";
  } catch {
    // an unreadable body is a wrong password
  }
  // Limited before the password is compared, so a refused guess learns nothing.
  const client = clientOf(request.headers);
  const wait = limiter.begin(client);
  if (wait > 0) {
    return NextResponse.json(
      { detail: `Too many tries. Wait ${wait} s and try again.` },
      { status: 429, headers: { "retry-after": String(wait) } },
    );
  }
  let ok = false;
  try {
    ok = await passwordMatches(auth.secret, auth.password, password);
    // A pause on every failure, holding its slot, so parallel guesses queue behind it.
    if (!ok) await new Promise((resolve) => setTimeout(resolve, 600));
  } finally {
    limiter.release(client, ok);
  }
  if (!ok) return NextResponse.json({ detail: "That password is not right." }, { status: 401 });
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, await signSession(auth.secret), {
    httpOnly: true,
    sameSite: "lax",
    secure: secure(request),
    path: "/",
    maxAge: SESSION_SECONDS,
  });
  return response;
}

export async function DELETE(request: NextRequest) {
  if (!changeAllowed(request)) return refused();
  const session = request.cookies.get(USER_COOKIE)?.value;
  if (session) {
    // End it at the API too, so a copied cookie stops working; leave even if the API is down.
    await callApi("/auth/signout", { method: "POST", session }).catch(() => undefined);
  }
  const response = NextResponse.json({ ok: true });
  response.cookies.set(userCookie(false, "", 0));
  response.cookies.set(SESSION_COOKIE, "", {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  return response;
}

/**
 * Whether this deployment asks for a sign-in, for the shell's sign-out control, and with accounts,
 * who is signed in (so the shell can show their name and the pages their role allows).
 */
export async function GET(request: NextRequest) {
  if (!(await accountsOn())) {
    return NextResponse.json({
      required: authConfig().mode !== "open",
      accounts: false,
      user: null,
    });
  }
  const session = request.cookies.get(USER_COOKIE)?.value;
  let user: User | null = null;
  if (session) {
    const response = await callApi("/me", { session }).catch(() => null);
    if (response?.ok) user = (await response.json()) as User;
  }
  return NextResponse.json({ required: true, accounts: true, user });
}
