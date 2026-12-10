import type { ServerEvent } from "@jugaad/contracts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { RealtimeHandlers } from "../lib/realtime";
import { useSession } from "./session";

const connections: RealtimeHandlers[] = [];
vi.mock("../lib/realtime", () => ({
  NotConnectedError: Error,
  RealtimeClient: class {
    constructor(
      _sessionId: string,
      private readonly handlers: RealtimeHandlers,
    ) {
      connections.push(handlers);
    }

    connect() {
      return Promise.resolve();
    }

    close() {
      this.handlers.onStatus("closed");
    }
  },
}));

const SESSION = "session-1";
const OTHER = "session-2";
const QUESTION = "question-1";
const ANSWER = "answer-1";
const events = (sessionId: string, seq: number) => ({
  v: 1 as const,
  session_id: sessionId,
  event_id: `event-${sessionId}-${seq}`,
  seq,
  server_ts: 0,
});

function question(seq: number, questionId = QUESTION, sessionId = SESSION): ServerEvent {
  return {
    ...events(sessionId, seq),
    type: "question.detected",
    payload: {
      question_id: questionId,
      revision: 1,
      text: "Design a cache",
      confidence: 1,
      kind: "system_design",
      origin: "detected",
      segment_ids: [],
      is_follow_up: false,
      snapshot_id: null,
    },
  };
}

function started(seq: number): ServerEvent {
  return {
    ...events(SESSION, seq),
    type: "answer.started",
    payload: {
      answer_id: ANSWER,
      question_id: QUESTION,
      revision: 1,
      style: "quick",
      model_label: "Mock",
      provider_mode: "mock",
    },
  };
}

function delta(seq: number, deltaSeq: number, text: string): ServerEvent {
  return {
    ...events(SESSION, seq),
    type: "answer.delta",
    payload: { answer_id: ANSWER, question_id: QUESTION, revision: 1, delta_seq: deltaSeq, text },
  };
}

function open(sessionId = SESSION): RealtimeHandlers {
  useSession.getState().open(sessionId);
  const current = connections.at(-1);
  if (!current) throw new Error("No realtime connection");
  return current;
}

let hidden = false;
const frames = new Map<number, FrameRequestCallback>();
const cancelFrame = vi.fn((id: number) => frames.delete(id));

beforeEach(() => {
  vi.useFakeTimers();
  hidden = false;
  connections.length = 0;
  frames.clear();
  cancelFrame.mockClear();
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  let frameId = 0;
  vi.stubGlobal("requestAnimationFrame", (run: FrameRequestCallback) => {
    frameId += 1;
    frames.set(frameId, run);
    return frameId;
  });
  vi.stubGlobal("cancelAnimationFrame", cancelFrame);
});

afterEach(() => {
  useSession.getState().close();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("realtime event scheduling", () => {
  it("keeps ordered answer deltas flowing if the animation callback stalls", async () => {
    const live = open();
    [question(1), started(2), delta(3, 0, "Bounded "), delta(4, 1, "backoff")].forEach(
      live.onEvent,
    );
    expect(live.getLastSeq()).toBe(4);
    expect(useSession.getState().view?.answers[ANSWER]).toBeUndefined();

    await vi.advanceTimersByTimeAsync(40);
    expect(useSession.getState().view?.answers[ANSWER]?.text).toBe("Bounded backoff");
    expect(cancelFrame).toHaveBeenCalledExactlyOnceWith(1);
  });

  it("cancels the timer when the animation frame drains its batch first", async () => {
    const live = open();
    live.onEvent(question(1));
    expect(vi.getTimerCount()).toBe(1);
    frames.get(1)?.(0);
    expect(useSession.getState().view?.activeQuestionId).toBe(QUESTION);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("continues selecting new questions while the renderer reports hidden", async () => {
    const live = open();
    live.onEvent(question(1));
    hidden = true;
    live.onEvent(question(2, "question-2"));
    await Promise.resolve();
    expect(useSession.getState().view?.questionOrder).toEqual([QUESTION, "question-2"]);
    expect(useSession.getState().view?.activeQuestionId).toBe("question-2");
    expect(cancelFrame).toHaveBeenCalledExactlyOnceWith(1);
    expect(vi.getTimerCount()).toBe(0);

    live.onEvent(question(3, "question-3"));
    await Promise.resolve();
    expect(useSession.getState().view?.activeQuestionId).toBe("question-3");
  });

  it("discards old work and ignores previous connection callbacks after switching", async () => {
    const previous = open();
    previous.onEvent(question(1));
    const staleFrame = frames.get(1);
    const current = open(OTHER);
    previous.onStatus("refused", "Old connection");
    previous.onEvent(question(2));
    current.onEvent(question(1, "current", OTHER));
    staleFrame?.(0);
    expect(useSession.getState().conn).toBe("connecting");
    expect(previous.getLastSeq()).toBe(0);
    expect(useSession.getState().view?.questionOrder).toEqual([]);

    await vi.advanceTimersByTimeAsync(40);
    expect(useSession.getState().view?.questionOrder).toEqual(["current"]);
    hidden = true;
    current.onEvent(question(2, "unprocessed", OTHER));
    useSession.getState().close();
    await Promise.resolve();
    expect(useSession.getState().view).toBeNull();
    expect(useSession.getState().conn).toBe("idle");
  });
});
