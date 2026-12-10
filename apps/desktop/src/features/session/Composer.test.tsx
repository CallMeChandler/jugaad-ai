import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { SnapshotOut } from "@jugaad/contracts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const submitSnapshot = vi.fn();
const deleteSnapshot = vi.fn();
vi.mock("../../lib/api", () => ({
  api: {
    submitSnapshot: (...a: unknown[]) => submitSnapshot(...a) as unknown,
    deleteSnapshot: (...a: unknown[]) => deleteSnapshot(...a) as unknown,
  },
  describeError: (e: unknown) => (e instanceof Error ? e.message : "error"),
}));

const takeScreenshot = vi.fn();
let tauri = false;
vi.mock("../../lib/native", () => ({
  isTauri: () => tauri,
  native: { takeScreenshot: () => takeScreenshot() as unknown },
  describeNativeError: (e: { message?: string }) => e.message ?? "native error",
  nativeErrorCode: (e: { code?: string }) => e.code ?? null,
}));

let screenshotMethod = "xdg_portal";
vi.mock("../../lib/platform", () => ({
  platformInfo: () =>
    Promise.resolve({ capabilities: { screenshot: { method: screenshotMethod } } }),
}));

const ask = vi.fn(() => true);
const screenshotListener =
  vi.fn<(receive: (event: { session_id: string }) => void) => Promise<() => void>>();
let requestScreenshot: (event: { session_id: string }) => void;
let conn = "open";
let currentSession = "s1";
vi.mock("../../store/session", () => ({
  useSession: Object.assign(
    (sel: (s: unknown) => unknown) => sel({ ask, lastCommandError: null }),
    {
      getState: () => ({ conn, view: { sessionId: currentSession, state: { status: "running" } } }),
    },
  ),
}));
vi.mock("../../lib/presenter", () => ({
  onPresenterScreenshotRequested: (receive: (event: { session_id: string }) => void) =>
    screenshotListener(receive),
}));

import { Composer } from "./Composer";

const SNAP: SnapshotOut = {
  id: "2f1e0d9c-8b7a-4695-a483-72615f4e3d2c",
  mime: "image/png",
  width: 640,
  height: 480,
  bytes: 1234,
  expires_at: "2026-12-08T12:15:00Z",
};

function png(): File {
  return new File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 0])], "shot.png", {
    type: "image/png",
  });
}

beforeEach(() => {
  tauri = false;
  conn = "open";
  currentSession = "s1";
  screenshotListener.mockReset().mockImplementation(async (receive) => {
    requestScreenshot = receive;
    return vi.fn<() => void>();
  });
  submitSnapshot.mockReset().mockResolvedValue(SNAP);
  deleteSnapshot.mockReset().mockResolvedValue(undefined);
  takeScreenshot.mockReset();
  ask.mockReset().mockReturnValue(true);
  sessionStorage.clear();
  URL.createObjectURL = vi.fn(() => "blob:preview");
  URL.revokeObjectURL = vi.fn();
});
afterEach(cleanup);

async function openPicker(options: Parameters<typeof userEvent.setup>[0] = {}) {
  const user = userEvent.setup(options);
  render(<Composer sessionId="s1" disabled={false} />);
  await user.click(screen.getByRole("button", { name: /Screenshot/ }));
  return user;
}

async function openFromPresenter() {
  tauri = true;
  const user = userEvent.setup();
  const result = render(<Composer sessionId="s1" disabled={false} presenterScreenshotAllowed />);
  await waitFor(() => expect(screenshotListener).toHaveBeenCalledOnce());
  act(() => requestScreenshot({ session_id: "s1" }));
  return { user, ...result };
}

