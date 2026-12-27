import { describe, expect, it } from "vitest";
import { dueAt, dueOf, inboxRows, nextStep, type MyAssignment } from "./inbox";

const NOW = Date.parse("2027-01-10T12:00:00Z");

function part(over: Partial<MyAssignment>): MyAssignment {
  return {
    id: "a",
    case_id: "c1",
    case_title: "Research engineer",
    candidate_name: "Ada Example",
    case_state: "open",
    role: "evaluator",
    stage_idx: 0,
    stage_name: "Screen",
    stage_state: "evaluating",
    stage_deadline: null,
    deadline: null,
    must_declare: false,
    mine: "to_do",
    ...over,
  };
}

describe("dueAt", () => {
  it("reads a bare date as the end of that day, UTC", () => {
    expect(dueAt("2027-01-10")).toBe(Date.parse("2027-01-10T23:59:59Z"));
  });
  it("reads a moment without a zone as UTC, like the API", () => {
    expect(dueAt("2027-01-10T09:00:00")).toBe(Date.parse("2027-01-10T09:00:00Z"));
    expect(dueAt("2027-01-10T09:00:00+03:00")).toBe(Date.parse("2027-01-10T06:00:00Z"));
  });
});

describe("dueOf", () => {
  it("takes the earliest deadline on owed work only", () => {
    const due = dueOf(
      [
        part({ deadline: "2027-01-20" }),
        part({ id: "b", stage_deadline: "2027-01-15T10:00:00Z" }),
        part({ id: "c", mine: "submitted", deadline: "2027-01-01" }),
      ],
      NOW,
    );
    expect(due?.text).toBe("2027-01-15T10:00:00Z");
    expect(due?.overdue).toBe(false);
  });
  it("marks a passed deadline overdue, but not on the day it falls due", () => {
    expect(dueOf([part({ deadline: "2027-01-09" })], NOW)?.overdue).toBe(true);
    expect(dueOf([part({ deadline: "2027-01-10" })], NOW)?.overdue).toBe(false);
  });
  it("ignores deadlines on a stage not yet open, and on non-evaluators", () => {
    expect(dueOf([part({ stage_state: "waiting", deadline: "2027-01-01" })], NOW)).toBeNull();
    expect(dueOf([part({ role: "chair", deadline: "2027-01-01" })], NOW)).toBeNull();
  });
});

describe("nextStep", () => {
  it("asks for the conflict question before anything else", () => {
    const step = nextStep([part({}), part({ id: "b", must_declare: true })]);
    expect(step.label).toBe("Answer the conflict question");
    expect(step.href).toBe("/cases/c1");
  });
  it("sends an evaluator to the stage", () => {
    expect(nextStep([part({ mine: "draft" })])).toMatchObject({
      label: "Draft saved — finish it",
      href: "/cases/c1/stages/0",
    });
  });
});

describe("inboxRows", () => {
  it("orders conflict, overdue, by deadline, undated, waiting, done", () => {
    const rows = inboxRows(
      [
        part({ case_id: "done", candidate_name: "F", mine: "submitted" }),
        part({ case_id: "wait", candidate_name: "E", stage_state: "waiting" }),
        part({ case_id: "undated", candidate_name: "D" }),
        part({ case_id: "later", candidate_name: "C", deadline: "2027-02-01" }),
        part({ case_id: "soon", candidate_name: "B2", deadline: "2027-01-12" }),
        part({ case_id: "late", candidate_name: "B", deadline: "2027-01-02" }),
        part({ case_id: "declare", candidate_name: "A", must_declare: true }),
        part({ case_id: "closed", candidate_name: "Z", case_state: "closed" }),
      ],
      NOW,
    );
    expect(rows.map((row) => row.parts[0].case_id)).toEqual([
      "declare",
      "late",
      "soon",
      "later",
      "undated",
      "wait",
      "done",
    ]);
  });
  it("groups a person's parts in one case into one row", () => {
    const rows = inboxRows([part({}), part({ id: "b", role: "observer", stage_idx: 1 })], NOW);
    expect(rows).toHaveLength(1);
    expect(rows[0].parts).toHaveLength(2);
  });
});

describe("a chair", () => {
  it("is asked for the decision, due by their own deadline", () => {
    const chair = part({
      role: "chair",
      mine: "to_decide",
      stage_state: "revealed",
      stage_deadline: "2027-01-01T00:00:00Z",
      deadline: "2027-01-20",
    });
    expect(nextStep([chair])).toMatchObject({ label: "Record the decision", tone: "act" });
    expect(dueOf([chair], NOW)).toMatchObject({ text: "2027-01-20", overdue: false });
  });
});
