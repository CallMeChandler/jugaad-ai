import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PresenterPrivacyCapability } from "../../lib/presenter";
import { useSession } from "../../store/session";
import { initialSessionView } from "../../store/sessionReducer";
import { CoachingPanel } from "./CoachingPanel";
import type { PresenterState } from "./presenterSync";

let desktop: "kde" | "gnome" | "other" | null = null;
let native = true;
const capability = vi.fn<() => Promise<PresenterPrivacyCapability>>();
const verify = vi.fn();
const open = vi.fn();
const openPrivate = vi.fn();
const closePrivate = vi.fn();
const close = vi.fn();
const hideMainToTray = vi.fn();
let report: (state: PresenterState) => void;
let approve: () => boolean;
vi.mock("../../lib/native", () => ({
  isTauri: () => native,
  native: { hideMainToTray: () => hideMainToTray() },
}));
vi.mock("../../lib/platform", () => ({ usePlatform: () => ({ data: { desktop } }) }));
vi.mock("../../lib/presenter", () => ({ presenterPrivacyCapability: () => capability() }));
vi.mock("./presenterSync", () => ({
  connectPresenter: (
    _id: string,
    onState: (s: PresenterState) => void,
    approved: () => boolean,
  ) => {
    report = onState;
    approve = approved;
    onState({ phase: "closed", error: null });
    return {
      open,
      close,
      dispose: vi.fn(),
      verifyPrivacy: verify,
      redactPrivacy: vi.fn(),
      openPrivate,
      closePrivate,
    };
  },
}));

import { PresenterControl } from "./PresenterControl";

const ID = "01995230-aaaa-4666-9b30-0123456789ab";
const MANUAL: PresenterPrivacyCapability = {
  support: "manual",
  reason: "Requires the Plasma setting.",
};
const refreshApproval = vi.fn<() => Promise<boolean>>();

beforeEach(() => {
  native = true;
  useSession.setState({
    view: {
      ...initialSessionView(ID),
      activeQuestionId: "question",
      questionOrder: ["question"],
      questions: {
        question: {
          question_id: "question",
          revision: 1,
          text: "Design a cache",
          confidence: 1,
          kind: "system_design",
          origin: "manual",
          segment_ids: [],
          is_follow_up: false,
          snapshot_id: null,
        },
      },
      currentAnswer: { question: "answer" },
      answers: {
        answer: {
          answerId: "answer",
          questionId: "question",
          revision: 1,
          style: "quick",
          modelLabel: "Mock",
          providerMode: "mock",
          status: "streaming",
          text: "Real coaching answer in main window",
          lastDeltaSeq: 1,
          gap: false,
          sections: [],
          evidence: [],
          missingEvidence: [],
          firstTokenMs: null,
          latencyMs: null,
          failure: null,
          cancelReason: null,
          reroute: null,
        },
      },
    },
  });
  capability.mockReset().mockResolvedValue(MANUAL);
  verify.mockReset().mockResolvedValue(true);
  open.mockReset().mockImplementation(async () => {
    report({ phase: "open", error: null });
    return true;
  });
  hideMainToTray.mockReset().mockResolvedValue({ status: "hidden" });
  openPrivate.mockReset().mockImplementation(() => {
    report({ phase: "awaiting_verification", error: null, privacy: MANUAL });
  });
  closePrivate.mockReset().mockImplementation(() => {
    report({ phase: "closed", error: null });
  });
  close.mockReset().mockImplementation(async () => {
    report({ phase: "closed", error: null });
    return true;
  });
  refreshApproval.mockReset().mockResolvedValue(true);
});

afterEach(() => {
  cleanup();
  useSession.setState({ view: null });
});

function Harness({ approved }: { approved: boolean }) {
  const [answersRedacted, setAnswersRedacted] = useState(false);
  return (
    <>
      <PresenterControl
        sessionId={ID}
        available
        privateApproved={approved}
        answersRedacted={answersRedacted}
        onAnswersRedacted={setAnswersRedacted}
        refreshApproval={refreshApproval}
      />
      <CoachingPanel sessionId={ID} answersRedacted={answersRedacted} />
    </>
  );
}

