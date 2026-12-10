import { expect, test } from "@playwright/test";
import bank from "../../../fixtures/questions/bank.json" with { type: "json" };

test("home shows honest mock state and onboarding", async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByText("MOCK", { exact: true })).toBeVisible();
  expect(await nav.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await expect(page.getByText("Backend reachable")).toBeVisible();
  const example = bank.questions.find((question) => question.id === "tech-idempotency");
  if (!example?.hints[0]) throw new Error("Missing Home sample in the practice bank");
  const sample = page.getByRole("region", { name: "Sample technical question" });
  await expect(sample.getByText(example.text, { exact: true })).toBeVisible();
  const hint = sample.getByText(example.hints[0], { exact: true });
  await expect(hint).toBeHidden();
  await sample.getByText("Interviewer hint").focus();
  await page.keyboard.press("Enter");
  await expect(hint).toBeVisible();
});

test("practice: typed question streams a grounded answer, simulated interviewer, end, export", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("button", { name: /^Practice/ })
    .first()
    .click();
  await page.getByRole("button", { name: "Start coaching" }).first().click();

  await expect(page.getByText("MOCK AI")).toBeVisible();
  await expect(page.getByText("Capture off")).toBeVisible();
  await expect(page.getByText("Not saved — memory only")).toBeVisible();

  const composer = page.getByLabel("Type a question");
  await expect(composer).toBeEnabled();
  await composer.fill("Tell me about a time you disagreed with a product manager.");
  await composer.press("Enter");

  const answer = page.getByRole("article", { name: "Current question and answer" });
  await expect(answer.getByText("Sources from your documents")).toBeVisible({ timeout: 20_000 });
  await expect(
    answer
      .getByRole("group", { name: "Regenerate in a different style" })
      .getByRole("button", { name: "STAR" }),
  ).toBeVisible();
  await expect(answer.getByText("mock-fixture-llm")).toBeVisible();

  // Start the simulated interviewer (mock-only, not capture).
  await page.getByRole("button", { name: "Start", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Start session" });
  await expect(dialog.getByText(/Simulated interviewer/)).toBeVisible();
  await dialog.getByRole("button", { name: "Start" }).click();
  await expect(page.getByText("running", { exact: true })).toBeVisible();
  await expect(page.getByText("Simulated (mock)").first()).toBeVisible({ timeout: 20_000 });
  // Simulated input never shows the capture indicator.
  await expect(page.getByText("Capture off")).toBeVisible();
  await expect(page.getByRole("button", { name: /How would you design a cache/ })).toBeVisible({
    timeout: 30_000,
  });

  // Pause via keyboard, then end.
  await page.keyboard.press("Control+Shift+P");
  await expect(page.getByText("paused", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "End" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "End session" }).click();
  await expect(page.getByRole("heading", { name: "History" })).toBeVisible();
  await expect(page.getByText("ended").first()).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "MD" }).first().click();
  expect((await download).suggestedFilename()).toMatch(/^jugaad-session-.*\.md$/);
});

test("authorized live requires both attestations before creation", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Set up" }).click();
  await expect(page.getByRole("radio", { name: /Authorized live/ })).toBeChecked();
  await page.getByRole("button", { name: "Continue" }).click();
  const dialog = page.getByRole("dialog", { name: "Confirm permission and consent" });
  const confirm = dialog.getByRole("button", { name: "Confirm and create" });
  const privacy = dialog.getByRole("checkbox", { name: /omit.*Presenter|Presenter.*omission/i });
  await expect(privacy).not.toBeChecked();
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/explicitly permitted AI assistance/).check();
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel(/consent to audio capture/).check();
  await expect(confirm).toBeEnabled();
  await privacy.check();
  const consent = page.waitForResponse(
    (response) => response.request().method() === "POST" && response.url().endsWith("/consent"),
  );
  await confirm.click();
  expect((await (await consent).json()).consent.presenter_privacy).toBe(true);
  await expect(page.getByText("Authorized live", { exact: true })).toBeVisible();
  // Screenshots were not part of this session's consent.
  await expect(page.getByRole("button", { name: "Screenshot" })).toBeDisabled();
});

test("one checkbox confirms all required statements but not optional ones", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Set up" }).click();
  await page.getByRole("button", { name: "Continue" }).click();
  const dialog = page.getByRole("dialog", { name: "Confirm permission and consent" });
  const confirm = dialog.getByRole("button", { name: "Confirm and create" });
  const all = dialog.getByRole("checkbox", { name: /confirm all of the required statements/ });
  const organizer = dialog.getByLabel(/explicitly permitted AI assistance/);
  const participants = dialog.getByLabel(/consent to audio capture/);
  const privacy = dialog.getByRole("checkbox", { name: /omit.*Presenter|Presenter.*omission/i });

  await expect(all).not.toBeChecked();
  await all.check();
  await expect(organizer).toBeChecked();
  await expect(participants).toBeChecked();
  await expect(privacy).not.toBeChecked();
  await expect(confirm).toBeEnabled();

  await participants.uncheck();
  await expect(all).not.toBeChecked();
  expect(await all.evaluate((el: HTMLInputElement) => el.indeterminate)).toBe(true);
  await expect(confirm).toBeDisabled();

  await all.click();
  await expect(participants).toBeChecked();
  await all.uncheck();
  await expect(organizer).not.toBeChecked();
  await expect(participants).not.toBeChecked();
  await expect(confirm).toBeDisabled();
});

