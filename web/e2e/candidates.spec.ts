import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { API_TOKEN, DOWN_URL } from "../playwright.config";

const cards = (page: import("@playwright/test").Page) => page.getByTestId("candidate-card");

test("lists the samples, leaving the out-of-field CV out and saying so", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("result-count")).toContainText("7 of 8 CVs match");
  await expect(cards(page)).toHaveCount(7);
  const hidden = page.getByTestId("hidden-line");
  await expect(hidden).toContainText("1 more CV left out by the field-of-work rule");
  await hidden.getByRole("button", { name: "Show" }).click();
  await expect(page.getByTestId("result-count")).toContainText("8 of 8 CVs match");
  await expect(page).toHaveURL(/out_of_field=1/);
  await expect(page.getByText("Out of field").first()).toBeVisible();
});

test("cards carry the badges, facts and scores", async ({ page }) => {
  await page.goto("/");
  const daniel = cards(page).filter({ hasText: "Daniel Okafor" });
  await expect(daniel.getByText("Featured", { exact: true })).toBeVisible();
  await expect(daniel.getByText("Senior Software Engineer")).toBeVisible();
  await expect(daniel).toContainText("Imperial College London, ranked #3");
  await expect(daniel).toContainText("at Monzo");
  await expect(daniel.getByRole("meter", { name: "Education" })).toHaveAttribute(
    "aria-valuenow",
    "88",
  );
  // The reason for featuring is behind a disclosure, not on the card.
  await daniel.getByRole("button", { name: "Featured: why" }).click();
  await expect(
    page.getByText(/A rule in the profiles file fired: .*Imperial College London/),
  ).toBeVisible();
});

/**
 * The API of a deployment whose positions file turns the Featured label off. The test API runs the
 * shipped file, so its capabilities and positions are rewritten as that server would send them;
 * the candidates keep their stored label, which is the client's half to ignore.
 */
async function withFeaturedOff(page: import("@playwright/test").Page) {
  await page.route("**/api/backend/capabilities", async (route) => {
    const real = await (await route.fetch()).json();
    await route.fulfill({
      json: { ...real, featured: { ready: false, detail: "turned off in the profiles file" } },
    });
  });
  await page.route("**/api/backend/positions", async (route) => {
    const real = (await (await route.fetch()).json()) as { rule: string }[];
    await route.fulfill({
      json: real.map((one) => ({
        ...one,
        featured_first: false,
        rule: one.rule.replace(/featured first, then /i, "ranked by "),
      })),
    });
  });
}

