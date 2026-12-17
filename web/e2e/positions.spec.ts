// Drafting a position from a job advert, ranking with it, then saving, editing and deleting it.
// The test API is sidecar-only and calls no model, so the draft itself is mocked at the proxy;
// ranking, saving, editing and deleting go to the real API on the samples' database.
import { expect, test, type Page } from "@playwright/test";

const cards = (page: Page) => page.getByTestId("candidate-card");

const ADVERT = `Senior NLP Engineer - Northwind Labs (Doha, hybrid)

What you need
- 6+ years of professional software engineering experience
- Strong Python; PyTorch or JAX

Nice to have
- Ideally 3 years building machine learning systems in production
- A PhD in computer science or a related field`;

// What the API answers once the reader and the verifier have run: the AI line was read as a rule,
// and the verifier left it out because the advert lists it under "Nice to have".
const DRAFT = {
  position: {
    label: "Senior NLP Engineer",
    doctorate: "any",
    more_than: { years: 6, ai_years: null, leadership_years: null },
    sort: "experience-then-education",
  },
  evidence: [
    { field: "label", quote: "Senior NLP Engineer" },
    { field: "years", quote: "6+ years of professional software engineering experience" },
  ],
  left_out: [
    {
      field: "ai_years",
      rule: "more than 3 years of AI work",
      quote: "Ideally 3 years building machine learning systems in production",
      reason: "the advert does not require it: it is listed under Nice to have",
    },
  ],
  verified: true,
  not_applied: ["Strong Python; PyTorch or JAX", "A PhD in computer science or a related field"],
  not_applied_more: 0,
  skills: ["Python", "PyTorch", "JAX"],
  problems: [],
  rule: "Over 6 years of net experience, featured first, then experience score, then education score.",
};

/** The same reading when the check could not run: every rule shown, none applied. */
const UNCHECKED = {
  ...DRAFT,
  position: {
    ...DRAFT.position,
    more_than: { years: null, ai_years: null, leadership_years: null },
  },
  evidence: [DRAFT.evidence[0]],
  left_out: [
    {
      field: "years",
      rule: "more than 6 years of net experience",
      quote: "6+ years of professional software engineering experience",
      reason: "not checked: the check could not run",
    },
    { ...DRAFT.left_out[0], reason: "not checked: the check could not run" },
  ],
  verified: false,
  problems: [
    "the rules could not be checked against the advert, so none is applied; set any the advert requires by hand",
  ],
  rule: "Featured first, then experience score, then education score.",
};

/** A model that can draft, which the test API (sidecar-only) does not have. */
async function withADrafter(page: Page, answer: object = DRAFT) {
  await page.route("**/api/backend/capabilities", async (route) => {
    const real = await (await route.fetch()).json();
    await route.fulfill({ json: { ...real, extraction: { ready: true, detail: "mocked" } } });
  });
  await page.route("**/api/backend/positions/draft", (route) => route.fulfill({ json: answer }));
}

/** No saved positions left over from an earlier attempt at this test. */
async function forgetSaved(page: Page) {
  const listed = await page.request.get("/api/backend/saved-positions");
  for (const one of (await listed.json()) as { id: string }[])
    await page.request.delete(`/api/backend/saved-positions/${one.id}`);
}

