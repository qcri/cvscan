// The README's hiring pictures and demo, recorded from the synthetic samples and the fictional team
// that `seed_team.py` adds when HIRING_MEDIA_DIR is set: `npm run hiring-media` records them both.
// Pictures go to $HIRING_MEDIA_DIR/images, the demo's screencast frames to $HIRING_MEDIA_DIR/frames.
//
// One case for Daniel Okafor on the built-in engineering loop: the coordinator opens the phone
// screen, an evaluator declares no conflict and writes her evaluation without seeing anyone
// else's, and after the reveal the coordinator reads both and records the decision. Nothing calls a
// model or the web.
import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const DIR = process.env.HIRING_MEDIA_DIR;
const PASSWORD = process.env.E2E_TEAM_PASSWORD ?? "sample-pass-123";
const SIZE = { width: 1280, height: 800 };

test.skip(!DIR, "set HIRING_MEDIA_DIR to record the hiring pictures and demo");
test.setTimeout(240_000);

const beat = (page: Page, ms = 1800) => page.waitForTimeout(ms);

/** A visible pointer, and a caption saying whose screen this is: recordings show neither. */
const OVERLAY = `
  addEventListener("DOMContentLoaded", () => {
    const dot = document.createElement("div");
    dot.dataset.overlay = "";
    dot.style.cssText = "position:fixed;z-index:2147483647;pointer-events:none;width:18px;height:18px;" +
      "margin:-9px 0 0 -9px;border-radius:50%;background:rgba(37,99,235,.28);" +
      "border:2px solid rgba(37,99,235,.75);left:-40px;top:-40px;transition:left .25s,top .25s";
    document.body.appendChild(dot);
    addEventListener("mousemove", (e) => { dot.style.left = e.clientX + "px"; dot.style.top = e.clientY + "px"; }, true);
    const who = sessionStorage.getItem("cvscan:caption");
    if (who) {
      const tag = document.createElement("div");
      tag.dataset.overlay = "";
      tag.textContent = who;
      tag.style.cssText = "position:fixed;z-index:2147483646;pointer-events:none;left:18px;bottom:18px;" +
        "padding:6px 14px;border-radius:999px;font:500 13px system-ui,sans-serif;" +
        "background:rgba(15,23,42,.86);color:#fff;box-shadow:0 2px 10px rgba(0,0,0,.18)";
      document.body.appendChild(tag);
    }
  });
`;

/**
 * Frames of several pages as one film. A screencast sends a frame only when the screen changes, so
 * the film keeps its own clock: each scene starts a short cut after the previous scene *ended*,
 * pauses at its end included, and the end marker is written at the last scene's end.
 */
class Film {
  /** Where the film has got to (ms), on the frames' clock. */
  private cursor = 0;
  private last = 0;
  constructor(private readonly dir: string) {}

  async record(page: Page, scene: () => Promise<void>) {
    const cdp = await page.context().newCDPSession(page);
    // Frames are stamped in seconds since the epoch; this scene's are moved to follow the cursor.
    const shift = this.cursor ? this.cursor + 400 - Date.now() : 0;
    cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
      const ms = Math.round((metadata.timestamp ?? Date.now() / 1000) * 1000) + shift;
      if (ms > this.last) {
        this.last = ms;
        writeFileSync(join(this.dir, `${ms}.png`), Buffer.from(data, "base64"));
      }
      void cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
    });
    try {
      await cdp.send("Page.startScreencast", {
        format: "png",
        maxWidth: SIZE.width,
        maxHeight: SIZE.height,
      });
      await scene();
    } finally {
      this.cursor = Math.max(this.last, Date.now() + shift);
      await cdp.send("Page.stopScreencast").catch(() => {});
      await cdp.detach().catch(() => {});
    }
  }

  end() {
    writeFileSync(join(this.dir, `${this.cursor}.end`), "");
  }
}

