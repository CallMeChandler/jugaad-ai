import { Monitor } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Banner } from "../../components/ui/misc";
import { isTauri } from "../../lib/native";
import { usePlatform } from "../../lib/platform";
import { connectPresenter, type PresenterState } from "./presenterSync";

export function PresenterControl({ sessionId }: { sessionId: string }) {
  const native = isTauri();
  const connection = useRef<ReturnType<typeof connectPresenter> | null>(null);
  const [state, setState] = useState<PresenterState>({ phase: "connecting", error: null });
  const [openHelp, setOpenHelp] = useState(false);
  const platform = usePlatform();
  const kde = platform.data?.desktop === "kde";

  useEffect(() => {
    if (!native) return;
    const presenter = connectPresenter(sessionId, setState);
    connection.current = presenter;
    return () => {
      connection.current = null;
      presenter.dispose();
    };
  }, [native, sessionId]);

  const presenterOpen = state.phase === "open";
  const canToggle = state.phase === "closed" || presenterOpen;

  async function toggle() {
    if (presenterOpen) await connection.current?.close();
    else if (await connection.current?.open()) setOpenHelp(false);
  }

  return (
    <>
      <Button size="sm" onClick={() => setOpenHelp(true)}>
        <Monitor className="h-4 w-4" aria-hidden />
        {presenterOpen ? "Presenter view open" : "Presenter view"}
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
        description="Open a separate read-only window with the selected question and AI answer. They are visible when you share the presenter window or its display."
        footer={
          native ? (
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
        {native ? (
          <div className="space-y-3 text-sm">
            <p className="font-medium">Choose what your meeting shares</p>
            <ul className="list-disc space-y-2 pl-5 text-muted">
              <li>
                Share a single window (for example your slides or editor) instead of the whole
                screen, or share a monitor that Presenter is not on.
              </li>
              <li>
                Sharing the screen or monitor that shows Presenter shows Presenter to everyone in
                the meeting.
              </li>
              <li>Check the meeting app’s sharing preview before you start.</li>
            </ul>
            {kde ? (
              <>
                <p className="font-medium">KDE Plasma: share a virtual screen</p>
                <ol className="list-decimal space-y-2 pl-5 text-muted">
                  <li>
                    Start screen sharing in your meeting app and choose <b>Share virtual screen</b>{" "}
                    in the KDE picker.
                  </li>
                  <li>
                    Open the title-bar menu of the app you want to share and use{" "}
                    <b>Move to Screen</b> to move it to the virtual display. Keep the Jugaad windows
                    on your physical display.
                  </li>
                  <li>
                    Check the meeting app’s sharing preview. The virtual display exists only during
                    the share.
                  </li>
                </ol>
              </>
            ) : null}
            {state.error ? <Banner title="Presenter window">{state.error}</Banner> : null}
          </div>
        ) : (
          <p className="text-sm text-muted">
            The presenter window is available in the desktop app.
          </p>
        )}
      </Dialog>
    </>
  );
}
