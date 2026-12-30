import { describe, expect, it } from "vitest";
import {
  activeFilterCount,
  appliedFilters,
  changeFromReading,
  DEFAULT_FILTERS,
  effectiveSort,
  filtersFromParams,
  paramsFromFilters,
  readingPart,
  readingPreview,
  sameReading,
  searchQuery,
  type Filters,
} from "./filters";

const set = (change: Partial<Filters>): Filters => ({ ...DEFAULT_FILTERS, ...change });

describe("URL state", () => {
  it("round-trips every filter", () => {
    const filters = set({
      q: "arabic nlp",
      position: ["scientist", "senior-scientist"],
      positionsMatch: "all",
      sort: "name",
      pageSize: 250,
      page: 3,
      view: "table",
      tag: ["shortlist", "phone screen"],
      tags_match: "all",
      featured_only: true,
      includeOutOfField: true,
      exclude_field: ["networking"],
      keep_also_ai: false,
      max_world_rank: 100,
      include_unranked: false,
      gpa_min: 0.8,
      years_min: 5,
      years_max: 12.5,
      employer: "Globex",
      skill: ["Python", "Rust"],
      skills_match: "any",
      degree: ["masters"],
    });
    expect(filtersFromParams(paramsFromFilters(filters))).toEqual(filters);
  });

  it("writes nothing for the defaults, so a plain list has a plain URL", () => {
    expect(paramsFromFilters(DEFAULT_FILTERS).toString()).toBe("");
  });

  it("names each filter as the API does", () => {
    const params = paramsFromFilters(
      set({ featured_only: true, tag: ["a"], position: ["scientist"] }),
    );
    expect(params.toString()).toBe("position=scientist&tag=a&featured_only=1");
  });

  it("ignores malformed values rather than failing", () => {
    const filters = filtersFromParams(
      new URLSearchParams("size=7&page=-2&sort=bogus&years_min=abc&tags_match=most"),
    );
    expect(filters.pageSize).toBe(DEFAULT_FILTERS.pageSize);
    expect(filters.page).toBe(1);
    expect(filters.sort).toBeNull();
    expect(filters.years_min).toBeNull();
    expect(filters.tags_match).toBe("any");
  });

  it("keeps 250 a page for the table, since cards that many are slow to draw", () => {
    expect(filtersFromParams(new URLSearchParams("size=250")).pageSize).toBe(100);
    expect(filtersFromParams(new URLSearchParams("size=250&view=table")).pageSize).toBe(250);
  });
});

describe("the API query", () => {
  it("leaves out-of-field CVs out by default", () => {
    expect(searchQuery(DEFAULT_FILTERS).in_field_only).toBe(true);
    expect(searchQuery(set({ includeOutOfField: true })).in_field_only).toBeUndefined();
  });

  it("pages by offset, or not at all", () => {
    expect(searchQuery(set({ page: 3, pageSize: 25 }))).toMatchObject({ limit: 25, offset: 50 });
    expect(searchQuery(set({ page: 3 }), false)).toMatchObject({
      limit: undefined,
      offset: undefined,
    });
  });

  it("sends several positions and leaves the order to them", () => {
    const query = searchQuery(set({ position: ["scientist", "senior-scientist"], sort: "name" }));
    expect(query.position).toEqual(["scientist", "senior-scientist"]);
    expect(query.positions_match).toBeUndefined();
    expect(query.sort).toBeUndefined();
    const all = searchQuery(
      set({ position: ["scientist", "senior-scientist"], positionsMatch: "all" }),
    );
    expect(all.positions_match).toBe("all");
  });

  it("sends a match mode only when it can matter", () => {
    expect(searchQuery(set({ tag: ["a"], tags_match: "all" })).tags_match).toBeUndefined();
    expect(searchQuery(set({ tag: ["a", "b"], tags_match: "all" })).tags_match).toBe("all");
    expect(searchQuery(set({ keep_also_ai: false })).keep_also_ai).toBeUndefined();
  });

  it("drops untagged-only when tags are chosen, since the two contradict", () => {
    expect(searchQuery(set({ tag: ["x"], untagged_only: true })).untagged_only).toBeUndefined();
  });

  it("sends the advanced filters under their own names", () => {
    expect(
      searchQuery(set({ max_world_rank: 50, include_unranked: false, employer: " Globex " })),
    ).toMatchObject({ max_world_rank: 50, include_unranked: false, employer: "Globex" });
  });
});

describe("the order", () => {
  it("ranks by relevance when there is text and nothing else was asked", () => {
    expect(effectiveSort(set({ q: "go" }))).toEqual({ sort: "relevance", fellBack: false });
  });

  it("falls back to the scores, and says so, when relevance has nothing to rank against", () => {
    expect(effectiveSort(set({ sort: "relevance" }))).toEqual({ sort: "combined", fellBack: true });
  });
});