/** Every context the test opens, closed at its end whether it passes or not. */
const contexts: BrowserContext[] = [];
test.afterEach(async () => {
  await Promise.all(contexts.splice(0).map((context) => context.close().catch(() => {})));
});

async function signIn(browser: Browser, baseURL: string, email: string, caption: string) {
  const context = await browser.newContext({
    baseURL,
    viewport: SIZE,
    deviceScaleFactor: 2,
    storageState: { cookies: [], origins: [] },
  });
  contexts.push(context);
  await context.addInitScript(OVERLAY);
  await context.addInitScript((text) => sessionStorage.setItem("cvscan:caption", text), caption);
  const page = await context.newPage();
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/signin/);
  return page;
}

/** A call to the API as the signed-in person, through the web app's proxy. */
async function api<T = unknown>(page: Page, method: string, path: string, data?: unknown) {
  const response = await page.request.fetch(`/api/backend${path}`, { method, data });
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBeTruthy();
  return (await response.json().catch(() => null)) as T;
}

/** A still for the README, without the recording's pointer and caption. */
async function shot(page: Page, name: string) {
  await page.waitForTimeout(600);
  await page.screenshot({
    path: join(DIR!, "images", `${name}.png`),
    style: "[data-overlay] { display: none !important; }",
  });
}

