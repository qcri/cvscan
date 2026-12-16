// Doing one thing to many candidates, one request each: some can fail while others succeed, so
// the outcome says which, and a batch never stops halfway without saying how far it got.

export interface EachOutcome {
  done: number;
  failed: { id: string; message: string }[];
}

/** Run `step` for every id in turn, carrying on past failures, and say what happened. */
export async function forEachId(
  ids: string[],
  step: (id: string) => Promise<void>,
): Promise<EachOutcome> {
  const outcome: EachOutcome = { done: 0, failed: [] };
  for (const id of ids) {
    try {
      await step(id);
      outcome.done += 1;
    } catch (error) {
      outcome.failed.push({ id, message: error instanceof Error ? error.message : String(error) });
    }
  }
  return outcome;
}

/** Every match of a list but those left out one by one, up to `ceiling` of them. */
export function leavingOut(
  ids: string[],
  excluded: Iterable<string>,
  ceiling = Infinity,
): string[] {
  const out = new Set(excluded);
  return ids.filter((id) => !out.has(id)).slice(0, ceiling);
}

/**
 * How many "every one matching" holds: the list's total, less only those left out who still match
 * (one unticked and since retagged off the list no longer counts against it). `matching` is the
 * list's ids, or undefined while they load, when the count is not known yet (null).
 */
export function reconcile(
  total: number,
  excluded: ReadonlySet<string>,
  matching: string[] | undefined,
): { count: number | null; leftOut: string[] } {
  if (!excluded.size) return { count: total, leftOut: [] };
  if (!matching) return { count: null, leftOut: [] };
  const leftOut = matching.filter((id) => excluded.has(id));
  return { count: Math.max(0, total - leftOut.length), leftOut };
}

/** Thrown when some of a batch failed: its message says how many did and did not. */
export class PartlyFailed extends Error {
  constructor(
    readonly outcome: EachOutcome,
    doneLine: string,
  ) {
    const first = outcome.failed[0]?.message ?? "";
    super(
      `${doneLine}; ${outcome.failed.length} failed (${first}). ` +
        "Running it again is safe: the ones already done stay done.",
    );
  }
}