async function openDialog(approved = false) {
  const client = new QueryClient();
  const user = userEvent.setup();
  const result = render(<Harness approved={approved} />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  await user.click(screen.getByRole("button", { name: /Presenter view/ }));
  return { ...result, user };
}

describe("PresenterControl instructions", () => {
  it("gives general sharing guidance and no KDE steps outside KDE", async () => {
    desktop = "gnome";
    await openDialog();
    expect(screen.getByRole("button", { name: "Open ordinary Presenter" })).toBeVisible();
    expect(screen.getByText("Choose what your meeting shares")).toBeInTheDocument();
    expect(screen.getByText(/shows Presenter to everyone in the meeting/)).toBeInTheDocument();
    expect(screen.queryByText(/Share virtual screen/)).toBeNull();
  });

  it("adds the virtual-screen steps on KDE Plasma", async () => {
    desktop = "kde";
    await openDialog();
    expect(screen.getByText("Choose what your meeting shares")).toBeInTheDocument();
    expect(screen.getByText("KDE Plasma: share a virtual screen")).toBeInTheDocument();
  });

  it("offers source selection and manual redaction when same-display privacy is unavailable", async () => {
    capability.mockResolvedValue({
      support: "unsupported",
      reason: "No reliable native exclusion.",
    });
    const { user } = await openDialog(true);
    expect(await screen.findByText("Unsupported")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Check same-display visibility" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Redact answers in main window" }));
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    expect(openPrivate).not.toHaveBeenCalled();
  });

  it("offers no same-display test without organizer approval", async () => {
    await openDialog();
    expect(screen.getByText(/Available during an authorized live session/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Check same-display visibility" })).toBeNull();
    expect(capability).not.toHaveBeenCalled();
  });

  it("scopes KDE pinning and saved window rules to the exact private title", async () => {
    const { user } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    expect(screen.getByText("Keep Above Others")).toBeVisible();
    const summary = screen.getByText("Save KDE settings for this private window");
    const disclosure = summary.closest("details");
    if (!disclosure) throw new Error("Missing saved-rule disclosure");
    expect(disclosure).not.toHaveAttribute("open");
    await user.click(summary);
    const rule = within(disclosure);
    expect(rule.getByText("Window class (application)").closest("li")).toHaveTextContent(
      "Jugaad AI Private Presenter",
    );
    expect(rule.getByText("Exact Match")).toBeVisible();
    expect(rule.getByText("Skip switcher").closest("p")).toHaveTextContent("Apply Initially");
    expect(rule.getByText("Jugaad AI Presenter")).toBeVisible();
    expect(rule.getByText("Minimize to tray")).toBeVisible();
    expect(rule.getByText(/Check the audience view every time/)).toBeVisible();
    expect(verify).not.toHaveBeenCalled();
  });

  it("redacts the main answer immediately and closes an ordinary Presenter", async () => {
    const { user } = await openDialog();
    act(() => report({ phase: "open", error: null }));
    close.mockImplementationOnce(async () => {
      expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
      report({ phase: "closed", error: null });
      return true;
    });
    await user.click(screen.getByRole("button", { name: "Redact answers in main window" }));
    expect(close).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restore answers in main window" }));
    expect(screen.getByText("Real coaching answer in main window")).toBeInTheDocument();
  });

  it("minimizes to the tray only after ordinary Presenter opens successfully", async () => {
    const { user } = await openDialog();
    const button = screen.getByRole("button", { name: "Open ordinary Presenter" });
    open.mockResolvedValueOnce(false);
    await user.click(button);
    expect(hideMainToTray).not.toHaveBeenCalled();
    await user.click(button);
    await waitFor(() => expect(hideMainToTray).toHaveBeenCalledTimes(1));
    expect(close).not.toHaveBeenCalled();
  });

  it("keeps Presenter open and explains when the system tray is unavailable", async () => {
    hideMainToTray.mockResolvedValue({
      status: "unavailable",
      reason: "No system tray available.",
    });
    const { user } = await openDialog();
    await user.click(screen.getByRole("button", { name: "Open ordinary Presenter" }));
    expect(await screen.findByText("No system tray available.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Presenter view open" })).toBeVisible();
    expect(close).not.toHaveBeenCalled();
  });

  it("manually redacts and restores in the browser preview without native commands", async () => {
    native = false;
    const { user } = await openDialog();
    await user.click(screen.getByRole("button", { name: "Redact answers in main window" }));
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restore answers in main window" }));
    expect(screen.getByText("Real coaching answer in main window")).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    expect(capability).not.toHaveBeenCalled();
  });

  it("unmounts the main answer before opening and waits for preview confirmation and fresh approval", async () => {
    const { user } = await openDialog(true);
    expect(screen.getByText("Real coaching answer in main window")).toBeInTheDocument();
    openPrivate.mockImplementation(() => {
      expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
      report({ phase: "awaiting_verification", error: null, privacy: MANUAL });
    });
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    expect(openPrivate).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Hide from Screenshots and Screen Recordings")).toBeVisible();
    const show = screen.getByRole("button", { name: "Confirm preview and show answers" });
    expect(show).toBeDisabled();
    expect(verify).not.toHaveBeenCalled();
    expect(hideMainToTray).not.toHaveBeenCalled();
    await user.click(screen.getByRole("checkbox", { name: /^The organizer still approves/ }));
    await user.click(show);
    await waitFor(() => expect(verify).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(hideMainToTray).toHaveBeenCalledTimes(1));
    expect(refreshApproval).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Design a cache/ })).toBeVisible(),
    );
    expect(screen.getByRole("button", { name: "Stop generating" })).toBeVisible();
  });

  it("closes when rechecking approval fails and requires an explicit restore", async () => {
    const { user } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    refreshApproval.mockResolvedValue(false);
    await user.click(screen.getByRole("checkbox", { name: /^The organizer still approves/ }));
    await user.click(screen.getByRole("button", { name: "Confirm preview and show answers" }));
    expect(
      await screen.findByText("Approval could not be confirmed. Answers remain redacted."),
    ).toBeVisible();
    expect(verify).not.toHaveBeenCalled();
    expect(closePrivate).toHaveBeenCalled();
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restore answers in main window" }));
    expect(screen.getByText("Real coaching answer in main window")).toBeInTheDocument();
  });

  it("keeps answers redacted when the audience sees the test or visibility is uncertain", async () => {
    const { user } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    const confirm = screen.getByRole("checkbox", { name: /^The organizer still approves/ });
    const show = screen.getByRole("button", { name: "Confirm preview and show answers" });
    await user.click(confirm);
    expect(show).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Test is visible or I’m unsure" }));
    expect(screen.getByText("Answers remain redacted")).toBeVisible();
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    expect(confirm).not.toBeChecked();
    expect(confirm).toBeDisabled();
    expect(show).toBeDisabled();
    expect(close).not.toHaveBeenCalled();
    expect(refreshApproval).not.toHaveBeenCalled();
    expect(verify).not.toHaveBeenCalled();
    expect(hideMainToTray).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Check again" }));
    expect(confirm).toBeEnabled();
    expect(show).toBeDisabled();
  });

  it("rejects a pending verification when the audience check is reported as failed", async () => {
    let finishApproval!: (approved: boolean) => void;
    refreshApproval.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishApproval = resolve;
        }),
    );
    const { user } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    await user.click(screen.getByRole("checkbox", { name: /^The organizer still approves/ }));
    await user.click(screen.getByRole("button", { name: "Confirm preview and show answers" }));
    await waitFor(() => expect(refreshApproval).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole("button", { name: "Test is visible or I’m unsure" }));
    await act(async () => finishApproval(true));
    expect(screen.getByText("Answers remain redacted")).toBeVisible();
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    expect(verify).not.toHaveBeenCalled();
  });

  it("closes Presenter if failure is reported just after native verification starts", async () => {
    let finishVerification!: (verified: boolean) => void;
    verify.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishVerification = resolve;
        }),
    );
    const { user } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    await user.click(screen.getByRole("checkbox", { name: /^The organizer still approves/ }));
    await user.click(screen.getByRole("button", { name: "Confirm preview and show answers" }));
    await waitFor(() => expect(verify).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole("button", { name: "Test is visible or I’m unsure" }));
    await act(async () => finishVerification(true));
    expect(close).toHaveBeenCalledTimes(1);
    expect(hideMainToTray).not.toHaveBeenCalled();
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    expect(screen.getByRole("button", { name: "Restore answers in main window" })).toBeVisible();
  });

  it("keeps main answers redacted when approval is withdrawn with a window open", async () => {
    const { user, rerender } = await openDialog(true);
    await user.click(await screen.findByRole("button", { name: "Check same-display visibility" }));
    act(() => report({ phase: "open", error: null, privacy: MANUAL }));
    closePrivate.mockClear();
    rerender(<Harness approved={false} />);
    expect(approve()).toBe(false);
    expect(closePrivate).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Real coaching answer in main window")).toBeNull();
    expect(screen.getByRole("button", { name: "Restore answers in main window" })).toBeVisible();
  });
});
