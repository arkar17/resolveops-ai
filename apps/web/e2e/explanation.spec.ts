import { expect, test } from "@playwright/test";

import { signIn } from "./sign-in";

// These need EXPLANATIONS=demo. The text is scripted. It says nothing about an AI model.

test("the experimental explanation is labelled and changes nothing", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await page.goto("/cases/new");
  await page.getByLabel("Order number").fill("NS-1002");
  await page.getByLabel("Customer question").fill("Why is it late?");
  await page.getByRole("button", { name: "Create case" }).click();
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page.getByText("No ticket permitted")).toBeVisible();
  await expect(page.getByText("Experimental demo. The text is a scripted example")).toBeVisible();
  await page.getByRole("button", { name: "Explain the rule" }).click();
  await expect(
    page.getByRole("heading", { name: "May a carrier-delay ticket be created for an order" }),
  ).toBeVisible();
  await expect(page.getByText("No.", { exact: true })).toBeVisible();
  await expect(page.getByText("No ticket permitted")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Propose a ticket" })).toHaveCount(0);
});

test("an admin finds the request ID of an event, and the metrics are not on this site", async ({
  page,
}) => {
  await signIn(page, "Morgan Reyes");
  await page.goto("/audit");
  await expect(page.getByRole("cell", { name: /^req_[0-9a-f]{24}$/ }).first()).toBeVisible();
  expect((await page.request.get("/metrics")).status()).toBe(404);
});
