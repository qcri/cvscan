import { describe, expect, it } from "vitest";
import {
  passwordMatches,
  sameString,
  SESSION_SECONDS,
  signSession,
  verifySession,
} from "./session";

const SECRET = "a-test-secret-of-enough-length";

describe("the session cookie", () => {
  it("verifies what it signed", async () => {
    expect(await verifySession(SECRET, await signSession(SECRET))).toBe(true);
  });

  it("refuses another secret's cookie, a tampered one, and junk", async () => {
    const cookie = await signSession(SECRET);
    expect(await verifySession("another-secret-entirely", cookie)).toBe(false);
    const [expiry, signature] = cookie.split(".");
    expect(await verifySession(SECRET, `${Number(expiry) + 999}.${signature}`)).toBe(false);
    for (const junk of [undefined, "", "abc", "1.2.3", ".x", "12."]) {
      expect(await verifySession(SECRET, junk)).toBe(false);
    }
  });

  it("expires", async () => {
    const now = Date.now();
    const cookie = await signSession(SECRET, now);
    expect(await verifySession(SECRET, cookie, now + (SESSION_SECONDS - 5) * 1000)).toBe(true);
    expect(await verifySession(SECRET, cookie, now + (SESSION_SECONDS + 5) * 1000)).toBe(false);
  });
});

it("compares passwords exactly", async () => {
  expect(await passwordMatches(SECRET, "hunter2", "hunter2")).toBe(true);
  expect(await passwordMatches(SECRET, "hunter2", "hunter")).toBe(false);
  expect(await passwordMatches(SECRET, "hunter2", "")).toBe(false);
  expect(sameString("abc", "abc")).toBe(true);
  expect(sameString("abc", "abd")).toBe(false);
  expect(sameString("abc", "abcd")).toBe(false);
});
