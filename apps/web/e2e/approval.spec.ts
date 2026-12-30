import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./sign-in";

async function openNewCase(page: Page, order: string) {
  await page.goto("/cases/new");
  await page.getByLabel("Order number").fill(order);
  await page.getByLabel("Customer question").fill("Where is my order?");
  await page.getByRole("button", { name: "Create case" }).click();
  await expect(page.getByRole("heading", { name: `Order ${order}` })).toBeVisible();
}

async function investigate(page: Page) {
  await page.getByRole("button", { name: "Run investigation" }).click();
  await expect(page.getByRole("heading", { name: "Findings" })).toBeVisible();
}

test("a ticket needs an agent, a different reviewer and one approval", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await openNewCase(page, "NS-1001");
  const caseUrl = page.url();
  await investigate(page);
  await expect(page.getByText("Ticket permitted")).toBeVisible();
  await expect(page.getByText("No delivery event explains why")).toBeVisible();
  await page.getByRole("link", { name: "POL-DELAY@3#3" }).first().click();
  await expect(page.getByText("A cancelled order is not eligible for any")).toBeInViewport();

  const summary = `No movement since 4 March. <b>${Date.now()}</b>`;
  await page.getByLabel("Ticket summary").fill(summary);
  await page.getByRole("button", { name: "Propose ticket" }).click();
  await expect(page.getByText("Waiting for a reviewer")).toBeVisible();
  await page.getByRole("link", { name: "Open proposal" }).click();
  await expect(page.getByText("You proposed this ticket")).toBeVisible();
  const proposalUrl = page.url();

  // An admin sees the proposal, and cannot decide.
  await signIn(page, "Morgan Reyes");
  await page.goto(proposalUrl);
  await expect(page.getByText(summary)).toBeVisible();
  await expect(page.getByText("Only a person with the Reviewer role can decide.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and create ticket" })).toHaveCount(0);

  await signIn(page, "Jamie Okoro");
  await page.goto(proposalUrl);
  await expect(page.getByRole("heading", { name: "Not found" })).toBeVisible();

  await signIn(page, "Rowan Hale");
  await page.getByRole("link", { name: "Approvals" }).click();
  await expect(page.getByRole("link", { name: "NS-1001" }).first()).toBeVisible();
  await page.goto(proposalUrl);
  await page.getByRole("button", { name: "Approve and create ticket" }).click();
  await expect(page.getByText(/^tkt_/)).toBeVisible();

  await signIn(page, "Avery Lin");
  await page.goto(caseUrl);
  await expect(page.getByText("Proposal approved")).toBeVisible();
  await expect(page.getByRole("button", { name: "Propose ticket" })).toHaveCount(0);
  // A second case for the same order cannot lead to a second ticket.
  await openNewCase(page, "NS-1001");
  await investigate(page);
  await expect(page.getByText("A ticket of this type is already open for this order.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Propose ticket" })).toHaveCount(0);
});

test("a reviewer rejects with a reason, and the agent sees it", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await openNewCase(page, "NS-1003");
  await investigate(page);
  await expect(page.getByText("Do not say that the parcel was delivered or lost.")).toBeVisible();
  await page.getByRole("button", { name: "Propose ticket" }).click();
  await page.getByRole("link", { name: "Open proposal" }).click();
  await expect(page.getByText("You proposed this ticket")).toBeVisible();
  const proposalUrl = page.url();

  await signIn(page, "Rowan Hale");
  await page.goto(proposalUrl);
  await page.getByLabel("Reason for a rejection").fill("Name the facility.");
  await page.getByRole("button", { name: "Reject" }).click();
  await expect(page.getByText("Name the facility.", { exact: true })).toBeVisible();
  await expect(page.getByText("Rejected", { exact: true })).toBeVisible();
});

for (const [order, badge, text] of [
  ["NS-1002", "No ticket permitted", "the policy forbids this ticket during a hold"],
  ["NS-1004", "No ticket permitted", "The order is cancelled"],
  ["NS-1005", "Cannot be decided", "no delivery event supports it"],
  ["NS-1006", "No ticket permitted", "A shipping label or a facility scan is not enough"],
] as const) {
  test(`order ${order} permits no ticket`, async ({ page }) => {
    await signIn(page, "Avery Lin");
    await openNewCase(page, order);
    await investigate(page);
    await expect(page.getByText(badge, { exact: true })).toBeVisible();
    await expect(page.getByText(text)).toBeVisible();
    await expect(page.getByRole("button", { name: "Propose ticket" })).toHaveCount(0);
  });
}
