import type { AnswerStyle, SnapshotOut } from "@jugaad/contracts";
import { ImagePlus, Send, TriangleAlert, X } from "lucide-react";
import { useEffect, useEffectEvent, useId, useRef, useState, type FormEvent } from "react";

import { Button } from "../../components/ui/button";
import { Select } from "../../components/ui/form";
import { api } from "../../lib/api";
import { isTauri } from "../../lib/native";
import { onPresenterScreenshotRequested } from "../../lib/presenter";
import { imageFromClipboard, type PickedImage } from "../../lib/screenshot";
import { useSession } from "../../store/session";
import { STYLE_OPTIONS } from "./labels";
import { SnapshotDialog } from "./SnapshotDialog";

const draftKey = (sessionId: string) => `jugaad.draft.${sessionId}`;
const DEFAULT_SCREENSHOT_QUESTION =
  "Analyze the screenshot. Explain the key information and answer any question it shows. For coding or design tasks, include the approach, implementation, and complexity where relevant.";

function isConnectedSession(sessionId: string): boolean {
  const { view, conn } = useSession.getState();
  return (
    conn === "open" &&
    view?.sessionId === sessionId &&
    view.state?.status !== "ended" &&
    view.state?.status !== "failed"
  );
}

/**
 * Typed question input. Draft text is kept in sessionStorage (cleared when the app
 * closes). An optional screenshot, chosen and previewed by the user, is attached to
 * the next question only.
 */
