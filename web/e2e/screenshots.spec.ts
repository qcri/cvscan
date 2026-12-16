// Screenshots for design review, at a desktop and a phone width. Skipped unless SCREENSHOTS_DIR
// names where to put them: `SCREENSHOTS_DIR=/tmp/shots npm run e2e -- screenshots`.
import { expect, test, type Page } from "@playwright/test";
import { DOWN_URL } from "../playwright.config";

const DIR = process.env.SCREENSHOTS_DIR;
const SIZES = [
  { name: "desktop", width: 1440, height: 1000 },
  { name: "phone", width: 390, height: 844 },
] as const;

test.skip(!DIR, "set SCREENSHOTS_DIR to take screenshots");
// Full Chromium rather than the headless shell, which cannot draw a PDF.
test.use({ channel: "chromium" });
test.setTimeout(180_000);

async function shot(page: Page, name: string, full = false) {
  await page.waitForTimeout(400); // let transitions settle
  await page.screenshot({ path: `${DIR}/${name}.png`, fullPage: full });
}

/** A model that can read a sentence, which the test API (sidecar-only) does not have. */
async function withAReader(page: Page) {
  await page.route("**/api/backend/capabilities", async (route) => {
    const real = await (await route.fetch()).json();
    await route.fulfill({
      json: { ...real, extraction: { ready: true, detail: "mocked for the screenshot" } },
    });
  });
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
}

