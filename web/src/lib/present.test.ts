import { describe, expect, it } from "vitest";
import type { Candidate, PositionView } from "./api/types";
import {
  candidateFacts,
  factText,
  gateFlags,
  indexPositions,
  leftOutCount,
  scoreTone,
} from "./present";

const positions = indexPositions([
  {
    role: "software-engineer",
    label: "Software Engineer",
    ladder: "Engineering",
    rule: "",
    sort: "experience-then-education",
    research: false,
    show_employer: true,
  },
  {
    role: "scientist",
    label: "Scientist",
    ladder: "Science",
    rule: "",
    sort: "education-then-experience",
    research: true,
    show_employer: true,
    h_index_bar: 10,
    publications_bar: 10,
  },
] as PositionView[]);

function candidate(
  overrides: Partial<Candidate> = {},
  cv: Partial<Candidate["cv"]> = {},
): Candidate {
  return {
    id: "x",
    source_path: "samples/x.pdf",
    source_pages: 1,
    education_in_field: true,
    academic_experience_only: false,
    currently_employed: true,
    raw_text: "",
    cv: { full_name: "X", ...cv } as Candidate["cv"],
    years_experience: 6.04,
    research_years: 6.04,
    ai_years: 0,
    leadership_years: 0,
    best_degree_level: "masters",
    best_world_rank: 12,
    representative_gpa: 0.875,
    education_score: { total: 70, components: {}, notes: [] },
    experience_score: { total: 81, components: {}, notes: [] },
    fits_roles: ["software-engineer"],
    display_name: "X",
    featured: false,
    from_search: false,
    effective_h_index: null,
    h_index_from_register: false,
    primary_institution: "Uni",
    ...overrides,
  } as Candidate;
}

it("reads scores as strong, fair or thin", () => {
  expect([scoreTone(80), scoreTone(79.9), scoreTone(60), scoreTone(12)]).toEqual([
    "strong",
    "fair",
    "fair",
    "thin",
  ]);
});

describe("the facts line", () => {
  it("names the institution, rank, employer, degree, grade and years", () => {
    const facts = candidateFacts(candidate(), positions, {
      candidate_id: "x",
      employer: "Globex",
      ongoing: false,
    }).map(factText);
    expect(facts).toEqual([
      "Uni",
      "#12 worldwide",
      "last at Globex",
      "Master's",
      "GPA 0.88",
      "6.0 net yrs",
    ]);
  });

  it("says unranked and no GPA rather than leaving gaps", () => {
    const facts = candidateFacts(
      candidate({ best_world_rank: null, representative_gpa: null }),
      positions,
    ).map(factText);
    expect(facts).toContain("unranked");
    expect(facts).toContain("no GPA");
  });

  it("adds the published record on the research ladder", () => {
    const facts = candidateFacts(
      candidate(
        { fits_roles: ["scientist"], effective_h_index: 14, research_years: 9, ai_years: 5.5 },
        { publications_count: 20 },
      ),
      positions,
    ).map(factText);
    expect(facts).toEqual(
      expect.arrayContaining(["9.0 research yrs", "h-index 14", "20 publications", "5.5 AI yrs"]),
    );
  });

  it("says a figure no role was judged for is not assessed, with why, rather than 0.0", () => {
    const facts = candidateFacts(
      candidate({ fits_roles: ["scientist"], ai_work_assessed: false, leading_assessed: false }),
      positions,
    );
    const shown = facts.map(factText);
    expect(shown).toEqual(expect.arrayContaining(["AI yrs not assessed", "leading not assessed"]));
    expect(shown).not.toContain("0.0 AI yrs");
    expect(facts.find((fact) => fact.key === "ai-years")?.title).toMatch(/count it as 0 years/);
  });

  it("works it out from the roles when a record comes without the two answers", () => {
    const role = (flags: object) => ({ employer: "A", seniority: "mid", ...flags });
    const shown = (experience: object[]) =>
      candidateFacts(
        candidate({ fits_roles: ["scientist"] }, { experience } as Partial<Candidate["cv"]>),
        positions,
      ).map(factText);
    expect(shown([role({ ai_work: null, leads: null })])).toContain("AI yrs not assessed");
    expect(shown([role({ ai_work: false, leads: false })])).toContain("0.0 AI yrs");
    expect(shown([])).toContain("0.0 AI yrs");
  });

  it("shows an h-index wherever one is known, but publications only for scientists", () => {
    const facts = candidateFacts(
      candidate({ effective_h_index: 3 }, { publications_count: 4 }),
      positions,
    ).map(factText);
    expect(facts).toContain("h-index 3");
    expect(facts).not.toContain("4 publications");
  });
});

it("explains a zero education score with the scorer's own note", () => {
  const flags = gateFlags(
    candidate({
      education_score: { total: 0, components: {}, notes: ["No computing degree."] },
      academic_experience_only: true,
    }),
  );
  expect(flags).toEqual([
    { label: "out of field", why: "No computing degree." },
    { label: "academic only", why: expect.any(String) },
  ]);
});

describe("leftOutCount", () => {
  it("says more only beside a list", () => {
    expect(leftOutCount(1, 0)).toBe("1 CV");
    expect(leftOutCount(2, 0)).toBe("2 CVs");
    expect(leftOutCount(1, 3)).toBe("1 more CV");
    expect(leftOutCount(2, 3)).toBe("2 more CVs");
  });
});
