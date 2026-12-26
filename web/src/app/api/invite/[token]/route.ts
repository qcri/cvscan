// An invite or reset link: what it is for (GET), and using it (POST), which makes the account (an
// invite) or sets a new password (a reset) and signs the browser in. Reachable without a session;
// the token in the path is the credential.
import { NextResponse, type NextRequest } from "next/server";
import { callApi, cameOverHttps, userCookie } from "@/lib/server/accounts";
import { changeAllowed } from "@/lib/server/origin";

type Context = { params: Promise<{ token: string }> };

function detail(body: unknown, fallback: string): string {
  const value = (body as { detail?: unknown } | null)?.detail;
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.length)
    return String((value[0] as { msg?: string }).msg ?? fallback);
  return fallback;
}

export async function GET(_request: NextRequest, { params }: Context) {
  const { token } = await params;
  const upstream = await callApi(`/invites/${encodeURIComponent(token)}`).catch(() => null);
  if (!upstream)
    return NextResponse.json({ detail: "The cvscan API is not answering." }, { status: 502 });
  const body = await upstream.json().catch(() => ({}));
  if (!upstream.ok)
    return NextResponse.json(
      { detail: detail(body, "This link cannot be used.") },
      { status: upstream.status },
    );
  return NextResponse.json(body);
}

export async function POST(request: NextRequest, { params }: Context) {
  if (!changeAllowed(request)) {
    return NextResponse.json({ detail: "Refused: this came from another site." }, { status: 403 });
  }
  const { token } = await params;
  const sent = (await request.json().catch(() => ({}))) as { name?: unknown; password?: unknown };
  const upstream = await callApi(`/invites/${encodeURIComponent(token)}/accept`, {
    method: "POST",
    body: {
      // A reset link sends no name.
      name: typeof sent.name === "string" && sent.name.trim() ? sent.name : null,
      password: typeof sent.password === "string" ? sent.password : "",
    },
  }).catch(() => null);
  if (!upstream)
    return NextResponse.json({ detail: "The cvscan API is not answering." }, { status: 502 });
  const body = (await upstream.json().catch(() => ({}))) as { token?: string };
  if (!upstream.ok || !body.token) {
    return NextResponse.json(
      { detail: detail(body, "Using the link failed.") },
      { status: upstream.ok ? 502 : upstream.status },
    );
  }
  const response = NextResponse.json({ ok: true });
  response.cookies.set(userCookie(cameOverHttps(request.nextUrl, request.headers), body.token));
  return response;
}
