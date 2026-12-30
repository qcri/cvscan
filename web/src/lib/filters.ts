// The candidates page's state lives in the URL, so a filtered list can be bookmarked, shared and
// returned to with the back button. This module is the one place that state becomes an API query.
//
// Every filter is named in the URL exactly as `GET /candidates` names it, so a reading from
// `POST /interpret` (which answers in those names) can be applied without translation.
import type { Sort } from "./api/types";

export const PAGE_SIZES = [25, 50, 100, 250] as const;
export const DEFAULT_PAGE_SIZE = 50;
/** The most a page of cards shows: 250 is for the table, which is cheap to draw. */
export const MOST_CARDS = 100;

/** The orders a person picks from. Relevance needs search text. */
export const SORT_OPTIONS: { value: Sort; label: string }[] = [
  { value: "combined", label: "Education + experience" },
  { value: "relevance", label: "Best match" },
  { value: "education", label: "Education score" },
  { value: "experience", label: "Experience score" },
  { value: "years", label: "Net experience" },
  { value: "rank", label: "Institution rank" },
  { value: "name", label: "Name" },
];

export type Match = "any" | "all";
export type View = "cards" | "table";

/** The filters behind the "Filters" button, under their API names. */
export interface Advanced {
  tag: string[];
  tags_match: Match;
  untagged_only: boolean;
  featured_only: boolean;
  flagged_only: boolean;
  exclude_field: string[];
  keep_also_ai: boolean;
  education_score_min: number | null;
  experience_score_min: number | null;
  degree: string[];
  university: string[];
  country: string[];
  max_world_rank: number | null;
  include_unranked: boolean;
  gpa_min: number | null;
  gpa_max: number | null;
  doctorate_only: boolean;
  years_min: number | null;
  years_max: number | null;
  employer: string;
  title: string;
  current_role_only: boolean;
  publications_min: number | null;
  h_index_min: number | null;
  location: string;
  email: string;
  phone: string;
  link: string;
  headline: string;
  skill: string[];
  skills_match: Match;
  language: string[];
  certification: string[];
}

export type AdvancedKey = keyof Advanced;

export interface Filters extends Advanced {
  q: string;
  /** Positions being shortlisted for; the primary control. Several join by `positionsMatch`. */
  position: string[];
  positionsMatch: Match;
  /** A saved position's id (`GET /saved-positions`): shortlists in place of `position`. */
  savedPosition: string | null;
  /** A position not saved yet, as `CustomPosition` JSON: shortlists in place of `position`. */
  customPosition: string | null;
  sort: Sort | null;
  pageSize: number;
  page: number;
  view: View;
  /** Out-of-field CVs are left out unless asked for. */
  includeOutOfField: boolean;
  /**
   * Instead of the shortlist, the CVs its position left out only because they were never
   * assessed for AI work or leading. Informational: nobody joins or leaves the shortlist.
   */
  notAssessedLeftOut: boolean;
  /** A candidate whose look-alikes the list shows instead, or null. */
  similar: string | null;
}

export const DEFAULT_ADVANCED: Advanced = {
  tag: [],
  tags_match: "any",
  untagged_only: false,
  featured_only: false,
  flagged_only: false,
  exclude_field: [],
  keep_also_ai: true,
  education_score_min: null,
  experience_score_min: null,
  degree: [],
  university: [],
  country: [],
  max_world_rank: null,
  include_unranked: true,
  gpa_min: null,
  gpa_max: null,
  doctorate_only: false,
  years_min: null,
  years_max: null,
  employer: "",
  title: "",
  current_role_only: false,
  publications_min: null,
  h_index_min: null,
  location: "",
  email: "",
  phone: "",
  link: "",
  headline: "",
  skill: [],
  skills_match: "all",
  language: [],
  certification: [],
};

export const DEFAULT_FILTERS: Filters = {
  ...DEFAULT_ADVANCED,
  q: "",
  position: [],
  positionsMatch: "any",
  savedPosition: null,
  customPosition: null,
  sort: null,
  pageSize: DEFAULT_PAGE_SIZE,
  page: 1,
  view: "cards",
  includeOutOfField: false,
  notAssessedLeftOut: false,
  similar: null,
};

export const ADVANCED_KEYS = Object.keys(DEFAULT_ADVANCED) as AdvancedKey[];

