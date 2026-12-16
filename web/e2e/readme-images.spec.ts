// The README's pictures, from the synthetic samples the e2e API ingests. Skipped unless
// README_IMAGES_DIR names where to write them: `README_IMAGES_DIR=/tmp/raw npm run e2e -- readme`.
// Raw 2x captures, reduced to a 256-colour palette for docs/images/ (each well under 400 KB).
//
// Only the capabilities are stubbed (so buttons read as they do on a configured deployment), and
// the describe-in-words reader, which needs a model. Nothing calls a model or the web.
import { expect, test, type Page } from "@playwright/test";

const DIR = process.env.README_IMAGES_DIR;

test.skip(!DIR, "set README_IMAGES_DIR to write the README's images");
test.use({ channel: "chromium", viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
test.setTimeout(120_000);

async function shot(page: Page, name: string) {
  await page.mouse.move(0, 0);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${DIR}/${name}.png` });
}

async function configured(page: Page) {
  await page.route("**/api/backend/capabilities", async (route) => {
    const real = await (await route.fetch()).json();
    const ready = Object.fromEntries(
      Object.keys(real).map((key) => [key, { ready: true, detail: "configured" }]),
    );
    await route.fulfill({ json: { ...real, ...ready } });
  });
}

async function idOf(page: Page, name: string): Promise<string> {
  const found = await (
    await page.request.get(`/api/backend/candidates?q=${encodeURIComponent(name)}&limit=1`)
  ).json();
  return found.items[0].id;
}

test("README images", async ({ page }) => {
  await configured(page);
  // Tags a reviewer might have set, so the cards show them.
  for (const [name, tags] of [
    ["Daniel Okafor", ["shortlist"]],
    ["Chen Wei", ["shortlist", "phone screen"]],
    ["Amina Rahman", ["phone screen"]],
  ] as const) {
    const id = await idOf(page, name);
    await page.request.post(`/api/backend/candidates/${id}/tags`, { data: { tags } });
  }
  const twoPositions = "/?position=senior-software-engineer&position=scientist";

  await page.goto(twoPositions);
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await shot(page, "list");

  await page
    .getByTestId("candidate-card")
    .filter({ hasText: "Daniel Okafor" })
    .getByRole("link", { name: "Daniel Okafor" })
    .click();
  await expect(page.getByTestId("candidate-panel")).toBeVisible();
  await shot(page, "detail");

  await page.goto("/?q=Chen");
  await page.getByRole("link", { name: "Chen Wei" }).click();
  await page.getByRole("tab", { name: "Investigate" }).click();
  await expect(page.getByTestId("dossier")).toBeVisible();
  await shot(page, "investigate");

  await page.route("**/api/backend/interpret", (route) =>
    route.fulfill({
      json: {
        reading:
          "A senior engineer with Python and at least five years, leaving out telecommunications.",
        could_not: ["“good communicator”: no filter says that"],
        conflicts: [],
        filters: {
          q: null,
          university: [],
          country: [],
          include_unranked: true,
          skill: ["Python"],
          years_min: 5,
          exclude_field: ["telecommunications"],
        },
      },
    }),
  );
  await page.goto("/");
  await page.getByTestId("describe-open").click();
  await page
    .getByRole("textbox", { name: "Describe who you are looking for" })
    .fill("a senior Python engineer, five years or more, not from telecom, good communicator");
  await page.getByRole("button", { name: "Read it" }).click();
  await expect(page.getByRole("list", { name: "Filters it would set" })).toBeVisible();
  await shot(page, "describe");

  await page.goto("/?view=table");
  await page.getByTestId("table-columns").click();
  for (const name of ["Institution"]) {
    await page.getByRole("menuitemcheckbox", { name }).click();
  }
  await page.keyboard.press("Escape");
  await expect(page.getByRole("columnheader", { name: "Institution" })).toBeVisible();
  // Focus returns to the Columns button at the far right; start the table from its first column.
  await page.locator("table").evaluate((table) => table.parentElement?.scrollTo({ left: 0 }));
  await page.locator("body").click({ position: { x: 5, y: 880 } });
  await shot(page, "table");

  await page.goto("/library");
  await page.getByRole("button", { name: "Scan" }).click();
  await expect(page.getByTestId("import-row").first()).toBeVisible();
  await page.getByText("What is in the library").click();
  // The note that the scan finished, which would otherwise sit over the statistics.
  await page.waitForTimeout(6000);
  await shot(page, "library");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(twoPositions);
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await shot(page, "phone");
});