for (const size of SIZES) {
  const phone = size.name === "phone";
  const at = (n: string, what: string) => `${size.name}-${n}-${what}`;

  test.describe(size.name, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("screens", async ({ page, browser }) => {
      const signedOut = await browser.newContext({
        storageState: undefined,
        viewport: { width: size.width, height: size.height },
      });
      const signin = await signedOut.newPage();
      await signin.goto("/");
      await expect(signin.getByLabel("Password")).toBeVisible();
      await shot(signin, at("01", "signin"));
      await signedOut.close();

      // The list.
      await page.goto("/");
      await expect(page.getByTestId("candidate-card").first()).toBeVisible();
      await shot(page, at("02", "candidates"));
      await shot(page, at("02b", "candidates-full"), true);

      await page.goto("/?position=senior-software-engineer");
      await expect(page.getByTestId("result-count")).toContainText("of");
      await shot(page, at("03", "position-selected"));

      await page.goto("/?position=senior-software-engineer&position=scientist&positions_match=any");
      await expect(page.getByTestId("result-count")).toContainText("of");
      await shot(page, at("03b", "two-positions"));

      await page.goto("/");
      await page.getByTestId("filters-open").click();
      await expect(page.getByTestId("filters-dialog")).toBeVisible();
      await shot(page, at("04", "filters-dialog"));
      await page
        .getByTestId("filters-dialog")
        .getByRole("spinbutton", { name: "Net years from" })
        .fill("5");
      await page.getByTestId("filters-apply").click();
      await expect(page).toHaveURL(/years_min=5/);
      await shot(page, at("05", "filters-applied-chips"));

      await withAReader(page);
      await page.goto("/");
      if (phone) {
        await page.getByRole("button", { name: "Describe who you are looking for" }).click();
      } else {
        await page.getByTestId("describe-open").click();
      }
      await page
        .getByRole("textbox", { name: "Describe who you are looking for" })
        .fill("a senior Python engineer, five years or more, not from telecom, good communicator");
      await page.getByRole("button", { name: "Read it" }).click();
      await expect(page.getByRole("list", { name: "Filters it would set" })).toBeVisible();
      await shot(page, at("06", "describe-read-as"));
      await page.unrouteAll({ behavior: "ignoreErrors" });

      await page.goto("/");
      await page.getByRole("checkbox", { name: "Select Chen Wei" }).click();
      await page.getByRole("checkbox", { name: "Select Amina Rahman" }).click();
      await expect(page.getByTestId("selection-bar")).toBeVisible();
      await shot(page, at("07", "selection-bar"));

      if (!phone) {
        await page.goto("/?view=table");
        await page.getByTestId("table-columns").click();
        await page.getByRole("menuitemcheckbox", { name: "Institution" }).click();
        await page.getByRole("menuitemcheckbox", { name: "h-index" }).click();
        await page.keyboard.press("Escape");
        await expect(page.getByRole("columnheader", { name: "Institution" })).toBeVisible();
        await shot(page, at("08", "table-more-columns"));
      }

      // A candidate.
      await page.goto("/?q=Chen");
      await page.getByRole("link", { name: "Chen Wei" }).click();
      await expect(page.getByRole("heading", { name: "Chen Wei" })).toBeVisible();
      await shot(page, at("09", "detail-overview"));
      await page.getByRole("tab", { name: "Scores" }).click();
      await shot(page, at("10", "detail-scores"));
      await page.getByRole("tab", { name: "Documents" }).click();
      await page.waitForTimeout(800);
      await shot(page, at("11", "detail-documents"));
      await page.getByRole("tab", { name: "Investigate" }).click();
      await expect(page.getByTestId("dossier")).toBeVisible();
      await shot(page, at("12", "investigate-research"));
      await page.getByTestId("interview").scrollIntoViewIfNeeded();
      await shot(page, at("13", "investigate-interview"));
      await page.getByText("Conversations about them").scrollIntoViewIfNeeded();
      await shot(page, at("14", "investigate-conversations"));

      const { items } = await (await page.request.get("/api/backend/candidates?limit=1")).json();
      await page.goto(`/candidates/${items[0].id}`);
      await expect(page.getByTestId("candidate-view")).toBeVisible();
      await shot(page, at("15", "candidate-full-page"));
      await page.getByRole("button", { name: "More actions" }).click();
      await shot(page, at("15b", "candidate-overflow"));
      await page.keyboard.press("Escape");

      await page.goto(`/?similar=${items[0].id}`);
      await expect(page.getByTestId("similar-list")).toBeVisible();
      await page.waitForTimeout(800);
      await shot(page, at("16", "similar"));

      // Library.
      await page.goto("/library");
      await expect(page.getByRole("heading", { name: /Library/ }).first()).toBeVisible();
      await shot(page, at("17", "library"));
      if (!phone) {
        await page.getByRole("button", { name: "Scan" }).click();
        await expect(page.getByTestId("import-row").first()).toBeVisible();
        await shot(page, at("18", "library-scan-report"));
      }
      await page.getByText("What is in the library").click();
      await shot(page, at("18b", "library-stats"), true);

      // Conversations.
      await page.goto("/conversations?new=1");
      await expect(page.getByTestId("chat-groups")).toBeVisible();
      await shot(page, at("19", "conversations-start"));
      await page
        .getByTestId("chat-groups")
        .getByRole("button", { name: /^Everyone/ })
        .click();
      await expect(page.getByTestId("chat-scope")).toBeVisible();
      await shot(page, at("20", "conversation-new-group"));
      await page.request.post("/api/backend/chats", {
        data: {
          candidate_ids: items.map((one: { id: string }) => one.id),
          title: "Who has shipped retrieval?",
        },
      });
      await page.goto("/conversations");
      await shot(page, at("21", "conversations-list"));
      const first = page.getByTestId("chat-list").getByRole("link").first();
      if (await first.count()) {
        await first.click();
        await page.waitForTimeout(600);
        await shot(page, at("22", "conversation-thread"));
      }

      // States.
      await page.goto("/?q=zzzz-no-such-word");
      await expect(page.getByText("No candidates match")).toBeVisible();
      await shot(page, at("23", "no-matches"));

      await page.route("**/api/backend/facets*", async (route) => {
        const real = await (await route.fetch()).json();
        await route.fulfill({ json: { ...real, total: 0 } });
      });
      await page.route("**/api/backend/candidates?*", (route) =>
        route.fulfill({ json: { total: 0, items: [], tags: {} } }),
      );
      await page.goto("/");
      await page.waitForTimeout(800);
      await shot(page, at("24", "empty-store"));
      await page.unrouteAll({ behavior: "ignoreErrors" });

      await page.route("**/api/backend/candidates?*", () => new Promise(() => {}));
      await page.goto("/?q=loading");
      await expect(page.getByLabel("Loading candidates")).toBeVisible();
      await shot(page, at("25", "loading"));
      await page.unrouteAll({ behavior: "ignoreErrors" });

      const down = await browser.newContext({
        storageState: undefined,
        viewport: { width: size.width, height: size.height },
      });
      const error = await down.newPage();
      await error.goto(DOWN_URL);
      await expect(error.getByText("The cvscan API is not answering")).toBeVisible();
      await shot(error, at("26", "api-down"));
      await down.close();
    });
  });
}