export function Composer({
  sessionId,
  disabled,
  snapshotBlocked = null,
  presenterScreenshotAllowed = false,
  providerMode = "mock",
}: {
  sessionId: string;
  disabled: boolean;
  /** Why screenshots are not allowed in this session (null = allowed). */
  snapshotBlocked?: string | null;
  presenterScreenshotAllowed?: boolean;
  providerMode?: "mock" | "real";
}) {
  const ask = useSession((s) => s.ask);
  const commandError = useSession((s) => s.lastCommandError);
  const [text, setText] = useState(() => sessionStorage.getItem(draftKey(sessionId)) ?? "");
  const [style, setStyle] = useState<AnswerStyle | "auto">("auto");
  const [attached, setAttached] = useState<SnapshotOut | null>(null);
  const [snapOpen, setSnapOpen] = useState(false);
  const [snapKey, setSnapKey] = useState(0);
  const [pasted, setPasted] = useState<PickedImage | null>(null);
  const [fromPresenter, setFromPresenter] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);
  const blockedId = useId();

  const previewBlock =
    snapshotBlocked ??
    (disabled
      ? "Reconnect to the session before using a screenshot."
      : fromPresenter && !presenterScreenshotAllowed
        ? "Screenshot questions are unavailable for this session."
        : null);

  const openPresenterScreenshot = useEffectEvent(({ session_id }: { session_id: string }) => {
    if (session_id !== sessionId) return;
    if (
      disabled ||
      snapshotBlocked ||
      !presenterScreenshotAllowed ||
      !isConnectedSession(sessionId)
    ) {
      setRequestError(snapshotBlocked ?? "Screenshot questions are unavailable for this session.");
      return;
    }
    setRequestError(null);
    if (snapOpen) return;
    setFromPresenter(true);
    setPasted(null);
    setSnapKey((key) => key + 1);
    setSnapOpen(true);
  });

  useEffect(() => {
    if (!isTauri()) return;
    let live = true;
    let unlisten: (() => void) | undefined;
    void onPresenterScreenshotRequested((event) => {
      if (live) openPresenterScreenshot(event);
    }).then(
      (stop) => {
        if (live) unlisten = stop;
        else stop();
      },
      () => {
        if (live) setRequestError("Could not receive Presenter screenshot requests.");
      },
    );
    return () => {
      live = false;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    if (text) sessionStorage.setItem(draftKey(sessionId), text);
    else sessionStorage.removeItem(draftKey(sessionId));
  }, [text, sessionId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA");
      if (e.key === "/" && !typing) {
        e.preventDefault();
        ref.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || disabled) return;
    if (ask(q, style === "auto" ? null : style, undefined, attached?.id)) {
      setText("");
      // One question per attachment; the server keeps it (memory only) for regenerate.
      setAttached(null);
    }
  };

  const removeAttachment = () => {
    if (attached) void api.deleteSnapshot(sessionId, attached.id).catch(() => undefined);
    setAttached(null);
  };

  function askFromPreview(screenshot: SnapshotOut, question: string): boolean {
    return (
      previewBlock === null &&
      isConnectedSession(sessionId) &&
      ask(
        question.trim() || DEFAULT_SCREENSHOT_QUESTION,
        style === "auto" ? null : style,
        undefined,
        screenshot.id,
      )
    );
  }

  return (
    <form onSubmit={submit} className="border-t border-line bg-surface px-5 py-3">
      {requestError || commandError ? (
        <p role="alert" className="mb-2 flex items-start gap-1.5 text-xs text-warn">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {requestError ?? commandError}
        </p>
      ) : null}
      {attached ? (
        <div className="mb-2 flex items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 rounded-md border border-accent/50 bg-accent/10 px-2 py-1 text-fg">
            <ImagePlus className="h-3.5 w-3.5" aria-hidden />
            Screenshot attached · {attached.width}×{attached.height} · sent with your next question
          </span>
          <button
            type="button"
            onClick={removeAttachment}
            className="inline-flex items-center gap-1 rounded px-1.5 py-1 text-muted hover:bg-raised hover:text-fg"
            aria-label="Remove attached screenshot"
          >
            <X className="h-3.5 w-3.5" aria-hidden /> Remove
          </button>
        </div>
      ) : null}
      <div className="session-composer__controls flex flex-wrap items-end gap-2">
        <label htmlFor="composer" className="sr-only">
          Type a question
        </label>
        <textarea
          id="composer"
          ref={ref}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onPaste={(e) => {
            const img = imageFromClipboard(e.clipboardData);
            if (!img || snapshotBlocked || disabled) return;
            e.preventDefault();
            setRequestError(null);
            setFromPresenter(false);
            setPasted({ blob: img, origin: "paste" });
            setSnapKey((k) => k + 1);
            setSnapOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          rows={2}
          maxLength={2000}
          placeholder={
            disabled
              ? "Waiting for connection… (your text is kept)"
              : "Type a question… (Enter to ask, Shift+Enter for a new line, / to focus)"
          }
          className="min-h-11 min-w-0 flex-1 resize-none rounded-lg border border-line bg-bg px-3 py-2 text-sm placeholder:text-muted/70"
        />
        <Button
          type="button"
          onClick={() => {
            setRequestError(null);
            setFromPresenter(false);
            setPasted(null);
            setSnapKey((k) => k + 1);
            setSnapOpen(true);
          }}
          disabled={disabled || snapshotBlocked !== null}
          aria-describedby={snapshotBlocked ? blockedId : undefined}
          title={snapshotBlocked ?? "Attach a screenshot you choose and preview"}
        >
          <ImagePlus className="h-4 w-4" aria-hidden /> Screenshot
        </Button>
        <label htmlFor="composer-style" className="sr-only">
          Answer style
        </label>
        <Select
          id="composer-style"
          value={style}
          onChange={(e) => setStyle(e.target.value as AnswerStyle | "auto")}
          className="w-36"
        >
          <option value="auto">Auto style</option>
          {STYLE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
        <Button type="submit" variant="primary" disabled={disabled || !text.trim()}>
          <Send className="h-4 w-4" aria-hidden /> Ask
        </Button>
      </div>
      {snapshotBlocked ? (
        <p id={blockedId} className="sr-only">
          {snapshotBlocked}
        </p>
      ) : null}
      <SnapshotDialog
        key={snapKey}
        open={snapOpen}
        onOpenChange={setSnapOpen}
        sessionId={sessionId}
        providerMode={providerMode}
        initial={pasted}
        blocked={previewBlock}
        onAsk={fromPresenter ? askFromPreview : null}
        onAttached={(snap) => {
          if (attached && attached.id !== snap.id)
            void api.deleteSnapshot(sessionId, attached.id).catch(() => undefined);
          setAttached(snap);
          ref.current?.focus();
        }}
      />
    </form>
  );
}
