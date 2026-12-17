// Positions of the reviewer's own: a draft read from a job advert, or one saved in the database.
// Pure functions over API data, so they are unit-tested. The rule in words always comes from the
// API (`rule` on a draft, a saved position and a search), never from here.
import type { CustomPosition, Quote, Sort } from "./api/types";

export type Doctorate = CustomPosition["doctorate"];
export type Measure = "years" | "ai_years" | "leadership_years";

/** The thresholds, in the order the API lists them, with how each reads beside its box. */
export const MEASURES: { key: Measure; label: string; help: string }[] = [
  {
    key: "years",
    label: "Net experience",
    help: "Years of work, with months alongside a degree counted at a tenth.",
  },
  { key: "ai_years", label: "AI work", help: "Years whose work was artificial intelligence." },
  { key: "leadership_years", label: "Leading", help: "Years in a leading role." },
];

export const DOCTORATE_OPTIONS: { value: Doctorate; label: string }[] = [
  { value: "any", label: "Not considered" },
  { value: "required", label: "Required: computing or mathematics" },
  { value: "excluded", label: "Excluded: no doctorate holders" },
];

/** The orders a position can rank by. Relevance needs search text, which a position has none of. */
export const POSITION_ORDERS: { value: Sort; label: string }[] = [
  { value: "experience-then-education", label: "Experience, then education" },
  { value: "education-then-experience", label: "Education, then experience" },
  { value: "combined", label: "Education + experience" },
  { value: "experience", label: "Experience score" },
  { value: "education", label: "Education score" },
  { value: "years", label: "Net experience" },
  { value: "rank", label: "Institution rank" },
  { value: "name", label: "Name" },
];

/** A position as an editor holds it: every field present. */
export interface Editable {
  label: string;
  doctorate: Doctorate;
  more_than: Record<Measure, number | null>;
  sort: Sort;
  /** Read featured candidates first. True unless the position says otherwise. */
  featured_first: boolean;
}

export function editable(position: CustomPosition): Editable {
  return {
    label: position.label,
    doctorate: position.doctorate ?? "any",
    more_than: {
      years: position.more_than?.years ?? null,
      ai_years: position.more_than?.ai_years ?? null,
      leadership_years: position.more_than?.leadership_years ?? null,
    },
    sort: position.sort ?? "experience-then-education",
    featured_first: position.featured_first ?? true,
  };
}

/** The position the API takes: thresholds that are unset left out, the label trimmed. */
export function toPosition(edit: Editable): CustomPosition {
  const more_than: CustomPosition["more_than"] = {};
  for (const { key } of MEASURES) {
    const value = edit.more_than[key];
    if (value !== null) more_than[key] = value;
  }
  return {
    label: edit.label.trim(),
    doctorate: edit.doctorate,
    more_than,
    sort: edit.sort,
    featured_first: edit.featured_first,
  };
}

/** What is wrong with a position before it is sent, or null when nothing is. */
export function problemWith(edit: Editable): string | null {
  if (!edit.label.trim()) return "Give the position a name.";
  for (const { key, label } of MEASURES) {
    const value = edit.more_than[key];
    if (value !== null && (!Number.isFinite(value) || value < 0))
      return `${label} must be a number of years, zero or more.`;
  }
  return null;
}

/** The position as the URL carries it (`custom_position`), compact and in a stable key order. */
export function positionParam(edit: Editable): string {
  return JSON.stringify(toPosition(edit));
}

/** A `custom_position` value read back, or null when it is not a position this page can show. */
export function parsePositionParam(value: string | null): Editable | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as unknown;
    if (
      !parsed ||
      typeof parsed !== "object" ||
      typeof (parsed as CustomPosition).label !== "string"
    )
      return null;
    return editable(parsed as CustomPosition);
  } catch {
    return null;
  }
}

/** The advert's words behind one part of the position, if it was drafted from one. */
export function quoteFor(evidence: Quote[], field: Quote["field"]): string | undefined {
  return evidence.find((one) => one.field === field)?.quote;
}

/** Whether two positions would shortlist and rank alike. */
export function samePosition(a: Editable, b: Editable): boolean {
  return positionParam(a) === positionParam(b);
}

/** The value of one quotable part of a position, as compared to tell whether it was changed. */
function partOf(edit: Editable, field: Quote["field"]): unknown {
  if (field === "label") return edit.label.split(/\s+/).join(" ").trim().toLowerCase();
  if (field === "doctorate") return edit.doctorate;
  return edit.more_than[field];
}

/** Whether the reviewer changed this part since the advert's words were quoted for it. */
export function changedSince(original: Editable, now: Editable, field: Quote["field"]): boolean {
  return partOf(original, field) !== partOf(now, field);
}

/**
 * The quotes that still stand behind a position: those whose part the reviewer did not change. A
 * quote is evidence for the value it was drafted with, not for whatever the box says now.
 */
export function standingEvidence(evidence: Quote[], original: Editable, now: Editable): Quote[] {
  return evidence.filter((one) => !changedSince(original, now, one.field));
}
