import type { SessionMode, SessionOut, SessionStatus } from "@jugaad/contracts";

import {
  emptyPresenterFrame,
  MAX_TRANSCRIPT_LINE_BYTES,
  MAX_TRANSCRIPT_LINES,
  onPresenterClosed,
  presenterClose,
  presenterOpen,
  presenterOpenPrivate,
  presenterRedact,
  presenterUpdate,
  presenterVerifyPrivacy,
  type PresenterFrame,
  type PresenterPrivacyCapability,
  type PresenterTranscriptLine,
} from "../../lib/presenter";
import { describeNativeError } from "../../lib/native";
import { useSession } from "../../store/session";
import { currentAnswerFor, type SessionView } from "../../store/sessionReducer";

type Phase =
  | "connecting"
  | "closed"
  | "opening"
  | "open"
  | "awaiting_verification"
  | "verifying"
  | "redacting"
  | "blocked"
  | "closing"
  | "unavailable";

export interface PresenterState {
  phase: Phase;
  error: string | null;
  privacy?: PresenterPrivacyCapability;
}

const UPDATE_INTERVAL_MS = 80;
const PRIVACY_ENDED = "Private Presenter closed. Answers are still redacted in the session window.";
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { ignoreBOM: true });

function redactionKey(sessionId: string): string {
  return `jugaad.presenter.redacted.${sessionId}`;
}

export function readPresenterRedaction(sessionId: string): boolean {
  try {
    return sessionStorage.getItem(redactionKey(sessionId)) === "true";
  } catch {
    return false;
  }
}

export function savePresenterRedaction(sessionId: string, redacted: boolean): void {
  try {
    if (redacted) sessionStorage.setItem(redactionKey(sessionId), "true");
    else sessionStorage.removeItem(redactionKey(sessionId));
  } catch {
    // Live redaction still applies when the webview blocks session storage.
  }
}

function boundedText(text: string, maxBytes: number): string {
  const buffer = new Uint8Array(Math.min(maxBytes, text.length * 3));
  const { written } = encoder.encodeInto(text, buffer);
  return decoder.decode(buffer.subarray(0, written));
}

const ELLIPSIS = "…"; // 3 bytes in UTF-8

/** Keeps the end of a long line (the newest words), within `maxBytes` UTF-8 bytes. */
export function tailText(text: string, maxBytes: number): string {
  const bytes = encoder.encode(text);
  if (bytes.length <= maxBytes) return text;
  let start = bytes.length - (maxBytes - 3);
  // Skip UTF-8 continuation bytes so the cut lands on a character boundary.
  while (start < bytes.length && ((bytes[start] ?? 0) & 0xc0) === 0x80) start += 1;
  return ELLIPSIS + decoder.decode(bytes.subarray(start));
}

/** The newest transcript lines (finals, then in-progress partials), echoes excluded. */
export function recentTranscript(view: SessionView): PresenterTranscriptLine[] {
  const finals: SessionView["segments"][string][] = [];
  for (let i = view.segmentOrder.length - 1; i >= 0 && finals.length < MAX_TRANSCRIPT_LINES; i--) {
    const id = view.segmentOrder[i];
    const seg = id ? view.segments[id] : undefined;
    if (seg && seg.echo_of == null && seg.text.trim()) finals.push(seg);
  }
  finals.reverse();
  const partials = Object.values(view.partials)
    .filter((seg) => seg.echo_of == null && seg.text.trim())
    .sort((a, b) => a.start_ms - b.start_ms);
  const line = (seg: (typeof finals)[number], partial: boolean): PresenterTranscriptLine => ({
    source: seg.source,
    speaker: seg.speaker_label,
    text: tailText(seg.text, MAX_TRANSCRIPT_LINE_BYTES),
    partial,
  });
  return [...finals.map((s) => line(s, false)), ...partials.map((s) => line(s, true))].slice(
    -MAX_TRANSCRIPT_LINES,
  );
}

export function canPresentSession(
  session: Pick<SessionOut, "mode" | "status" | "flow" | "consent">,
  status: SessionStatus,
  realtimeMode?: SessionMode,
): boolean {
  const closed = (value: SessionStatus) => value === "ended" || value === "failed";
  if (session.flow !== "coaching" || closed(status) || closed(session.status)) return false;
  if (realtimeMode && session.mode !== realtimeMode) return false;
  // The server only records authorized-live consent after both required attestations.
  return session.mode === "practice" || (session.mode === "authorized_live" && !!session.consent);
}

export function canPresentPrivately(
  session: Pick<SessionOut, "mode" | "status" | "flow" | "consent">,
  status: SessionStatus,
  realtimeMode?: SessionMode,
): boolean {
  return (
    status === "running" &&
    realtimeMode === "authorized_live" &&
    canPresentSession(session, status, realtimeMode) &&
    session.consent?.presenter_privacy === true
  );
}

