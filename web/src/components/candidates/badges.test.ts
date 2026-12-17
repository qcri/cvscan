import { describe, expect, it } from "vitest";
import type { IntegrityFlag } from "@/lib/api/types";
import { integrityWarnings, notCheckedNote } from "./badges";

const note: IntegrityFlag = {
  kind: "not_checked",
  detail: "Not checked for hidden text: 250 pages, more than the 200 checked.",
  excerpt: "",
  found_by: "layout",
};
const hidden: IntegrityFlag = {
  kind: "hidden_text",
  detail: "Text the same colour as the background, on page 1.",
  excerpt: "",
  found_by: "layout",
};

describe("integrity flags", () => {
  it("does not count the not-checked note as a warning", () => {
    expect(integrityWarnings([note])).toEqual([]);
    expect(integrityWarnings([hidden, note])).toEqual([hidden]);
  });

  it("finds the not-checked note, and nothing on a CV without one", () => {
    expect(notCheckedNote([hidden, note])).toBe(note);
    expect(notCheckedNote([hidden])).toBeUndefined();
  });
});
