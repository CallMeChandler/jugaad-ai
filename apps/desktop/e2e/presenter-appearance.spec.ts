import { expect, test, type Locator } from "@playwright/test";

async function backgroundAlpha(element: Locator): Promise<number> {
  return element.evaluate((node) => {
    const context = document.createElement("canvas").getContext("2d");
    if (!context) throw new Error("2D canvas unavailable");
    context.fillStyle = getComputedStyle(node).backgroundColor;
    context.fillRect(0, 0, 1, 1);
    return context.getImageData(0, 0, 1, 1).data[3] ?? 0;
  });
}

test("Presenter tints only its surfaces and restores solid panels in forced colors", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "__TAURI_INTERNALS__", {
      value: {
        transformCallback: () => 1,
        invoke: async (command: string) =>
          command === "presenter_snapshot"
            ? {
                revision: 1,
                frame: {
                  question: "How does a queue work?",
                  answer: {
                    markdown: "Items leave in arrival order.",
                    status: "completed",
                    model_label: "",
                    is_mock: true,
                    error: null,
                  },
                },
              }
            : null,
      },
    });
  });
  await page.goto("/presenter.html");
  const answer = page.getByText("Items leave in arrival order.");
  const panel = page.locator(".presenter-answer");
  await expect(answer).toBeVisible();
  expect(await backgroundAlpha(panel)).toBe(255);

  // Only the native window with alpha enabled adds this class at startup.
  await page.locator("html").evaluate((html) => html.classList.add("presenter-composited"));
  expect(await backgroundAlpha(page.getByRole("main"))).toBe(Math.round(255 * 0.58));
  expect(await backgroundAlpha(panel)).toBe(Math.round(255 * 0.86));
  await expect(answer).toHaveCSS("opacity", "1");

  await page.emulateMedia({ forcedColors: "active" });
  expect(await backgroundAlpha(page.getByRole("main"))).toBe(255);
  expect(await backgroundAlpha(panel)).toBe(255);
});