test("drafts a position from a job ad, ranks with it, saves, edits and deletes it", async ({
  page,
}) => {
  await forgetSaved(page);
  await withADrafter(page);
  await page.goto("/");
  await expect(cards(page)).toHaveCount(7);

  await page.getByTestId("draft-open").click();
  const editor = page.getByTestId("position-editor");
  await editor.getByRole("textbox", { name: "Job description" }).fill(ADVERT);
  await editor.getByRole("button", { name: "Draft the position" }).click();

  // The draft: labelled as one, every applied rule with the advert's words, what was left out and why.
  const fields = page.getByTestId("position-fields");
  await expect(fields.getByText("Draft", { exact: true })).toBeVisible();
  await expect(fields.getByTestId("quote")).toHaveCount(2);
  await expect(fields).toContainText("6+ years of professional software engineering experience");
  await expect(fields.getByTestId("left-out")).toContainText("listed under Nice to have");
  await expect(fields.getByTestId("left-out")).toContainText("Ideally 3 years building");
  await expect(page.getByRole("spinbutton", { name: "AI work: more than" })).toHaveValue("");
  await expect(page.getByTestId("draft-unverified")).toHaveCount(0);
  await expect(page.getByTestId("not-applied")).toContainText("Strong Python; PyTorch or JAX");
  // Nothing has changed the list yet.
  await expect(page).not.toHaveURL(/custom_position/);
  await expect(cards(page)).toHaveCount(7);

  // Adjust it, then rank with it straight away.
  await editor.getByRole("spinbutton", { name: "Net experience: more than" }).fill("");
  await expect(fields).toContainText("Not applied. The advert says: 6+ years");
  await editor.getByRole("spinbutton", { name: "Net experience: more than" }).fill("6");
  await editor.getByRole("spinbutton", { name: "Leading: more than" }).fill("1");
  await expect(fields).toContainText("Set by you, not from the advert.");
  await editor.getByRole("spinbutton", { name: "Leading: more than" }).fill("");
  await editor.getByRole("button", { name: "Rank with it" }).click();
  await expect(page).toHaveURL(/custom_position=/);
  await expect(page.getByTestId("position-picker")).toContainText("Draft: Senior NLP Engineer");
  await expect(cards(page).filter({ hasText: "Chen Wei" })).toHaveCount(1);
  await expect(cards(page).filter({ hasText: "Sara Lindqvist" })).toHaveCount(0);
  await expect(editor).toContainText("The list below is ranked with this draft");

  // Save it: the list is now for the saved position, and the picker lists it.
  await editor.getByRole("button", { name: "Save as a position" }).click();
  await expect(page).toHaveURL(/saved_position=senior-nlp-engineer/);
  await expect(page).not.toHaveURL(/custom_position/);
  await expect(page.getByTestId("position-editor")).toHaveCount(0);
  await page.getByTestId("position-picker").click();
  await expect(page.getByRole("option", { name: "Senior NLP Engineer" })).toBeVisible();
  await page.keyboard.press("Escape");

  // Its rule, from the API, and an edit that keeps the id.
  await page.getByTestId("position-order").click();
  await expect(page.getByTestId("position-rule")).toHaveText(
    "Over 6 years of net experience, featured first, then experience score, then education score.",
  );
  await page.getByTestId("position-edit").click();
  await expect(page.getByTestId("position-rule")).toBeHidden();
  await editor.getByRole("textbox", { name: "Name" }).fill("Lead NLP Engineer");
  await editor.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByTestId("position-picker")).toContainText("Lead NLP Engineer");
  await expect(page).toHaveURL(/saved_position=senior-nlp-engineer/);

  // Delete it.
  await page.getByTestId("position-order").click();
  await page.getByTestId("position-edit").click();
  await expect(page.getByTestId("position-rule")).toBeHidden();
  await editor.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page).not.toHaveURL(/saved_position/);
  await expect(cards(page)).toHaveCount(7);
  await page.getByTestId("position-picker").click();
  await expect(page.getByRole("option", { name: "Lead NLP Engineer" })).toHaveCount(0);
});

test("a skill the advert names is one click from the skill filter", async ({ page }) => {
  await withADrafter(page);
  await page.goto("/");
  await page.getByTestId("draft-open").click();
  const editor = page.getByTestId("position-editor");
  await editor.getByRole("textbox", { name: "Job description" }).fill(ADVERT);
  await editor.getByRole("button", { name: "Draft the position" }).click();
  const offered = page.getByTestId("skill-filters");
  // Only skills some CV lists are offered: the samples have Python and PyTorch, not JAX.
  await expect(offered.getByRole("button", { name: "+ Python" })).toBeVisible();
  await expect(offered.getByRole("button", { name: /JAX/ })).toHaveCount(0);
  await offered.getByRole("button", { name: "+ Python" }).click();
  await expect(page).toHaveURL(/skill=Python/);
  await expect(offered.getByRole("button", { name: "Python (filtering)" })).toBeDisabled();
});

test("a draft whose rules could not be checked applies none and says so", async ({ page }) => {
  await withADrafter(page, UNCHECKED);
  await page.goto("/");
  await page.getByTestId("draft-open").click();
  const editor = page.getByTestId("position-editor");
  await editor.getByRole("textbox", { name: "Job description" }).fill(ADVERT);
  await editor.getByRole("button", { name: "Draft the position" }).click();
  await expect(page.getByTestId("draft-unverified")).toContainText(
    "The rules could not be checked, so none is applied.",
  );
  await expect(page.getByRole("spinbutton", { name: "Net experience: more than" })).toHaveValue("");
  await expect(page.getByTestId("left-out")).toHaveCount(2);
  await expect(page.getByTestId("position-fields")).toContainText(
    "not checked: the check could not run",
  );
  // The reviewer can still set a rule by hand.
  await editor.getByRole("spinbutton", { name: "Net experience: more than" }).fill("6");
  await expect(page.getByTestId("position-fields")).toContainText(
    "Set by you, not from the advert.",
  );
});

