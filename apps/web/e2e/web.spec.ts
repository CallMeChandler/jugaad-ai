import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("landing is honest about what the product will not do", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("shows its work");
  await expect(
    page.getByText("Hide from screen sharing, recording or proctoring software"),
  ).toBeVisible();
  await expect(page.getByText(/undetectable/i)).toHaveCount(1); // only in the sentence rejecting it
});

test("plans show limits and no prices", async ({ page }) => {
  await page.goto("/pricing");
  await expect(page.getByText("Not priced yet")).toHaveCount(3);
  await expect(page.locator("main")).not.toContainText(/[$₹€£]\s?\d/);
});

test("security headers deny camera, microphone and screen capture", async ({ request }) => {
  const res = await request.get("/");
  const pp = res.headers()["permissions-policy"] ?? "";
  expect(pp).toContain("microphone=()");
  expect(pp).toContain("display-capture=()");
  expect(res.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
});

test("mock sign-in → dashboard → knowledge upload and delete", async ({ page }) => {
  await page.goto("/sign-in");
  await expect(page.getByText("Local development sign-in")).toBeVisible();
  await page.getByRole("link", { name: "Continue to dashboard" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByText(/MOCK MODE/)).toBeVisible();
  await expect(page.getByText("min left")).toBeVisible();

  await page.getByRole("link", { name: "Knowledge" }).click();
  await expect(page.getByText("SYNTHETIC").first()).toBeVisible();
  const name = `e2e-notes-${Date.now()}.md`;
  await page.getByLabel(/^File/).setInputFiles({
    name,
    mimeType: "text/markdown",
    buffer: Buffer.from("# Notes\n\n## Project\nBuilt a rate limiter handling 2k rps.\n"),
  });
  await page.getByLabel("Type").selectOption("notes");
  await page.getByRole("button", { name: "Upload" }).click();
  const row = page.getByRole("listitem").filter({ hasText: name });
  await expect(row).toContainText("ready");
  await row.getByRole("button", { name: "Delete" }).click();
  await row.getByRole("button", { name: "Confirm delete" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: name })).toHaveCount(0);
});

test("public pages and the dashboard pass WCAG 2.1 AA axe checks", async ({ page }) => {
  const failures: Record<string, string[]> = {};
  for (const path of [
    "/",
    "/pricing",
    "/privacy",
    "/terms",
    "/support",
    "/sign-in",
    "/app",
    "/app/knowledge",
  ]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    const v = results.violations.map(
      (x) => `${x.id}: ${x.nodes.map((n) => n.target.join(" ")).join(", ")}`,
    );
    if (v.length) failures[path] = v;
  }
  expect(failures).toEqual({});
});

test("mock billing: checkout is simulated, plan changes only after the webhook, portal cancels", async ({
  page,
}) => {
  await page.goto("/app/billing");
  await expect(page.getByRole("heading", { name: "Plan & usage" })).toBeVisible();
  await expect(page.getByText(/Mock billing: simulated checkout/)).toBeVisible();
  await expect(page.getByRole("meter", { name: "AI answers" })).toBeVisible();
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await page.getByRole("button", { name: /Upgrade to pro/i }).click();
  await expect(page.getByText("No payment is taken")).toBeVisible();
  await page.getByRole("button", { name: "Simulate successful payment" }).click();
  await expect(page.getByText(/never assumes success/)).toBeVisible();
  await expect(page.getByRole("heading", { name: /Current plan: pro/i })).toBeVisible();
  await page.getByRole("button", { name: "Manage subscription" }).click();
  await page.getByRole("button", { name: "Cancel this subscription" }).click();
  await expect(page.getByRole("heading", { name: /Current plan: free/i })).toBeVisible();
});

test("mock GitHub: device code, import a synthetic repo, disconnect", async ({ page }) => {
  await page.goto("/app/integrations");
  await expect(page.getByRole("heading", { name: "GitHub (read-only)" })).toBeVisible();
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);
  await page.getByRole("button", { name: "Connect GitHub" }).click();
  await expect(page.getByText("MOCK-0000")).toBeVisible();
  await expect(page.getByText(/Connected as/)).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Import" }).first().click();
  await expect(page.getByText(/5 files indexed, 3 skipped/)).toBeVisible();
  await page.getByRole("button", { name: "Disconnect and revoke" }).click();
  await expect(page.getByRole("button", { name: "Connect GitHub" })).toBeVisible();
});

// Runs last: it deletes the shared demo account (mock mode reseeds it on the next request).
test("account: export all data, then delete with typed confirmation", async ({ page }) => {
  await page.goto("/app/account");
  await expect(page.getByRole("heading", { name: "Delete account" })).toBeVisible();
  const axe = await new AxeBuilder({ page }).analyze();
  expect(axe.violations).toEqual([]);

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download all my data (JSON)" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^jugaad-export-\d{4}-\d{2}-\d{2}\.json$/);
  const path = await download.path();
  const { readFileSync } = await import("node:fs");
  const body = JSON.parse(readFileSync(path, "utf8")) as { format: string; documents: unknown[] };
  expect(body.format).toBe("jugaad-account-export");

  const remove = page.getByRole("button", { name: "Delete my account" });
  await expect(remove).toBeDisabled();
  await page.getByLabel("Type DELETE to confirm").fill("delete");
  await expect(remove).toBeDisabled();
  await page.getByLabel("Type DELETE to confirm").fill("DELETE");
  await remove.click();
  await expect(
    page.getByText(/Account deleted: \d+ session\(s\) and \d+ document\(s\) removed/),
  ).toBeVisible();
  await expect(page.getByText("Kept on purpose:")).toBeVisible();
});
