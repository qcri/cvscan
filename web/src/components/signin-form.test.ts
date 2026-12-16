import { expect, it } from "vitest";
import { safeNext } from "./signin-form";

const HERE = "https://cvscan.example.org";

it("keeps a path on this site, with its query and fragment", () => {
  expect(safeNext("/?q=go", HERE)).toBe("/?q=go");
  expect(safeNext("/candidates/abc?view=table#top", HERE)).toBe("/candidates/abc?view=table#top");
  expect(safeNext(null, HERE)).toBe("/");
});

it("refuses anywhere else, however it is spelled", () => {
  expect(safeNext("https://evil.example", HERE)).toBe("/");
  expect(safeNext("//evil.example", HERE)).toBe("/");
  expect(safeNext("/\\evil.example", HERE)).toBe("/");
  expect(safeNext("/\\/evil.example", HERE)).toBe("/");
  // A tab, CR or LF is dropped by URL parsing: "/<TAB>/evil.example" would become "//evil.example".
  expect(safeNext("/\t/evil.example", HERE)).toBe("/");
  expect(safeNext("/\r/evil.example", HERE)).toBe("/");
  expect(safeNext("/\n/evil.example", HERE)).toBe("/");
  expect(safeNext("/\u0000x", HERE)).toBe("/");
  expect(safeNext("javascript:alert(1)", HERE)).toBe("/");
});

it("refuses dot segments that collapse into another site", () => {
  expect(safeNext("/a/..//evil.example", HERE)).toBe("/");
  expect(safeNext("/a/../..//evil.example/x", HERE)).toBe("/");
  expect(safeNext("/./%2e%2e//evil.example", HERE)).toBe("/");
  expect(safeNext("/a//b", HERE)).toBe("/a//b"); // a double slash later on stays on this site
  expect(safeNext("/a/../candidates", HERE)).toBe("/candidates");
});