const SORTS = new Set<string>(SORT_OPTIONS.map((option) => option.value));

function positiveInt(value: string | null, fallback: number): number {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}

function number(value: string | null): number | null {
  if (value === null || value.trim() === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
}

function match(value: string | null, fallback: Match): Match {
  return value === "any" || value === "all" ? value : fallback;
}

/** Read one advanced filter from the URL by the kind its default says it is. */
function readAdvanced(params: URLSearchParams, key: AdvancedKey): Advanced[AdvancedKey] {
  const fallback = DEFAULT_ADVANCED[key];
  if (Array.isArray(fallback)) return params.getAll(key).filter(Boolean);
  if (typeof fallback === "boolean") {
    const value = params.get(key);
    // A default-on flag is written only when off, and the other way round.
    return value === null ? fallback : value === "1" || value === "true";
  }
  if (key === "tags_match" || key === "skills_match")
    return match(params.get(key), fallback as Match);
  if (typeof fallback === "string") return params.get(key) ?? "";
  return number(params.get(key));
}

function isDefault(key: AdvancedKey, value: Advanced[AdvancedKey]): boolean {
  const fallback = DEFAULT_ADVANCED[key];
  if (Array.isArray(fallback)) return (value as string[]).length === 0;
  if (typeof value === "string") return value.trim() === "" || value === fallback;
  return value === fallback;
}

/** Read the page's state from the URL, ignoring anything malformed rather than failing on it. */
export function filtersFromParams(params: URLSearchParams): Filters {
  const view: View = params.get("view") === "table" ? "table" : "cards";
  const size = positiveInt(params.get("size"), DEFAULT_PAGE_SIZE);
  const sort = params.get("sort");
  const advanced = Object.fromEntries(
    ADVANCED_KEYS.map((key) => [key, readAdvanced(params, key)]),
  ) as unknown as Advanced;
  const allowed = (PAGE_SIZES as readonly number[]).includes(size) ? size : DEFAULT_PAGE_SIZE;
  // Read as written, even when several name a position: the API refuses that with a message the
  // page shows, rather than this guessing which one was meant.
  const savedPosition = params.get("saved_position") || null;
  const customPosition = params.get("custom_position") || null;
  return {
    ...advanced,
    q: params.get("q") ?? "",
    position: [...new Set(params.getAll("position").filter(Boolean))],
    positionsMatch: match(params.get("positions_match"), "any"),
    savedPosition,
    customPosition,
    sort: sort && SORTS.has(sort) ? (sort as Sort) : null,
    pageSize: view === "cards" ? Math.min(allowed, MOST_CARDS) : allowed,
    page: positiveInt(params.get("page"), 1),
    view,
    includeOutOfField: params.get("out_of_field") === "1",
    notAssessedLeftOut: params.get("not_assessed") === "1",
    similar: params.get("similar") || null,
  };
}

/** The URL for a state: only what differs from the defaults, so a plain list has a plain URL. */
export function paramsFromFilters(filters: Filters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.q.trim()) params.set("q", filters.q.trim());
  for (const role of filters.position) params.append("position", role);
  if (filters.position.length > 1 && filters.positionsMatch === "all")
    params.set("positions_match", "all");
  if (filters.savedPosition) params.set("saved_position", filters.savedPosition);
  if (filters.customPosition) params.set("custom_position", filters.customPosition);
  if (filters.sort) params.set("sort", filters.sort);
  for (const key of ADVANCED_KEYS) {
    const value = filters[key];
    if (isDefault(key, value)) continue;
    if (Array.isArray(value)) for (const one of value) params.append(key, one);
    else if (typeof value === "boolean") params.set(key, value ? "1" : "0");
    else params.set(key, String(typeof value === "string" ? value.trim() : value));
  }
  if (filters.includeOutOfField) params.set("out_of_field", "1");
  if (filters.notAssessedLeftOut) params.set("not_assessed", "1");
  if (filters.similar) params.set("similar", filters.similar);
  if (filters.view === "table") params.set("view", "table");
  if (filters.pageSize !== DEFAULT_PAGE_SIZE) params.set("size", String(filters.pageSize));
  if (filters.page > 1) params.set("page", String(filters.page));
  return params;
}

/**
 * The sort actually applied. A position imposes its own; relevance without search text has nothing
 * to rank against, so it falls back to the scores, and the page says so.
 */
