import { useMutation, useQuery } from "@tanstack/react-query";
import { Monitor } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Checkbox } from "../../components/ui/form";
import { Badge, Banner, Spinner } from "../../components/ui/misc";
import { isTauri, native as nativeBridge } from "../../lib/native";
import { usePlatform } from "../../lib/platform";
import { presenterPrivacyCapability } from "../../lib/presenter";
import { connectPresenter, type PresenterState } from "./presenterSync";

interface PresenterControlProps {
  sessionId: string;
  available: boolean;
  privateApproved: boolean;
  screenshotAllowed?: boolean;
  answersRedacted: boolean;
  onAnswersRedacted: (redacted: boolean) => void;
  refreshApproval: () => Promise<boolean>;
}

function ShareSourceHelp({ kde }: { kde: boolean }) {
  return (
    <>
      <p className="font-medium">Choose what your meeting shares</p>
      <ul className="list-disc space-y-2 pl-5 text-muted">
        <li>
          Share a single window (for example your slides or editor) instead of the whole screen, or
          share a monitor that Presenter is not on.
        </li>
        <li>
          Sharing the screen or monitor that shows Presenter shows Presenter to everyone in the
          meeting.
        </li>
        <li>Check the meeting app’s sharing preview before you start.</li>
      </ul>
      {kde ? (
        <>
          <p className="font-medium">KDE Plasma: share a virtual screen</p>
          <ol className="list-decimal space-y-2 pl-5 text-muted">
            <li>
              Start screen sharing in your meeting app and choose <b>Share virtual screen</b> in the
              KDE picker.
            </li>
            <li>
              Open the title-bar menu of the app you want to share and use <b>Move to Screen</b> to
              move it to the virtual display. Keep the Jugaad windows on your physical display.
            </li>
            <li>
              Check the meeting app’s sharing preview. The virtual display exists only during the
              share.
            </li>
          </ol>
        </>
      ) : null}
    </>
  );
}

function KdePrivatePresenterHelp() {
  return (
    <>
      <ol className="list-decimal space-y-2 pl-5 text-muted">
        <li>In the meeting app, start sharing the intended physical display.</li>
        <li>
          Right-click the system title bar of <b>Jugaad AI Private Presenter</b>. Choose{" "}
          <b>Keep Above Others</b> to pin it while switching windows.
        </li>
        <li>
          From the same menu, open <b>More Actions</b> and turn on{" "}
          <b>Hide from Screenshots and Screen Recordings</b> (called <b>Hide from Screencast</b> on
          Plasma 6.6).
        </li>
        <li>
          If that option is missing or the audience still sees the test card, keep answers redacted.
        </li>
      </ol>
      <details className="rounded-lg border border-line p-3">
        <summary className="cursor-pointer font-medium">
          Save KDE settings for this private window
        </summary>
        <ol className="mt-2 list-decimal space-y-2 pl-5 text-muted">
          <li>
            In the private window’s title-bar menu, open <b>More Actions</b> and choose{" "}
            <b>Configure Special Window Settings</b>.
          </li>
          <li>
            Keep the detected <b>Window class (application)</b> and set <b>Window title</b> to{" "}
            <b>Jugaad AI Private Presenter</b>. Choose <b>Exact Match</b> for both.
          </li>
          <li>
            Choose <b>Add Properties</b> and add <b>Keep above other windows</b> and{" "}
            <b>Hide from screenshots and screen recordings</b>. Set both to <b>Apply Initially</b>{" "}
            and <b>Yes</b>, then save the rule.
          </li>
        </ol>
        <p className="mt-2">
          To keep Private Presenter out of Alt+Tab, add <b>Skip switcher</b> to this exact-title
          rule and set it to <b>Apply Initially</b> and <b>Yes</b>. Close and reopen Private
          Presenter to apply the rule. Its Task Manager entry provides access from the desktop
          panel.
        </p>
        <p className="mt-2">
          In the window list, <b>Jugaad AI Presenter</b> is the ordinary window. Use{" "}
          <b>Check same-display visibility</b> to open <b>Jugaad AI Private Presenter</b>. If you
          see <b>Jugaad AI</b> after a screenshot request, use <b>Minimize to tray</b> in the
          session window.
        </p>
        <p className="mt-2">
          Check the audience view every time you share, even with a saved rule.
        </p>
      </details>
    </>
  );
}

