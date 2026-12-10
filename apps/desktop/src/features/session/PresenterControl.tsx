import { useMutation, useQuery } from "@tanstack/react-query";
import { Monitor } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Checkbox } from "../../components/ui/form";
import { Badge, Banner, Spinner } from "../../components/ui/misc";
import { isTauri } from "../../lib/native";
import { usePlatform } from "../../lib/platform";
import { presenterPrivacyCapability } from "../../lib/presenter";
import { connectPresenter, type PresenterState } from "./presenterSync";

interface PresenterControlProps {
  sessionId: string;
  available: boolean;
  privateApproved: boolean;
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

export function PresenterControl({
  sessionId,
  available,
  privateApproved,
  answersRedacted,
  onAnswersRedacted,
  refreshApproval,
}: PresenterControlProps) {
  const native = isTauri();
  const connection = useRef<ReturnType<typeof connectPresenter> | null>(null);
  const approval = useRef(privateApproved);
  const [state, setState] = useState<PresenterState>({ phase: "connecting", error: null });
  const [openHelp, setOpenHelp] = useState(false);
  const [previewConfirmed, setPreviewConfirmed] = useState(false);
  const platform = usePlatform();
  const kde = platform.data?.desktop === "kde";
  const capability = useQuery({
    queryKey: ["presenter-privacy-capability"],
    queryFn: presenterPrivacyCapability,
    enabled: native && privateApproved && openHelp,
    retry: false,
  });
  const verify = useMutation({
    mutationFn: async () => {
      if (!(await refreshApproval())) {
        connection.current?.closePrivate();
        throw new Error("Approval could not be confirmed. Answers remain redacted.");
      }
      return connection.current?.verifyPrivacy();
    },
    onSuccess: (verified) => {
      if (verified) setOpenHelp(false);
    },
  });

  useLayoutEffect(() => {
    approval.current = privateApproved;
    if (!available) void connection.current?.close();
    else if (!privateApproved) connection.current?.closePrivate();
  }, [available, privateApproved]);

  useEffect(() => {
    if (!native) return;
    const presenter = connectPresenter(sessionId, setState, () => approval.current);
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
  const canStartPrivate =
    privateApproved &&
    state.phase === "closed" &&
    capability.isSuccess &&
    capability.data.support !== "unsupported";

  async function toggle() {
    if (presenterOpen) await connection.current?.close();
    else if (await connection.current?.open()) setOpenHelp(false);
  }

  function startPrivate() {
    if (!canStartPrivate) return;
    setPreviewConfirmed(false);
    verify.reset();
    // Commit removal of the main answer before requesting a private window from Rust.
    flushSync(() => onAnswersRedacted(true));
    void connection.current?.openPrivate();
  }

  function recheck() {
    setPreviewConfirmed(false);
    verify.reset();
    void connection.current?.redactPrivacy();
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
      {!openHelp && state.error ? (
        <span role="alert" className="text-xs text-danger">
          {state.error}
        </span>
      ) : null}
      <Dialog
        open={openHelp}
        onOpenChange={setOpenHelp}
        title="Presenter window"
        description={
          answersRedacted
            ? "The main window shows your questions and capture controls. Its AI answers are redacted."
            : "Open a separate read-only window with the selected question and AI answer. They are visible when you share the presenter window or its display."
        }
        footer={
          native && !answersRedacted ? (
            <Button
              variant={presenterOpen ? "secondary" : "primary"}
              onClick={() => void toggle()}
              disabled={!canToggle}
            >
              {presenterOpen ? "Close presenter window" : "Open presenter window"}
            </Button>
          ) : undefined
        }
      >
        <div className="space-y-3 text-sm">
          {native ? (
            <>
              {!answersRedacted ? <ShareSourceHelp kde={kde} /> : null}
              {state.error ? <Banner title="Presenter window">{state.error}</Banner> : null}
              {!answersRedacted && (state.phase === "closed" || state.phase === "connecting") ? (
                <div className="space-y-3 border-t border-line pt-3">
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
                          <Button onClick={startPrivate}>Check same-display visibility</Button>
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
                    <p className="text-muted">
                      In Presenter’s title-bar menu, open <b>More Actions</b> and select{" "}
                      <b>Hide from Screenshots and Screen Recordings</b> (called{" "}
                      <b>Hide from Screencast</b> on Plasma 6.6).
                    </p>
                  ) : null}
                  <p className="text-muted">
                    Check your meeting app’s audience preview. It should show the physical display
                    you mean to share without the <b>Presenter visibility test</b> window. If the
                    test is visible or you cannot check the preview, keep the answers redacted.
                  </p>
                  <Checkbox
                    checked={previewConfirmed}
                    onChange={setPreviewConfirmed}
                    disabled={!privateApproved || verify.isPending}
                  >
                    The organizer still approves. I checked that the audience sees the intended
                    physical display without Presenter and will keep this share source and capture
                    method.
                  </Checkbox>
                  <Button
                    variant="primary"
                    disabled={!privateApproved || !previewConfirmed || verify.isPending}
                    onClick={() => verify.mutate()}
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
                  {state.privacy ? "Close private Presenter" : "Close presenter window"}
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