export function effectiveSort(filters: Filters): { sort: Sort; fellBack: boolean } {
  const q = filters.q.trim();
  const asked = filters.sort ?? (q ? "relevance" : "combined");
  if (asked === "relevance" && !q) return { sort: "combined", fellBack: true };
  return { sort: asked, fellBack: false };
}

/** The advanced filters that are set, as `GET /candidates` parameters. */
function advancedQuery(filters: Advanced): Record<string, unknown> {
  const query: Record<string, unknown> = {};
  for (const key of ADVANCED_KEYS) {
    const value = filters[key];
    if (isDefault(key, value)) continue;
    query[key] = typeof value === "string" ? value.trim() : value;
  }
  // A match mode only means something over more than one value.
  if (filters.tag.length < 2) delete query.tags_match;
  if (filters.skill.length < 2) delete query.skills_match;
  if (!filters.exclude_field.length) delete query.keep_also_ai;
  // "Untagged" and a tag cannot both hold; the tag is the more specific request.
  if (filters.tag.length) delete query.untagged_only;
  return query;
}

/** Whether a position decides the list, and so its order: the file's, a saved one or a draft. */
export function hasPosition(filters: Filters): boolean {
  return Boolean(filters.position.length || filters.savedPosition || filters.customPosition);
}

/** A change that makes `own` the list's position, in place of whichever one it had. */
export function ownPosition(own: { saved: string } | { custom: string }): Partial<Filters> {
  return {
    position: [],
    savedPosition: "saved" in own ? own.saved : null,
    customPosition: "custom" in own ? own.custom : null,
  };
}

/** The `GET /candidates` query for a state, unpaged when `paged` is false. */
export function searchQuery(filters: Filters, paged = true): Record<string, unknown> {
  const q = filters.q.trim();
  return {
    ...advancedQuery(filters),
    q: q || undefined,
    position: filters.position.length ? filters.position : undefined,
    positions_match:
      filters.position.length > 1 && filters.positionsMatch === "all" ? "all" : undefined,
    saved_position: filters.savedPosition || undefined,
    custom_position: filters.customPosition || undefined,
    // The position's own order wins in the API, so none is sent with one.
    sort: hasPosition(filters) ? undefined : effectiveSort(filters).sort,
    in_field_only: !filters.includeOutOfField || undefined,
    not_assessed_left_out: (filters.notAssessedLeftOut && hasPosition(filters)) || undefined,
    limit: paged ? filters.pageSize : undefined,
    offset: paged ? (filters.page - 1) * filters.pageSize : undefined,
  };
}

/** The filters as `POST /interpret` takes them: positions included, paging and order not. */
export function interpretCurrent(filters: Filters): Record<string, unknown> {
  return {
    ...advancedQuery(filters),
    q: filters.q.trim() || undefined,
    position: filters.position,
    positions_match: filters.positionsMatch,
    in_field_only: !filters.includeOutOfField,
  };
}

/** A reading's filters, which use the API's names, as a change to this page's state. */
export function changeFromReading(read: Record<string, unknown>): Partial<Filters> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(read)) {
    if (value === null || value === undefined || value === "") continue;
    if (Array.isArray(value)) for (const one of value) params.append(key, String(one));
    else if (typeof value === "boolean") params.set(key, value ? "1" : "0");
    else params.set(key, String(value));
  }
  const parsed = filtersFromParams(params);
  const change: Partial<Filters> = {
    q: parsed.q,
    position: parsed.position,
    positionsMatch: parsed.positionsMatch,
  };
  for (const key of ADVANCED_KEYS) (change as Record<string, unknown>)[key] = parsed[key];
  if (typeof read.in_field_only === "boolean") change.includeOutOfField = !read.in_field_only;
  return change;
}

/** How many filters behind the Filters button are set. Search and position are visible already. */
export function activeFilterCount(filters: Filters): number {
  return appliedFilters(filters).length;
}

/** The advanced filters that are set, reset to their defaults. */
export function withoutAdvanced(): Partial<Filters> {
  return { ...DEFAULT_ADVANCED, includeOutOfField: false, notAssessedLeftOut: false };
}

// ---------------------------------------------------------------------- applied chips

export interface Applied {
  id: string;
  label: string;
  /** What removing this one chip changes. */
  remove: Partial<Filters>;
}

export interface Labels {
  field?: (value: string) => string;
}

