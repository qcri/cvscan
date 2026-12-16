// Regressions from the web app's review: whole-list actions and the list they act on, selection
// across pages and queries, partial failures, and requests from another site.
import { expect, test, type Page } from "@playwright/test";

const cards = (page: Page) => page.getByTestId("candidate-card");
const nav = (page: Page) => page.getByRole("navigation", { name: "Main" });

/** Pretend the list is longer than the samples: 100 more match, and every page shows the first. */
async function inflate(page: Page) {
  await page.route(/\/api\/backend\/candidates\?/, async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("limit") === "500") return route.continue();
    url.searchParams.set("offset", "0");
    const response = await route.fetch({ url: url.toString() });
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, total: body.total + 100 } });
  });
}

test("whole-list actions wait while the next list loads", async ({ page }) => {
  await page.goto("/");
  await expect(cards(page)).toHaveCount(7);
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(/\/api\/backend\/candidates\?.*q=Chen/, async (route) => {
    await held;
    await route.continue();
  });
  await page
    .getByPlaceholder(/Search/)
    .first()
    .fill("Chen");
  await expect(page.getByTestId("updating")).toBeVisible();
  await page.getByTestId("list-actions").click();
  await expect(page.getByRole("menuitem", { name: /Add all 7 to a tag/ })).toBeDisabled();
  await expect(page.getByRole("menuitem", { name: /Ask about this list/ })).toBeDisabled();
  await expect(page.getByRole("menuitem", { name: /Download this page/ })).toBeDisabled();
  await page.keyboard.press("Escape");
  release();
  await expect(cards(page)).toHaveCount(1);
});

test("a confirmed whole-list tag goes on the list it named, even if Back changed the filters", async ({
  page,
}) => {
  await page.goto("/?featured_only=1");
  await expect(cards(page)).toHaveCount(2);
  // An in-app step to the unfiltered list, so Back returns to the featured one without a reload.
  await nav(page).getByRole("link", { name: "Candidates" }).click();
  await expect(cards(page)).toHaveCount(7);
  await page.getByTestId("list-actions").click();
  await page.getByRole("menuitem", { name: /Add all 7 to a tag/ }).click();
  await page.getByPlaceholder(/shortlist, phone screen/).fill("e2e-snapshot");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alertdialog")).toContainText("Tag 7 candidates?");
  await page.goBack();
  await expect(cards(page)).toHaveCount(2);
  await page.getByRole("alertdialog").getByRole("button", { name: "Tag 7 candidates" }).click();
  await expect
    .poll(
      async () =>
        (await (await page.request.get("/api/backend/candidates?tag=e2e-snapshot")).json()).total,
    )
    .toBe(7);
});

test("a page past the last query's end is not clamped while its own list loads", async ({
  page,
}) => {
  // "q=e" is made long (3 pages) and held; the unfiltered list has one page.
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(/\/api\/backend\/candidates\?.*q=e/, async (route) => {
    await held;
    const url = new URL(route.request().url());
    url.searchParams.set("offset", "0");
    const response = await route.fetch({ url: url.toString() });
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, total: body.total + 100 } });
  });
  await page.goto("/");
  await expect(cards(page)).toHaveCount(7);
  // An in-app move to page 3 of another query (as Back or a link would make): Next's own router.
  await page.evaluate(() =>
    (window as unknown as { next: { router: { push: (href: string) => void } } }).next.router.push(
      "/?q=e&page=3",
    ),
  );
  await expect(page.getByTestId("updating")).toBeVisible();
  await page.waitForTimeout(500);
  await expect(page).toHaveURL(/page=3/);
  release();
  await expect(page.getByText("Page 3 of 3").first()).toBeVisible();
  await expect(page).toHaveURL(/page=3/);
});

test("every-one-matching lapses when the query changes and does not come back", async ({
  page,
}) => {
  await inflate(page);
  await page.goto("/");
  await page.getByRole("checkbox", { name: "Select this page" }).click();
  const bar = page.getByTestId("selection-bar");
  await bar.getByRole("button", { name: /Select all 107 matching/ }).click();
  await expect(bar).toContainText("All 107 matching");
  await page
    .getByPlaceholder(/Search/)
    .first()
    .fill("Chen");
  await expect(cards(page)).toHaveCount(1);
  await page
    .getByPlaceholder(/Search/)
    .first()
    .fill("");
  await expect(cards(page)).toHaveCount(7);
  await expect(bar).toContainText("7 selected");
  await expect(bar).not.toContainText("All 107 matching");
});

test("the table ticks every row on every page while every one matching is chosen", async ({
  page,
}) => {
  // Page 1 shows the first three samples and every later page the other four, so a later page's
  // rows were never ticked one by one.
  await page.route(/\/api\/backend\/candidates\?/, async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get("limit") === "500") return route.continue();
    const later = Number(url.searchParams.get("offset") ?? 0) > 0;
    url.searchParams.set("offset", "0");
    const response = await route.fetch({ url: url.toString() });
    const body = await response.json();
    const items = later ? body.items.slice(3) : body.items.slice(0, 3);
    await route.fulfill({ response, json: { ...body, items, total: body.total + 100 } });
  });
  await page.goto("/?view=table&size=25");
  const rows = page.getByTestId("candidate-row");
  await expect(rows).toHaveCount(3);
  await page.getByRole("checkbox", { name: "Select this page" }).last().click();
  const bar = page.getByTestId("selection-bar");
  await bar.getByRole("button", { name: /Select all 107 matching/ }).click();
  await page.getByRole("button", { name: "Next page" }).first().click();
  await expect(page).toHaveURL(/page=2/);
  await expect(rows).toHaveCount(4);
  for (const box of await rows.getByRole("checkbox").all()) await expect(box).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "Select this page" }).last()).toBeChecked();
  await expect(bar).toContainText("All 107 matching");
  // Unticking one leaves just that one out: never shrinks to the page in view.
  await rows.first().getByRole("checkbox").click();
  await expect(bar).toContainText("106 of 107 matching");
  await expect(rows.first().getByRole("checkbox")).not.toBeChecked();
  await expect(rows.nth(1).getByRole("checkbox")).toBeChecked();
  await page.getByRole("button", { name: "Previous page" }).first().click();
  await expect(rows).toHaveCount(3);
  for (const box of await rows.getByRole("checkbox").all()) await expect(box).toBeChecked();
  await expect(bar).toContainText("106 of 107 matching");
});

