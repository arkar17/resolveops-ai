import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./sign-in";

async function openCase(page: Page, order: string) {
  await page.goto("/cases/new");
  await page.getByLabel("Order number").fill(order);
  await page.getByLabel("Customer question").fill("Where is my order?");
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.getByRole("heading", { name: `Order ${order}` })).toBeVisible();
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page.getByRole("heading", { name: "Findings" })).toBeVisible();
}

// Only this test uses NS-1007, because an open ticket changes what other cases of the order show.
test("a ticket closes, then its case, and a new ticket is possible", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await openCase(page, "NS-1007");
  const caseUrl = page.url();
  await expect(page.getByText("Ticket permitted", { exact: true })).toBeVisible();
  await expect(page.getByText("Payment holds this order.")).toBeVisible();
  await expect(page.getByText("It also allows one while a payment holds the order.")).toBeVisible();
  await page.getByRole("button", { name: "Propose ticket" }).click();
  await expect(page.getByText("A ticket proposal is waiting for a decision.")).toBeVisible();
  await page.getByRole("link", { name: "Open proposal" }).click();
  await expect(page.getByText("You proposed this ticket")).toBeVisible();
  const proposalUrl = page.url();

  await signIn(page, "Rowan Hale");
  await page.goto(proposalUrl);
  await page.getByRole("button", { name: "Approve and create ticket" }).click();
  await expect(page.getByText(/^tkt_/)).toBeVisible();
  // A reviewer sees the ticket, and cannot close anything or write a reply.
  await page.goto(caseUrl);
  await expect(page.getByRole("heading", { name: "Tickets" })).toBeVisible();
  for (const name of ["Close ticket", "Close case", "Write reply draft"]) {
    await expect(page.getByRole("button", { name })).toHaveCount(0);
  }

  await signIn(page, "Avery Lin");
  await page.goto(caseUrl);
  await expect(page.getByText("Close the open ticket first.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Close case" })).toHaveCount(0);
  await page.getByLabel("Outcome").selectOption("Resolved");
  await page.getByLabel("Reason for closing the ticket").fill("The carrier found the parcel.");
  await page.getByRole("button", { name: "Close ticket" }).click();
  await expect(page.getByText("The carrier found the parcel.")).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: "Ticket closed" })).toBeVisible();

  // The same case can lead to a new ticket, but only after a new investigation.
  await expect(page.getByRole("button", { name: "Propose ticket" })).toHaveCount(0);
  await page.getByRole("button", { name: "Investigate again" }).click();
  await expect(page.getByText("An earlier record conflict ticket for this order")).toBeVisible();
  await expect(page.getByRole("button", { name: "Propose ticket" })).toBeVisible();

  await page.getByLabel("Reason for closing the case").fill("The customer has the parcel.");
  await page.getByRole("button", { name: "Close case" }).click();
  await expect(page.getByText("The customer has the parcel.")).toBeVisible();
  for (const name of ["Investigate again", "Propose ticket", "Close case", "Write reply draft"]) {
    await expect(page.getByRole("button", { name })).toHaveCount(0);
  }
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();

  // Reopening keeps the history, leaves the ticket closed and asks for a new investigation.
  await page.getByLabel("Reason for reopening the case").fill("The customer wrote again.");
  await page.getByRole("button", { name: "Reopen case" }).click();
  await expect(page.getByRole("heading", { name: "Earlier closures" })).toBeVisible();
  await expect(page.getByText("The customer wrote again.")).toBeVisible();
  await expect(page.getByText("The customer has the parcel.")).toBeVisible();
  await expect(page.getByText("from before the case was reopened")).toBeVisible();
  await expect(page.getByRole("button", { name: "Close ticket" })).toHaveCount(0);
  for (const name of ["Propose ticket", "Write reply draft", "Reopen case"]) {
    await expect(page.getByRole("button", { name })).toHaveCount(0);
  }
  await page.getByRole("button", { name: "Investigate again" }).click();
  await expect(page.getByRole("button", { name: "Propose ticket" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Write reply draft" })).toBeVisible();
});

test("a reply draft can be edited and copied, and is not saved", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signIn(page, "Avery Lin");
  await openCase(page, "NS-1003");
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET") writes.push(request.url());
  });
  await page.getByRole("button", { name: "Write reply draft" }).click();
  const field = page.getByLabel("Reply to the customer", { exact: true });
  await expect(field).toHaveValue(/do not agree with each other/);
  await expect(field).not.toHaveValue(/ticket|POL-|was delivered|lost/);
  await field.fill("My own words.");
  await page.getByRole("button", { name: "Copy text" }).click();
  await expect(page.getByText("Copied.")).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("My own words.");
  expect(writes).toEqual([]);
  await page.reload();
  await expect(page.getByRole("button", { name: "Write reply draft" })).toBeVisible();
  await expect(page.getByText("My own words.")).toHaveCount(0);
});

test("a policy that decides about tickets needs its rule values", async ({ page }) => {
  await signIn(page, "Morgan Reyes");
  await page.goto("/knowledge/upload");
  // It starts far in the future, so that it cannot change the other tests.
  await page.getByLabel("Policy ID").fill("POL-HOLD");
  await page.getByLabel("Title").fill("Payment Hold and Fulfilment Policy");
  await page.getByLabel("First day in force").fill("2099-01-01");
  await page.getByLabel("Who can read it").selectOption("all_staff");
  await page.getByLabel("File").setInputFiles({
    name: "hold.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(`# Hold\n\n## Release\nAfter payment ${Date.now()}.\n\n## Tickets\nNone.`),
  });
  await page.getByRole("button", { name: "Upload as draft" }).click();
  await expect(page.getByRole("heading", { name: "Rule values" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Publish", exact: true })).toHaveCount(0);
  await page.getByLabel("Carrier-delay tickets are forbidden during a hold").check();
  await page.getByLabel("Release after payment").selectOption("Release");
  // The browser asks for the second section before it sends anything.
  await page.getByRole("button", { name: "Confirm values and publish" }).click();
  await expect(page.getByText("Scheduled")).toHaveCount(0);
  await page.getByLabel("Tickets during a hold").selectOption("Tickets");
  await page.getByRole("button", { name: "Confirm values and publish" }).click();
  await expect(page.getByText("Scheduled")).toBeVisible();
  await expect(page.getByText("Forbidden during a payment hold: carrier delay")).toBeVisible();
});
