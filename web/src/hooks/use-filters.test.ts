import { describe, expect, it } from "vitest";
import { DEFAULT_FILTERS, paramsFromFilters, type Filters } from "@/lib/filters";
import { changed, positionChanged } from "./use-filters";

const at = (change: Partial<Filters>): Filters => ({ ...DEFAULT_FILTERS, ...change });

describe("positionChanged", () => {
  it("is true for another file position, saved position or draft", () => {
    const before = at({ position: ["senior-scientist"] });
    expect(positionChanged(before, at({ position: ["principal-scientist"] }))).toBe(true);
    expect(positionChanged(before, at({ savedPosition: "lead" }))).toBe(true);
    expect(positionChanged(before, at({ customPosition: '{"label":"x"}' }))).toBe(true);
  });

  it("is false for anything else, the left-out view included", () => {
    const before = at({ position: ["senior-scientist"], notAssessedLeftOut: true });
    expect(positionChanged(before, { ...before, q: "nlp", page: 2 })).toBe(false);
    expect(positionChanged(before, { ...before, notAssessedLeftOut: false })).toBe(false);
  });
});

describe("changed", () => {
  const showing = at({ position: ["senior-scientist"], notAssessedLeftOut: true, page: 3 });

  it("leaves the left-out view for another position of any kind", () => {
    for (const change of [
      { position: ["principal-scientist"] },
      { position: [], savedPosition: "lead" },
      { position: [], customPosition: '{"label":"x"}' },
    ]) {
      const next = changed(showing, change);
      expect(next.notAssessedLeftOut).toBe(false);
      expect(paramsFromFilters(next).has("not_assessed")).toBe(false);
    }
  });

  it("and when several positions switch between any and all", () => {
    const several = { ...showing, position: ["senior-scientist", "principal-scientist"] };
    expect(changed(several, { positionsMatch: "all" }).notAssessedLeftOut).toBe(false);
  });

  it("keeps it for any other change, and goes back to page one", () => {
    const next = changed(showing, { q: "nlp" });
    expect(next.notAssessedLeftOut).toBe(true);
    expect(next.page).toBe(1);
    expect(paramsFromFilters(next).get("not_assessed")).toBe("1");
  });
});
