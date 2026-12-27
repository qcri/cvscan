import { describe, expect, it } from "vitest";
import { resolveUnitChoice } from "./use-unit-choice";

const physics = { id: "p", name: "Physics" };
const chemistry = { id: "c", name: "Chemistry" };
const wide = { on: true, everything: true, ready: true };
const scoped = { on: true, everything: false, ready: true };

describe("resolveUnitChoice", () => {
  it("waits while the units are not known", () => {
    expect(resolveUnitChoice({ ...wide, ready: false }, [physics], "").unit).toBeNull();
    expect(resolveUnitChoice(wide, [physics], "", { known: false }).unit).toBeNull();
  });

  it("sends no unit when units are off", () => {
    expect(resolveUnitChoice({ ...wide, on: false }, [], "")).toMatchObject({
      unit: "",
      pick: false,
    });
  });

  it("lets someone who sees every unit leave it out, unless a unit is needed", () => {
    expect(resolveUnitChoice(wide, [physics, chemistry], "")).toMatchObject({
      unit: "",
      pick: true,
    });
    expect(resolveUnitChoice(wide, [physics], "", { noneAllowed: false }).unit).toBeNull();
  });

  it("uses a scoped person's only unit without asking", () => {
    expect(resolveUnitChoice(scoped, [physics], "")).toMatchObject({
      unit: "p",
      pick: false,
      only: physics,
    });
  });

  it("makes a scoped person with several units choose", () => {
    expect(resolveUnitChoice(scoped, [physics, chemistry], "")).toMatchObject({
      unit: null,
      pick: true,
    });
    expect(resolveUnitChoice(scoped, [physics, chemistry], "c").unit).toBe("c");
  });

  it("says when a scoped person has no unit", () => {
    expect(resolveUnitChoice(scoped, [], "")).toMatchObject({
      unit: null,
      none: true,
      pick: false,
    });
  });

  it("never sends a gone unit as no unit", () => {
    const gone = resolveUnitChoice(wide, [chemistry], "p");
    expect(gone).toMatchObject({ unit: null, value: null, stale: true });
  });
});

describe("resolveUnitChoice, a chosen unit gone", () => {
  it("keeps the picker for someone who sees every unit, even with no unit left", () => {
    expect(resolveUnitChoice(wide, [], "p")).toMatchObject({ unit: null, pick: true, stale: true });
  });

  it("does not switch a scoped person to the one unit left", () => {
    expect(resolveUnitChoice(scoped, [chemistry], "p")).toMatchObject({
      unit: null,
      pick: true,
      only: null,
    });
  });
});
