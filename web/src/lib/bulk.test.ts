import { expect, it } from "vitest";
import { forEachId, PartlyFailed } from "./bulk";

it("carries on past a failure and says which failed", async () => {
  const seen: string[] = [];
  const outcome = await forEachId(["a", "b", "c"], async (id) => {
    seen.push(id);
    if (id === "b") throw new Error("Not found");
  });
  expect(seen).toEqual(["a", "b", "c"]);
  expect(outcome).toEqual({ done: 2, failed: [{ id: "b", message: "Not found" }] });
  expect(new PartlyFailed(outcome, "2 candidates tagged").message).toBe(
    "2 candidates tagged; 1 failed (Not found). Running it again is safe: the ones already done stay done.",
  );
});

it("leaves out the ones unticked from every match, then caps", async () => {
  const { leavingOut } = await import("./bulk");
  expect(leavingOut(["a", "b", "c", "d"], ["b"])).toEqual(["a", "c", "d"]);
  expect(leavingOut(["a", "b", "c", "d"], new Set(["a"]), 2)).toEqual(["b", "c"]);
});

it("counts only the left-out ones that still match", async () => {
  const { reconcile } = await import("./bulk");
  const out = new Set(["a", "gone"]);
  expect(reconcile(2, out, ["a", "b"])).toEqual({ count: 1, leftOut: ["a"] });
  // "a" was unticked, then retagged off the list: the one left (b) is still chosen.
  expect(reconcile(1, new Set(["a"]), ["b"])).toEqual({ count: 1, leftOut: [] });
  expect(reconcile(5, out, undefined)).toEqual({ count: null, leftOut: [] });
  expect(reconcile(5, new Set(), undefined)).toEqual({ count: 5, leftOut: [] });
});