test("tagging every match leaves out the ones unticked", async ({ page }) => {
  await inflate(page); // 107 claimed, so "Select all" is offered; tagging reads the real 7
  await page.goto("/");
  await page.getByRole("checkbox", { name: "Select this page" }).click();
  const bar = page.getByTestId("selection-bar");
  await bar.getByRole("button", { name: /Select all 107 matching/ }).click();
  await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
  await expect(bar).toContainText("106 of 107 matching");
  await bar.getByRole("button", { name: "Tag", exact: true }).click();
  await page.getByPlaceholder(/shortlist, phone screen/).fill("e2e-exclude");
  await page.keyboard.press("Enter");
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText("Tag 106 candidates?");
  await expect(confirm).toContainText("but the 1 one you unticked");
  await confirm.getByRole("button", { name: "Tag 106 candidates" }).click();
  // Tagging runs one by one: wait for all of it, then check who.
  await expect
    .poll(
      async () =>
        (await (await page.request.get("/api/backend/candidates?tag=e2e-exclude")).json()).total,
    )
    .toBe(6);
  await page.waitForTimeout(500); // a seventh, wrongly, would land now
  const tagged = await (await page.request.get("/api/backend/candidates?tag=e2e-exclude")).json();
  expect(tagged.total).toBe(6);
  expect(tagged.items.map((one: { display_name: string }) => one.display_name)).not.toContain(
    "Chen Wei",
  );
});

test("a bulk tag that partly fails says so and still shows the ones it tagged", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
  await page.getByRole("checkbox", { name: "Select Amina Rahman" }).click();
  const amina = cards(page).filter({ hasText: "Amina Rahman" });
  const aminaHref = await amina.getByRole("link").first().getAttribute("href");
  const aminaId = aminaHref!.split("/candidates/")[1].split("?")[0];
  await page.route(`**/api/backend/candidates/${aminaId}/tags`, (route) =>
    route.request().method() === "POST"
      ? route.fulfill({ status: 500, json: { detail: "Disk full" } })
      : route.continue(),
  );
  const bar = page.getByTestId("selection-bar");
  await bar.getByRole("button", { name: "Tag", exact: true }).click();
  await page.getByPlaceholder(/shortlist, phone screen/).fill("e2e-partial");
  await page.keyboard.press("Enter");
  await expect(page.getByText(/1 candidate tagged; 1 failed \(Disk full\)/)).toBeVisible();
  // Refreshed although the batch failed: Chen's card shows the tag it got.
  await expect(
    cards(page).filter({ hasText: "Chen Wei" }).getByRole("list", { name: "Tags" }),
  ).toContainText("e2e-partial");
});

test("a change posted from another site is refused before it reaches the API", async ({ page }) => {
  const refused = await page.request.post("/api/backend/candidates/x/research", {
    headers: { origin: "https://evil.example" },
  });
  expect(refused.status()).toBe(403);
  const session = await page.request.delete("/api/session", {
    headers: { origin: "https://evil.example" },
  });
  expect(session.status()).toBe(403);
});

test("one left out and since gone from the list no longer counts against it", async ({ page }) => {
  for (const name of ["Chen Wei", "Amina Rahman"]) {
    const found = await (
      await page.request.get(`/api/backend/candidates?q=${encodeURIComponent(name)}`)
    ).json();
    await page.request.post(`/api/backend/candidates/${found.items[0].id}/tags`, {
      data: { tags: ["e2e-reconcile"] },
    });
  }
  await inflate(page); // 102 claimed for the two, so "Select all" is offered
  await page.goto("/?tag=e2e-reconcile");
  await expect(cards(page)).toHaveCount(2);
  await page.getByRole("checkbox", { name: "Select this page" }).click();
  const bar = page.getByTestId("selection-bar");
  await bar.getByRole("button", { name: /Select all 102 matching/ }).click();
  await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
  await expect(bar).toContainText("101 of 102 matching");
  // Chen leaves the list elsewhere (another tab, say); the list is read again.
  const chen = await (await page.request.get("/api/backend/candidates?q=Chen%20Wei")).json();
  await page.request.delete(`/api/backend/candidates/${chen.items[0].id}/tags/e2e-reconcile`);
  await page.getByRole("combobox", { name: "Per page" }).click();
  await page.getByRole("option", { name: "25 per page" }).click();
  await expect(cards(page)).toHaveCount(1);
  await expect(bar).toContainText("All 101 matching");
  await bar.getByRole("button", { name: "Tag", exact: true }).click();
  await page.getByPlaceholder(/shortlist, phone screen/).fill("e2e-reconciled");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alertdialog")).toContainText("Tag 101 candidates?");
});
