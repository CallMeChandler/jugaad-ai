import type { AnswerStyle, AudioSource, ServerEvent } from "@jugaad/contracts";
import { create } from "zustand";

import { NotConnectedError, RealtimeClient, type ConnStatus } from "../lib/realtime";
import { applyServerEvent, initialSessionView, type SessionView } from "./sessionReducer";

interface SessionStore {
  view: SessionView | null;
  conn: ConnStatus;
  connDetail: string | null;
  lastCommandError: string | null;
  open: (sessionId: string) => void;
  close: () => void;
  start: (sources: AudioSource[]) => void;
  pause: () => void;
  resume: () => void;
  stop: () => void;
  ask: (
    text: string,
    style?: AnswerStyle | null,
    questionId?: string,
    snapshotId?: string | null,
  ) => boolean;
  cancel: (questionId: string, revision: number) => void;
  editSegment: (segmentId: string, expectedRevision: number, text: string) => void;
  setActiveQuestion: (questionId: string) => void;
  clearCommandError: () => void;
}

const MAX_FRAME_WAIT_MS = 32;

export const useSession = create<SessionStore>()((set, get) => {
  let client: RealtimeClient | null = null;
  let pending: ServerEvent[] = [];
  let scheduled: { hidden: boolean; cancel: () => void } | null = null;

  const flush = () => {
    const batch = pending;
    pending = [];
    set((s) => {
      if (!s.view) return s;
      let view = s.view;
      for (const e of batch) view = applyServerEvent(view, e);
      return { view };
    });
  };

  const enqueue = (e: ServerEvent) => {
    pending.push(e);
    const hidden = typeof document !== "undefined" && document.hidden;
    if (scheduled && (!hidden || scheduled.hidden)) return;
    scheduled?.cancel();

    let frame: number | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const batch = {
      hidden,
      cancel() {
        if (frame !== undefined) cancelAnimationFrame(frame);
        if (timeout !== undefined) clearTimeout(timeout);
      },
    };
    scheduled = batch;
    const deliver = () => {
      if (scheduled !== batch) return;
      batch.cancel();
      scheduled = null;
      flush();
    };

    // A minimized renderer may not receive a frame even as its socket receives live events.
    if (hidden) queueMicrotask(deliver);
    else {
      timeout = setTimeout(deliver, MAX_FRAME_WAIT_MS);
      if (typeof requestAnimationFrame === "function") frame = requestAnimationFrame(deliver);
    }
  };

  const disconnect = () => {
    const previous = client;
    client = null;
    scheduled?.cancel();
    scheduled = null;
    pending = [];
    previous?.close();
  };

  const command = (fn: (c: RealtimeClient) => void): boolean => {
    if (!client) return false;
    try {
      fn(client);
      set({ lastCommandError: null });
      return true;
    } catch (err) {
      set({
        lastCommandError:
          err instanceof NotConnectedError
            ? "Not connected — your text is kept; retry when the connection is back."
            : "Command could not be sent.",
      });
      return false;
    }
  };

  return {
    view: null,
    conn: "idle",
    connDetail: null,
    lastCommandError: null,
    open: (sessionId) => {
      if (client && get().view?.sessionId === sessionId) return;
      disconnect();
      set({ view: initialSessionView(sessionId), conn: "connecting", connDetail: null });
      const next = new RealtimeClient(sessionId, {
        onEvent: (event) => {
          if (client === next && event.session_id === sessionId) enqueue(event);
        },
        onStatus: (conn, detail) => {
          if (client === next) set({ conn, connDetail: detail ?? null });
        },
        getLastSeq: () => {
          if (client !== next) return 0;
          const v = get().view;
          const queued = pending.reduce((m, e) => Math.max(m, e.seq), 0);
          return Math.max(v?.lastSeq ?? 0, queued);
        },
      });
      client = next;
      void next.connect();
    },
    close: () => {
      disconnect();
      set({ view: null, conn: "idle", connDetail: null, lastCommandError: null });
    },
    start: (sources) => void command((c) => c.send("session.start", { sources })),
    pause: () => void command((c) => c.send("session.pause", {})),
    resume: () => void command((c) => c.send("session.resume", {})),
    stop: () => void command((c) => c.send("session.stop", {})),
    ask: (text, style, questionId, snapshotId) =>
      command((c) =>
        c.send("question.ask", {
          text,
          ...(style ? { style } : {}),
          ...(questionId ? { question_id: questionId } : {}),
          ...(snapshotId ? { snapshot_id: snapshotId } : {}),
        }),
      ),
    cancel: (questionId, revision) =>
      void command((c) => c.send("question.cancel", { question_id: questionId, revision })),
    editSegment: (segmentId, expectedRevision, text) =>
      void command((c) =>
        c.send("transcript.edit", {
          segment_id: segmentId,
          expected_revision: expectedRevision,
          text,
        }),
      ),
    setActiveQuestion: (questionId) =>
      set((s) => (s.view ? { view: { ...s.view, activeQuestionId: questionId } } : s)),
    clearCommandError: () => set({ lastCommandError: null }),
  };
});
