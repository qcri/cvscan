import { describe, expect, it } from "vitest";
import {
  DEFAULT_FILTERS,
  filtersFromParams,
  hasPosition,
  ownPosition,
  paramsFromFilters,
  searchQuery,
  type Filters,
} from "./filters";
import {
  changedSince,
  editable,
  parsePositionParam,
  positionParam,
  problemWith,
  quoteFor,
  samePosition,
  standingEvidence,
  toPosition,
} from "./own-position";

const set = (change: Partial<Filters>): Filters => ({ ...DEFAULT_FILTERS, ...change });

describe("a position of one's own in the URL", () => {
  it("round-trips a saved position and a draft", () => {
    for (const change of [
      { savedPosition: "data-lead" },
      { customPosition: '{"label":"X","doctorate":"any","more_than":{"years":4},"sort":"name"}' },
    ]) {
      const filters = set(change);
      expect(filtersFromParams(paramsFromFilters(filters))).toEqual(filters);
    }
  });

  it("passes conflicting positions through, so the API refuses them out loud", () => {
    const params = new URLSearchParams(
      "position=scientist&saved_position=data-lead&custom_position=%7B%7D",
    );
    const filters = filtersFromParams(params);
    expect(filters.position).toEqual(["scientist"]);
    const query = searchQuery(filters);
    expect(query.position).toEqual(["scientist"]);
    expect(query.saved_position).toBe("data-lead");
    expect(query.custom_position).toBe("{}");
    // A position decides the order, so none is sent.
    expect(query.sort).toBeUndefined();
    expect(hasPosition(filters)).toBe(true);
    expect(filtersFromParams(paramsFromFilters(filters))).toEqual(filters);
  });

  it("replaces whichever position the list had", () => {
    const change = ownPosition({ custom: "{}" });
    expect(change).toEqual({ position: [], savedPosition: null, customPosition: "{}" });
    expect(ownPosition({ saved: "a" })).toEqual({
      position: [],
      savedPosition: "a",
      customPosition: null,
    });
  });
});

describe("editing a position", () => {
  const drafted = {
    label: "  Senior NLP Engineer ",
    doctorate: "required" as const,
    more_than: { years: 6, ai_years: null, leadership_years: 2 },
    sort: "experience-then-education" as const,
    featured_first: true,
  };

  it("sends only the thresholds that are set, and a trimmed label", () => {
    expect(toPosition(editable(drafted))).toEqual({
      label: "Senior NLP Engineer",
      doctorate: "required",
      more_than: { years: 6, leadership_years: 2 },
      sort: "experience-then-education",
      featured_first: true,
    });
  });

  it("carries featured_first, true unless the position turns it off", () => {
    expect(
      editable({ ...drafted, featured_first: undefined as unknown as boolean }).featured_first,
    ).toBe(true);
    const off = { ...editable(drafted), featured_first: false };
    expect(toPosition(off).featured_first).toBe(false);
    expect(parsePositionParam(positionParam(off))!.featured_first).toBe(false);
    expect(samePosition(off, editable(drafted))).toBe(false);
  });

  it("reads its own URL value back, and refuses what is not a position", () => {
    const edit = editable(drafted);
    expect(samePosition(parsePositionParam(positionParam(edit))!, edit)).toBe(true);
    expect(parsePositionParam("not json")).toBeNull();
    expect(parsePositionParam('{"doctorate":"any"}')).toBeNull();
    expect(parsePositionParam(null)).toBeNull();
  });

  it("says what is wrong before anything is sent", () => {
    expect(problemWith(editable({ ...drafted, label: " " }))).toMatch(/name/);
    expect(
      problemWith(editable({ ...drafted, more_than: { years: -1 } as typeof drafted.more_than })),
    ).toMatch(/zero or more/);
    expect(problemWith(editable(drafted))).toBeNull();
  });

  it("keeps a quote only while its part is as drafted", () => {
    const original = editable(drafted);
    const evidence = [
      { field: "years" as const, quote: "6+ years" },
      { field: "doctorate" as const, quote: "PhD required" },
      { field: "label" as const, quote: "Senior NLP Engineer" },
    ];
    const now = {
      ...original,
      label: "senior  nlp engineer",
      more_than: { ...original.more_than, years: 20 },
    };
    expect(changedSince(original, now, "years")).toBe(true);
    expect(changedSince(original, now, "label")).toBe(false);
    expect(standingEvidence(evidence, original, now).map((one) => one.field)).toEqual([
      "doctorate",
      "label",
    ]);
  });

  it("finds the advert's words for a field", () => {
    const evidence = [{ field: "years" as const, quote: "6+ years" }];
    expect(quoteFor(evidence, "years")).toBe("6+ years");
    expect(quoteFor(evidence, "doctorate")).toBeUndefined();
  });
});
