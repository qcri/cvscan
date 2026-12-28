// Start single sign-on: the API makes the attempt and says where to send the browser; this keeps
// the binding in a cookie of this browser and answers with the provider's URL, which the page
// opens. A POST behind the same-origin check, so another site cannot start a link for someone.
import { NextResponse, type NextRequest } from "next/server";
import { callApi, cameOverHttps, USER_COOKIE } from "@/lib/server/accounts";
import { changeAllowed } from "@/lib/server/origin";
import { failureCode, packAttempt, ssoCookie, ssoCookieName } from "@/lib/server/sso";

type Purpose = "signin" | "link" | "invite";

export async function POST(request: NextRequest) {
  if (!changeAllowed(request)) {
    return NextResponse.json({ detail: "Refused: this came from another site." }, { status: 403 });
  }
  const parsed: unknown = await request.json().catch(() => null);
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return NextResponse.json({ code: "incomplete" }, { status: 400 });
  }
  const sent = parsed as { purpose?: unknown; next?: unknown; token?: unknown };
  const purpose: Purpose =
    sent.purpose === "link" || sent.purpose === "invite" ? sent.purpose : "signin";
  const token = typeof sent.token === "string" ? sent.token : null;
  const next = typeof sent.next === "string" ? sent.next : null;
  const back =
    purpose === "link"
      ? "/account"
      : purpose === "invite" && token
        ? `/invite/${token}`
        : "/signin";
  let upstream: Response;
  try {
    upstream = await callApi("/auth/sso/start", {
      method: "POST",
      body: { purpose, next, link_token: purpose === "invite" ? token : null },
      // Only linking acts for whoever is signed in; a sign-in must not fail on a stale cookie.
      session: purpose === "link" ? request.cookies.get(USER_COOKIE)?.value : undefined,
    });
  } catch {
    return NextResponse.json({ code: "provider_unreachable" }, { status: 502 });
  }
  const body = (await upstream.json().catch(() => ({}))) as { url?: string; binding?: string };
  if (!upstream.ok || !body.url || !body.binding) {
    const status = upstream.status === 401 ? 401 : upstream.ok ? 502 : upstream.status;
    return NextResponse.json({ code: failureCode(body) }, { status });
  }
  let state: string | null = null;
  try {
    state = new URL(body.url).searchParams.get("state");
  } catch {
    state = null;
  }
  if (!state) return NextResponse.json({ code: "provider_unreachable" }, { status: 502 });
  const response = NextResponse.json({ url: body.url });
  response.cookies.set(
    ssoCookie(
      ssoCookieName(state),
      cameOverHttps(request.nextUrl, request.headers),
      packAttempt(body.binding, back, next),
    ),
  );
  return response;
}
