import type { SessionState } from "@jugaad/contracts";
import { describe, expect, it } from "vitest";

import { desiredPhase } from "./useNativeCapture";

function st(status: SessionState["status"], sources: SessionState["active_sources"]): SessionState {
  return {
    status,
    mode: "practice",
    active_sources: sources,
    capture_active: status === "running" && sources.includes("mic"),
    provider_health: { stt: "ok", llm: "ok" },
    provider_mode: "mock",
    persistence: false,
    auto_suggest: true,
  };
}

describe("desiredPhase", () => {
  it("opens the mic only while running with mic selected", () => {
    expect(desiredPhase(st("running", ["mic"]))).toBe("on");
    expect(desiredPhase(st("running", ["simulated"]))).toBe("off");
    expect(desiredPhase(null)).toBe("off");
  });

  it("releases the device while paused or reconnecting", () => {
    expect(desiredPhase(st("paused", ["mic"]))).toBe("paused");
    expect(desiredPhase(st("reconnecting", ["mic"]))).toBe("paused");
  });

  it("stops on terminal states", () => {
    expect(desiredPhase(st("ended", ["mic"]))).toBe("off");
    expect(desiredPhase(st("failed", ["mic"]))).toBe("off");
    expect(desiredPhase(st("ready", ["mic"]))).toBe("off");
  });

  it("tracks system audio independently of the microphone", () => {
    expect(desiredPhase(st("running", ["mic"]), "system")).toBe("off");
    expect(desiredPhase(st("running", ["mic", "system"]), "system")).toBe("on");
    expect(desiredPhase(st("paused", ["system"]), "system")).toBe("paused");
    expect(desiredPhase(st("running", ["system"]), "mic")).toBe("off");
  });
});
