// The README's demo, recorded from the synthetic samples the e2e API ingests. Skipped unless
// DEMO_FRAMES_DIR names where to write its frames; `npm run demo` records them and makes the GIF.
// Frames come from Chromium's screencast, losslessly and only when the screen changes, named by
// the time they were drawn (ms), so still screens cost nothing and text stays sharp.
//
// Only the capabilities are stubbed (so buttons read as they do on a configured deployment), and
// the describe-in-words reader, which needs a model. Nothing calls a model or the web.
import { expect, test, type Page } from "@playwright/test";
import { writeFileSync } from "node:fs";
import { join } from "node:path";

const DIR = process.env.DEMO_FRAMES_DIR;
const SIZE = { width: 1280, height: 800 };

test.skip(!DIR, "set DEMO_FRAMES_DIR to record the README's demo");
test.setTimeout(180_000);

/** A pause long enough to read what just appeared. */
const beat = (page: Page, ms = 1800) => page.waitForTimeout(ms);

/** A visible pointer: recordings do not show the real one. */
const POINTER = `
  addEventListener("DOMContentLoaded", () => {
    const dot = document.createElement("div");
    dot.style.cssText = "position:fixed;z-index:2147483647;pointer-events:none;width:18px;height:18px;" +
      "margin:-9px 0 0 -9px;border-radius:50%;background:rgba(37,99,235,.28);" +
      "border:2px solid rgba(37,99,235,.75);left:-40px;top:-40px;transition:left .25s,top .25s";
    document.body.appendChild(dot);
    addEventListener("mousemove", (e) => { dot.style.left = e.clientX + "px"; dot.style.top = e.clientY + "px"; }, true);
  });
`;

test("README demo", async ({ browser, baseURL }) => {
  const context = await browser.newContext({
    baseURL,
    viewport: SIZE,
    storageState: "e2e/.auth/session.json",
  });
  await context.addInitScript(POINTER);
  const page = await context.newPage();
  await page.route("**/api/backend/capabilities", async (route) => {
    const real = await (await route.fetch()).json();
    const ready = Object.fromEntries(
      Object.keys(real).map((key) => [key, { ready: true, detail: "configured" }]),
    );
    await route.fulfill({ json: { ...real, ...ready } });
  });
  await page.route("**/api/backend/interpret", async (route) => {
    const asked = route.request().postDataJSON() as { current?: { position?: string[] } };
    await route.fulfill({
      json: {
        reading: "Someone with Python and at least five years of experience.",
        could_not: [],
        conflicts: [],
        filters: { position: asked.current?.position ?? [], skill: ["Python"], years_min: 5 },
      },
    });
  });

  await page.goto("/");
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await page.mouse.move(640, 400);

  // From here on, every change on screen is a frame.
  const cdp = await context.newCDPSession(page);
  let last = 0;
  cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
    const ms = Math.round((metadata.timestamp ?? Date.now() / 1000) * 1000);
    if (ms > last) {
      last = ms;
      writeFileSync(join(DIR!, `${ms}.png`), Buffer.from(data, "base64"));
    }
    void cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });
  await cdp.send("Page.startScreencast", {
    format: "png",
    maxWidth: SIZE.width,
    maxHeight: SIZE.height,
  });
  await beat(page, 1500);

  // Shortlist for a position: its own rule orders the list.
  await page.getByTestId("position-picker").click();
  await beat(page, 900);
  await page.getByRole("option", { name: "Senior Software Engineer" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("result-count")).toContainText("3 of 8");
  await beat(page, 2500);

  // Open a candidate: Overview, then Scores.
  await page
    .getByTestId("candidate-card")
    .filter({ hasText: "Daniel Okafor" })
    .getByRole("link", { name: "Daniel Okafor" })
    .click();
  await expect(page.getByTestId("candidate-panel")).toBeVisible();
  await beat(page, 3000);
  await page.getByRole("tab", { name: "Scores" }).click();
  await beat(page, 3000);
  await page.getByTestId("panel-close").click();
  await expect(page).not.toHaveURL(/candidates\//);
  await expect(page.getByTestId("candidate-panel")).toBeHidden();
  await beat(page, 800);

  // Describe the search in words, look at the reading, apply it.
  await page.getByTestId("describe-open").click();
  await page
    .getByRole("textbox", { name: "Describe who you are looking for" })
    .pressSequentially("Python, five years or more", { delay: 55 });
  await beat(page, 500);
  await page.getByRole("button", { name: "Read it" }).click();
  await expect(page.getByRole("list", { name: "Filters it would set" })).toBeVisible();
  await beat(page, 2800);
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByTestId("applied")).toBeVisible();
  await beat(page, 2500);

  // The same list as a table.
  await page.getByRole("radio", { name: /Table/ }).click();
  await expect(page.getByTestId("candidate-row").first()).toBeVisible();
  await page.mouse.move(640, 700);
  await beat(page, 3000);

  await cdp.send("Page.stopScreencast");
  // The end, as a frame of its own, so the last screen is held for its full time.
  writeFileSync(join(DIR!, `${Date.now()}.end`), "");
  await context.close();
});
