import { expect, type Page } from "@playwright/test";

export async function signIn(page: Page, name: string) {
  await page.goto("/sign-in");
  await expect(page.getByText("Development sign-in.")).toBeVisible();
  await page.getByRole("button", { name }).click();
  await expect(page.getByRole("heading", { name: "Cases" })).toBeVisible();
}
