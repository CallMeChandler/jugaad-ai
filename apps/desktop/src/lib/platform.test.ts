import { afterEach, describe, expect, it } from "vitest";

import { browserPreviewInfo, SUPPORT_LABEL } from "./platform";

describe("browser preview platform info", () => {
  afterEach(() => {
    Reflect.deleteProperty(navigator, "mediaDevices");
  });

  it("never reports native audio capture in the browser", () => {
    const info = browserPreviewInfo();
    expect(info.os).toBe("browser");
    expect(info.capture_backends).toEqual([]);
    expect(info.capabilities.microphone.status).toBe("unavailable");
    expect(info.capabilities.system_audio.status).toBe("unavailable");
  });

  it("offers the browser picker only when the browser has one", () => {
    expect(browserPreviewInfo().capabilities.screenshot.status).toBe("unavailable");
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getDisplayMedia: () => Promise.reject(new Error("unused")) },
    });
    const shot = browserPreviewInfo().capabilities.screenshot;
    expect(shot.status).toBe("available");
    expect(shot.method).toBe("browser_display_media");
  });

  it("labels untested support honestly", () => {
    expect(SUPPORT_LABEL.untested).toBe("Not yet tested on this OS");
  });
});
