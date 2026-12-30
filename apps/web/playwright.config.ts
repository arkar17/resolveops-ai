import { defineConfig, devices } from "@playwright/test";

// Each run keeps its own names, results and traces, so a later run cannot replace the evidence
// of a failure. Workers inherit the variable.
process.env.E2E_RUN ??= new Date().toISOString().replace(/[:.]/g, "-");
const evidence = `test-results/${process.env.E2E_RUN}`;

// The tests create cases, so they run against a separate Compose project by default.
export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  outputDir: `${evidence}/traces`,
  reporter: [["list"], ["json", { outputFile: `${evidence}/report.json` }]],
  // For a whole test. Some have many steps and wait for the search index. On a busy computer,
  // 20 seconds was too short although every step worked. Most checks still have only 5 seconds.
  timeout: 90_000,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3100",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
