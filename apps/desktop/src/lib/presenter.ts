import type { AudioSource, QuestionKind } from "@jugaad/contracts";
import { Channel, invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

/** Limits enforced again in Rust (`presenter.rs`). */
export const MAX_TRANSCRIPT_LINES = 8;
export const MAX_TRANSCRIPT_LINE_BYTES = 1024;

export interface PresenterTranscriptLine {
  source: AudioSource;
  speaker: "interviewer" | "candidate" | "unknown";
  text: string;
  /** Still being transcribed; the text can change. */
  partial: boolean;
}

export interface PresenterFrame {
  question: string | null;
  screenshot_allowed?: boolean;
  question_info?: {
    origin: "detected" | "manual";
    kind: QuestionKind;
    is_follow_up: boolean;
  } | null;
  /** Capture state mirrored from the session window, which owns capture. */
  listening?: {
    capture_active: boolean;
    sources: AudioSource[];
    auto_suggest: boolean;
  } | null;
  /** Most recent transcript lines, oldest first. */
  transcript?: PresenterTranscriptLine[];
  answer: {
    markdown: string;
    status: "streaming" | "completed" | "cancelled" | "failed";
    model_label: string;
    is_mock: boolean;
    /** Short failure reason when status is "failed". */
    error: string | null;
  } | null;
}

export const emptyPresenterFrame = (): PresenterFrame => ({
  question: null,
  question_info: null,
  answer: null,
  listening: null,
  transcript: [],
});

export interface PresenterSnapshot {
  revision: number;
  frame: PresenterFrame;
  privacy_preview?: boolean;
}

export interface PresenterPrivacyCapability {
  support: "native" | "manual" | "unsupported";
  reason: string;
}

interface PresenterClosed {
  session_id: string;
}

export const presenterSnapshot = () => invoke<PresenterSnapshot | null>("presenter_snapshot");

export const requestPresenterScreenshot = () => invoke<null>("presenter_request_screenshot");

export const onPresenterScreenshotRequested = (receive: (event: { session_id: string }) => void) =>
  listen<{ session_id: string }>(
    "presenter://screenshot-requested",
    ({ payload }) => receive(payload),
    { target: { kind: "WebviewWindow", label: "main" } },
  );

export async function onPresenterUpdate(
  receive: (snapshot: PresenterSnapshot) => void,
  onError?: (error: unknown) => void,
) {
  let active = true;
  let pulling = false;
  let newestRevision = 0;
  let processedRevision = 0;

  async function pull() {
    if (!active || pulling || processedRevision >= newestRevision) return;
    pulling = true;
    const requested = newestRevision;
    try {
      const snapshot = await presenterSnapshot();
      if (active) {
        if (snapshot) {
          processedRevision = Math.max(processedRevision, snapshot.revision);
          receive(snapshot);
        } else {
          receive({ revision: requested, frame: emptyPresenterFrame() });
        }
      }
    } catch (error) {
      if (active) onError?.(error);
    } finally {
      processedRevision = Math.max(processedRevision, requested);
      pulling = false;
      void pull();
    }
  }

  const onFrame = new Channel<{ revision: number }>(({ revision }) => {
    newestRevision = Math.max(newestRevision, revision);
    void pull();
  });
  const unsubscribe = () => {
    active = false;
    onFrame.onmessage = () => undefined;
  };
  try {
    await invoke<null>("presenter_subscribe", { onFrame });
    return unsubscribe;
  } catch (error) {
    unsubscribe();
    throw error;
  }
}

export const presenterOpen = (sessionId: string, frame: PresenterFrame) =>
  invoke<null>("presenter_open", { sessionId, frame });

export const presenterPrivacyCapability = () =>
  invoke<PresenterPrivacyCapability>("presenter_privacy_capability");

export const presenterOpenPrivate = (sessionId: string) =>
  invoke<PresenterPrivacyCapability>("presenter_open_private", {
    sessionId,
    organizerApproved: true,
  });

export const presenterVerifyPrivacy = (sessionId: string) =>
  invoke<null>("presenter_verify_privacy", { sessionId });

export const presenterRedact = (sessionId: string) =>
  invoke<null>("presenter_redact", { sessionId });

export const presenterUpdate = (sessionId: string, frame: PresenterFrame) =>
  invoke<boolean>("presenter_update", { sessionId, frame });

export const presenterClose = (sessionId: string) => invoke<null>("presenter_close", { sessionId });

export const onPresenterClosed = (receive: (event: PresenterClosed) => void) =>
  listen<PresenterClosed>("presenter://closed", ({ payload }) => receive(payload));