describe("applied filters", () => {
  it("one removable chip per value, and removing one keeps the rest", () => {
    const filters = set({ tag: ["a", "b"], featured_only: true });
    const chips = appliedFilters(filters);
    expect(chips.map((chip) => chip.label)).toEqual(["Tag: a", "Tag: b", "Featured only"]);
    expect(chips[0].remove).toEqual({ tag: ["b"] });
  });

  it("names the integrity filter, and removing it clears it", () => {
    const chips = appliedFilters(set({ flagged_only: true }));
    expect(chips.map((chip) => chip.label)).toEqual(["Integrity warnings only"]);
    expect(chips[0].remove).toEqual({ flagged_only: false });
    expect(searchQuery(set({ flagged_only: true })).flagged_only).toBe(true);
    expect(searchQuery(set({})).flagged_only).toBeUndefined();
  });

  it("says a rank as a ceiling and a range in both directions", () => {
    const labels = appliedFilters(set({ max_world_rank: 100, years_min: 5, gpa_max: 0.9 })).map(
      (chip) => chip.label,
    );
    expect(labels).toContain("University rank ≤ 100");
    expect(labels).toContain("Experience ≥ 5 yrs");
    expect(labels).toContain("GPA ≤ 0.90");
  });

  it("names a field of work in the library's words", () => {
    const chips = appliedFilters(set({ exclude_field: ["networking"] }), {
      field: () => "Networking and telecom",
    });
    expect(chips[0].label).toBe("Not networking and telecom");
  });

  it("counts what the Filters button reports, positions and search aside", () => {
    expect(activeFilterCount(DEFAULT_FILTERS)).toBe(0);
    expect(
      activeFilterCount(
        set({ position: ["scientist"], q: "x", tag: ["a", "b"], featured_only: true }),
      ),
    ).toBe(3);
  });
});

describe("a reading", () => {
  it("becomes this page's state, positions and the field rule included", () => {
    const change = changeFromReading({
      position: ["software-engineer"],
      positions_match: "any",
      skill: ["Python"],
      years_min: 5,
      in_field_only: true,
      keep_also_ai: true,
      employer: null,
    });
    expect(change).toMatchObject({
      position: ["software-engineer"],
      skill: ["Python"],
      years_min: 5,
      includeOutOfField: false,
      employer: "",
    });
  });
});

describe("a reading's preview", () => {
  const base: Filters = { ...DEFAULT_FILTERS, years_min: 5 };
  const label = (role: string) => role;

  it("counts clearing a filter as a change, and shows it as cleared", () => {
    const proposed: Filters = { ...base, years_min: null };
    expect(sameReading(base, proposed)).toBe(false);
    const preview = readingPreview(base, proposed, label);
    expect(preview.adds).toEqual([]);
    expect(preview.drops.map((chip) => chip.label)).toEqual(["Experience ≥ 5 yrs"]);
    // Keeping it puts it back as it is now.
    expect({ ...proposed, ...preview.drops[0].remove }.years_min).toBe(5);
  });

  it("does not show positions already chosen as changes", () => {
    const current: Filters = { ...DEFAULT_FILTERS, position: ["scientist"] };
    const proposed: Filters = { ...current, position: ["scientist"], skill: ["Python"] };
    const preview = readingPreview(current, proposed, label);
    expect(preview.adds.map((chip) => chip.label)).toEqual(["Python"]);
    expect(preview.drops).toEqual([]);
    expect(sameReading(current, { ...current, position: ["scientist"] })).toBe(true);
  });

  it("leaves out one added list value without touching the others", () => {
    const current: Filters = { ...DEFAULT_FILTERS, skill: ["Go"] };
    const proposed: Filters = { ...current, skill: ["Go", "Python", "Rust"] };
    const python = readingPreview(current, proposed, label).adds.find((c) => c.label === "Python")!;
    expect({ ...proposed, ...python.remove }.skill).toEqual(["Go", "Rust"]);
  });

  it("applies only what a reading may set, never the order, page size or view", () => {
    const part = readingPart({ ...DEFAULT_FILTERS, sort: "name", pageSize: 25, view: "table" });
    expect(Object.keys(part)).not.toContain("sort");
    expect(Object.keys(part)).not.toContain("pageSize");
    expect(Object.keys(part)).not.toContain("view");
    expect(part.years_min).toBeNull();
  });

  it("sees a reading made against other filters as outdated", () => {
    expect(sameReading(base, { ...base, featured_only: true })).toBe(false);
    expect(sameReading(base, { ...base, sort: "name", page: 3, view: "table" })).toBe(true);
  });
});