// 64x48 solid PNG (synthetic; no real screen content).
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAwCAIAAAAuKetIAAAAU0lEQVR4nO3PQQ3AIADAQOCJYiQiayJ4XJb0FLRznzv+bOmAVw1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgfktkBqnGEHR4AAAAASUVORK5CYII=",
  "base64",
);

test("practice: preview a screenshot and draw a diagram and data chart", async ({ page }) => {
  await page.goto("/");
  await page
    .getByRole("button", { name: /^Practice/ })
    .first()
    .click();
  await page.getByRole("button", { name: "Start coaching" }).first().click();
  const composer = page.getByLabel("Type a question");
  await expect(composer).toBeEnabled();

  await page.getByRole("button", { name: "Screenshot" }).click();
  const picker = page.getByRole("dialog", { name: "Attach a screenshot" });
  await picker.getByLabel("Image file").setInputFiles({
    name: "problem.png",
    mimeType: "image/png",
    buffer: PNG,
  });
  const preview = page.getByRole("dialog", { name: "Preview screenshot" });
  await expect(preview.getByRole("img", { name: "Screenshot preview" })).toBeVisible();
  await expect(preview.getByText(/64×48 px/)).toBeVisible();
  await expect(preview.getByText(/Mock mode cannot read images/)).toBeVisible();
  await preview.getByRole("button", { name: "Attach to next question" }).click();
  await expect(page.getByText(/Screenshot attached · 64×48/)).toBeVisible();

  await composer.fill("Solve the problem in this screenshot");
  await composer.press("Enter");
  const answer = page.getByRole("article", { name: "Current question and answer" });
  await expect(answer.getByText(/Mock mode cannot read images\. A 64x48 screenshot/)).toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByText("· with screenshot").first()).toBeVisible();
  await expect(page.getByText(/Screenshot attached/)).toHaveCount(0);

  await composer.fill("How would you design a cache for merchant config?");
  await composer.press("Enter");
  await expect(answer.getByRole("img", { name: /Diagram with 5 steps/ })).toBeVisible({
    timeout: 20_000,
  });
  await expect(answer.getByText("Diagram source")).toBeVisible();

  await composer.fill("Draw a sample chart of API requests");
  await composer.press("Enter");
  await expect(answer.getByRole("img", { name: "Sample API requests" })).toBeVisible({
    timeout: 20_000,
  });
  await expect(answer.getByText("Chart source")).toBeVisible();
});

test("knowledge shows provenance; settings change theme and text size", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "auto");
  const minutes = page.getByRole("navigation", { name: "Main" }).locator(".fare-meter");
  await expect(minutes).toBeVisible();
  await expect(minutes).toHaveCSS("font-family", /DSEG7 Classic/);
  await expect
    .poll(() => page.evaluate(() => document.fonts.check('16px "DSEG7 Classic"', "0123456789")))
    .toBe(true);
  await page.keyboard.press("Control+4");
  await expect(page.getByRole("heading", { name: "Knowledge" })).toBeVisible();
  await expect(page.getByText("resume-synthetic.md")).toBeVisible();
  await page.getByRole("button", { name: "Sections" }).first().click();
  await expect(
    page
      .getByRole("dialog")
      .getByText(/section \d/)
      .first(),
  ).toBeVisible();
  await page.keyboard.press("Escape");

  await page.keyboard.press("Control+6");
  const presenter = await page.context().newPage();
  await presenter.goto("/presenter.html");
  await expect(presenter.locator("html")).toHaveAttribute("data-theme", "auto");
  await expect(page.getByLabel("Theme").locator("option:checked")).toHaveText("Black and yellow");
  await page.getByLabel("Theme").selectOption("light");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(presenter.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByLabel("Text size").selectOption("2");
  await expect(page.locator("html")).toHaveAttribute("style", /--j-font-scale: 2/);
  await expect(presenter.locator("html")).toHaveAttribute("style", /--j-font-scale: 2/);
  await presenter.close();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.keyboard.press("Control+6");

  // The browser preview never claims native capture.
  await expect(page.getByRole("heading", { name: "Platform support" })).toBeVisible();
  await expect(page.getByText("Browser preview", { exact: true })).toBeVisible();
  await expect(page.getByText("Microphone capture needs the desktop app.")).toBeVisible();
  await expect(page.getByText("System-audio capture needs the desktop app.")).toBeVisible();
});
