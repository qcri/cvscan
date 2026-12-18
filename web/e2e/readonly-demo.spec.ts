import { expect, test, type Page } from "@playwright/test";

// The read-only demo (CVSCAN_DEMO=1) through its own front door: playwright.demo.config.ts.

const SHOTS = process.env.DEMO_SHOTS;

async function shot(page: Page, name: string, project: string) {
  if (!SHOTS) return;
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: `${SHOTS}/${project}-${name}.png`, fullPage: true });
}

async function idOf(page: Page, name: string): Promise<string> {
  const response = await page.request.get(`/api/backend/candidates?q=${encodeURIComponent(name)}`);
  expect(response.ok()).toBe(true);
  const body = await response.json();
  return body.items[0].id as string;
}

test("the API refuses every change, through the web app's proxy too", async ({ page }) => {
  const id = await idOf(page, "Amina Rahman");
  const writes = [
    page.request.post(`/api/backend/candidates/${id}/tags`, { data: { tags: ["x"] } }),
    page.request.delete(`/api/backend/candidates/${id}`),
    page.request.post(`/api/backend/candidates/${id}/interview`),
    page.request.post(`/api/backend/chats`, { data: { candidate_ids: [id] } }),
    page.request.post(`/api/backend/positions/draft`, { data: { job_description: "x" } }),
    page.request.post(`/api/backend/embeddings`),
    page.request.post(`/api/backend/interpret`, { data: { words: "python" } }),
  ];
  for (const response of await Promise.all(writes)) expect(response.status()).toBe(403);
  const capabilities = await (await page.request.get("/api/backend/capabilities")).json();
  expect(capabilities.demo).toBe(true);
  expect(capabilities.chat.ready).toBe(false);
});

test("the list carries the banner and no upload", async ({ page }, info) => {
  await page.goto("/");
  await expect(page.getByTestId("demo-banner")).toContainText("Demo · sample CVs");
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await shot(page, "list", info.project.name);
  await page.goto("/library");
  await expect(page.getByTestId("demo-note")).toBeVisible();
  await expect(page.locator('input[type="file"]')).toHaveCount(0);
  await shot(page, "library", info.project.name);
});

test("a candidate reads in full, with no way to change them", async ({ page }, info) => {
  const id = await idOf(page, "Amina Rahman");
  await page.goto(`/candidates/${id}`);
  await expect(page.getByTestId("candidate-view")).toBeVisible();
  await expect(page.getByRole("button", { name: "More actions" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Remove the tag/ })).toHaveCount(0);
  await shot(page, "candidate", info.project.name);
  await page.getByRole("tab", { name: "Investigate" }).click();
  await expect(page.getByTestId("interview")).toBeVisible();
  await expect(page.getByRole("button", { name: /virtual interview|Interview again/ })).toHaveCount(
    0,
  );
  await expect(page.getByTestId("demo-note").first()).toBeVisible();
  await shot(page, "interview", info.project.name);
});

test("a prepared conversation reads, and asks nothing new", async ({ page }, info) => {
  const chats = await (await page.request.get("/api/backend/chats")).json();
  const group = chats.find((one: { candidate_ids: string[] }) => one.candidate_ids.length > 1);
  await page.goto(`/conversations?c=${encodeURIComponent(group.id)}`);
  await expect(page.getByTestId("transcript")).toContainText("Daniel");
  await expect(page.getByRole("textbox", { name: "Your question" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Rename" })).toHaveCount(0);
  await expect(page.getByTestId("demo-note")).toBeVisible();
  await shot(page, "conversation", info.project.name);
});

test("a saved position shortlists, and cannot be saved over", async ({ page }, info) => {
  await page.goto("/?saved_position=staff-platform-engineer");
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await shot(page, "position", info.project.name);
  await page.goto("/?similar=" + (await idOf(page, "Daniel Okafor")));
  await expect(page.getByTestId("similar-list")).toBeVisible();
  await expect(page.getByTestId("similar-list")).not.toContainText("not embedded");
  await shot(page, "similar", info.project.name);
});

test("drafting a position says why it is off", async ({ page }, info) => {
  await page.goto("/");
  if (info.project.name === "mobile") {
    // On a phone the button lives in the position picker.
    await page.getByTestId("position-picker").click();
    await page.getByTestId("draft-open-picker").click();
  } else {
    await page.getByRole("button", { name: "Draft from a job ad" }).click();
  }
  const editor = page.getByTestId("position-editor");
  await expect(editor.getByTestId("demo-note")).toBeVisible();
  await expect(editor.getByRole("button", { name: "Draft the position" })).toBeDisabled();
  await shot(page, "draft-note", info.project.name);
});
