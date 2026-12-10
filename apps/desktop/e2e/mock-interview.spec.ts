import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** WCAG 2.1 A/AA checks on the current page. Returns readable violations. */
async function axe(page: Page): Promise<string[]> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  return results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`,
  );
}

const ANSWER =
  "I would ask whether duplicates can appear. A brute force check of every pair is O(n^2). " +
  "Better: a hash map of values seen so far, looking up the complement, which is O(n) time. " +
  "Edge cases: an empty array; I would test that.";

test("mock interview: setup, keyboard-only answering, hints, review with evidence, export", async ({
  page,
}) => {
  await page.goto("/");
  // Keyboard navigation to Practice (Ctrl+3).
  await page.keyboard.press("Control+3");
  await expect(page.getByRole("heading", { name: "Practice", exact: true })).toBeVisible();
  expect(await axe(page)).toEqual([]);

  await page.getByLabel("Role track").selectOption("general");
  await page.getByLabel("Difficulty").selectOption("easy");
  await page.getByLabel("Number of questions").selectOption("2");
  for (const kind of ["Introduction", "Behavioral", "Technical", "System design"]) {
    await page.getByLabel(kind, { exact: true }).uncheck();
  }
  await page.getByLabel(/^Challenging/).check();
  // Submit with the keyboard.
  await page.getByRole("button", { name: "Start mock interview" }).focus();
  await page.keyboard.press("Enter");

  await expect(
    page.getByRole("heading", { name: /Mock interview · Software engineer/ }),
  ).toBeVisible();
  await expect(page.getByText("Simulated interviewer", { exact: true })).toBeVisible();
  await expect(page.getByRole("timer", { name: "Time on this question" })).toBeVisible();
  const box = page.getByLabel("Your answer to question 1");
  await expect(box).toBeFocused();
  expect(await axe(page)).toEqual([]);

  // Hint ladder via keyboard: Shift+Tab from the answer area is not needed; tab to Hint.
  const hint = page.getByRole("button", { name: /^Hint 1 of/ });
  await hint.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("complementary", { name: "Hints" })).toBeVisible();

  // Question 1 (coding, easy): answer by keyboard; Ctrl+Enter submits.
  await page.getByLabel("Your answer to question 1").focus();
  await page.keyboard.type(ANSWER);
  await page.keyboard.press("Control+Enter");

  // Either a follow-up (challenging style probes missing points) or question 2.
  for (let step = 0; step < 6; step += 1) {
    const done = page.getByRole("heading", { name: /^Review ·/ });
    if (await done.isVisible()) break;
    const field = page.getByLabel(/Your answer to (the follow-up|question \d)/);
    await expect(field).toBeFocused();
    await page.keyboard.type("I would add tests for an empty input and use a stack where needed.");
    await page.keyboard.press("Control+Enter");
    await page.waitForTimeout(150);
  }

  await expect(page.getByRole("heading", { name: /^Review · Software engineer/ })).toBeVisible({
    timeout: 15_000,
  });
  await expect(page.getByText("Evidence found").first()).toBeVisible();
  await expect(page.getByText(/^Hints \/ follow-ups$/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Limits of this review" })).toBeVisible();
  await expect(
    page.getByText(/Code was not executed|correctness was not checked/).first(),
  ).toBeVisible();
  // Quoted evidence is the candidate's own text.
  await expect(page.locator("q", { hasText: "hash map" }).first()).toBeVisible();
  expect(await axe(page)).toEqual([]);

  // Export via keyboard.
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).focus();
  await page.keyboard.press("Enter");
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^jugaad-practice-[0-9a-f]{8}\.md$/);

  // History lists it as a mock interview with a Review action.
  await page.keyboard.press("Control+5");
  const row = page.getByRole("listitem").filter({ hasText: "Mock interview" }).first();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Review" }).click();
  await expect(page.getByRole("heading", { name: /^Review ·/ })).toBeVisible();
});

test("mock interview: ending early marks unasked questions as not reached", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Control+3");
  await page.getByLabel("Number of questions").selectOption("3");
  await page.getByRole("button", { name: "Start mock interview" }).click();
  await expect(page.getByLabel("Your answer to question 1")).toBeFocused();
  await page.getByRole("button", { name: /End and review/ }).click();
  const dialog = page.getByRole("dialog", { name: /End the interview/ });
  await dialog.getByRole("button", { name: "End and review" }).click();
  await expect(page.getByRole("heading", { name: /^Review ·/ })).toBeVisible();
  await expect(page.getByText("Not reached before the interview ended.").first()).toBeVisible();
  await expect(page.getByText("Skipped: there was no answer to assess.")).toBeVisible();
});

test("accessibility: light theme at 200% text with reduced motion passes axe without sideways scrolling", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await page.keyboard.press("Control+6");
  await page.getByLabel("Theme").selectOption("light");
  await page.getByLabel("Text size").selectOption("2");
  await page.getByLabel("Reduce motion").click();
  await expect(page.locator("html")).toHaveAttribute("data-reduced-motion", "true");
  expect(await axe(page)).toEqual([]);

  await page.keyboard.press("Control+3");
  await page.getByLabel("Number of questions").selectOption("1");
  await page.getByRole("button", { name: "Start mock interview" }).click();
  await expect(page.getByLabel("Your answer to question 1")).toBeFocused();
  expect(await axe(page)).toEqual([]);
  const overflow = await page
    .locator("#main > div")
    .last()
    .evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);

  await page.keyboard.type("We measured latency and added a cache with a TTL.");
  await page.keyboard.press("Control+Enter");
  for (let i = 0; i < 3; i += 1) {
    if (await page.getByRole("heading", { name: /^Review ·/ }).isVisible()) break;
    await page.keyboard.type("I would monitor the hit rate.");
    await page.keyboard.press("Control+Enter");
    await page.waitForTimeout(150);
  }
  await expect(page.getByRole("heading", { name: /^Review ·/ })).toBeVisible();
  expect(await axe(page)).toEqual([]);
});

for (const theme of ["auto", "dark", "light"] as const) {
  test(`accessibility sweep (${theme}): every main page and a coaching session pass axe`, async ({
    page,
  }) => {
    await page.goto("/");
    await page.keyboard.press("Control+6");
    await page.getByLabel("Theme").selectOption(theme);
    const failures: Record<string, string[]> = {};
    for (const [key, name] of [
      ["1", "home"],
      ["2", "new session"],
      ["3", "practice"],
      ["4", "knowledge"],
      ["5", "history"],
      ["6", "settings"],
    ] as const) {
      await page.keyboard.press(`Control+${key}`);
      await page.waitForTimeout(300);
      const v = await axe(page);
      if (v.length) failures[name] = v;
    }
    await page.keyboard.press("Control+3");
    await page.getByRole("button", { name: "Start coaching" }).first().click();
    const composer = page.getByLabel("Type a question");
    await expect(composer).toBeEnabled();
    await composer.fill("How would you design a cache for merchant configuration?");
    await composer.press("Enter");
    await expect(
      page
        .getByRole("article", { name: "Current question and answer" })
        .getByText("mock-fixture-llm"),
    ).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(1500);
    const v = await axe(page);
    if (v.length) failures["coaching session"] = v;
    expect(failures).toEqual({});
  });
}