test("a file position stays read-only and replaces a saved one", async ({ page }) => {
  await forgetSaved(page);
  const made = await page.request.post("/api/backend/saved-positions", {
    data: { position: { label: "Anyone experienced", more_than: { years: 1 } } },
  });
  expect(made.status()).toBe(201);
  await page.goto("/?saved_position=anyone-experienced");
  await expect(page.getByTestId("position-picker")).toContainText("Anyone experienced");
  await page.getByTestId("position-picker").click();
  await page.getByRole("option", { name: "Senior Software Engineer" }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/position=senior-software-engineer/);
  await expect(page).not.toHaveURL(/saved_position/);
  await page.getByTestId("position-order").click();
  await expect(page.getByTestId("position-edit")).toHaveCount(0);
  await forgetSaved(page);
});

test("a save that answers after the editor closed does not move the list", async ({ page }) => {
  await forgetSaved(page);
  await withADrafter(page);
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/backend/saved-positions", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await held;
    await route.fallback();
  });
  await page.goto("/");
  await page.getByTestId("draft-open").click();
  const editor = page.getByTestId("position-editor");
  await editor.getByRole("textbox", { name: "Job description" }).fill(ADVERT);
  await editor.getByRole("button", { name: "Draft the position" }).click();
  await editor.getByRole("button", { name: "Save as a position" }).click();
  await editor.getByRole("button", { name: "Close" }).click();
  // Somewhere else, in the same page: the save is still in flight.
  await page.getByTestId("position-picker").click();
  await page.getByRole("option", { name: "Scientist", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/position=scientist/);
  const answered = page.waitForResponse(
    (response) =>
      response.url().includes("/saved-positions") && response.request().method() === "POST",
  );
  release();
  await answered;
  await page.waitForTimeout(500);
  await expect(page).toHaveURL(/position=scientist/);
  await expect(page).not.toHaveURL(/saved_position/);
  await forgetSaved(page);
});

test("drafting without a model says so", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("draft-open").click();
  await expect(page.getByTestId("position-editor")).toContainText(
    "Drafting needs a model, and this deployment calls none",
  );
  await expect(page.getByRole("button", { name: "Draft the position" })).toBeDisabled();
});

// Screenshots for review, at a desktop and a phone width, on the samples only. Skipped unless
// SCREENSHOTS_DIR names where to put them: `SCREENSHOTS_DIR=/tmp/shots npx playwright test positions`.
const DIR = process.env.SCREENSHOTS_DIR;
for (const size of [
  { name: "desktop", width: 1440, height: 1000 },
  { name: "phone", width: 390, height: 844 },
] as const) {
  test(`screenshots of the job-ad flow, ${size.name}`, async ({ page }) => {
    test.skip(!DIR, "set SCREENSHOTS_DIR to take screenshots");
    await page.setViewportSize({ width: size.width, height: size.height });
    const shot = async (name: string, full = false) => {
      await page.waitForTimeout(400);
      await page.screenshot({ path: `${DIR}/${size.name}-${name}.png`, fullPage: full });
    };
    await forgetSaved(page);
    await withADrafter(page);
    await page.goto("/");
    if (size.name === "phone") {
      await page.getByTestId("position-picker").click();
      await page.getByTestId("draft-open-picker").click();
    } else {
      await page.getByTestId("draft-open").click();
    }
    const editor = page.getByTestId("position-editor");
    await editor.getByRole("textbox", { name: "Job description" }).fill(ADVERT);
    await shot("01-paste-advert");
    await editor.getByRole("button", { name: "Draft the position" }).click();
    await expect(page.getByTestId("position-fields")).toBeVisible();
    await shot("02-draft", true);
    await editor.getByRole("button", { name: "Rank with it" }).click();
    await expect(page).toHaveURL(/custom_position=/);
    await shot("03-ranked-with-draft", true);
    await editor.getByRole("button", { name: "Save as a position" }).click();
    await expect(page).toHaveURL(/saved_position=/);
    await page.getByTestId("position-picker").click();
    await shot("04-picker-saved");
    await page.keyboard.press("Escape");
    await page.getByTestId("position-order").click();
    await shot("05-saved-rule");
    await page.getByTestId("position-edit").click();
    await expect(page.getByTestId("position-rule")).toBeHidden();
    await shot("06-edit-saved", true);
    await forgetSaved(page);
  });
}
