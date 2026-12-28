import { describe, expect, it } from "vitest";
import { erasureWords } from "./words";

describe("erasure words", () => {
  it("counts mentions in plain words", () => {
    expect(erasureWords.kind("evaluation", 1)).toBe("mention in evaluations");
    expect(erasureWords.kind("decision rationale", 3)).toBe("mentions in decision rationales");
  });
  it("keeps a kind it does not know as it came", () => {
    expect(erasureWords.kind("memo", 2)).toBe("mentions in memo");
  });
});
