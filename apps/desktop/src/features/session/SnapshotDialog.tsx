import type { SnapshotOut } from "@jugaad/contracts";
import { Camera, FileImage, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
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
  onAttached,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  sessionId: string;
  providerMode: "mock" | "real";
  /** Pre-selected image (paste); skips straight to the preview. */
  initial: PickedImage | null;
  onAttached: (snap: SnapshotOut) => void;
}) {
  // Fresh state per opening: the parent remounts this dialog (key) each time it opens.
  const [picked, setPicked] = useState<PickedImage | null>(initial);
  const [notice, setNotice] = useState<{ tone: "warn" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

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
    setPicked(null); // discard: the image is dropped from the app
    onOpenChange(false);
  };

  const capture = async () => {
    setBusy(true);
    setNotice(null);
    try {
      accept(await captureScreen());
    } catch (e) {
      const cancelled = e instanceof SnapshotPickError && e.cancelled;
      setNotice({
        tone: cancelled ? "warn" : "danger",
        text: e instanceof Error ? e.message : "Screenshot failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  const attach = async () => {
    if (!picked) return;
    setBusy(true);
    setNotice(null);
    try {
      const snap = await api.submitSnapshot(sessionId, picked.blob);
      onAttached(snap);
      setPicked(null);
      onOpenChange(false);
    } catch (e) {
      setNotice({ tone: "danger", text: describeError(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => (o ? onOpenChange(true) : close())}
      title={picked ? "Preview screenshot" : "Attach a screenshot"}
      description={
        picked
          ? "Check the whole image before attaching. Only this image is sent."
          : "Attach one image to your next question. You will preview it first; nothing is captured automatically."
      }
      footer={
        picked ? (
          <>
            <Button variant="ghost" onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => void attach()} disabled={busy}>
              {busy ? "Attaching…" : "Attach to next question"}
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
          </>
        ) : (
          <div className="flex flex-wrap gap-2">
            {canCaptureScreen() ? (
              <Button onClick={() => void capture()} disabled={busy}>
                <Camera className="h-4 w-4" aria-hidden />
                {busy ? "Waiting for your selection…" : "Capture screen…"}
              </Button>
            ) : null}
            <Button onClick={() => fileRef.current?.click()} disabled={busy}>
              <FileImage className="h-4 w-4" aria-hidden /> Choose image file…
            </Button>
            <input
              ref={fileRef}
              type="file"
              accept={SNAPSHOT_TYPES.join(",")}
              className="sr-only"
              aria-label="Image file"
              tabIndex={-1}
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
