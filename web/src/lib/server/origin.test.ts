import { describe, expect, it } from "vitest";
import { changeAllowed } from "./origin";

const at = (url: string, method: string, headers: Record<string, string>) =>
  new Request(url, { method, headers });
const req = (method: string, headers: Record<string, string>) =>
  at("http://cvscan.local:3000/api/backend/candidates/x/research", method, {
    host: "cvscan.local:3000",
    ...headers,
  });

describe("changes from another site", () => {
  it("lets reads through from anywhere", () => {
    expect(changeAllowed(req("GET", { origin: "https://evil.example" }), [], false)).toBe(true);
  });

  it("refuses a cross-origin POST, PUT, PATCH or DELETE", () => {
    for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
      expect(changeAllowed(req(method, { origin: "https://evil.example" }), [], false)).toBe(false);
    }
    // Same site but another origin (another port) is still another origin.
    expect(changeAllowed(req("POST", { origin: "http://cvscan.local:4000" }), [], false)).toBe(
      false,
    );
    expect(changeAllowed(req("POST", { origin: "null" }), [], false)).toBe(false);
  });

  it("compares the scheme too: an http page cannot post to the https app", () => {
    const https = (origin: string) =>
      at("https://cvscan.example.org/api/backend/x", "POST", {
        host: "cvscan.example.org",
        origin,
      });
    expect(changeAllowed(https("http://cvscan.example.org"), [], false)).toBe(false);
    expect(changeAllowed(https("https://cvscan.example.org"), [], false)).toBe(true);
  });

  it("falls back to Referer when there is no Origin", () => {
    expect(
      changeAllowed(req("POST", { referer: "http://cvscan.local:3000/candidates" }), [], false),
    ).toBe(true);
    expect(changeAllowed(req("POST", { referer: "https://evil.example/x" }), [], false)).toBe(
      false,
    );
  });

  it("trusts a proxy's forwarded scheme and host only when told to", () => {
    const behind = at("http://web:3000/api/backend/x", "POST", {
      host: "web:3000",
      "x-forwarded-proto": "https",
      "x-forwarded-host": "cvscan.example.org",
      origin: "https://cvscan.example.org",
    });
    expect(changeAllowed(behind, [], false)).toBe(false);
    expect(changeAllowed(behind, [], true)).toBe(true);
    // A forged forwarded host, untrusted, changes nothing.
    const forged = req("POST", {
      "x-forwarded-host": "evil.example",
      origin: "http://evil.example",
    });
    expect(changeAllowed(forged, [], false)).toBe(false);
  });

  it("uses CVSCAN_WEB_ORIGIN's list, when set, instead of the request's own", () => {
    const allowed = ["https://cvscan.example.org"];
    const post = (origin: string) => at("http://web:3000/x", "POST", { host: "web:3000", origin });
    expect(changeAllowed(post("https://cvscan.example.org"), allowed, false)).toBe(true);
    expect(changeAllowed(post("http://cvscan.example.org"), allowed, false)).toBe(false);
    expect(changeAllowed(post("http://web:3000"), allowed, false)).toBe(false);
  });

  it("lets a program with neither header through, but not a browser saying cross-site", () => {
    expect(changeAllowed(req("POST", {}), [], false)).toBe(true);
    expect(changeAllowed(req("POST", { "sec-fetch-site": "cross-site" }), [], false)).toBe(false);
  });
});
