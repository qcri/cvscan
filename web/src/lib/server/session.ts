// The signed session cookie that stands for "this browser gave the password".
//
// The value is `<expiry seconds>.<HMAC-SHA256(secret, "cvscan-web:" + expiry)>`, base64url. It
// carries no identity, because there is none: one shared password. Web
// Crypto only, so the same code runs in the proxy and in route handlers.

export const SESSION_COOKIE = "cvscan_session";
/** How long a sign-in lasts. */
export const SESSION_SECONDS = 7 * 24 * 60 * 60;

const encoder = new TextEncoder();

function base64url(bytes: ArrayBuffer): string {
  let binary = "";
  for (const byte of new Uint8Array(bytes)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function hmac(secret: string, message: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  return base64url(await crypto.subtle.sign("HMAC", key, encoder.encode(message)));
}

/** Compare two strings in time that depends only on their length. */
export function sameString(left: string, right: string): boolean {
  const a = encoder.encode(left);
  const b = encoder.encode(right);
  let difference = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i++) difference |= (a[i] ?? 0) ^ (b[i] ?? 0);
  return difference === 0;
}

export async function signSession(secret: string, now = Date.now()): Promise<string> {
  const expiry = Math.floor(now / 1000) + SESSION_SECONDS;
  return `${expiry}.${await hmac(secret, `cvscan-web:${expiry}`)}`;
}

export async function verifySession(
  secret: string,
  value: string | undefined,
  now = Date.now(),
): Promise<boolean> {
  if (!value) return false;
  const [expiry, signature, ...rest] = value.split(".");
  if (!expiry || !signature || rest.length || !/^\d+$/.test(expiry)) return false;
  if (Number(expiry) * 1000 <= now) return false;
  return sameString(signature, await hmac(secret, `cvscan-web:${expiry}`));
}

/**
 * Whether the password matches, compared as HMACs so neither its length nor its prefix leaks
 * through timing.
 */
export async function passwordMatches(
  secret: string,
  expected: string,
  given: string,
): Promise<boolean> {
  return sameString(await hmac(secret, `pw:${expected}`), await hmac(secret, `pw:${given}`));
}