test("hiring pictures and demo", async ({ browser, baseURL }) => {
  mkdirSync(join(DIR!, "images"), { recursive: true });
  mkdirSync(join(DIR!, "frames"), { recursive: true });
  const film = new Film(join(DIR!, "frames"));

  const sam = await signIn(browser, baseURL!, "sam@example.org", "Sam · coordinator");
  const maya = await signIn(browser, baseURL!, "maya@example.org", "Maya · evaluator");
  const lina = await signIn(browser, baseURL!, "lina@example.org", "Lina · evaluator");

  const users = await api<{ id: string; email: string }[]>(sam, "GET", "/users");
  const id = (email: string) => users.find((one) => one.email === email)!.id;
  const found = await api<{ items: { id: string }[] }>(sam, "GET", "/candidates?q=Okafor&limit=1");
  const daniel = found.items[0].id;
  // An admin publishes the ready-made engineering loop, as a new install would.
  const rania = await signIn(browser, baseURL!, "rania@example.org", "");
  const starters = await api<{ title: string; source: string }[]>(
    rania,
    "GET",
    "/templates/starters",
  );
  const { source } = starters.find((one) => one.title === "Engineering interview loop")!;
  const draft = await api<{ id: string }>(rania, "POST", "/templates", { source });
  const loop = await api<{ id: string }>(rania, "POST", `/templates/${draft.id}/publish`, {
    source,
  });
  const made = await api<{ id: string }>(sam, "POST", "/cases", {
    candidate_id: daniel,
    template_version_id: loop.id,
    no_conflict: true,
    position_ref: "Senior Software Engineer, Platform",
  });
  const cases = `/cases/${made.id}`;
  for (const email of ["maya@example.org", "lina@example.org"]) {
    await api(sam, "POST", `${cases}/assignments`, {
      user_id: id(email),
      role: "evaluator",
      stage_idx: 0,
      // A month ahead, so the assignment reads as upcoming whenever this is recorded.
      deadline: new Date(Date.now() + 30 * 86_400_000).toISOString().slice(0, 10),
    });
  }

  // The coordinator opens the phone screen for evaluation.
  await sam.goto(cases);
  await expect(sam.getByRole("heading", { name: /Daniel Okafor/ })).toBeVisible();
  await film.record(sam, async () => {
    await beat(sam, 2200);
    await sam.getByRole("button", { name: "Open for evaluation" }).first().click();
    await beat(sam, 1200);
    await sam.getByRole("dialog").getByRole("button", { name: "Open for evaluation" }).click();
    await expect(sam.getByRole("dialog")).toBeHidden();
    await beat(sam, 2200);
  });
  await shot(sam, "case");

  // An evaluator: the conflict question comes before the candidate, then her own evaluation.
  await maya.goto("/");
  await film.record(maya, async () => {
    await beat(maya, 2000);
    await maya
      .getByRole("link", { name: /Daniel Okafor/ })
      .first()
      .click();
    await expect(maya.getByRole("heading", { name: "Before you see the candidate" })).toBeVisible();
    await beat(maya, 2600);
    await maya.getByText("I have no conflict of interest").click();
    await beat(maya, 600);
    await maya.getByRole("button", { name: "Confirm" }).click();
    await expect(maya.getByRole("heading", { name: "Before you see the candidate" })).toBeHidden();
    await beat(maya, 1600);
    await maya.getByRole("link", { name: "Evaluate" }).click();
    await expect(maya.getByRole("button", { name: "Submit evaluation…" })).toBeVisible();
    await beat(maya, 1600);
    await maya
      .getByRole("group", { name: /^Coding/ })
      .first()
      .getByRole("radio", { name: /^4/ })
      .click();
    await beat(maya, 500);
    await maya
      .getByRole("group", { name: /^Communication/ })
      .first()
      .getByRole("radio", { name: /^3/ })
      .click();
    await beat(maya, 500);
    await maya
      .getByLabel(/^Notes/)
      .pressSequentially("Clean, well-tested solution; explained the trade-offs clearly.", {
        delay: 25,
      });
    await beat(maya, 500);
    await maya.getByRole("radio", { name: "Advance", exact: true }).click();
    await beat(maya, 1200);
    await shot(maya, "evaluate");
    await maya.getByRole("button", { name: "Submit evaluation…" }).click();
    await beat(maya, 1200);
    await maya.getByRole("dialog").getByRole("button", { name: "Submit" }).click();
    await expect(maya.getByRole("dialog")).toBeHidden();
    await beat(maya, 3000);
  });

  // The second evaluator answers off camera.
  await api(lina, "PUT", `${cases}/declaration`, { conflict: false });
  await api(lina, "POST", `${cases}/stages/0/evaluation/submit`, {
    answers: {
      coding: 3,
      communication: 4,
      notes: "Solid fundamentals; would like to see more depth on concurrency in the loop.",
    },
    recommendation: "advance",
  });

  // Everyone has submitted, so the stage is revealed: the coordinator reads both and decides.
  await sam.goto(`${cases}/stages/0`);
  await expect(sam.getByRole("heading", { name: "Record the decision" })).toBeVisible();
  await film.record(sam, async () => {
    await beat(sam, 2600);
    await sam.mouse.wheel(0, 500);
    await beat(sam, 2400);
    await sam.getByRole("radio", { name: "Advance", exact: true }).click();
    await sam
      .getByLabel("Rationale")
      .pressSequentially("Both evaluators recommend advancing; strong coding signal.", {
        delay: 25,
      });
    await beat(sam, 800);
    // The still: the evaluations side by side, from the top of the stage.
    await sam.evaluate(() => scrollTo(0, 0));
    await shot(sam, "reveal");
    await sam.getByRole("button", { name: "Record decision" }).scrollIntoViewIfNeeded();
    await beat(sam, 600);
    await sam.getByRole("button", { name: "Record decision" }).click();
    await expect(sam.getByText("Decision recorded").first()).toBeVisible();
    // The note goes by itself; the closing shot is the decision, not the note over it.
    await expect(sam.getByText("Decision recorded")).toHaveCount(0, { timeout: 10_000 });
    await sam
      .locator("#decision-heading")
      .evaluate((heading) => heading.scrollIntoView({ block: "center", behavior: "smooth" }));
    await sam.mouse.move(1000, 420);
    await beat(sam, 3500);
  });
  film.end();

  // The team, as an admin sees it.
  await rania.goto("/people");
  await expect(rania.getByText("Maya Ortiz").first()).toBeVisible();
  await shot(rania, "people");
});
