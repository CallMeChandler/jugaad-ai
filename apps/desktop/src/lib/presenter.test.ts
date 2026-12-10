import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  emptyPresenterFrame,
  onPresenterUpdate,
  presenterOpenPrivate,
  presenterPrivacyCapability,
  presenterRedact,
  presenterVerifyPrivacy,
  type PresenterSnapshot,
} from "./presenter";

const invoke = vi.hoisted(() => vi.fn());

vi.mock("@tauri-apps/api/core", () => ({
  invoke,
  Channel: class<T> {
    onmessage: (message: T) => void;

    constructor(receive: (message: T) => void) {
      this.onmessage = receive;
    }
  },
}));

function notify(revision: number) {
  const subscribe = invoke.mock.calls.find(([command]) => command === "presenter_subscribe");
  const options = subscribe?.[1] as { onFrame: { onmessage: (data: object) => void } };
  options.onFrame.onmessage({ revision });
}

describe("presenter snapshot channel", () => {
  beforeEach(() => {
    invoke.mockReset().mockResolvedValue(undefined);
  });

  it("coalesces revision notifications around an in-flight snapshot and stops on cleanup", async () => {
    let finishRead: ((snapshot: PresenterSnapshot) => void) | undefined;
    invoke.mockImplementation((command: string) =>
      command === "presenter_snapshot"
        ? new Promise<PresenterSnapshot>((resolve) => {
            finishRead = resolve;
          })
        : Promise.resolve(),
    );
    const receive = vi.fn();
    const unsubscribe = await onPresenterUpdate(receive);
    notify(1);
    notify(2);
    notify(3);
    expect(invoke.mock.calls.filter(([command]) => command === "presenter_snapshot")).toHaveLength(
      1,
    );

    const current = { revision: 3, frame: { question: "Current question", answer: null } };
    finishRead?.(current);
    await Promise.resolve();
    expect(receive).toHaveBeenCalledExactlyOnceWith(current);
    expect(invoke.mock.calls.filter(([command]) => command === "presenter_snapshot")).toHaveLength(
      1,
    );

    notify(4);
    unsubscribe();
    finishRead?.({ ...current, revision: 4 });
    await Promise.resolve();
    expect(receive).toHaveBeenCalledTimes(1);
  });

  it("clears the displayed frame when the closed window has no snapshot", async () => {
    invoke.mockResolvedValue(null);
    const receive = vi.fn();
    const unsubscribe = await onPresenterUpdate(receive);
    notify(7);
    await Promise.resolve();
    expect(receive).toHaveBeenCalledExactlyOnceWith({
      revision: 7,
      frame: emptyPresenterFrame(),
    });
    unsubscribe();
  });
});

it("opens and verifies the private window without passing coaching content to IPC", async () => {
  const capability = { support: "manual", reason: "Verify the share preview." };
  invoke.mockReset().mockResolvedValue(capability);

  await expect(presenterPrivacyCapability()).resolves.toEqual(capability);
  await expect(presenterOpenPrivate("session")).resolves.toEqual(capability);
  await presenterVerifyPrivacy("session");
  await presenterRedact("session");

  expect(invoke.mock.calls).toEqual([
    ["presenter_privacy_capability"],
    ["presenter_open_private", { sessionId: "session", organizerApproved: true }],
    ["presenter_verify_privacy", { sessionId: "session" }],
    ["presenter_redact", { sessionId: "session" }],
  ]);
});
