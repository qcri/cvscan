// What the inbox asks of a member, case by case, and in which order: the pure part of the inbox,
// kept apart from the page so it can be tested without rendering anything.
import type { components } from "@/lib/api/schema";
import { instant } from "./words";

export type MyAssignment = components["schemas"]["MyAssignment"];

export type Step = {
  label: string;
  tone: "act" | "wait" | "done";
  href: string;
};

/** Work the person still owes: an evaluator's evaluation not yet submitted, in a stage that is open
 * (or has revealed without it), or a chair's decision on a stage that has revealed. Only this work has a deadline worth showing. */
function owed(one: MyAssignment): boolean {
  if (one.mine === "to_decide") return true;
  return (
    one.role === "evaluator" &&
    (one.mine === "to_do" || one.mine === "draft") &&
    (one.stage_state === "evaluating" || one.stage_state === "revealed")
  );
}

/** What a row of the inbox asks of the person now, most pressing first. */
export function nextStep(parts: MyAssignment[]): Step {
  const first = parts[0];
  const caseHref = `/cases/${first.case_id}`;
  if (parts.some((one) => one.must_declare))
    return { label: "Answer the conflict question", tone: "act", href: caseHref };
  const evaluating = parts.find((one) => owed(one) && one.stage_state === "evaluating");
  if (evaluating)
    return {
      label: evaluating.mine === "draft" ? "Draft saved — finish it" : "Evaluate",
      tone: "act",
      href: `${caseHref}/stages/${evaluating.stage_idx}`,
    };
  const deciding = parts.find((one) => one.mine === "to_decide");
  if (deciding)
    return {
      label: "Record the decision",
      tone: "act",
      href: `${caseHref}/stages/${deciding.stage_idx}`,
    };
  const late = parts.find((one) => owed(one) && one.stage_state === "revealed");
  if (late)
    return {
      label: "Revealed — submit yours to read the others",
      tone: "act",
      href: `${caseHref}/stages/${late.stage_idx}`,
    };
  const revealed = parts.find((one) => one.stage_state === "revealed");
  if (revealed)
    return {
      label: "Revealed — read and discuss",
      tone: "act",
      href: `${caseHref}/stages/${revealed.stage_idx}`,
    };
  if (parts.some((one) => one.stage_state === "waiting" && one.role === "evaluator"))
    return { label: "Waiting for the stage to open", tone: "wait", href: caseHref };
  if (parts.some((one) => one.mine === "submitted" && one.stage_state === "evaluating"))
    return { label: "Submitted — waiting for the others", tone: "done", href: caseHref };
  return { label: "Nothing to do now", tone: "done", href: caseHref };
}

/** When a deadline falls: an assignment's is a date, due by the end of that day (UTC); a stage's
 * is a moment, UTC when it carries no zone. The same reading as the API's. */
export const dueAt = instant;

export type Due = { at: number; text: string; overdue: boolean };

/** The earliest deadline on work the person still owes in this case, if any. */
export function dueOf(parts: MyAssignment[], now: number): Due | null {
  let best: Due | null = null;
  for (const one of parts) {
    if (!owed(one)) continue;
    // A chair's decision is due by their own deadline; the stage's was the evaluators'.
    const dates = one.mine === "to_decide" ? [one.deadline] : [one.deadline, one.stage_deadline];
    for (const text of dates) {
      if (!text) continue;
      const at = dueAt(text);
      if (Number.isNaN(at)) continue;
      if (!best || at < best.at) best = { at, text, overdue: at <= now };
    }
  }
  return best;
}

export type Row = { parts: MyAssignment[]; step: Step; due: Due | null };

/** Group the person's assignments by open case, and order the cases by what is most pressing: the
 * conflict question, then overdue work, then work by its deadline, then work without one, then
 * waiting, then nothing to do. Ties keep the candidate's name order, so the list stays put. */
export function inboxRows(mine: MyAssignment[], now: number): Row[] {
  const byCase = new Map<string, MyAssignment[]>();
  for (const one of mine) {
    if (one.case_state !== "open") continue;
    byCase.set(one.case_id, [...(byCase.get(one.case_id) ?? []), one]);
  }
  const rows = [...byCase.values()].map((parts) => ({
    parts,
    step: nextStep(parts),
    due: dueOf(parts, now),
  }));
  const rank = (row: Row) =>
    row.parts.some((one) => one.must_declare)
      ? 0
      : row.step.tone === "act"
        ? row.due?.overdue
          ? 1
          : row.due
            ? 2
            : 3
        : row.step.tone === "wait"
          ? 4
          : 5;
  return rows.sort(
    (a, b) =>
      rank(a) - rank(b) ||
      (a.due?.at ?? Infinity) - (b.due?.at ?? Infinity) ||
      a.parts[0].candidate_name.localeCompare(b.parts[0].candidate_name),
  );
}
