import type { SnapshotOut } from "@jugaad/contracts";
import { Camera, FileImage, ShieldAlert } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Textarea } from "../../components/ui/form";
import { Banner } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import {
  canCaptureScreen,
  captureScreen,
  SnapshotPickError,
  SNAPSHOT_TYPES,
  validateImageBlob,
  type PickedImage,
} from "../../lib/screenshot";

function formatBytes(n: number): string {
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`;
}

const ORIGIN_LABEL: Record<PickedImage["origin"], string> = {
  screen: "screen capture",
  file: "image file",
  paste: "pasted image",
};

type ScreenshotOperation = { cancelled: boolean };

/** Local preview only: an object URL revoked when the preview goes away. */
function PreviewImage({ image }: { image: PickedImage }) {
  const imgRef = useRef<HTMLImageElement>(null);
  // Created and revoked inside one effect (safe under StrictMode's double run).
  useEffect(() => {
    const url = URL.createObjectURL(image.blob);
    if (imgRef.current) imgRef.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [image.blob]);
  const [dims, setDims] = useState<{ w: number; h: number } | null>(null);
  return (
    <>
      <img
        ref={imgRef}
        alt="Screenshot preview"
        onLoad={(e) =>
          setDims({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })
        }
        className="max-h-[45vh] w-full rounded-lg border border-line bg-bg object-contain"
      />
      <p className="text-xs text-muted">
        {dims ? `${dims.w}×${dims.h} px · ` : ""}
        {formatBytes(image.blob.size)} · {ORIGIN_LABEL[image.origin]}
      </p>
    </>
  );
}

/**
 * Two steps: choose a source, then preview. Nothing is uploaded until the user
 * presses Attach on the preview; Cancel discards the image in the app.
 */
export function SnapshotDialog({
  open,
  onOpenChange,
  sessionId,
  providerMode,
  initial,
  blocked,
  onAsk,
  onAttached,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  sessionId: string;
  providerMode: "mock" | "real";
  /** Pre-selected image (paste); skips straight to the preview. */
  initial: PickedImage | null;
  blocked: string | null;
  /** Presenter-origin preview submits one question directly. */
  onAsk: ((snapshot: SnapshotOut, question: string) => boolean) | null;
  onAttached: (snap: SnapshotOut) => void;
}) {
  // Fresh state per opening: the parent remounts this dialog (key) each time it opens.
  const [picked, setPicked] = useState<PickedImage | null>(initial);
  const [notice, setNotice] = useState<{ tone: "warn" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [question, setQuestion] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const questionId = useId();
  const operation = useRef<ScreenshotOperation | null>(null);
  const allowed = useRef(false);

  useLayoutEffect(() => {
    allowed.current = open && blocked === null;
    if (!allowed.current && operation.current) operation.current.cancelled = true;
    return () => {
      allowed.current = false;
    };
  }, [open, blocked]);

  useLayoutEffect(
    () => () => {
      operation.current = null;
    },
    [],
  );

  function begin(): ScreenshotOperation | null {
    if (operation.current || !allowed.current) return null;
    const ticket = { cancelled: false };
    operation.current = ticket;
    setBusy(true);
    setNotice(null);
    return ticket;
  }

  function mayComplete(ticket: ScreenshotOperation): boolean {
    return operation.current === ticket && !ticket.cancelled && allowed.current;
  }

  function finish(ticket: ScreenshotOperation) {
    if (operation.current !== ticket) return;
    operation.current = null;
    setBusy(false);
  }

  const accept = (img: PickedImage) => {
    const problem = validateImageBlob(img.blob);
    if (problem) {
      setNotice({ tone: "danger", text: problem });
      return;
    }
    setNotice(null);
    setPicked(img);
  };

  const close = () => {
    operation.current = null;
    setBusy(false);
    setPicked(null); // discard: the image is dropped from the app
    onOpenChange(false);
  };

  const capture = async () => {
    const ticket = begin();
    if (!ticket) return;
    try {
      const screenshot = await captureScreen();
      if (mayComplete(ticket)) accept(screenshot);
    } catch (e) {
      if (!mayComplete(ticket)) return;
      const cancelled = e instanceof SnapshotPickError && e.cancelled;
      setNotice({
        tone: cancelled ? "warn" : "danger",
        text: e instanceof Error ? e.message : "Screenshot failed.",
      });
    } finally {
      finish(ticket);
    }
  };

  const submit = async () => {
    if (!picked) return;
    const ticket = begin();
    if (!ticket) return;
    let uploaded: SnapshotOut | null = null;
    try {
      uploaded = await api.submitSnapshot(sessionId, picked.blob);
      if (!mayComplete(ticket)) return;
      if (onAsk) {
        if (!onAsk(uploaded, question)) {
          setNotice({
            tone: "danger",
            text: "Could not send the screenshot question. Check your session connection and retry.",
          });
          return;
        }
      } else {
        onAttached(uploaded);
      }
      uploaded = null;
      close();
    } catch (e) {
      if (mayComplete(ticket)) setNotice({ tone: "danger", text: describeError(e) });
    } finally {
      if (uploaded) void api.deleteSnapshot(sessionId, uploaded.id).catch(() => undefined);
      finish(ticket);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => (o ? onOpenChange(true) : close())}
      title={
        picked ? "Preview screenshot" : onAsk ? "Screenshot for Presenter" : "Attach a screenshot"
      }
      description={
        picked
          ? onAsk
            ? "Review the image before asking about it. The preview is open in the main Jugaad window."
            : "Check the whole image before attaching. Only this image is sent."
          : onAsk
            ? "Jugaad opened the main window for this screenshot. Check what your audience can see before choosing an image."
            : "Attach one image to your next question. You will preview it first; nothing is captured automatically."
      }
      footer={
        picked ? (
          <>
            <Button variant="ghost" onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={() => void submit()}
              disabled={busy || blocked !== null}
            >
              {onAsk
                ? busy
                  ? "Sending…"
                  : "Ask about screenshot"
                : busy
                  ? "Attaching…"
                  : "Attach to next question"}
            </Button>
          </>
        ) : (
          <Button variant="ghost" onClick={close}>
            Close
          </Button>
        )
      }
    >
      <div className="space-y-3">
        {blocked ? <Banner title="Screenshot unavailable">{blocked}</Banner> : null}
        {notice ? (
          <Banner tone={notice.tone} title={notice.tone === "warn" ? "No screenshot" : "Problem"}>
            {notice.text}
          </Banner>
        ) : null}
        {picked ? (
          <>
            <PreviewImage image={picked} />
            {picked.savedPath ? (
              <p className="text-xs text-muted">
                Your desktop saved a copy at <span className="font-mono">{picked.savedPath}</span>.
                Jugaad does not delete or upload that file.
              </p>
            ) : null}
            <div className="flex gap-2 rounded-lg bg-raised p-3 text-xs text-muted">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-warn" aria-hidden />
              <p>
                Look for private information — notifications, other tabs, names, messages.
                {providerMode === "real"
                  ? " The whole image is sent to the configured AI provider."
                  : " Mock mode cannot read images: you will get a note instead of an analysis."}{" "}
                The server keeps it in memory for up to 15 minutes and never saves it.
              </p>
            </div>
            {onAsk ? (
              <Field
                label="Question about this screenshot (optional)"
                htmlFor={questionId}
                hint="Leave blank for an explanation and an answer to any visible question."
              >
                <Textarea
                  id={questionId}
                  value={question}
                  maxLength={2000}
                  disabled={busy || blocked !== null}
                  onChange={(event) => setQuestion(event.target.value)}
                />
              </Field>
            ) : null}
          </>
        ) : (
          <div className="flex flex-wrap gap-2">
            {canCaptureScreen() ? (
              <Button onClick={() => void capture()} disabled={busy || blocked !== null}>
                <Camera className="h-4 w-4" aria-hidden />
                {busy ? "Waiting for your selection…" : "Capture screen…"}
              </Button>
            ) : null}
            <Button onClick={() => fileRef.current?.click()} disabled={busy || blocked !== null}>
              <FileImage className="h-4 w-4" aria-hidden /> Choose image file…
            </Button>
            <input
              ref={fileRef}
              type="file"
              accept={SNAPSHOT_TYPES.join(",")}
              className="sr-only"
              aria-label="Image file"
              tabIndex={-1}
              disabled={busy || blocked !== null}
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) accept({ blob: f, origin: "file" });
              }}
            />
            <p className="w-full text-xs text-muted">
              You can also paste an image into the question box. Capture uses your desktop&apos;s
              own screenshot dialog, where you choose what to include or cancel.
            </p>
          </div>
        )}
      </div>
    </Dialog>
  );
}
