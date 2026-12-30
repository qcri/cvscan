// How a candidate record reads on a card and in the detail view. Pure functions over API data, so
// they are unit-tested.
import type { Candidate, EmploymentView, PositionView, ScoreBreakdown } from "./api/types";
import { degreeLabel } from "./filters";

export type Tone = "strong" | "fair" | "thin";

/** A three-step reading of a score: a reviewer wants strong / fair / thin, not a gradient. */
export function scoreTone(value: number): Tone {
  if (value >= 80) return "strong";
  if (value >= 60) return "fair";
  return "thin";
}

export type PositionIndex = Map<string, PositionView>;

export function indexPositions(positions: PositionView[] | undefined): PositionIndex {
  return new Map((positions ?? []).map((position) => [position.role, position]));
}

/** The research rung this candidate holds, if any: the first fitted position on a research ladder. */
export function researchPosition(
  candidate: Candidate,
  positions: PositionIndex,
): PositionView | undefined {
  for (const role of candidate.fits_roles ?? []) {
    const position = positions.get(role);
    if (position?.research) return position;
  }
  return undefined;
}

/** One fact on the line under a name, as `before` + `strong` + `after`; `strong` is what a reviewer scans for. */
export interface Fact {
  key: string;
  before?: string;
  strong?: string;
  after?: string;
  title?: string;
}

/** A fact as plain text. */
export function factText(fact: Fact): string {
  return `${fact.before ?? ""}${fact.strong ?? ""}${fact.after ?? ""}`;
}

const one = (value: number) => value.toFixed(1);

/** What the world rank is, for a tooltip: a ranking of universities, never of the candidate. */
const RANKING = "CWTS Leiden Ranking 2026 (research output)";

/**
 * The institution and its world rank. Each rank sits on a university, so it cannot be read as the
 * candidate's place in the list. The named university is that of the highest degree, with its own
 * rank; `best_world_rank`, the best among the CV's qualifying degrees, may belong to another one,
 * and then a second fact names it with its rank.
 */
export function institutionFacts(candidate: Candidate): Fact[] {
  const named = candidate.primary_institution;
  const best = candidate.best_world_rank;
  const education = candidate.cv.education ?? [];
  const matches = candidate.university_matches ?? [];
  const title = (where: string | null | undefined, rank: number) =>
    `${where ? `${where}: ` : ""}#${rank} of universities worldwide in the ${RANKING}. A ranking of the university, not of the candidate.`;
  // The named university's own rank over every entry naming it: a number when one of them
  // resolved to a rank, "unranked" when they were all looked up and none is ranked, and unknown
  // (no suffix) when none was looked up, as in records stored before matches were kept.
  const naming = education.flatMap((entry, index) =>
    named && entry.institution === named ? [matches[index]] : [],
  );
  const ranks = naming.flatMap((match) => (match?.world_rank ? [match.world_rank] : []));
  const allLooked = naming.length > 0 && naming.every((match) => match !== undefined);
  const own = ranks.length ? Math.min(...ranks) : allLooked ? "unranked" : null;
  const facts: Fact[] = [
    !named
      ? { key: "institution", after: "institution unknown" }
      : typeof own === "number"
        ? {
            key: "institution",
            before: `${named}, ranked `,
            strong: `#${own}`,
            title: title(named, own),
          }
        : own === "unranked"
          ? {
              key: "institution",
              before: named,
              after: ", unranked",
              title: `${named} is not in the ${RANKING}`,
            }
          : { key: "institution", after: named },
  ];
  if (best && best !== own) {
    const index = matches.findIndex((match) => match.world_rank === best);
    const where = index >= 0 ? matches[index]?.matched_name || education[index]?.institution : null;
    facts.push(
      where
        ? {
            key: "rank",
            before: `also ${where}, ranked `,
            strong: `#${best}`,
            title: title(where, best),
          }
        : // Which university it is was not kept: it may be the one named, so not "also".
          {
            key: "rank",
            before: "a university attended ranked ",
            strong: `#${best}`,
            title: title(null, best),
          },
    );
  }
  return facts;
}

export function candidateFacts(
  candidate: Candidate,
  positions: PositionIndex,
  employment?: EmploymentView,
): Fact[] {
  const facts: Fact[] = institutionFacts(candidate);
  if (employment) {
    facts.push({
      key: "employer",
      before: employment.ongoing ? "at " : "last at ",
      strong: employment.employer,
    });
  }
  const gpa = candidate.representative_gpa;
  facts.push(
    { key: "degree", after: degreeLabel(candidate.best_degree_level) },
    { key: "gpa", after: gpa != null ? `GPA ${gpa.toFixed(2)}` : "no GPA" },
    { key: "years", after: `${one(candidate.years_experience)} net yrs` },
  );
  const research = researchPosition(candidate, positions);
  // Both figures where they differ, so the research rung beside the name can be checked.
  if (research && one(candidate.research_years) !== one(candidate.years_experience)) {
    facts.push({ key: "research-years", after: `${one(candidate.research_years)} research yrs` });
  }
  return [...facts, ...researchFacts(candidate, research !== undefined)];
}

