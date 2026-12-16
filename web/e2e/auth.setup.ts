import { expect, test as setup } from "@playwright/test";
import { PASSWORD } from "../playwright.config";

setup("signs in with the shared password", async ({ page }) => {
  await page.goto("/?q=python");
  // Every page is behind the sign-in, and it remembers where you were going.
  await expect(page).toHaveURL(/\/signin\?next=/);

  await page.getByLabel("Password").fill("not-it");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /\S/ })).toHaveText(
    "That password is not right.",
  );

  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/\?q=python$/);
  await expect(page.getByTestId("candidate-card").first()).toBeVisible();
  await page.context().storageState({ path: "e2e/.auth/session.json" });
});
