import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./sign-in";

async function search(page: Page, words: string, method = "Full-text keyword") {
  await page.goto("/knowledge");
  await page.getByLabel("Search method").selectOption(method);
  await page.getByLabel("Search policies").fill(words);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByRole("heading", { name: "Search results" })).toBeVisible();
}

test("an admin uploads a policy and an agent opens the exact passage", async ({ page }) => {
  const word = `quokka${Date.now()}`;
  const policyId = `E2E-${Date.now()}`;
  const passage = `The ${word} rule 🚚 <img src=x onerror="alert(1)"> applies.`;
  const file = {
    name: "policy.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(
      `# Guide\n\n## First\n\nIntro 🚚.\n\n${"Filler line.\n\n".repeat(80)}## Second\n\n${passage}\n\n<script>alert(2)</script>\n`,
    ),
  };
  let dialogs = 0;
  page.on("dialog", (dialog) => {
    dialogs += 1;
    void dialog.dismiss();
  });

  await signIn(page, "Morgan Reyes");
  await page.getByRole("link", { name: "Knowledge" }).click();
  await page.getByRole("link", { name: "Upload document" }).click();
  await page.getByLabel("File").setInputFiles(file);
  await page.getByLabel("Policy ID").fill(policyId);
  await page.getByLabel("Title").fill("Browser test guide");
  await page.getByLabel("First day in force").fill("2026-01-01");
  await page.getByLabel("Who can read it").selectOption("all_staff");
  await page.getByRole("button", { name: "Upload as draft" }).click();
  await expect(page.getByText("Draft", { exact: true })).toBeVisible();

  await search(page, word);
  await expect(page.getByText("No policy passage contains enough of these words.")).toBeVisible();

  await page.goto(`/knowledge/${policyId}/versions/1`);
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("In force", { exact: true })).toBeVisible();

  await signIn(page, "Avery Lin");
  await search(page, word);
  await expect(page.locator("mark")).toHaveText(word);
  await page.getByRole("link", { name: "Second" }).click();
  const highlighted = page.getByRole("region", { name: "Passage 2" });
  await expect(highlighted).toBeInViewport();
  await expect(highlighted).toHaveText(`${passage}\n\n<script>alert(2)</script>`);
  await expect(highlighted).toHaveClass(/passage-selected/);
  await expect(page.locator("main img, main script")).toHaveCount(0);
  expect(dialogs).toBe(0);
  await expect(page.getByRole("button", { name: "Withdraw" })).toHaveCount(0);

  await signIn(page, "Jamie Okoro");
  await search(page, word);
  await expect(page.getByText("No policy passage contains enough of these words.")).toBeVisible();
  await page.goto(`/knowledge/${policyId}/versions/1?passage=2`);
  await expect(page.getByRole("heading", { name: "Not found" })).toBeVisible();
});

test("search follows the chosen date, and restricted policies stay hidden", async ({ page }) => {
  await signIn(page, "Avery Lin");
  await search(page, "delay threshold business days");
  await expect(page.getByText("POL-DELAY@3#3")).toBeVisible();
  await page.getByLabel("In force on (optional)").fill("2026-02-28");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByText("POL-DELAY@1#3")).toBeVisible();
  await expect(page.getByText("POL-DELAY@3#3")).toHaveCount(0);

  await page.goto("/knowledge");
  await expect(page.getByText("POL-DELAY")).toBeVisible();
  await expect(page.getByText("POL-REVIEW")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Upload document" })).toHaveCount(0);
  await signIn(page, "Rowan Hale");
  await page.goto("/knowledge");
  await expect(page.getByText("POL-REVIEW")).toBeVisible();
});

test("a paraphrase finds the exact passage once the index is up to date", async ({ page }) => {
  const policyId = `E2E-S${Date.now()}`;
  const rule = "Shoppers may return a broken lamp within 14 days.";
  await signIn(page, "Morgan Reyes");
  await page.goto("/knowledge/upload");
  await page.getByLabel("File").setInputFiles({
    name: "policy.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(`# Guide\n\n## Unrelated\n\nThe office is blue.\n\n## Damaged goods\n\n${rule}\n`),
  });
  await page.getByLabel("Policy ID").fill(policyId);
  await page.getByLabel("Title").fill("Damaged goods policy");
  await page.getByLabel("First day in force").fill("2026-01-01");
  await page.getByLabel("Who can read it").selectOption("reviewers");
  await page.getByRole("button", { name: "Upload as draft" }).click();
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("In force", { exact: true })).toBeVisible();

  const question = "how long do I have to send back a smashed light";
  const link = page.locator(`a[href*="${policyId}/versions/1?passage=2"]`);
  await expect(async () => {
    await search(page, question, "Hybrid");
    await expect(link).toBeVisible({ timeout: 500 });
  }).toPass();
  await expect(page.getByText("even when no policy answers the question")).toBeVisible();
  await expect(page.getByText(/%|score|confidence/i)).toHaveCount(0);
  await link.click();
  await expect(page.locator(".passage-selected")).toHaveText(rule);

  await search(page, question);
  await expect(link).toHaveCount(0);
  await signIn(page, "Avery Lin");
  for (const method of ["Hybrid", "Semantic", "BM25 keyword"]) {
    await expect(async () => {
      await search(page, question, method);
      await expect(page.getByText(`${method} search was used.`)).toBeVisible({ timeout: 500 });
    }).toPass();
    await expect(link).toHaveCount(0);
  }
});