export function frameFor(sessionId: string, screenshotAllowed = false): PresenterFrame {
  const { view, conn } = useSession.getState();
  if (
    view?.sessionId !== sessionId ||
    view.state?.status === "ended" ||
    view.state?.status === "failed"
  ) {
    return emptyPresenterFrame();
  }
  const state = view.state;
  const question = view.activeQuestionId ? view.questions[view.activeQuestionId] : undefined;
  const answer = question ? currentAnswerFor(view, question.question_id) : null;
  return {
    question: question ? boundedText(question.text, 4096) : null,
    screenshot_allowed: screenshotAllowed && conn === "open",
    question_info: question
      ? { origin: question.origin, kind: question.kind, is_follow_up: question.is_follow_up }
      : null,
    listening: state
      ? {
          capture_active: state.capture_active,
          sources: [...new Set(state.active_sources)].slice(0, 3),
          auto_suggest: state.auto_suggest,
        }
      : null,
    transcript: recentTranscript(view),
    answer: answer
      ? {
          markdown: answer.status === "failed" ? "" : boundedText(answer.text, 262_144),
          status: answer.status,
          model_label: boundedText(answer.modelLabel, 256),
          is_mock: answer.providerMode === "mock",
          error:
            answer.status === "failed" && answer.failure
              ? boundedText(answer.failure.message, 1024)
              : null,
        }
      : null,
  };
}

function sameFrame(a: PresenterFrame, b: PresenterFrame): boolean {
  // Frames come from frameFor with a fixed key order, so serialized equality is exact.
  return JSON.stringify(a) === JSON.stringify(b);
}

// A previous session's cleanup must finish before a new controller opens the same native window.
let transport = Promise.resolve();
function send<T>(operation: () => Promise<T>): Promise<T> {
  const result = transport.then(operation);
  transport = result.then(
    () => undefined,
    () => undefined,
  );
  return result;
}