describe("Composer screenshots", () => {
  it("cancel on the preview uploads nothing", async () => {
    const user = await openPicker();
    await user.upload(screen.getByLabelText("Image file"), png());
    expect(await screen.findByRole("img", { name: "Screenshot preview" })).toBeInTheDocument();
    expect(screen.getByText(/Look for private information/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(submitSnapshot).not.toHaveBeenCalled();
    expect(screen.queryByText(/Screenshot attached/)).not.toBeInTheDocument();
  });

  it("attach uploads once, then the next question carries the snapshot id", async () => {
    const user = await openPicker();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.click(await screen.findByRole("button", { name: "Attach to next question" }));
    expect(submitSnapshot).toHaveBeenCalledTimes(1);
    expect(submitSnapshot.mock.calls[0]?.[0]).toBe("s1");
    expect(await screen.findByText(/Screenshot attached · 640×480/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Type a question"), "Solve this{Enter}");
    expect(ask).toHaveBeenCalledWith("Solve this", null, undefined, SNAP.id);
    // One question per attachment.
    expect(screen.queryByText(/Screenshot attached/)).not.toBeInTheDocument();
  });

  it("removing an attachment deletes it on the server", async () => {
    const user = await openPicker();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.click(await screen.findByRole("button", { name: "Attach to next question" }));
    await user.click(await screen.findByRole("button", { name: "Remove attached screenshot" }));
    expect(deleteSnapshot).toHaveBeenCalledWith("s1", SNAP.id);
    await user.type(screen.getByLabelText("Type a question"), "Plain{Enter}");
    expect(ask).toHaveBeenLastCalledWith("Plain", null, undefined, undefined);
  });

  it("rejects unsupported files before any preview or upload", async () => {
    // Bypass the input's `accept` filter, as a drag-in or a lenient file dialog could.
    const user = await openPicker({ applyAccept: false });
    const gif = new File([new Uint8Array([71, 73, 70])], "a.gif", { type: "image/gif" });
    await user.upload(screen.getByLabelText("Image file"), gif);
    expect(await screen.findByText("Choose a PNG, JPEG or WebP image.")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Screenshot preview" })).not.toBeInTheDocument();
    expect(submitSnapshot).not.toHaveBeenCalled();
  });

  it("a cancelled desktop screenshot captures nothing", async () => {
    tauri = true;
    takeScreenshot.mockRejectedValue({
      code: "cancelled",
      message: "Screenshot cancelled. Nothing was captured.",
    });
    const user = await openPicker();
    await user.click(screen.getByRole("button", { name: /Capture screen/ }));
    expect(
      await screen.findByText("Screenshot cancelled. Nothing was captured."),
    ).toBeInTheDocument();
    expect(screen.getByText("No screenshot")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Screenshot preview" })).not.toBeInTheDocument();
    expect(submitSnapshot).not.toHaveBeenCalled();
  });

  it("a denied desktop screenshot explains the fallback", async () => {
    tauri = true;
    takeScreenshot.mockRejectedValue({
      code: "permission_denied",
      message: "The desktop did not allow the screenshot. … or choose an image file instead.",
    });
    const user = await openPicker();
    await user.click(screen.getByRole("button", { name: /Capture screen/ }));
    expect(await screen.findByText(/did not allow the screenshot/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Choose image file/ })).toBeEnabled();
  });

  it("a desktop screenshot shows where the desktop saved it before attaching", async () => {
    tauri = true;
    takeScreenshot.mockResolvedValue({
      path: "/home/u/Pictures/Screenshot.png",
      mime: "image/png",
      data_base64: "iVBORw0KGgo=",
    });
    const user = await openPicker();
    await user.click(screen.getByRole("button", { name: /Capture screen/ }));
    expect(await screen.findByText("/home/u/Pictures/Screenshot.png")).toBeInTheDocument();
    expect(submitSnapshot).not.toHaveBeenCalled();
  });

  it("off Linux the desktop app uses the webview picker, never the portal", async () => {
    tauri = true;
    screenshotMethod = "webview_display_media";
    const getDisplayMedia = vi.fn().mockRejectedValue(new DOMException("no", "NotAllowedError"));
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getDisplayMedia },
    });
    try {
      const user = await openPicker();
      await user.click(screen.getByRole("button", { name: /Capture screen/ }));
      expect(await screen.findByText(/cancelled or denied/)).toBeInTheDocument();
      expect(getDisplayMedia).toHaveBeenCalledOnce();
      expect(takeScreenshot).not.toHaveBeenCalled();
      expect(submitSnapshot).not.toHaveBeenCalled();
    } finally {
      screenshotMethod = "xdg_portal";
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("is unavailable when the session's consent excludes screenshots", () => {
    render(
      <Composer
        sessionId="s1"
        disabled={false}
        snapshotBlocked="Screenshots were not included in this session's consent."
      />,
    );
    const button = screen.getByRole("button", { name: /Screenshot/ });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(
      "Screenshots were not included in this session's consent.",
    );
  });
});

describe("Composer submit", () => {
  it("waits for upload errors to surface without attaching", async () => {
    submitSnapshot.mockRejectedValue(new Error("Snapshots are limited to 8 MB."));
    const user = await openPicker();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.click(await screen.findByRole("button", { name: "Attach to next question" }));
    await waitFor(() => expect(screen.getByText("Snapshots are limited to 8 MB.")).toBeVisible());
    expect(screen.queryByText(/Screenshot attached/)).not.toBeInTheDocument();
  });
});

describe("Presenter screenshot questions", () => {
  it("opens a chooser without capturing and asks with the previewed image while preserving the draft", async () => {
    sessionStorage.setItem("jugaad.draft.s1", "Keep this draft");
    const { user } = await openFromPresenter();
    expect(screen.getByRole("dialog", { name: "Screenshot for Presenter" })).toBeVisible();
    expect(takeScreenshot).not.toHaveBeenCalled();
    expect(submitSnapshot).not.toHaveBeenCalled();
    await user.upload(screen.getByLabelText("Image file"), png());
    expect(screen.getByRole("img", { name: "Screenshot preview" })).toBeVisible();
    act(() => requestScreenshot({ session_id: "s1" }));
    expect(screen.getByRole("img", { name: "Screenshot preview" })).toBeVisible();
    expect(submitSnapshot).not.toHaveBeenCalled();
    expect(ask).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Ask about screenshot" }));
    await waitFor(() =>
      expect(ask).toHaveBeenCalledExactlyOnceWith(
        expect.stringContaining("Analyze the screenshot"),
        null,
        undefined,
        SNAP.id,
      ),
    );
    expect(submitSnapshot).toHaveBeenCalledTimes(1);
    expect(deleteSnapshot).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByLabelText("Type a question")).toHaveValue("Keep this draft");
  });

  it("leaves an already-open ordinary preview in place", async () => {
    tauri = true;
    const user = userEvent.setup();
    render(<Composer sessionId="s1" disabled={false} presenterScreenshotAllowed />);
    await user.click(screen.getByRole("button", { name: "Screenshot" }));
    await user.upload(screen.getByLabelText("Image file"), png());
    act(() => requestScreenshot({ session_id: "s1" }));
    expect(screen.getByRole("img", { name: "Screenshot preview" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Attach to next question" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Ask about screenshot" })).toBeNull();
    expect(submitSnapshot).not.toHaveBeenCalled();
  });

  it("ignores a stale session and explains the current session's snapshot denial", async () => {
    tauri = true;
    render(
      <Composer
        sessionId="s1"
        disabled={false}
        snapshotBlocked="Screenshot consent is required."
      />,
    );
    await waitFor(() => expect(screenshotListener).toHaveBeenCalledOnce());
    act(() => requestScreenshot({ session_id: "old-session" }));
    expect(screen.queryByRole("alert")).toBeNull();
    act(() => requestScreenshot({ session_id: "s1" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Screenshot consent is required.");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(takeScreenshot).not.toHaveBeenCalled();
    expect(submitSnapshot).not.toHaveBeenCalled();
  });

  it("keeps the preview and removes the upload when the selected question cannot be sent", async () => {
    ask.mockReturnValueOnce(false);
    const { user } = await openFromPresenter();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.type(
      screen.getByLabelText("Question about this screenshot (optional)"),
      "Explain these bars",
    );
    await user.click(screen.getByRole("button", { name: "Ask about screenshot" }));
    expect(await screen.findByText(/Could not send the screenshot question/)).toBeVisible();
    expect(ask).toHaveBeenCalledExactlyOnceWith("Explain these bars", null, undefined, SNAP.id);
    expect(deleteSnapshot).toHaveBeenCalledExactlyOnceWith("s1", SNAP.id);
    expect(screen.getByRole("img", { name: "Screenshot preview" })).toBeVisible();
  });

  it("cleans up an upload that finishes after cancelling the preview", async () => {
    let finishUpload!: (result: SnapshotOut) => void;
    submitSnapshot.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishUpload = resolve;
        }),
    );
    const { user } = await openFromPresenter();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.click(screen.getByRole("button", { name: "Ask about screenshot" }));
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await act(async () => finishUpload(SNAP));
    expect(deleteSnapshot).toHaveBeenCalledExactlyOnceWith("s1", SNAP.id);
    expect(ask).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("does not send an in-flight upload if permission was lost before it completed", async () => {
    let finishUpload!: (result: SnapshotOut) => void;
    submitSnapshot.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishUpload = resolve;
        }),
    );
    const { user, rerender } = await openFromPresenter();
    await user.upload(screen.getByLabelText("Image file"), png());
    await user.click(screen.getByRole("button", { name: "Ask about screenshot" }));
    rerender(<Composer sessionId="s1" disabled={false} />);
    expect(
      screen.getByText("Screenshot questions are unavailable for this session."),
    ).toBeVisible();
    rerender(<Composer sessionId="s1" disabled={false} presenterScreenshotAllowed />);
    await act(async () => finishUpload(SNAP));
    expect(deleteSnapshot).toHaveBeenCalledExactlyOnceWith("s1", SNAP.id);
    expect(ask).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Ask about screenshot" })).toBeEnabled();
  });
});
