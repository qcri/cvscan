// Server-side settings, read per call so a restart is the only thing that changes them and tests
// can set them. None of these ever reach the browser.

export type AuthConfig =
  | { mode: "open" }
  | { mode: "password"; password: string; secret: string }
  | { mode: "misconfigured"; reason: string };

/** Whether sign-in is required, and with what. */
export function authConfig(): AuthConfig {
  const password = process.env.CVSCAN_UI_PASSWORD || "";
  if (!password) return { mode: "open" };
  const secret = process.env.CVSCAN_WEB_SECRET || "";
  if (secret.length < 16) {
    // Refuse rather than sign cookies with a guessable key, or with one derived from the password,
    // which would let anyone holding a cookie test passwords offline.
    return {
      mode: "misconfigured",
      reason:
        "CVSCAN_UI_PASSWORD is set but CVSCAN_WEB_SECRET is not (or is shorter than 16 characters). " +
        "Set it to a long random value, e.g. `openssl rand -hex 32`.",
    };
  }
  return { mode: "password", password, secret };
}

/** Where the FastAPI service is, without a trailing slash. */
export function apiBaseUrl(): string {
  return (process.env.CVSCAN_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
}

export function apiToken(): string | undefined {
  return process.env.CVSCAN_API_TOKEN || undefined;
}

/**
 * The origins the browser may send changes from, e.g. `https://cvscan.example.org`, when the app
 * sits behind a proxy that rewrites the Host header. Unset, the request's own host is the one.
 */
export function webOrigins(): string[] {
  return (process.env.CVSCAN_WEB_ORIGIN || "")
    .split(",")
    .map((one) => one.trim().replace(/\/+$/, ""))
    .filter(Boolean);
}

/**
 * Whether X-Forwarded-Proto and X-Forwarded-Host describe the address people opened. Only a proxy
 * in front can be trusted to set them (a client can send anything), so this is opt-in:
 * CVSCAN_TRUST_PROXY=1.
 */
export function trustProxy(): boolean {
  return process.env.CVSCAN_TRUST_PROXY === "1";
}