const DEGREES: Record<string, string> = {
  doctorate: "Doctorate",
  masters: "Master's",
  bachelors: "Bachelor's",
  associate: "Associate",
  diploma: "Diploma",
  secondary: "Secondary",
  other: "Other degree",
};

export function degreeLabel(value: string): string {
  return DEGREES[value] ?? value;
}

const figure = (value: number) => (Number.isInteger(value) ? String(value) : value.toFixed(2));

/** Every filter behind the Filters button that is set, as a removable chip, in the dialog's order. */
export function appliedFilters(filters: Filters, labels: Labels = {}): Applied[] {
  const field = labels.field ?? ((value: string) => value.replace(/_/g, " "));
  const chips: Applied[] = [];
  const each = (
    key:
      | "tag"
      | "skill"
      | "language"
      | "certification"
      | "degree"
      | "university"
      | "country"
      | "exclude_field",
    label: (value: string) => string,
  ) => {
    for (const value of filters[key]) {
      chips.push({
        id: `${key}:${value}`,
        label: label(value),
        remove: { [key]: filters[key].filter((one) => one !== value) } as Partial<Filters>,
      });
    }
  };
  const flag = (key: AdvancedKey, label: string) => {
    if (!isDefault(key, filters[key]))
      chips.push({ id: key, label, remove: { [key]: DEFAULT_ADVANCED[key] } as Partial<Filters> });
  };
  const text = (key: AdvancedKey, label: string) => {
    const value = filters[key];
    if (typeof value === "string" && value.trim())
      chips.push({ id: key, label: `${label} “${value.trim()}”`, remove: { [key]: "" } });
  };
  const range = (low: AdvancedKey, high: AdvancedKey, label: string, unit = "") => {
    const a = filters[low] as number | null;
    const b = filters[high] as number | null;
    if (a === null && b === null) return;
    const said =
      a !== null && b !== null
        ? `${label} ${figure(a)}–${figure(b)}${unit}`
        : a !== null
          ? `${label} ≥ ${figure(a)}${unit}`
          : `${label} ≤ ${figure(b!)}${unit}`;
    chips.push({ id: `${low}-${high}`, label: said, remove: { [low]: null, [high]: null } });
  };
  const atLeast = (key: AdvancedKey, label: string) => {
    const value = filters[key];
    if (typeof value === "number")
      chips.push({ id: key, label: `${label} ≥ ${figure(value)}`, remove: { [key]: null } });
  };

  each("tag", (value) => `Tag: ${value}`);
  if (filters.tag.length > 1 && filters.tags_match === "all")
    chips.push({ id: "tags_match", label: "Every tag", remove: { tags_match: "any" } });
  if (!filters.tag.length) flag("untagged_only", "Untagged only");
  flag("featured_only", "Featured only");
  flag("flagged_only", "Integrity warnings only");
  if (filters.includeOutOfField)
    chips.push({
      id: "out_of_field",
      label: "Including out-of-field CVs",
      remove: { includeOutOfField: false },
    });
  if (filters.notAssessedLeftOut && hasPosition(filters))
    chips.push({
      id: "not_assessed",
      label: "Left out: AI work or leading not assessed",
      remove: { notAssessedLeftOut: false },
    });
  each("exclude_field", (value) => `Not ${field(value).toLowerCase()}`);
  if (filters.exclude_field.length) flag("keep_also_ai", "Also leaving out those with ML work");
  atLeast("education_score_min", "Education");
  atLeast("experience_score_min", "Experience");
  each("degree", degreeLabel);
  each("university", (value) => value);
  each("country", (value) => `Studied in ${value}`);
  if (filters.max_world_rank !== null)
    chips.push({
      id: "max_world_rank",
      label: `University rank ≤ ${filters.max_world_rank}`,
      remove: { max_world_rank: null },
    });
  flag("include_unranked", "Ranked universities only");
  range("gpa_min", "gpa_max", "GPA");
  flag("doctorate_only", "Computing doctorate");
  range("years_min", "years_max", "Experience", " yrs");
  text("employer", "Employer");
  text("title", "Title");
  flag("current_role_only", "Employed now");
  atLeast("publications_min", "Publications");
  atLeast("h_index_min", "h-index");
  text("location", "Location");
  text("email", "Email");
  text("phone", "Phone");
  text("link", "Link");
  text("headline", "Summary line");
  each("skill", (value) => value);
  if (filters.skill.length > 1 && filters.skills_match === "any")
    chips.push({ id: "skills_match", label: "Any of the skills", remove: { skills_match: "all" } });
  each("language", (value) => value);
  each("certification", (value) => value);
  return chips;
}

