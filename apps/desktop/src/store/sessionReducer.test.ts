import type { ServerEvent } from "@jugaad/contracts";
import { describe, expect, it } from "vitest";

import {
  applyServerEvent,
  currentAnswerFor,
  initialSessionView,
  type SessionView,
} from "./sessionReducer";

const SID = "5b0f1c2e-9a7d-4e3b-8c1f-2d3e4f5a6b7c";
const Q = "7c6b5a49-3827-4615-a4b3-c2d1e0f9a8b7";
const A1 = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const A2 = "2a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
const SEG = "9f8e7d6c-5b4a-4392-8170-6f5e4d3c2b1a";

let n = 0;
function ev(type: ServerEvent["type"], payload: unknown, eventId?: string): ServerEvent {
  n += 1;
  return {
    v: 1,
    type,
    event_id: eventId ?? `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    session_id: SID,
    seq: n,
    server_ts: 0,
    payload,
  } as ServerEvent;
}

const question = (revision: number) =>
  ev("question.detected", {
    question_id: Q,
    revision,
    text: "Design a cache",
    confidence: 1,
    kind: "system_design",
    origin: "manual",
    segment_ids: [],
    is_follow_up: false,
  });
const started = (answerId: string, revision: number) =>
  ev("answer.started", {
    answer_id: answerId,
    question_id: Q,
    revision,
    style: "quick",
    model_label: "mock-fixture-llm",
    provider_mode: "mock",
  });
const delta = (answerId: string, revision: number, seq: number, text: string) =>
  ev("answer.delta", { answer_id: answerId, question_id: Q, revision, delta_seq: seq, text });

function run(events: ServerEvent[]): SessionView {
  return events.reduce((v, e) => applyServerEvent(v, e, 0), initialSessionView(SID));
}

describe("session reducer", () => {
  it("streams deltas in order", () => {
    const v = run([
      question(1),
      started(A1, 1),
      delta(A1, 1, 0, "Hello "),
      delta(A1, 1, 1, "world"),
    ]);
    expect(currentAnswerFor(v, Q)?.text).toBe("Hello world");
    expect(v.activeQuestionId).toBe(Q);
  });

  it("ignores duplicate events and duplicate delta sequences", () => {
    const d = delta(A1, 1, 0, "Hi");
    const dupSeq = delta(A1, 1, 0, "Hi");
    const v = run([question(1), started(A1, 1), d, d, dupSeq]);
    expect(currentAnswerFor(v, Q)?.text).toBe("Hi");
  });

  it("never splices deltas from a superseded revision", () => {
    const v = run([
      question(1),
      started(A1, 1),
      delta(A1, 1, 0, "old "),
      question(2),
      started(A2, 2),
      delta(A2, 2, 0, "new"),
      delta(A1, 1, 1, "STALE"), // late delta from the old answer
    ]);
    const current = currentAnswerFor(v, Q);
    expect(current?.answerId).toBe(A2);
    expect(current?.text).toBe("new");
    expect(v.answers[A1]?.text).toBe("old ");
  });

  it("rejects a late answer.started for an older revision", () => {
    const v = run([question(2), started(A2, 2), started(A1, 1), delta(A1, 1, 0, "STALE")]);
    expect(currentAnswerFor(v, Q)?.answerId).toBe(A2);
  });

  it("marks gaps and lets answer.completed restore the authoritative text", () => {
    let v = run([question(1), started(A1, 1), delta(A1, 1, 0, "a"), delta(A1, 1, 2, "c")]);
    expect(currentAnswerFor(v, Q)?.gap).toBe(true);
    v = applyServerEvent(
      v,
      ev("answer.completed", {
        answer_id: A1,
        question_id: Q,
        revision: 1,
        markdown: "abc",
        sections: [{ kind: "summary", title: "Answer", markdown: "abc" }],
        evidence: [],
        missing_evidence: [],
        first_token_ms: 5,
        latency_ms: 10,
        usage: {},
      }),
    );
    const a = currentAnswerFor(v, Q);
    expect(a?.text).toBe("abc");
    expect(a?.status).toBe("completed");
    expect(a?.gap).toBe(false);
  });

  it("drops deltas after cancellation", () => {
    const v = run([
      question(1),
      started(A1, 1),
      delta(A1, 1, 0, "a"),
      ev("answer.cancelled", { answer_id: A1, question_id: Q, revision: 1, reason: "user" }),
      delta(A1, 1, 1, "b"),
    ]);
    expect(currentAnswerFor(v, Q)?.text).toBe("a");
    expect(currentAnswerFor(v, Q)?.status).toBe("cancelled");
  });

  it("replaces partials with finals and applies edits by revision", () => {
    const seg = (revision: number, text: string) => ({
      segment_id: SEG,
      source: "simulated",
      speaker_label: "interviewer",
      start_ms: 0,
      end_ms: 10,
      revision,
      text,
      edited: revision > 1,
    });
    let v = run([ev("transcript.partial", seg(1, "How would"))]);
    expect(v.partials[SEG]?.text).toBe("How would");
    v = applyServerEvent(v, ev("transcript.final", seg(1, "How would you?")));
    expect(v.partials[SEG]).toBeUndefined();
    v = applyServerEvent(v, ev("transcript.final", seg(2, "Edited")));
    v = applyServerEvent(v, ev("transcript.final", seg(1, "Old replay")));
    expect(v.segments[SEG]?.text).toBe("Edited");
    // A late partial for a finalized segment is ignored.
    v = applyServerEvent(v, ev("transcript.partial", seg(1, "late")));
    expect(v.partials[SEG]).toBeUndefined();
    expect(v.segmentOrder).toEqual([SEG]);
  });

  it("tracks the highest sequence for ack/replay and ignores other sessions", () => {
    const q = question(1);
    const e = ev("pong", {});
    const v = run([q, e]);
    expect(v.lastSeq).toBe(e.seq);
    const foreign = {
      ...ev("pong", {}),
      session_id: "11111111-1111-4111-8111-111111111111",
    } as ServerEvent;
    expect(applyServerEvent(v, foreign)).toBe(v);
  });

  it("bounds notices", () => {
    const events = Array.from({ length: 40 }, () =>
      ev("error", { code: "x", message: "y", retryable: false }),
    );
    expect(run(events).notices).toHaveLength(20);
  });
});

describe("provider reroute", () => {
  it("keeps a reroute that arrives before answer.started and shows it on the answer", () => {
    const sid = "00000000-0000-4000-8000-000000000001";
    const qid = "00000000-0000-4000-8000-0000000000a1";
    const aid = "00000000-0000-4000-8000-0000000000b1";
    const env = (seq: number, type: string, payload: unknown) =>
      ({
        v: 1,
        event_id: crypto.randomUUID(),
        session_id: sid,
        seq,
        server_ts: 1,
        type,
        payload,
      }) as never;
    let v = initialSessionView(sid);
    v = applyServerEvent(
      v,
      env(1, "answer.rerouted", {
        answer_id: aid,
        question_id: qid,
        revision: 1,
        from_label: "openai:fast",
        to_label: "anthropic:fast",
        reason_code: "circuit_open",
      }),
    );
    v = applyServerEvent(
      v,
      env(2, "answer.started", {
        answer_id: aid,
        question_id: qid,
        revision: 1,
        style: "quick",
        model_label: "anthropic:fast",
        provider_mode: "real",
      }),
    );
    expect(v.answers[aid]?.reroute).toEqual({
      from: "openai:fast",
      to: "anthropic:fast",
      reason: "circuit_open",
    });
  });
});
