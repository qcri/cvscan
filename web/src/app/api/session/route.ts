// Sign in (POST) and sign out (DELETE). The cookie is httpOnly, SameSite=Lax, and Secure whenever
// the request arrived over HTTPS, so it is never readable by script and never sent cross-site.
import { NextResponse, type NextRequest } from "next/server";
import { clientOf, SignInLimiter } from "@/lib/server/attempts";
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

function secure(request: NextRequest): boolean {
  return (
    request.nextUrl.protocol === "https:" || request.headers.get("x-forwarded-proto") === "https"
  );
}

export async function POST(request: NextRequest) {
  if (!changeAllowed(request)) return refused();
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
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, "", {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  return response;
}

/** Whether this deployment asks for a password, for the shell's sign-out control. */
export async function GET() {
  return NextResponse.json({ required: authConfig().mode !== "open" });
}
