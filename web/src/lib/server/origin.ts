// Cross-site request forgery: a page elsewhere can make a visitor's browser post a form here, and
// the proxy would add the API token to it. Browsers say where a request came from (Origin, or
// failing that Referer), so a change is accepted only from this app's own origin: scheme, host
// and port all equal.
import { trustProxy, webOrigins } from "./config";

const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

function originOf(value: string): string | null {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.origin : null;
  } catch {
    return null;
  }
}

const first = (value: string | null) => value?.split(",")[0]?.trim() || null;

/**
 * The origin this request was made to: its own scheme, and its Host. Behind a proxy that ends TLS
 * or rewrites Host, that is the proxy's view, not the browser's; with `trusted` the proxy's
 * X-Forwarded-Proto and X-Forwarded-Host say what the browser opened.
 */
export function ownOrigin(request: Request, trusted: boolean): string | null {
  const url = new URL(request.url);
  let scheme = url.protocol.replace(/:$/, "");
  let host = request.headers.get("host") ?? url.host;
  if (trusted) {
    scheme = first(request.headers.get("x-forwarded-proto")) ?? scheme;
    host = first(request.headers.get("x-forwarded-host")) ?? host;
  }
  return originOf(`${scheme}://${host}`);
}

/**
 * Whether a request may change anything. Reads always may. A change must come from an allowed
 * origin: CVSCAN_WEB_ORIGIN's list when set, else the request's own (see `ownOrigin`). A request
 * naming neither Origin nor Referer comes from a program, not a browser page, and cannot be forged
 * by one: browsers always send Origin on a cross-origin POST, PUT, PATCH or DELETE.
 */
export function changeAllowed(
  request: Request,
  allowed: string[] = webOrigins(),
  trusted: boolean = trustProxy(),
): boolean {
  if (SAFE.has(request.method.toUpperCase())) return true;
  const headers = request.headers;
  const said = headers.get("origin") ?? headers.get("referer");
  if (said === null) {
    const site = headers.get("sec-fetch-site");
    return site === null || site === "same-origin";
  }
  const origin = originOf(said);
  if (!origin) return false; // "null" from a sandboxed frame or a data: page, or garbage
  const expected = allowed.length ? allowed.map(originOf) : [ownOrigin(request, trusted)];
  return expected.includes(origin);
}
