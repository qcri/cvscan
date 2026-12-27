// How the hiring workflow's rules and states read to people. One place, so the case page, the
// inbox and the templates page say the same thing.
import type { components } from "@/lib/api/schema";

export type StageRules = components["schemas"]["StageRules"];
export type CaseRole = components["schemas"]["CaseRole"];

export const ROLE_LABEL: Record<CaseRole, string> = {
  coordinator: "Coordinator",
  chair: "Chair",
  evaluator: "Evaluator",
  observer: "Observer",
};

export const ROLE_HINT: Record<CaseRole, string> = {
  coordinator: "Runs the whole case: assigns people, sets deadlines, closes it. Staff or admin.",
  chair: "Runs one stage and records its decision.",
  evaluator: "Writes their own evaluation in one stage, without seeing the others' first.",
  observer: "Reads one stage once it reveals. Never writes.",
};

/** A stage's rules as the API describes them: from a case, or from a template being written (where
 * a rule left out takes its default). */
type RulesLike = Partial<Omit<StageRules, "decision">> & {
  decision?: Partial<StageRules["decision"]>;
};

/** The stage's rules, one plain sentence each, in the order an evaluator cares about them. */
export function describeRules(given: RulesLike): string[] {
  const rules = {
    reveal: given.reveal ?? "all_submitted",
    ai_visibility: given.ai_visibility ?? "after_reveal",
    chair_access: given.chair_access ?? "status_only",
    earlier_stages: given.earlier_stages ?? "decision_only",
    quorum: given.quorum,
    decision: {
      rule: given.decision?.rule ?? "single",
      decider: given.decision?.decider ?? "chair",
      at_least: given.decision?.at_least,
      outcomes: given.decision?.outcomes ?? ["advance", "reject", "hold"],
    },
  };
  const reveal = {
    all_submitted: "Evaluators see each other's evaluations once everyone has submitted.",
    quorum_or_close: `Evaluators see each other's evaluations when the coordinator closes the stage, once at least ${rules.quorum ?? "a quorum"} have submitted.`,
    deadline: "Evaluators see each other's evaluations at the deadline, with whatever is in.",
    sealed: "Evaluators never see each other's evaluations; the decider and observers read them.",
  }[rules.reveal];
  const ai = {
    after_reveal: "cvscan's own assessment is shown after the reveal.",
    after_submission: "cvscan's own assessment is shown to each evaluator after they submit.",
    always: "cvscan's own assessment is shown from the start.",
    never: "cvscan's own assessment is not shown in this stage.",
  }[rules.ai_visibility];
  const chair = {
    status_only: "Before the reveal, the chair sees who has submitted, not what.",
    after_own_submission: "The chair reads submitted evaluations after submitting their own.",
    as_submitted: "The chair reads each evaluation as it comes in, so the chair does not evaluate.",
  }[rules.chair_access];
  const earlier = {
    nothing: "Earlier stages are not shown.",
    decision_only: "Of earlier stages, only their decisions are shown.",
    full: "Earlier stages are shown in full once they are decided.",
  }[rules.earlier_stages];
  const { decision } = rules;
  const who = decision.decider === "chair" ? "the chair" : "the coordinator";
  const how =
    decision.rule === "vote"
      ? `Recommendations are counted${decision.at_least ? ` (at least ${decision.at_least} to carry)` : " (simple majority)"}; ${who} records the outcome`
      : decision.rule === "consensus"
        ? `Decided by consensus; ${who} records it`
        : `Decided by ${who}`;
  return [reveal, ai, chair, earlier, `${how}: ${decision.outcomes.join(", ")}.`];
}

/** A day. A bare date ("2027-01-04") is a calendar day, so it reads the same in every time zone. */
export const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, {
    dateStyle: "medium",
    ...(iso.length === 10 ? { timeZone: "UTC" } : {}),
  });
/** When a moment the API sends falls. One without a zone is UTC, as the API reads it; the browser
 * alone would read it as local time. */
export const instant = (iso: string): number =>
  iso.length === 10
    ? Date.parse(`${iso}T23:59:59Z`)
    : Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);

/** A moment, in the reader's time, without the year when it is this year's: "Dec 27, 2:45 PM". */
export const moment = (iso: string) => {
  const at = new Date(instant(iso));
  const thisYear = at.getFullYear() === new Date().getFullYear();
  return at.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    ...(thisYear ? {} : { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
};

/** A label as a sentence starts: "invite to interview" reads "Invite to interview". CSS
 * `capitalize` would make it "Invite To Interview". */
export const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export type StageState = components["schemas"]["StageState"];

/** A stage's state, as a short label for a chip. */
export const STAGE_STATE: Record<StageState, string> = {
  waiting: "Not started",
  evaluating: "Evaluating",
  revealed: "Revealed",
  decided: "Decided",
  skipped: "Skipped",
};

/** The chip's tone for each state: what needs attention reads at a glance. */
export const STAGE_TONE: Record<StageState, string> = {
  waiting: "border-border text-muted-foreground",
  evaluating:
    "border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950/40 dark:text-sky-200",
  revealed:
    "border-violet-300 bg-violet-50 text-violet-900 dark:border-violet-800 dark:bg-violet-950/40 dark:text-violet-200",
  decided:
    "border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200",
  skipped: "border-dashed border-border text-muted-foreground",
};

/** How the evaluations became readable, in words that stay beside them for good. */
export function revealedLine(
  how: string | null | undefined,
  submitted: number | null | undefined,
  roster: number | null | undefined,
  sealed: boolean,
): string | null {
  if (!how) return null;
  const verb = sealed ? "Closed" : "Revealed";
  const count = submitted != null && roster != null ? `${submitted} of ${roster} submitted` : "";
  switch (how) {
    case "all_submitted":
      return `${verb} when every evaluator had submitted.`;
    case "deadline":
      return `${verb} at the deadline${count ? `, ${count}` : ""}.`;
    case "closed":
      return `${verb} by the coordinator once the quorum was in${count ? `, ${count}` : ""}.`;
    case "closed_early":
      return `${verb} early by the coordinator${count ? `: ${count}` : ""}.`;
    default:
      return null;
  }
}

export type MyEvaluation = "to_do" | "draft" | "submitted" | "lapsed";

export const MY_EVALUATION: Record<MyEvaluation, string> = {
  to_do: "To do",
  draft: "Draft saved",
  submitted: "Submitted",
  lapsed: "Not submitted before the decision",
};
