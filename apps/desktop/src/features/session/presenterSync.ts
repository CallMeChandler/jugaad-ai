import type { SessionMode, SessionOut, SessionStatus } from "@jugaad/contracts";

import {
  onPresenterClosed,
  presenterClose,
  presenterOpen,
  presenterUpdate,
  type PresenterFrame,
} from "../../lib/presenter";
import { useSession } from "../../store/session";
import { currentAnswerFor } from "../../store/sessionReducer";

type Phase = "connecting" | "closed" | "opening" | "open" | "closing" | "unavailable";

export interface PresenterState {
  phase: Phase;
  error: string | null;
}

const UPDATE_INTERVAL_MS = 80;
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { ignoreBOM: true });

function boundedText(text: string, maxBytes: number): string {
  const buffer = new Uint8Array(Math.min(maxBytes, text.length * 3));
  const { written } = encoder.encodeInto(text, buffer);
  return decoder.decode(buffer.subarray(0, written));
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

function frameFor(sessionId: string): PresenterFrame {
  const { view } = useSession.getState();
  if (
    view?.sessionId !== sessionId ||
    !view.activeQuestionId ||
    view.state?.status === "ended" ||
    view.state?.status === "failed"
  ) {
    return { question: null, answer: null };
  }
  const question = view.questions[view.activeQuestionId];
  const answer = question ? currentAnswerFor(view, question.question_id) : null;
  return {
    question: question ? boundedText(question.text, 4096) : null,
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
  return (
    a.question === b.question &&
    a.answer?.markdown === b.answer?.markdown &&
    a.answer?.status === b.answer?.status &&
    a.answer?.model_label === b.answer?.model_label &&
    a.answer?.is_mock === b.answer?.is_mock &&
    a.answer?.error === b.answer?.error
  );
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

export function connectPresenter(sessionId: string, report: (state: PresenterState) => void) {
  let disposed = false;
  let phase: Phase = "connecting";
  let mayOwnWindow = false;
  let unlisten: (() => void) | undefined;
  let unsubscribe: (() => void) | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let sending = false;
  let dirty = false;
  let verifyWindow = false;
  let lastFrame: PresenterFrame = { question: null, answer: null };

  const show = (next: Phase, error: string | null = null) => {
    phase = next;
    if (!disposed) report({ phase, error });
  };

  function stopUpdates() {
    unsubscribe?.();
    unsubscribe = undefined;
    clearTimeout(timer);
    timer = undefined;
    dirty = false;
    verifyWindow = false;
    lastFrame = { question: null, answer: null };
  }

  async function close(message: string | null = null): Promise<void> {
    if (disposed || phase !== "open") return;
    stopUpdates();
    show("closing", message);
    try {
      await send(() => presenterClose(sessionId));
      mayOwnWindow = false;
      show("closed", message);
    } catch {
      show("open", "Could not close the presenter window. Try again or use its title bar.");
    }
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
        const frame = frameFor(sessionId);
        const verify = verifyWindow;
        verifyWindow = false;
        if (!verify && sameFrame(frame, lastFrame)) return null;
        return (await presenterUpdate(sessionId, frame)) ? frame : false;
      });
      if (disposed || phase !== "open") return;
      if (update === false) {
        mayOwnWindow = false;
        stopUpdates();
        show("closed");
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
    // Verify the current window on a close event since delivery can lag behind reopening.
    if (session_id === sessionId && (phase === "open" || phase === "opening")) queueUpdate(true);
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

  async function open(): Promise<boolean> {
    if (disposed || phase !== "closed") return false;
    show("opening");
    mayOwnWindow = true;
    try {
      const initial = await send(async () => {
        if (disposed) return null;
        const frame = frameFor(sessionId);
        await presenterOpen(sessionId, frame);
        return frame;
      });
      if (disposed || !initial) return false;
      lastFrame = initial;
      show("open");
      unsubscribe = useSession.subscribe(({ view }, previous) => {
        if (
          view?.activeQuestionId !== previous.view?.activeQuestionId ||
          view?.questions !== previous.view?.questions ||
          view?.answers !== previous.view?.answers
        ) {
          queueUpdate();
        }
      });
      queueUpdate();
      return true;
    } catch {
      if (disposed) return false;
      show("open");
      await close("Could not open the presenter window. Try again.");
      return false;
    }
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    stopUpdates();
    unlisten?.();
    if (mayOwnWindow) void send(() => presenterClose(sessionId)).catch(() => undefined);
  }

  return { open, close, dispose };
}
