import { describe, expect, it } from "vitest";
import { type Document, parse, parseDocument } from "yaml";

import {
  appendItem,
  edited,
  idFor,
  moveItem,
  put,
  removeItem,
  shapeProblem,
  usesAliases,
} from "./template-form";

const SOURCE = `# Our faculty search. Keep this comment.
name: Faculty search
description: >
  Read the file, then interview.
stages:
  - name: Review # the first look
    form:
      - {id: research, type: scale, label: Research, scale: 5}
      - {id: notes, type: text, label: Notes}
  - name: Interview
    form:
      - {id: talk, type: scale, label: Talk, scale: 5}
`;

describe("editing the template through the form", () => {
  it("keeps comments and the style of what it does not touch", () => {
    const next = edited(SOURCE, (d) => put(d, ["stages", 1, "name"], "On-site"));
    expect(next).toContain("# Our faculty search. Keep this comment.");
    expect(next).toContain("- name: Review # the first look");
    expect(next).toContain("{ id: research, type: scale, label: Research, scale: 5 }");
    expect(parse(next).stages[1].name).toBe("On-site");
  });

  it("removes an optional value set to nothing", () => {
    const next = edited(SOURCE, (d) => put(d, ["description"], undefined));
    expect(parse(next).description).toBeUndefined();
    expect(next).toContain("# Our faculty search.");
  });

  it("writes new lists inline, as the starters do", () => {
    const next = edited(SOURCE, (d) => put(d, ["outcomes"], ["offer", "no offer"]));
    expect(next).toContain("outcomes: [ offer, no offer ]");
  });

  it("moves a stage with its comment", () => {
    const next = edited(SOURCE, (d) => moveItem(d, ["stages"], 0, 1));
    expect(parse(next).stages.map((one: { name: string }) => one.name)).toEqual([
      "Interview",
      "Review",
    ]);
    expect(next).toContain("- name: Review # the first look");
  });

  it("adds and removes questions", () => {
    const added = edited(SOURCE, (d) =>
      appendItem(
        d,
        ["stages", 1, "form"],
        { id: "vision", type: "scale", label: "Vision", scale: 5 },
        true,
      ),
    );
    expect(parse(added).stages[1].form.map((one: { id: string }) => one.id)).toEqual([
      "talk",
      "vision",
    ]);
    const removed = edited(added, (d) => removeItem(d, ["stages", 1, "form"], 0));
    expect(parse(removed).stages[1].form.map((one: { id: string }) => one.id)).toEqual(["vision"]);
  });

  it("starts an empty document as a template", () => {
    expect(parse(edited("", (d) => put(d, ["name"], "New")))).toEqual({ name: "New" });
  });
});

describe("a question's id from its label", () => {
  it("is lower case with underscores, and unique in the stage", () => {
    expect(idFor("Fit with the department", [])).toBe("fit_with_the_department");
    expect(idFor("Notes", ["notes"])).toBe("notes_2");
    expect(idFor("2nd interview!", [])).toBe("nd_interview");
    expect(idFor("¿Qué?", [])).toBe("que");
  });
});

describe("scale words", () => {
  it("are written as a mapping of points, even when the first word is for point 5", () => {
    const start =
      "stages:\n  - name: Review\n    form:\n      - {id: research, type: scale, label: Research, scale: 5}\n";
    const at = (point: number) => ["stages", 0, "form", 0, "anchors", point];
    let text = edited(start, (d) => put(d, at(5), "Excellent"));
    text = edited(text, (d) => put(d, at(1), "Weak"));
    expect(parse(text).stages[0].form[0].anchors).toEqual({ 5: "Excellent", 1: "Weak" });
    text = edited(text, (d) => put(d, at(1), undefined));
    expect(parse(text).stages[0].form[0].anchors).toEqual({ 5: "Excellent" });
  });
});

describe("shapeProblem", () => {
  it("lets a template, an empty document and one without stages through", () => {
    expect(shapeProblem(parse("name: A\nstages:\n  - name: B\n    form: []\n"))).toBeNull();
    expect(shapeProblem(null)).toBeNull();
    expect(shapeProblem({ name: "A" })).toBeNull();
  });
  it("names a half-written stage or question instead of failing", () => {
    expect(shapeProblem(parse("stages:\n  - name: A\n  -\n"))).toMatch(/Stage 2/);
    expect(shapeProblem(parse("stages:\n  - name: A\n    form:\n      -\n"))).toMatch(/question 1/);
    expect(shapeProblem(parse("- a\n- b\n"))).toMatch(/set of keys/);
  });
});

describe("lists of words", () => {
  const LIST = "recommendation:\n  - strong yes # champion\n  - yes # meets the bar\n  - no\n";
  it("keep each word's comment when one is renamed, added or moved", () => {
    let text = edited(LIST, (d) => put(d, ["recommendation"], ["strong yes", "lean yes", "no"]));
    expect(text).toContain("strong yes # champion");
    expect(text).toContain("lean yes # meets the bar");
    text = edited(text, (d) =>
      put(d, ["recommendation"], ["no", "strong yes", "lean yes", "maybe"]),
    );
    expect(parse(text).recommendation).toEqual(["no", "strong yes", "lean yes", "maybe"]);
    expect(text).toContain("strong yes # champion");
    expect(text).toContain("lean yes # meets the bar");
  });
});

describe("text over several lines", () => {
  it("is written as a block, not an escaped line", () => {
    const text = edited("name: A\n", (d) => put(d, ["description"], "First line.\nSecond line."));
    expect(text).toContain("description: |");
    expect(parse(text).description).toBe("First line.\nSecond line.");
    const again = edited("name: A\ndescription: short\n", (d) => put(d, ["description"], "a\nb"));
    expect(parse(again).description).toBe("a\nb");
    expect(again).toContain("description: |");
  });
});

describe("usesAliases", () => {
  it("spots a part reused through an alias", () => {
    const shared =
      "stages:\n  - name: A\n    decision: &panel {rule: consensus}\n  - name: B\n    decision: *panel\n";
    expect(usesAliases(parseDocument(shared) as unknown as Document)).toBe(true);
    expect(usesAliases(parseDocument("stages:\n  - name: A\n") as unknown as Document)).toBe(false);
  });
});
