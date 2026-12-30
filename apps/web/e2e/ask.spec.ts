import { join } from "node:path";

import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./sign-in";

// These need GENERATION_PROVIDER=demo. The answers are scripted, so they show that the
// application handles each result. They say nothing about the quality of an AI model.

// Other tests publish policies at the same time. The application then asks the user to try
// again, so this does that, but only for these two messages.
async function ask(page: Page, question: string) {
  const answered = page.getByRole("heading", { name: question });
  const updating = page.getByText("The search index is being updated.");
  for (let attempt = 0; attempt < 20; attempt++) {
    await page.goto("/ask");
    await expect(page.getByText("Demo mode. Answers are scripted examples")).toBeVisible();
    await page.getByLabel("Policy question").fill(question);
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    // The page says that this can take up to 30 seconds.
    await expect(answered.or(updating)).toBeVisible({ timeout: 30_000 });
    if (await answered.isVisible()) {
      await expect(page.getByText("Demo result. It is a scripted example")).toBeVisible();
      if (!(await page.getByText("Policies changed", { exact: true }).isVisible())) return;
    }
    await page.waitForTimeout(1_000);
  }
  throw new Error("The index did not become ready.");
}

test("a citation opens the exact policy passage", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await ask(page, "When can I open a delay investigation?");
  const result = page.getByRole("region", { name: "Result" });
  await expect(result.getByText("Answered", { exact: true })).toBeVisible();
  await expect(page.locator("main")).not.toContainText(/confidence|\d%/i);
  const quote = await result.getByRole("blockquote").first().innerText();
  await result.getByRole("link", { name: /Delay threshold/ }).click();
  const passage = page.locator(".passage-selected");
  await expect(passage).toBeInViewport();
  await expect(passage).toContainText(quote);
});

test("the Ask page is reached from the menu, and pages fit a phone", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await ask(page, "When can I open a delay investigation?"); // So that the list has a table.
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Ask a policy question" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of ["/ask", "/cases", "/knowledge"]) {
    await page.goto(path);
    await expect(page.getByRole("table")).toBeVisible();
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(extra, `${path} must not scroll sideways on a phone`).toBeLessThanOrEqual(0);
  }
});

test("missing evidence, rejected answers and failures look different", async ({ page }) => {
  await signIn(page, "Avery Lin");
  const result = page.getByRole("region", { name: "Result" });

  await ask(page, "office parking permit");
  await expect(result.getByText("Not answered by the policies")).toBeVisible();
  await expect(result.getByRole("blockquote")).toHaveCount(0);
  await page.getByText(/^Policy passages that were found/).click();
  await expect(page.getByText("some may not be relevant")).toBeVisible();

  await ask(page, "Is order NS-1001 ready for a delay investigation?");
  await expect(result.getByText("Partly answered")).toBeVisible();
  await expect(page.getByText(/^Business record: The order, payment and delivery/)).toBeVisible();

  await ask(page, "Demo: invented citation");
  await expect(result.getByText("Answer rejected")).toBeVisible();
  await expect(result.getByText("It cited a passage that was not supplied.")).toBeVisible();
  await expect(page.getByText("Every order may be refunded.")).toHaveCount(0);

  await ask(page, "Demo: model unavailable");
  await expect(result.getByText("Could not be answered")).toBeVisible();
  await expect(result.getByText("This does not mean that the policies have no answer.")).toBeVisible();
});

test("conflicting policies show both sides, and later changes are marked", async ({ page }) => {
  const corpus = join(__dirname, "../../../evaluations/answers/corpus");
  const question = "How long do customers have to report a damaged lamp?";
  const ids: string[] = [];
  const result = page.getByRole("region", { name: "Result" });
  await signIn(page, "Morgan Reyes");
  for (const name of ["care", "returns"]) {
    const policyId = `E2E-LAMP-${name.toUpperCase()}-${Date.now()}`;
    ids.push(policyId);
    await page.goto("/knowledge/upload");
    await page.getByLabel("File").setInputFiles(join(corpus, `damaged-lamps-${name}.md`));
    await page.getByLabel("Policy ID").fill(policyId);
    await page.getByLabel("Title").fill(`Lamp ${name}`);
    await page.getByLabel("First day in force").fill("2026-01-01");
    await page.getByLabel("Who can read it").selectOption("reviewers");
    await page.getByRole("button", { name: "Upload as draft" }).click();
    await page.getByRole("button", { name: "Publish" }).click();
    await expect(page.getByText("In force", { exact: true })).toBeVisible();
  }

  await ask(page, question);
  await expect(result.getByText("Policies conflict")).toBeVisible();
  await expect(result.getByRole("blockquote").filter({ hasText: "within 7 days" })).toHaveCount(1);
  await expect(result.getByRole("blockquote").filter({ hasText: "within 14 days" })).toHaveCount(1);
  const answer = page.url();

  page.on("dialog", (dialog) => void dialog.accept());
  for (const policyId of ids) {
    await page.goto(`/knowledge/${policyId}/versions/1`);
    await page.getByRole("button", { name: "Withdraw" }).click();
    await expect(page.locator(".badge-withdrawn")).toBeVisible();
  }
  await page.goto(answer);
  await expect(page.getByText("A policy used for this answer has changed since then.")).toBeVisible();

  // Saved answers are private.
  await signIn(page, "Avery Lin");
  await page.goto(answer);
  await expect(page.getByRole("heading", { name: "Not found" })).toBeVisible();
});

test("a question that arrives twice has one answer", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await page.goto("/ask");
  const question = `Sent twice ${Date.now()}`;
  await page.getByLabel("Policy question").fill(question);

  // Both requests have the same key. The page gets a refusal if there was one, and must wait
  // for the first request instead of showing an error.
  const statuses: number[] = [];
  await page.route("**/api/answers", async (route) => {
    const replies = await Promise.all([route.fetch(), route.fetch()]);
    statuses.push(...replies.map((reply) => reply.status()));
    const refused = replies.find((reply) => reply.status() === 409);
    await route.fulfill({ response: refused ?? replies[0] });
  });
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: question })).toBeVisible({ timeout: 30_000 });
  expect(statuses).toContain(201);
  expect(statuses.every((status) => status === 201 || status === 409)).toBe(true);

  await page.goto("/ask");
  await expect(page.getByRole("link", { name: question })).toHaveCount(1);
});
