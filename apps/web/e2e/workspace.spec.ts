import { expect, test } from "@playwright/test";

import { signIn } from "./sign-in";

test("a support agent signs in, creates a case and sees its history", async ({ page }) => {
  await page.goto("/cases");
  await expect(page).toHaveURL(/\/sign-in$/);
  await signIn(page, "Avery Lin");
  // The sample case is the oldest. Other tests add newer cases for the same order.
  await page.getByRole("link", { name: "NS-1002" }).last().click();
  await expect(page.getByText("Has the carrier lost it?")).toBeVisible();
  // A sample case is assigned to a person, but no person created it.
  await expect(page.getByRole("definition").filter({ hasText: "System (sample data)" })).toBeVisible();

  await page.getByRole("link", { name: "Back to cases" }).click();
  await page.getByRole("link", { name: "New case" }).click();
  await page.getByLabel("Order number").fill("wrong");
  const question = `Where is my parcel? <b>${Date.now()}</b>`;
  await page.getByLabel("Customer question").fill(question);
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.locator("form").getByRole("alert")).toContainText("such as NS-1001");

  // An order of another organization looks the same as one that does not exist.
  await page.getByLabel("Order number").fill("HL-2001");
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.locator("form").getByRole("alert")).toContainText("does not exist");

  await page.getByLabel("Order number").fill("NS-1006");
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.getByRole("heading", { name: "Order NS-1006" })).toBeVisible();
  await expect(page.getByText(question)).toBeVisible();
  await expect(page.getByText("Case created")).toBeVisible();
  await expect(page.getByText("Avery Lin, Support Agent")).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/sign-in$/);
  await page.goto("/cases");
  await expect(page).toHaveURL(/\/sign-in$/);
});

test("a lost response does not create a second case", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await page.goto("/cases/new");
  const question = `Lost response ${Date.now()}`;
  await page.getByLabel("Order number").fill("NS-1005");
  await page.getByLabel("Customer question").fill(question);

  // The API creates the case, but the browser never sees the first response.
  const created: string[] = [];
  await page.route("**/api/cases", async (route) => {
    const response = await route.fetch();
    created.push(((await response.json()) as { case_id: string }).case_id);
    if (created.length === 1) await route.abort("connectionreset");
    else await route.fulfill({ response });
  });
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.locator("form").getByRole("alert")).toContainText("Try again");
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.getByText(question)).toBeVisible();
  expect(created).toHaveLength(2);
  expect(created[0]).toBe(created[1]);
});

test("a user from another organization cannot see or open a Northstar case", async ({ page }) => {
  // An order number does not say whose case it is: anyone can type any prefix. So this compares
  // the cases themselves, on the page and in the API.
  type Cases = { items: { case_id: string; org_id: string }[] };
  const list = async () => {
    const response = await page.request.get("/api/cases?limit=100");
    return ((await response.json()) as Cases).items;
  };
  await signIn(page, "Avery Lin");
  const northstar = new Set((await list()).map((item) => item.case_id));
  expect(northstar.has("case_0001")).toBe(true);

  await signIn(page, "Jamie Okoro");
  await expect(page.locator('main a[href^="/cases/case_"]').first()).toBeVisible();
  const own = await list();
  expect(new Set(own.map((item) => item.org_id))).toEqual(new Set(["org_harborlight"]));
  const links = await page.locator('main a[href^="/cases/case_"]').evaluateAll((found) =>
    found.map((link) => link.getAttribute("href")?.replace("/cases/", "") ?? ""),
  );
  expect(links.length).toBeGreaterThan(0);
  expect(links.filter((id) => northstar.has(id))).toEqual([]);

  await page.goto("/cases/case_0001");
  await expect(page.getByRole("heading", { name: "Not found" })).toBeVisible();
  await expect(page.getByText("NS-1001")).toHaveCount(0);
  expect((await page.request.get("/api/cases/case_0001")).status()).toBe(404);
});

test("admins and reviewers see only what their role allows", async ({ page }) => {
  await signIn(page, "Rowan Hale");
  await expect(page.getByRole("link", { name: "New case" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Audit trail" })).toHaveCount(0);
  await page.goto("/audit");
  await expect(page.getByText("Only admins can view the whole audit trail.")).toBeVisible();

  await signIn(page, "Morgan Reyes");
  await expect(page.getByRole("link", { name: "New case" })).toHaveCount(0);
  await page.getByRole("link", { name: "Audit trail" }).click();
  await expect(page.getByRole("cell", { name: "Rowan Hale, Reviewer" }).first()).toBeVisible();
});
