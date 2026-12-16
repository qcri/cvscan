// Slows password guessing down, in memory (one web process; a restart forgets, which is fine for
// one shared password). Three limits, all checked before the password is compared:
//   - per client address: a few free failures, then a wait that doubles with each one more;
//   - for the whole deployment: the same, with more room, so rotating addresses does not help;
//   - at most a few attempts in flight at once, so a burst of parallel guesses is refused.

interface Record {
  failures: number;
  /** No attempt before this time (ms). */
  until: number;
  /** Last failure (ms), to forget a key that has gone quiet. */
  last: number;
}

export interface BackoffRule {
  /** Failures allowed before any wait. */
  free: number;
  /** The first wait; each further failure doubles it. */
  baseMs: number;
  maxMs: number;
  /** A key with no failure for this long starts over. */
  forgetMs: number;
}

export class Backoff {
  private records = new Map<string, Record>();
  constructor(
    private rule: BackoffRule,
    private most = 10_000,
  ) {}

  /** How long `key` must still wait, in ms; 0 when it may try now. */
  wait(key: string, now: number): number {
    const record = this.records.get(key);
    if (!record) return 0;
    if (now - record.last > this.rule.forgetMs) {
      this.records.delete(key);
      return 0;
    }
    return Math.max(0, record.until - now);
  }

  fail(key: string, now: number) {
    const record = this.records.get(key) ?? { failures: 0, until: 0, last: now };
    record.failures += 1;
    record.last = now;
    const over = record.failures - this.rule.free;
    if (over > 0)
      record.until = now + Math.min(this.rule.baseMs * 2 ** (over - 1), this.rule.maxMs);
    this.records.delete(key); // re-inserted last, so the map stays in order of last failure
    this.records.set(key, record);
    while (this.records.size > this.most) {
      this.records.delete(this.records.keys().next().value!);
    }
  }

  succeed(key: string) {
    this.records.delete(key);
  }
}

export class SignInLimiter {
  private inFlight = 0;
  constructor(
    private perClient = new Backoff({
      free: 5,
      baseMs: 1_000,
      maxMs: 15 * 60_000,
      forgetMs: 60 * 60_000,
    }),
    private overall = new Backoff({
      free: 50,
      baseMs: 1_000,
      maxMs: 5 * 60_000,
      forgetMs: 10 * 60_000,
    }),
    private mostInFlight = 4,
  ) {}

  /** Seconds to wait before trying, or 0 and a slot that `release` must give back. */
  begin(client: string, now = Date.now()): number {
    const wait = Math.max(this.perClient.wait(client, now), this.overall.wait("*", now));
    if (wait > 0) return Math.ceil(wait / 1000);
    if (this.inFlight >= this.mostInFlight) return 1;
    this.inFlight += 1;
    return 0;
  }

  release(client: string, ok: boolean, now = Date.now()) {
    this.inFlight = Math.max(0, this.inFlight - 1);
    if (ok) {
      this.perClient.succeed(client);
      return;
    }
    this.perClient.fail(client, now);
    this.overall.fail("*", now);
  }
}

/** The address a request came from: the first one a proxy in front names, else unknown. */
export function clientOf(headers: Headers): string {
  const forwarded = headers.get("x-forwarded-for")?.split(",")[0]?.trim();
  return forwarded || headers.get("x-real-ip") || "unknown";
}