/** What a list is, apart from how it is paged and drawn: "every one matching" is tied to this. */
export function listKey(filters: Filters): string {
  return paramsFromFilters({
    ...filters,
    page: 1,
    pageSize: DEFAULT_PAGE_SIZE,
    view: "cards",
  }).toString();
}

// ---------------------------------------------------------------------- a reading's change

/** What a reading of "describe who you are looking for" may change: never order, paging or view. */
export const READING_KEYS = [
  "q",
  "position",
  "positionsMatch",
  "includeOutOfField",
  ...ADVANCED_KEYS,
] as const satisfies readonly (keyof Filters)[];

/** Just the part of the filters a reading may change. */
export function readingPart(filters: Filters): Partial<Filters> {
  const part: Record<string, unknown> = {};
  for (const key of READING_KEYS) part[key] = filters[key];
  return part as Partial<Filters>;
}

/** Whether two states ask the API the same question, as far as a reading goes. */
export function sameReading(a: Filters, b: Filters): boolean {
  return JSON.stringify(interpretCurrent(a)) === JSON.stringify(interpretCurrent(b));
}

export interface ReadingPreview {
  /** What the reading sets that is not set now; dropping one leaves it as it is now. */
  adds: Applied[];
  /** What is set now that the reading clears; dropping one keeps it. */
  drops: Applied[];
}

/**
 * What applying `proposed` would change in `current`, as chips: each one's `remove` is the change
 * to the proposal that undoes just that part, leaving the filter as it is now.
 */
export function readingPreview(
  current: Filters,
  proposed: Filters,
  positionLabel: (role: string) => string,
  labels: Labels = {},
): ReadingPreview {
  const adds: Applied[] = [];
  const drops: Applied[] = [];
  for (const role of proposed.position.filter((one) => !current.position.includes(one)))
    adds.push({
      id: `position:${role}`,
      label: positionLabel(role),
      remove: { position: proposed.position.filter((one) => one !== role) },
    });
  for (const role of current.position.filter((one) => !proposed.position.includes(one)))
    drops.push({
      id: `position:${role}`,
      label: positionLabel(role),
      remove: { position: [...proposed.position, role] },
    });
  const allOf = (filters: Filters) =>
    filters.position.length > 1 && filters.positionsMatch === "all";
  if (allOf(proposed) !== allOf(current))
    (allOf(proposed) ? adds : drops).push({
      id: "positions_match",
      label: "Fits all of them",
      remove: { positionsMatch: current.positionsMatch },
    });
  const [was, now] = [current.q.trim(), proposed.q.trim()];
  if (was !== now) {
    if (now) adds.push({ id: "q", label: `Text “${now}”`, remove: { q: current.q } });
    if (was) drops.push({ id: "q", label: `Text “${was}”`, remove: { q: current.q } });
  }

  // Back to how it is now: a list loses or regains just this value, anything else is restored.
  const undo = (chip: Applied, from: Filters, adding: boolean): Partial<Filters> => {
    const change: Record<string, unknown> = {};
    for (const key of Object.keys(chip.remove) as (keyof Filters)[]) {
      const value = proposed[key];
      if (Array.isArray(value)) {
        const without = chip.remove[key] as string[];
        const gone = (from[key] as string[]).filter((one) => !without.includes(one));
        change[key] = adding
          ? value.filter((one) => !gone.includes(one))
          : [...value, ...gone.filter((one) => !value.includes(one))];
      } else change[key] = current[key];
    }
    return change as Partial<Filters>;
  };
  const before = appliedFilters(current, labels);
  const after = appliedFilters(proposed, labels);
  const labelsOf = (chips: Applied[]) => new Set(chips.map((chip) => chip.label));
  const [had, will] = [labelsOf(before), labelsOf(after)];
  for (const chip of after)
    if (!had.has(chip.label)) adds.push({ ...chip, remove: undo(chip, proposed, true) });
  for (const chip of before)
    if (!will.has(chip.label)) drops.push({ ...chip, remove: undo(chip, current, false) });
  return { adds, drops };
}
