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

export const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
export const moment = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
