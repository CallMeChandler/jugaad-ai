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

let client: RealtimeClient | null = null;
let pending: ServerEvent[] = [];
let flushScheduled = false;

export const useSession = create<SessionStore>()((set, get) => {
  const flush = () => {
    flushScheduled = false;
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
    if (!flushScheduled) {
      flushScheduled = true;
      // Batch high-rate deltas into one render per frame.
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(flush);
      else setTimeout(flush, 16);
    }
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
      client?.close();
      pending = [];
      set({ view: initialSessionView(sessionId), conn: "connecting", connDetail: null });
      client = new RealtimeClient(sessionId, {
        onEvent: enqueue,
        onStatus: (conn, detail) => set({ conn, connDetail: detail ?? null }),
        getLastSeq: () => {
          const v = get().view;
          const queued = pending.reduce((m, e) => Math.max(m, e.seq), 0);
          return Math.max(v?.lastSeq ?? 0, queued);
        },
      });
      void client.connect();
    },
    close: () => {
      client?.close();
      client = null;
      pending = [];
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