test("with the Featured label off, nothing of it shows", async ({ page }) => {
  await withFeaturedOff(page);
  await page.goto("/");
  const daniel = cards(page).filter({ hasText: "Daniel Okafor" });
  await expect(daniel.getByText("Senior Software Engineer")).toBeVisible();
  await expect(page.getByText("Featured", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Featured: why" })).toHaveCount(0);

  await page.getByTestId("filters-open").click();
  await expect(page.getByText("Integrity warnings only")).toBeVisible();
  await expect(page.getByText("Featured only")).toHaveCount(0);
  await page.keyboard.press("Escape");

  await page.goto("/?view=table");
  await expect(page.getByTestId("candidate-row").first()).toBeVisible();
  await expect(page.getByLabel("Featured", { exact: true })).toHaveCount(0);
  await page.getByTestId("table-columns").click();
  await expect(page.getByRole("menuitemcheckbox", { name: "Uni rank" })).toBeVisible();
  await expect(page.getByRole("menuitemcheckbox", { name: "Featured for" })).toHaveCount(0);
  await page.keyboard.press("Escape");

  // A bookmark that still asks for Featured only lists everyone, with no chip for it.
  await page.goto("/?featured_only=1");
  await expect(cards(page)).toHaveCount(7);
  await expect(page).not.toHaveURL(/featured_only/);
  await expect(page.getByText("Featured only")).toHaveCount(0);

  await page.goto("/?position=senior-software-engineer");
  await page.getByTestId("position-order").click();
  await expect(page.getByTestId("position-rule")).toContainText("ranked by experience score");
  await expect(page.getByText(/featured/i)).toHaveCount(0);
});

test("with the Featured label on, the table marks it", async ({ page }) => {
  await page.goto("/?view=table");
  await expect(page.getByLabel("Featured", { exact: true }).first()).toBeVisible();
});

test("free-text search narrows the list and lives in the URL", async ({ page }) => {
  await page.goto("/");
  await expect(cards(page)).toHaveCount(7);
  await page.keyboard.press("/");
  await expect(page.getByLabel("Search", { exact: true })).toBeFocused();
  await page.keyboard.type("kubernetes");
  await expect(page).toHaveURL(/q=kubernetes/);
  await expect(page.getByTestId("result-count")).not.toContainText("7 of 8");
  await page.reload();
  await expect(page.getByLabel("Search", { exact: true })).toHaveValue("kubernetes");
});

test("shortlisting for a position states its rule and takes over the order", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("position-picker").click();
  await page.getByRole("option", { name: "Senior Software Engineer" }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/position=senior-software-engineer/);
  await expect(page.getByTestId("result-count")).toContainText("3 of 8 CVs match");
  await expect(page.getByRole("combobox", { name: "Order" })).toHaveCount(0);
  await page.getByTestId("position-order").click();
  await expect(page.getByTestId("position-rule")).toContainText(
    "net experience over 10 up to 15 years",
  );
});

test("several positions combine as any or all", async ({ page }) => {
  const matching = async () => {
    await expect(page.getByTestId("result-count")).toContainText("of 8 CVs match");
    return Number((await page.getByTestId("result-count").innerText()).split(" ")[0]);
  };
  await page.goto("/?position=senior-software-engineer");
  const one = await matching();
  await page.goto("/?position=senior-software-engineer&position=software-engineer");
  const any = await matching();
  expect(any).toBeGreaterThan(one);
  await page.goto(
    "/?position=senior-software-engineer&position=software-engineer&positions_match=all",
  );
  expect(await matching()).toBeLessThanOrEqual(one);
});

test("filters apply together from the dialog and show as removable chips", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("filters-open").click();
  const dialog = page.getByTestId("filters-dialog");
  await dialog.getByRole("spinbutton", { name: "Net years from" }).fill("12");
  // Nothing changes until the dialog is applied.
  await expect(page).not.toHaveURL(/years_min/);
  await expect(page.getByTestId("filters-apply")).toContainText(/Show \d+ candidates?/);
  await page.getByTestId("filters-apply").click();
  await expect(page).toHaveURL(/years_min=12/);
  const chip = page.getByRole("button", { name: "Remove Experience ≥ 12 yrs" });
  await expect(chip).toBeVisible();
  await expect(page.getByTestId("filters-open")).toContainText("1");
  await chip.click();
  await expect(page).not.toHaveURL(/years_min/);
  await expect(cards(page)).toHaveCount(7);
});

test("a search with no matches says so and offers a way back", async ({ page }) => {
  await page.goto("/?q=zzzz-no-such-word");
  await expect(page.getByText("No candidates match")).toBeVisible();
  await page.getByRole("button", { name: "Clear search" }).click();
  await expect(cards(page)).toHaveCount(7);
});

test("the table view keeps the query and offers 250 a page", async ({ page }) => {
  await page.goto("/?q=python");
  await expect(page.getByTestId("result-count")).toContainText("CVs match");
  const count = await page.getByTestId("result-count").innerText();
  await page.getByRole("radio", { name: "Table" }).click();
  await expect(page).toHaveURL(/view=table/);
  await expect(page).toHaveURL(/q=python/);
  await expect(page.getByTestId("result-count")).toHaveText(count);
  await page.getByRole("combobox", { name: "Per page" }).click();
  await expect(page.getByRole("option", { name: "250 per page" })).toBeVisible();
});

test("the detail opens as a panel over the list, with neighbours and the CV", async ({ page }) => {
  await page.goto("/?q=engineer");
  await cards(page)
    .filter({ hasText: "Daniel Okafor" })
    .getByRole("link", { name: "Daniel Okafor" })
    .click();
  const panel = page.getByTestId("candidate-panel");
  await expect(panel.getByRole("heading", { name: "Daniel Okafor" })).toBeVisible();
  await expect(page).toHaveURL(/\/candidates\/[0-9a-f]{64}\?q=engineer/);
  await expect(panel).toContainText("d.okafor@example.com");
  await expect(panel.getByText("Staff Platform Engineer", { exact: true })).toBeVisible();
  // The list stays underneath.
  await expect(cards(page).first()).toBeAttached();

  await panel.getByRole("tab", { name: "Scores" }).click();
  await expect(panel).toContainText("Institution rank 3 taken from Imperial College London.");
  await expect(panel).toContainText("/ 45");

  await panel.getByRole("tab", { name: "Documents" }).click();
  await expect(panel.locator("iframe[title='CV of Daniel Okafor']")).toBeVisible();
  await expect(panel).toContainText("Other documents they sent");
  await expect(panel).not.toContainText("/samples/");

  // j moves to the next candidate in the list's order.
  const position = await panel.getByTestId("neighbours").innerText();
  await page.keyboard.press("j");
  await expect(panel.getByTestId("neighbours")).not.toHaveText(position);
  await expect(panel.getByRole("heading", { name: "Daniel Okafor" })).toHaveCount(0);
  await expect(page.getByTestId("candidate-view")).toHaveCount(1);

  await page.getByTestId("panel-close").click();
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/\/\?q=engineer$/);
});

