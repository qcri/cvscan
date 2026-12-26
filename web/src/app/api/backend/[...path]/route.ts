// The browser's only way to the cvscan API. Forwards the request to CVSCAN_API_URL, adds the API
// token server-side (it never reaches the browser), and streams the response back without
// buffering it, so PDFs and the chat's event stream arrive as they are produced.
import type { NextRequest } from "next/server";
import { apiHeaders, USER_COOKIE } from "@/lib/server/accounts";
import { apiBaseUrl } from "@/lib/server/config";
import { changeAllowed } from "@/lib/server/origin";

/** Request headers worth passing on. Everything else (cookies above all) stays here. */
const FORWARD_REQUEST = ["accept", "content-type", "content-length", "last-event-id"];
/** Response headers dropped: hop-by-hop ones, and encoding, since fetch has already decoded the body. */
const DROP_RESPONSE = new Set([
  "connection",
  "keep-alive",
  "transfer-encoding",
  "content-encoding",
  "content-length",
  "set-cookie",
]);
/** Asks for a PDF to be shown in the page rather than downloaded. Ours; never forwarded. */
const INLINE = "inline";

type Context = { params: Promise<{ path: string[] }> };

async function forward(request: NextRequest, { params }: Context): Promise<Response> {
  // proxy.ts refuses these first; checked again here, next to the token it protects.
  if (!changeAllowed(request)) {
    return Response.json({ detail: "Refused: this came from another site." }, { status: 403 });
  }
  const { path } = await params;
  if (path.some((segment) => segment === "." || segment === ".." || segment === "")) {
    return Response.json({ detail: "Bad path." }, { status: 400 });
  }
  const search = new URLSearchParams(request.nextUrl.searchParams);
  const inline = search.get(INLINE) === "1";
  search.delete(INLINE);
  const query = search.toString();
  const target = `${apiBaseUrl()}/${path.map(encodeURIComponent).join("/")}${query ? `?${query}` : ""}`;

  // The token, the person's session from their cookie, and the mark that this is a browser's
  // request: with accounts on, a request without a session is anonymous, never the service.
  const headers = apiHeaders(request.cookies.get(USER_COOKIE)?.value);
  for (const name of FORWARD_REQUEST) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const hasBody = !["GET", "HEAD"].includes(request.method);
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      // Streams the upload through rather than reading it into memory first.
      ...(hasBody ? { duplex: "half" } : {}),
      // A browser that leaves stops the work it asked for from being streamed to nobody.
      signal: request.signal,
      cache: "no-store",
      redirect: "manual",
    } as RequestInit);
  } catch (error) {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    const cause = (error as { cause?: { code?: string } }).cause?.code ?? String(error);
    console.error(`cvscan API unreachable at ${apiBaseUrl()}: ${cause}`);
    return Response.json(
      { detail: "The cvscan API is not answering. Is it running?", unreachable: true },
      { status: 502 },
    );
  }

  const out = new Headers();
  upstream.headers.forEach((value, name) => {
    if (!DROP_RESPONSE.has(name)) out.set(name, value);
  });
  // What one person may see is not what another may: never let a shared cache keep it.
  if (!out.has("cache-control")) out.set("cache-control", "private, no-store");
  if (inline) {
    const disposition = out.get("content-disposition");
    if (disposition) out.set("content-disposition", disposition.replace(/^attachment/i, "inline"));
  }
  if (out.get("content-type")?.startsWith("text/event-stream")) {
    out.set("cache-control", "no-cache, no-transform");
    out.set("x-accel-buffering", "no");
  }
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: out,
  });
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