export function connectPresenter(
  sessionId: string,
  report: (state: PresenterState) => void,
  privacyApproved: () => boolean = () => false,
  screenshotAllowed: () => boolean = () => false,
) {
  let disposed = false;
  let phase: Phase = "connecting";
  let mayOwnWindow = false;
  let privateMode = false;
  let privacy: PresenterPrivacyCapability | undefined;
  let unlisten: (() => void) | undefined;
  let unsubscribe: (() => void) | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let sending = false;
  let dirty = false;
  let verifyWindow = false;
  let lastFrame: PresenterFrame = emptyPresenterFrame();
  const isPhase = (expected: Phase) => phase === expected;

  const show = (next: Phase, error: string | null = null) => {
    phase = next;
    if (!disposed) report({ phase, error, ...(privacy ? { privacy } : {}) });
  };

  function privacyAllowed() {
    const { view, conn } = useSession.getState();
    return (
      privacyApproved() &&
      conn === "open" &&
      view?.sessionId === sessionId &&
      view.state?.mode === "authorized_live" &&
      view.state.status === "running"
    );
  }

  function stopUpdates() {
    unsubscribe?.();
    unsubscribe = undefined;
    clearTimeout(timer);
    timer = undefined;
    dirty = false;
    verifyWindow = false;
    lastFrame = emptyPresenterFrame();
  }

  async function close(message: string | null = null): Promise<boolean> {
    if (disposed || phase === "closing" || (!mayOwnWindow && phase !== "closed")) return false;
    const previousPhase = phase;
    stopUpdates();
    show("closing", message);
    try {
      await send(() => presenterClose(sessionId));
      mayOwnWindow = false;
      privateMode = false;
      privacy = undefined;
      show("closed", message);
      return true;
    } catch {
      show(
        previousPhase === "closed" ? "closed" : privateMode ? "blocked" : "open",
        "Could not close the presenter window. End the share or close Presenter using its title bar.",
      );
      return false;
    }
  }

  function closePrivate() {
    if (privateMode) void close(PRIVACY_ENDED);
  }

  function queueUpdate(force = false) {
    verifyWindow ||= force;
    if (disposed || phase !== "open") return;
    dirty = true;
    if (timer === undefined && !sending) timer = setTimeout(() => void flush(), UPDATE_INTERVAL_MS);
  }

  async function flush() {
    timer = undefined;
    dirty = false;
    sending = true;
    try {
      const update = await send(async () => {
        if (disposed || phase !== "open") return null;
        if (privateMode && !privacyAllowed()) {
          closePrivate();
          return null;
        }
        const frame = frameFor(sessionId, screenshotAllowed());
        const verify = verifyWindow;
        verifyWindow = false;
        if (!verify && sameFrame(frame, lastFrame)) return null;
        return (await presenterUpdate(sessionId, frame)) ? frame : false;
      });
      if (disposed || phase !== "open") return;
      if (update === false) {
        mayOwnWindow = false;
        stopUpdates();
        const message = privateMode ? PRIVACY_ENDED : null;
        privateMode = false;
        privacy = undefined;
        show("closed", message);
      } else if (update) {
        lastFrame = update;
      }
    } catch {
      void close("The presenter window stopped updating. Open it again to resume.");
    } finally {
      sending = false;
      if (dirty) queueUpdate();
    }
  }

  void onPresenterClosed(({ session_id }) => {
    if (session_id !== sessionId) return;
    if (privateMode) {
      closePrivate();
      return;
    }
    // Verify the current window on a close event since delivery can lag behind reopening.
    if (phase === "open" || phase === "opening") queueUpdate(true);
  }).then(
    (stop) => {
      if (disposed) stop();
      else {
        unlisten = stop;
        show("closed");
      }
    },
    () => show("unavailable", "Could not connect to the presenter window controls."),
  );

  function startUpdates(force = false) {
    unsubscribe = useSession.subscribe(({ view, conn }, previous) => {
      if (privateMode && !privacyAllowed()) {
        closePrivate();
        return;
      }
      if (
        conn !== previous.conn ||
        view?.activeQuestionId !== previous.view?.activeQuestionId ||
        view?.questions !== previous.view?.questions ||
        view?.answers !== previous.view?.answers ||
        view?.segments !== previous.view?.segments ||
        view?.partials !== previous.view?.partials ||
        view?.state !== previous.view?.state
      ) {
        queueUpdate();
      }
    });
    queueUpdate(force);
  }

  async function open(): Promise<boolean> {
    if (disposed || phase !== "closed") return false;
    show("opening");
    mayOwnWindow = true;
    try {
      const initial = await send(async () => {
        if (disposed || phase !== "opening") return null;
        const frame = frameFor(sessionId, screenshotAllowed());
        await presenterOpen(sessionId, frame);
        return frame;
      });
      if (disposed || !initial || !isPhase("opening")) return false;
      lastFrame = initial;
      show("open");
      startUpdates();
      return true;
    } catch {
      if (disposed || !isPhase("opening")) return false;
      await close("Could not open the presenter window. Try again.");
      return false;
    }
  }

  async function openPrivate(): Promise<void> {
    if (disposed || phase !== "closed" || !privacyAllowed()) return;
    privateMode = true;
    mayOwnWindow = true;
    show("opening");
    try {
      const available = await send(() =>
        !disposed && phase === "opening" && privacyAllowed()
          ? presenterOpenPrivate(sessionId)
          : Promise.resolve(null),
      );
      if (disposed || !isPhase("opening")) return;
      if (!available || !privacyAllowed() || available.support === "unsupported") {
        await close(available?.reason ?? PRIVACY_ENDED);
        return;
      }
      privacy = available;
      show("awaiting_verification");
    } catch (error) {
      if (!disposed && isPhase("opening")) await close(describeNativeError(error));
    }
  }

  async function verifyPrivacy(): Promise<boolean> {
    if (disposed || phase !== "awaiting_verification" || !privacyAllowed()) return false;
    show("verifying");
    try {
      const verified = await send(async () => {
        if (disposed || phase !== "verifying" || !privacyAllowed()) return false;
        await presenterVerifyPrivacy(sessionId);
        return true;
      });
      if (disposed || !isPhase("verifying")) return false;
      if (!verified || !privacyAllowed()) {
        closePrivate();
        return false;
      }
      show("open");
      startUpdates(true);
      return true;
    } catch (error) {
      if (!disposed && isPhase("verifying")) await close(describeNativeError(error));
      return false;
    }
  }

  async function redactPrivacy(): Promise<void> {
    if (disposed || !privateMode || phase !== "open") return;
    stopUpdates();
    show("redacting");
    try {
      await send(() => presenterRedact(sessionId));
      if (!disposed && isPhase("redacting")) show("awaiting_verification");
    } catch (error) {
      if (!disposed && isPhase("redacting")) await close(describeNativeError(error));
    }
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    stopUpdates();
    unlisten?.();
    if (mayOwnWindow && phase !== "closing")
      void send(() => presenterClose(sessionId)).catch(() => undefined);
  }

  return {
    open,
    openPrivate,
    verifyPrivacy,
    redactPrivacy,
    closePrivate,
    close,
    dispose,
    refreshScreenshotPermission: () => queueUpdate(),
  };
}
