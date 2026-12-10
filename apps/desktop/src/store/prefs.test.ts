import { beforeEach, describe, expect, it } from "vitest";

import { bindAppearancePreferences, usePrefs } from "./prefs";

describe("desktop appearance", () => {
  beforeEach(() => {
    usePrefs.setState(usePrefs.getInitialState(), true);
    localStorage.clear();
  });

  it("starts in Auto and keeps a previously saved theme and accessibility preferences", async () => {
    const stop = bindAppearancePreferences();
    try {
      expect(document.documentElement.dataset.theme).toBe("auto");
      localStorage.setItem(
        "jugaad.prefs.v1",
        JSON.stringify({
          state: { theme: "dark", fontScale: 1.5, reducedMotion: true },
          version: 0,
        }),
      );
      await usePrefs.persist.rehydrate();
      const root = document.documentElement;
      expect(root.dataset.theme).toBe("dark");
      expect(root.dataset.reducedMotion).toBe("true");
      expect(root.style.getPropertyValue("--j-font-scale")).toBe("1.5");
    } finally {
      stop();
    }
  });
});
