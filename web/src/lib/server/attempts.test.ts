import { describe, expect, it } from "vitest";
import { Backoff, clientOf, SignInLimiter } from "./attempts";

describe("password guessing", () => {
  it("allows a few failures, then waits longer after each", () => {
    const backoff = new Backoff({ free: 2, baseMs: 1000, maxMs: 8000, forgetMs: 60_000 });
    backoff.fail("a", 0);
    backoff.fail("a", 0);
    expect(backoff.wait("a", 0)).toBe(0);
    backoff.fail("a", 0);
    expect(backoff.wait("a", 0)).toBe(1000);
    backoff.fail("a", 0);
    expect(backoff.wait("a", 0)).toBe(2000);
    for (let i = 0; i < 10; i++) backoff.fail("a", 0);
    expect(backoff.wait("a", 0)).toBe(8000); // capped
    expect(backoff.wait("b", 0)).toBe(0); // another client is not affected
    expect(backoff.wait("a", 61_000)).toBe(0); // forgotten after a quiet spell
  });

  it("refuses before comparing once a client has failed too often, and forgives a success", () => {
    const limiter = new SignInLimiter(
      new Backoff({ free: 1, baseMs: 1000, maxMs: 10_000, forgetMs: 60_000 }),
      new Backoff({ free: 100, baseMs: 1000, maxMs: 10_000, forgetMs: 60_000 }),
    );
    expect(limiter.begin("a", 0)).toBe(0);
    limiter.release("a", false, 0);
    expect(limiter.begin("a", 0)).toBe(0);
    limiter.release("a", false, 0);
    expect(limiter.begin("a", 0)).toBe(1); // wait a second
    expect(limiter.begin("a", 1000)).toBe(0);
    limiter.release("a", true, 1000);
    expect(limiter.begin("a", 1000)).toBe(0);
  });

  it("limits the deployment as a whole, so rotating addresses does not help", () => {
    const limiter = new SignInLimiter(
      new Backoff({ free: 100, baseMs: 1000, maxMs: 10_000, forgetMs: 60_000 }),
      new Backoff({ free: 3, baseMs: 1000, maxMs: 10_000, forgetMs: 60_000 }),
    );
    for (const client of ["a", "b", "c", "d"]) {
      expect(limiter.begin(client, 0)).toBe(0);
      limiter.release(client, false, 0);
    }
    expect(limiter.begin("e", 0)).toBeGreaterThan(0);
  });

  it("caps attempts in flight at once", () => {
    const limiter = new SignInLimiter(undefined, undefined, 2);
    expect(limiter.begin("a", 0)).toBe(0);
    expect(limiter.begin("b", 0)).toBe(0);
    expect(limiter.begin("c", 0)).toBeGreaterThan(0);
    limiter.release("a", true, 0);
    expect(limiter.begin("c", 0)).toBe(0);
  });

  it("names the client by the first forwarded address", () => {
    expect(clientOf(new Headers({ "x-forwarded-for": "203.0.113.9, 10.0.0.1" }))).toBe(
      "203.0.113.9",
    );
    expect(clientOf(new Headers())).toBe("unknown");
  });
});