/**
 * Whether any role of the CV was judged for `flag`, as the API's `ai_work_assessed` and
 * `leading_assessed` say; worked out from the roles when a record arrives without them.
 */
function assessed(candidate: Candidate, flag: "ai_work" | "leads"): boolean {
  const given = flag === "ai_work" ? candidate.ai_work_assessed : candidate.leading_assessed;
  if (given !== undefined) return given;
  const roles = candidate.cv.experience ?? [];
  return roles.length === 0 || roles.some((role) => role[flag] != null);
}

/** Why a figure reads "not assessed", and what the ranking does meanwhile. */
function notAssessed(what: string): string {
  return `${what} was not assessed for any role on this CV. Re-extracting the CV may fill this in. Rankings and position rules count it as 0 years meanwhile.`;
}

/** The published record: an h-index wherever one is known; the rest only on the research ladder. */
export function researchFacts(candidate: Candidate, onResearchLadder: boolean): Fact[] {
  const facts: Fact[] = [];
  const h = candidate.effective_h_index;
  if (h != null) {
    const via = candidate.h_index_from_register && candidate.scholar_source;
    facts.push({
      key: "h-index",
      after: via ? ` (${candidate.scholar_source})` : "",
      strong: `h-index ${h}`,
      title: via ? `Looked up on ${candidate.scholar_source}` : "As stated on the CV",
    });
  }
  if (onResearchLadder) {
    const publications = candidate.cv.publications_count;
    if (publications != null)
      facts.push({ key: "publications", after: `${publications} publications` });
    facts.push(
      assessed(candidate, "ai_work")
        ? { key: "ai-years", after: `${one(candidate.ai_years)} AI yrs` }
        : { key: "ai-years", after: "AI yrs not assessed", title: notAssessed("AI work") },
    );
    if (!assessed(candidate, "leads")) {
      facts.push({ key: "leading", after: "leading not assessed", title: notAssessed("Leading") });
    } else if (candidate.leadership_years) {
      facts.push({ key: "leading", after: `${one(candidate.leadership_years)} yrs leading` });
    }
  }
  return facts;
}

export interface Flag {
  label: string;
  why: string;
}

/** Why an education score is zero, where the score is shown. */
export function gateFlags(candidate: Candidate): Flag[] {
  const flags: Flag[] = [];
  if (candidate.education_score.total === 0) {
    flags.push({
      label: "out of field",
      why: candidate.education_score.notes?.[0] ?? "Education scores zero.",
    });
  }
  if (candidate.academic_experience_only) {
    flags.push({
      label: "academic only",
      why: "Every role is inside a university, with no industry experience",
    });
  }
  return flags;
}

/** The sentence behind the "from a web search" badge. */
export function sourcedNote(candidate: Candidate): string {
  let why = "Built from a web search. No CV was supplied.";
  const sourced = candidate.sourced;
  if (sourced) {
    const kept = sourced.sources?.filter((source) => source.tie !== "rejected").length ?? 0;
    const rejected = (sourced.sources?.length ?? 0) - kept;
    why +=
      ` ${Math.round(sourced.confidence * 100)}% confident this is one person,` +
      ` from ${kept} source(s), with ${rejected} namesake(s) rejected.`;
  }
  return why;
}

/** One score's parts, in words, as the CLI prints them. */
export function breakdownParts(breakdown: ScoreBreakdown): { name: string; value: number }[] {
  return Object.entries(breakdown.components ?? {}).map(([name, value]) => {
    const words = name.replace(/_/g, " ").replace(/\bgpa\b/i, "GPA");
    return { name: words.charAt(0).toUpperCase() + words.slice(1), value };
  });
}

/** A role's span, with "present" for one still held. */
export function roleSpan(start?: string | null, end?: string | null, ongoing = false): string {
  return `${start || "?"} – ${ongoing ? "present" : end || "?"}`;
}

/** "Employer · title" for a table row: the card's employer, with the title held there. */
export function roleLine(candidate: Candidate, employment?: EmploymentView): string {
  if (!employment) return "";
  const role = (candidate.cv.experience ?? []).find((one) => one.employer === employment.employer);
  return [employment.employer, role?.title].filter(Boolean).join(" · ");
}

/**
 * "2 CVs" when the list is empty, "2 more CVs" beside a list: "more" says these are in addition to
 * what is shown, which reads wrongly under "0 of 8 CVs match".
 */
export function leftOutCount(count: number, shown: number): string {
  return `${count} ${shown > 0 ? "more " : ""}${count === 1 ? "CV" : "CVs"}`;
}