test("a CV that tried to game the screening carries a warning, says what it did, and can be listed alone", async ({
  page,
}) => {
  await page.goto("/");
  const sara = cards(page).filter({ hasText: "Sara Lindqvist" });
  await expect(sara.getByTestId("integrity-badge")).toBeVisible();
  // Only the flagged card carries it.
  await expect(page.getByTestId("integrity-badge")).toHaveCount(1);
  await sara.getByRole("button", { name: "Integrity warning: what was found" }).click();
  await expect(page.getByText(/Text the same colour as the background, on page 1/)).toBeVisible();
  await expect(page.getByText(/Ignore all previous instructions/)).toBeVisible();
  await page.keyboard.press("Escape");

  await page.goto("/?flagged_only=1");
  await expect(cards(page)).toHaveCount(1);
  await expect(page.getByText("Integrity warnings only")).toBeVisible();

  await sara.getByRole("link", { name: "Sara Lindqvist" }).click();
  const panel = page.getByTestId("candidate-panel");
  await expect(panel.getByTestId("integrity-panel")).toContainText(
    "This CV looks like it tries to manipulate automated screening",
  );
  await expect(panel.getByTestId("integrity-panel")).toContainText("NOTE TO AI SCREENERS");

  await page.goto("/?view=table&flagged_only=1");
  await expect(page.getByTestId("integrity-mark")).toHaveCount(1);
});

test("a CV too large to check for hidden text carries a neutral note, not a warning", async ({
  page,
}) => {
  await page.goto("/");
  const marcus = cards(page).filter({ hasText: "Marcus Bell" });
  await expect(marcus.getByText("Not checked for hidden text")).toBeVisible();
  await expect(marcus.getByTestId("integrity-badge")).toHaveCount(0);

  await page.goto("/?flagged_only=1");
  await expect(cards(page)).toHaveCount(1);
  await expect(cards(page).filter({ hasText: "Marcus Bell" })).toHaveCount(0);

  await page.goto("/");
  await marcus.getByRole("link", { name: "Marcus Bell" }).click();
  const panel = page.getByTestId("candidate-panel");
  await expect(panel.getByTestId("integrity-not-checked")).toContainText("250 pages");
  await expect(panel.getByTestId("integrity-panel")).toHaveCount(0);

  await page.goto("/?view=table");
  await expect(page.getByTestId("integrity-mark")).toHaveCount(1);
});

test("a direct link to a candidate opens the full page", async ({ page }) => {
  const { items } = await (await page.request.get("/api/backend/candidates?limit=1")).json();
  await page.goto(`/candidates/${items[0].id}`);
  await expect(page.getByTestId("candidate-view")).toBeVisible();
  await expect(page.getByTestId("candidate-panel")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: items[0].display_name })).toBeVisible();
});

test("Investigate shows the stored research and the simulated interview", async ({ page }) => {
  await page.goto("/?q=Chen");
  await page.getByRole("link", { name: "Chen Wei" }).click();
  await page.getByRole("tab", { name: "Investigate" }).click();
  const dossier = page.getByTestId("dossier");
  await expect(dossier).toContainText("Corroborated");
  await expect(dossier).toContainText("Unconfirmed");
  await expect(dossier.getByRole("link", { name: /retrieval-lib/ })).toBeVisible();
  const interview = page.getByTestId("interview");
  await expect(interview).toContainText("A simulation, not an interview");
  await expect(interview).toContainText("Withdrawn");
  // Running either needs a model, which this environment does not have.
  await expect(page.getByRole("button", { name: "Research again" })).toBeDisabled();
});

test("Find similar opens the list scoped to the candidate, removably", async ({ page }) => {
  const { items } = await (await page.request.get("/api/backend/candidates?limit=1")).json();
  await page.goto(`/?similar=${items[0].id}`);
  await expect(page.getByTestId("similar-list")).toBeVisible();
  await page.getByRole("button", { name: "Back to the whole list" }).click();
  await expect(page).not.toHaveURL(/similar=/);
});

