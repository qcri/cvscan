import { expect, it } from "vitest";
import { ssoMessage } from "./sso";

it("words only the codes it knows, whatever the address bar says", () => {
  expect(ssoMessage("not_linked")).toMatch(/not linked/);
  for (const code of ["__proto__", "constructor", "toString", "<b>"])
    expect(ssoMessage(code)).toBe("Single sign-on did not work. Try again.");
  expect(ssoMessage(null)).toBeNull();
  expect(ssoMessage("linked")).toBeNull();
});