export function PresenterControl({
  sessionId,
  available,
  privateApproved,
  screenshotAllowed = false,
  answersRedacted,
  onAnswersRedacted,
  refreshApproval,
}: PresenterControlProps) {
  const native = isTauri();
  const connection = useRef<ReturnType<typeof connectPresenter> | null>(null);
  const approval = useRef(privateApproved);
  const screenshotPermission = useRef(screenshotAllowed);
  const previewVersion = useRef(0);
  const nativeVerificationVersion = useRef<number | null>(null);
  const [state, setState] = useState<PresenterState>({ phase: "connecting", error: null });
  const [openHelp, setOpenHelp] = useState(false);
  const [trayError, setTrayError] = useState<string | null>(null);
  const [previewCheck, setPreviewCheck] = useState<"unconfirmed" | "confirmed" | "failed">(
    "unconfirmed",
  );
  const platform = usePlatform();
  const kde = platform.data?.desktop === "kde";
  const capability = useQuery({
    queryKey: ["presenter-privacy-capability"],
    queryFn: presenterPrivacyCapability,
    enabled: native && privateApproved && openHelp,
    retry: false,
  });
  const verify = useMutation({
    mutationFn: async (version: number) => {
      const approved = await refreshApproval();
      if (version !== previewVersion.current) return false;
      if (!approved) {
        connection.current?.closePrivate();
        throw new Error("Approval could not be confirmed. Answers remain redacted.");
      }
      const presenter = connection.current;
      if (!presenter) return false;
      nativeVerificationVersion.current = version;
      return presenter.verifyPrivacy();
    },
    onSuccess: (verified, version) => {
      if (verified && version === previewVersion.current && connection.current) {
        void moveMainToTray();
      }
    },
  });

  useLayoutEffect(() => {
    approval.current = privateApproved;
    if (!available) void connection.current?.close();
    else if (!privateApproved) connection.current?.closePrivate();
  }, [available, privateApproved]);

  useLayoutEffect(() => {
    if (screenshotPermission.current === screenshotAllowed) return;
    screenshotPermission.current = screenshotAllowed;
    connection.current?.refreshScreenshotPermission();
  }, [screenshotAllowed]);

  useEffect(() => {
    if (!native) return;
    const presenter = connectPresenter(
      sessionId,
      setState,
      () => approval.current,
      () => screenshotPermission.current,
    );
    connection.current = presenter;
    return () => {
      connection.current = null;
      presenter.dispose();
    };
  }, [native, sessionId]);

  const presenterOpen = state.phase === "open";
  const canToggle = available && (state.phase === "closed" || presenterOpen);
  const canRestore = !native || state.phase === "closed";
  const canCloseWindow =
    native &&
    state.phase !== "closed" &&
    state.phase !== "closing" &&
    state.phase !== "connecting" &&
    state.phase !== "unavailable";
  const readyForPreview = answersRedacted && state.phase === "awaiting_verification";
  const warning = state.error ?? trayError;
  const canStartPrivate =
    privateApproved &&
    state.phase === "closed" &&
    capability.isSuccess &&
    capability.data.support !== "unsupported";

  async function toggle() {
    const presenter = connection.current;
    if (!presenter) return;
    if (presenterOpen) await presenter.close();
    else if ((await presenter.open()) && presenter === connection.current) await moveMainToTray();
  }

  async function moveMainToTray() {
    setOpenHelp(false);
    setTrayError(null);
    try {
      const result = await nativeBridge.hideMainToTray();
      if (result.status !== "hidden") setTrayError(result.reason);
    } catch {
      setTrayError("Could not minimize Jugaad to the system tray.");
    }
  }

  function startPrivate() {
    if (!canStartPrivate) return;
    resetPreviewCheck();
    // Commit removal of the main answer before requesting a private window from Rust.
    flushSync(() => onAnswersRedacted(true));
    void connection.current?.openPrivate();
  }

  function recheck() {
    resetPreviewCheck();
    void connection.current?.redactPrivacy();
  }

  function resetPreviewCheck(result: "unconfirmed" | "failed" = "unconfirmed") {
    previewVersion.current += 1;
    setPreviewCheck(result);
    verify.reset();
  }

  function failPreviewCheck() {
    const verificationStarted = nativeVerificationVersion.current === previewVersion.current;
    resetPreviewCheck("failed");
    // The native call can start just before React removes the previous preview controls.
    if (verificationStarted) void connection.current?.close();
  }

  function redactAnswers() {
    flushSync(() => onAnswersRedacted(true));
    if (canCloseWindow) void connection.current?.close();
  }

  async function restoreAnswers() {
    if (!native || (await connection.current?.close())) onAnswersRedacted(false);
  }

  return (
    <>
      <Button size="sm" onClick={() => setOpenHelp(true)}>
        <Monitor className="h-4 w-4" aria-hidden />
        {answersRedacted
          ? "Presenter privacy controls"
          : presenterOpen
            ? "Presenter view open"
            : "Presenter view"}
      </Button>
      {!openHelp && warning ? (
        <span role="alert" className="text-xs text-danger">
          {warning}
        </span>
      ) : null}
      <Dialog
        open={openHelp}
        onOpenChange={setOpenHelp}
        title="Presenter window"
        description={
          answersRedacted
            ? "The main window shows your questions and capture controls. Its AI answers are redacted."
            : "Ordinary Presenter shows the selected question and AI answer in a separate window. A share that includes that window or its display can show the answers to your audience."
        }
        footer={
          native && !answersRedacted ? (
            <Button onClick={() => void toggle()} disabled={!canToggle}>
              {presenterOpen ? "Close ordinary Presenter" : "Open ordinary Presenter"}
            </Button>
          ) : undefined
        }
      >
        <div className="space-y-3 text-sm">
          {native ? (
            <>
              {state.error ? <Banner title="Presenter window">{state.error}</Banner> : null}
              {!answersRedacted && (state.phase === "closed" || state.phase === "connecting") ? (
                <div className="space-y-3 border-b border-line pb-3">
                  <p className="font-medium">Same-display privacy</p>
                  {privateApproved ? (
                    capability.isPending ? (
                      <Spinner label="Checking same-display privacy" />
                    ) : capability.isError ? (
                      <Banner
                        title="Could not check same-display privacy"
                        action={
                          <Button size="sm" onClick={() => void capability.refetch()}>
                            Retry
                          </Button>
                        }
                      />
                    ) : (
                      <>
                        <Badge
                          tone={
                            capability.data.support === "native"
                              ? "accent"
                              : capability.data.support === "manual"
                                ? "warn"
                                : "neutral"
                          }
                        >
                          {
                            {
                              native: "Native support",
                              manual: "Manual setup",
                              unsupported: "Unsupported",
                            }[capability.data.support]
                          }
                        </Badge>
                        <p className="text-muted">{capability.data.reason}</p>
                        {canStartPrivate ? (
                          <Button variant="primary" onClick={startPrivate}>
                            Check same-display visibility
                          </Button>
                        ) : null}
                      </>
                    )
                  ) : (
                    <p className="text-muted">
                      Available during an authorized live session with the organizer’s approval to
                      omit Presenter from the physical-display share.
                    </p>
                  )}
                </div>
              ) : null}
              {!answersRedacted ? <ShareSourceHelp kde={kde} /> : null}
            </>
          ) : (
            <p className="text-muted">The presenter window is available in the desktop app.</p>
          )}
          {!answersRedacted ? (
            <Button onClick={redactAnswers}>Redact answers in main window</Button>
          ) : (
            <div className="space-y-3 border-t border-line pt-3">
              {readyForPreview ? (
                <>
                  <p className="font-medium">Verify the audience preview</p>
                  {state.privacy?.support === "manual" ? (
                    <KdePrivatePresenterHelp />
                  ) : state.privacy?.support === "native" ? (
                    <p className="text-muted">
                      Jugaad asks Windows to keep Private Presenter above ordinary windows. Check
                      what your audience can see before showing answers.
                    </p>
                  ) : null}
                  <p className="text-muted">
                    Check the share on your phone or in the actual audience view. Look for the
                    <b> Presenter visibility test</b> card on the intended physical display.
                  </p>
                  <p className="text-muted">
                    If the session window moves to the tray after confirmation, choose{" "}
                    <b>Open Jugaad</b> to bring it back.
                  </p>
                  {previewCheck === "failed" ? (
                    <Banner
                      tone="warn"
                      title="Answers remain redacted"
                      action={
                        <Button size="sm" onClick={() => resetPreviewCheck()}>
                          Check again
                        </Button>
                      }
                    >
                      The test is still open. Check the audience view again when you are ready.
                    </Banner>
                  ) : (
                    <div className="space-y-2 rounded-lg border border-warn/40 bg-warn/10 p-3">
                      <p className="font-medium">
                        If the audience sees the test, the audience can see Presenter.
                      </p>
                      <Button onClick={failPreviewCheck}>Test is visible or I’m unsure</Button>
                    </div>
                  )}
                  <Checkbox
                    checked={previewCheck === "confirmed"}
                    onChange={(checked) => setPreviewCheck(checked ? "confirmed" : "unconfirmed")}
                    disabled={!privateApproved || previewCheck === "failed" || verify.isPending}
                  >
                    The organizer still approves. I checked that the audience sees the intended
                    physical display and the test card is absent. I will keep this share source and
                    capture method.
                  </Checkbox>
                  <Button
                    variant="primary"
                    disabled={!privateApproved || previewCheck !== "confirmed" || verify.isPending}
                    onClick={() => verify.mutate(previewVersion.current)}
                  >
                    Confirm preview and show answers
                  </Button>
                </>
              ) : presenterOpen && state.privacy ? (
                <>
                  <p className="text-muted">
                    Redact and recheck before changing the share source or capture method, or close
                    private Presenter if approval is withdrawn.
                  </p>
                  <Button onClick={recheck}>Redact and recheck</Button>
                </>
              ) : canRestore ? (
                <>
                  <p className="text-muted">
                    Restoring displays answers in the main window. Check what your audience can see
                    first.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {canStartPrivate ? (
                      <Button onClick={startPrivate}>Check same-display visibility</Button>
                    ) : null}
                    <Button onClick={() => void restoreAnswers()}>
                      Restore answers in main window
                    </Button>
                  </div>
                </>
              ) : state.error ? null : (
                <Spinner label="Updating Presenter" />
              )}
              {canCloseWindow ? (
                <Button size="sm" onClick={() => void connection.current?.close()}>
                  {state.privacy ? "Close private Presenter" : "Close ordinary Presenter"}
                </Button>
              ) : null}
              {verify.isError ? (
                <Banner title="Could not verify approval">{verify.error.message}</Banner>
              ) : null}
            </div>
          )}
        </div>
      </Dialog>
    </>
  );
}