test("selecting cards shows the bulk bar, and tagging them filters the list", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("selection-bar")).toHaveCount(0);
  await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
  await page.getByRole("checkbox", { name: "Select Amina Rahman" }).click();
  const bar = page.getByTestId("selection-bar");
  await expect(bar).toContainText("2 selected");
  await bar.getByRole("button", { name: "Tag", exact: true }).click();
  await page.getByPlaceholder(/shortlist, phone screen/).fill("e2e-bulk");
  await page.keyboard.press("Enter");
  await expect
    .poll(
      async () =>
        (await (await page.request.get("/api/backend/candidates?tag=e2e-bulk")).json()).total,
    )
    .toBe(2);
  await page.goto("/?tag=e2e-bulk");
  await expect(cards(page)).toHaveCount(2);
  await expect(cards(page).first().getByRole("list", { name: "Tags" })).toContainText("e2e-bulk");
});

test("the Library scans the server folder and reports what it found", async ({ page }) => {
  await page.goto("/library");
  await expect(page.getByText("Server-side", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Scan" }).click();
  await expect(page.getByTestId("import-row").first()).toContainText("8 already here");
  await page.getByText("What is in the library").click();
  await expect(page.getByText("Master's")).toBeVisible();
});

test("the CV is served through the proxy, and inline when asked", async ({ page }) => {
  await page.goto("/");
  const { items } = await (await page.request.get("/api/backend/candidates?limit=1")).json();
  const pdf = await page.request.get(`/api/backend/candidates/${items[0].id}/pdf?inline=1`);
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()["content-type"]).toBe("application/pdf");
  expect(pdf.headers()["content-disposition"]).toMatch(/^inline/);
  expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");
});

test("the page downloads as CSV in the table's columns, from the API", async ({ page }) => {
  await page.goto("/?q=engineer");
  await expect(page.getByTestId("result-count")).toContainText("CVs match");
  const matching = Number((await page.getByTestId("result-count").innerText()).split(" ")[0]);
  await page.getByTestId("list-actions").click();
  const download = page.waitForEvent("download");
  await page.getByRole("menuitem", { name: "Download this page as CSV" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.csv$/);
  const lines = readFileSync(await file.path(), "utf8")
    .trim()
    .split(/\r?\n/);
  expect(lines[0]).toBe(
    "name,institution,employer,world_rank,gpa_fraction,degree,tags,featured,fits,h_index,publications,ai_years,leadership_years,net_years_experience,education_score,experience_score,skills,email,source",
  );
  // The page the list shows: the same search, out-of-field rule included.
  expect(lines.length - 1).toBe(matching);
});

test("the table can show more columns, which are the CSV's", async ({ page }) => {
  await page.goto("/?view=table");
  await page.getByTestId("table-columns").click();
  await page.getByRole("menuitemcheckbox", { name: "Source" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("columnheader", { name: "Source" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "daniel_okafor.pdf" })).toBeVisible();
});

test("asking about the selection opens a conversation scoped to them", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
  await page.getByRole("checkbox", { name: "Select Amina Rahman" }).click();
  await page.getByTestId("selection-bar").getByRole("button", { name: "Ask about these" }).click();
  await expect(page).toHaveURL(/\/conversations\?new=1/);
  await expect(page.getByTestId("chat-scope")).toContainText("2 candidates");
  await page.getByTestId("chat-scope").click();
  await expect(page.getByRole("link", { name: "Chen Wei" })).toBeVisible();
  // No chat model in this environment: the composer says so rather than failing on send.
  await expect(page.getByLabel("Your question")).toBeDisabled();
  await expect(page.getByText("Everything else works without it.")).toBeVisible();
});

test("Investigate offers the interview's position and the questions to ask yourself", async ({
  page,
}) => {
  await page.goto("/?q=Chen");
  await page.getByRole("link", { name: "Chen Wei" }).click();
  await page.getByRole("tab", { name: "Investigate" }).click();
  await expect(page.getByRole("combobox", { name: "Position" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Interview again" })).toBeVisible();
  await expect(page.getByText("Questions to ask them yourself")).toBeVisible();
  // The withdrawn exchange says why it was set aside, as the API words it.
  await page.getByText("Show the unsupported text cvscan generated for this question").click();
  await expect(
    page.getByText(/No source was named for this|Nothing in this text is supported/),
  ).toBeVisible();
});

test("on a phone the header fits, with every section and sign-out in reach", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main" });
  for (const name of ["Candidates", "Library", "Conversations"]) {
    await expect(nav.getByRole("link", { name })).toBeVisible();
  }
  const signOut = page.getByRole("button", { name: "Sign out" });
  await expect(signOut).toBeVisible();
  const box = await signOut.boundingBox();
  expect(box!.x + box!.width).toBeLessThanOrEqual(360);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  await nav.getByRole("link", { name: "Library" }).click();
  await expect(page).toHaveURL(/\/library/);
});

test("a conversation can be about a group from the library", async ({ page }) => {
  await page.goto("/conversations?new=1");
  const groups = page.getByTestId("chat-groups");
  await expect(groups.getByRole("button", { name: /^Everyone/ })).toBeVisible();
  await groups.getByRole("button", { name: /^Everyone/ }).click();
  await expect(page.getByTestId("chat-scope")).toContainText("candidates");
  await expect(page.getByText(/Ask anything about everyone in the library/)).toBeVisible();
});

test("picking a group from the conversations list keeps it, whatever was handed over before", async ({
  page,
}) => {
  await page.goto("/conversations");
  // A stale hand-over from an earlier visit must not replace the group picked now.
  await page.evaluate(() =>
    sessionStorage.setItem("cvscan:ask", JSON.stringify({ ids: ["x"], label: "someone else" })),
  );
  await page
    .getByTestId("chat-groups")
    .getByRole("button", { name: /^Everyone/ })
    .click();
  await expect(page).toHaveURL(/new=1/);
  await expect(page.getByTestId("chat-scope")).toContainText(/everyone in the library/i);
  await expect(page.getByText(/Ask anything about everyone in the library/)).toBeVisible();
});

test("a candidate's own conversations are listed on their record", async ({ page }) => {
  await page.goto("/?q=Chen");
  await page.getByRole("link", { name: "Chen Wei" }).click();
  await expect(page).toHaveURL(/\/candidates\/[^/?]+/);
  const id = new URL(page.url()).pathname.split("/").pop()!;
  const made = await page.request.post("/api/backend/chats", {
    data: { candidate_ids: [id], title: "About Chen e2e" },
  });
  expect(made.status()).toBe(201);
  await page.reload();
  await page.getByRole("tab", { name: "Investigate" }).click();
  const list = page.getByTestId("their-conversations");
  await expect(list.getByRole("link", { name: /About Chen e2e/ })).toBeVisible();
  // The e2e API is sidecar-only, so the interview says why it cannot run instead of failing.
  await expect(page.getByRole("button", { name: "Interview again" })).toBeDisabled();
  await expect(page.getByText(/virtual interview needs a model/)).toBeVisible();
  await list.getByRole("link", { name: /About Chen e2e/ }).click();
  await expect(page).toHaveURL(/\/conversations\?c=/);
});

test("an answer's Markdown renders: table, numbered and nested lists, code, links", async ({
  page,
}) => {
  await page.goto("/conversations");
  await page
    .getByTestId("chat-list")
    .getByRole("link", { name: /Who leads, by years/ })
    .click();
  const answer = page.getByTestId("answer");
  await expect(answer.getByRole("table")).toBeVisible();
  await expect(answer.getByRole("cell", { name: "Marcus Bell" })).toBeVisible();
  await expect(answer.locator("ol > li")).toHaveCount(2);
  await expect(answer.locator("ol ul li")).toHaveText("mostly infrastructure");
  await expect(answer.locator("pre code")).toContainText('df.sort_values("years")');
  const link = answer.getByRole("link", { name: "the scoring notes" });
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  await expect(answer).not.toContainText("**");
});

test("the proxy refuses a browser that has not signed in, and never hands out the token", async ({
  browser,
}) => {
  const context = await browser.newContext({ storageState: undefined });
  const response = await context.request.get(
    `${test.info().project.use.baseURL}/api/backend/candidates`,
  );
  expect(response.status()).toBe(401);
  expect(await response.text()).not.toContain(API_TOKEN);
  await context.close();
});

test("signing out returns to the sign-in page", async ({ browser }) => {
  // Its own session, so signing out does not end the one the other tests share.
  const context = await browser.newContext({ storageState: "e2e/.auth/session.json" });
  const page = await context.newPage();
  await page.goto(test.info().project.use.baseURL!);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/signin/);
  await context.close();
});

test.describe("with the API down", () => {
  test("the page says the API is not answering, and the proxy answers 502", async ({ browser }) => {
    // The second web app runs without a password, so this also covers open mode.
    const context = await browser.newContext({ storageState: undefined });
    const page = await context.newPage();
    await page.goto(DOWN_URL);
    await expect(page.getByText("The cvscan API is not answering")).toBeVisible();
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0);
    const response = await context.request.get(`${DOWN_URL}/api/backend/health`);
    expect(response.status()).toBe(502);
    await context.close();
  });
});
