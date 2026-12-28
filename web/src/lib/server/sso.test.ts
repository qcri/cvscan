import { describe, expect, it } from "vitest";
import { failureCode, packAttempt, unpackAttempt } from "./sso";

const BINDING = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde";

describe("the attempt cookie", () => {
  it("carries the binding and a page to return to", () => {
    expect(unpackAttempt(packAttempt(BINDING, "/account", "/x"))).toEqual({
      binding: BINDING,
      back: "/account",
      next: "/x",
    });
    expect(unpackAttempt(packAttempt(BINDING, "/invite/tok_en-1"))?.back).toBe("/invite/tok_en-1");
  });

  it("returns only to the pages an attempt starts from", () => {
    for (const back of ["//evil.example", "https://evil.example", "/cases", "/invite/a/b", ""]) {
      expect(unpackAttempt(packAttempt(BINDING, back))?.back).toBe("/signin");
      const forged = Buffer.from(JSON.stringify({ binding: BINDING, back })).toString("base64url");
      expect(unpackAttempt(forged)?.back).toBe("/signin");
    }
  });

  it("is refused when missing or not ours", () => {
    const packed = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
    for (const value of [
      undefined,
      "",
      "not base64 json",
      packed(null),
      packed({ binding: "short", back: "/signin" }),
      packed({ binding: "has space here and more", back: "/signin" }),
    ]) {
      expect(unpackAttempt(value)).toBeNull();
    }
  });
});

describe("failure codes", () => {
  it("passes only our codes, never the provider's words", () => {
    expect(failureCode({ detail: { code: "not_linked" } })).toBe("not_linked");
    expect(failureCode({ detail: { code: "<script>" } })).toBe("failed");
    expect(failureCode({ detail: "Some sentence" })).toBe("failed");
    expect(failureCode(null)).toBe("failed");
  });
});
