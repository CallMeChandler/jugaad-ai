/**
 * Pure reducer applying validated server events to client session state.
 *
 * Guarantees (tested in sessionReducer.test.ts):
 *  - duplicate events (same event_id) are ignored;
 *  - final transcript segments replace partials; edits only apply at a higher revision;
 *  - answer deltas are accepted only for the question's *current* answer and revision,
 *    in delta_seq order — stale or duplicate deltas are dropped, never spliced;
 *  - `answer.completed` is authoritative and replaces streamed text.
 */
import type {
  AnswerCompleted,
  AnswerSection,
  EvidenceRef,
  QuestionDetected,
  ServerEvent,
  SessionState,
  TranscriptSegment,
} from "@jugaad/contracts";

export type AnswerStatus = "streaming" | "completed" | "cancelled" | "failed";

export interface AnswerView {
  answerId: string;
  questionId: string;
  revision: number;
  style: string;
  modelLabel: string;
  providerMode: "mock" | "real";
  status: AnswerStatus;
  text: string;
  lastDeltaSeq: number;
  /** A delta was missed; the completed event will restore the full text. */
  gap: boolean;
  sections: AnswerSection[];
  evidence: EvidenceRef[];
  missingEvidence: string[];
  firstTokenMs: number | null;
  latencyMs: number | null;
  failure: { code: string; message: string; retryable: boolean } | null;
  cancelReason: string | null;
  /** Provider switched before any text (user-approved fallback); always shown. */
  reroute: { from: string; to: string; reason: string } | null;
}

export interface Notice {
  id: string;
  kind: "error" | "gap" | "info";
  code: string;
  message: string;
  at: number;
}

export interface SessionView {
  sessionId: string;
  lastSeq: number;
  seenEventIds: string[];
  state: SessionState | null;
  segments: Record<string, TranscriptSegment>;
  segmentOrder: string[];
  partials: Record<string, TranscriptSegment>;
  questions: Record<string, QuestionDetected>;
  questionOrder: string[];
  /** question_id → answer_id of the answer for the question's current revision. */
  currentAnswer: Record<string, string>;
  /** answer.rerouted can precede that answer's answer.started (open circuit). */
  reroutes: Record<string, { from: string; to: string; reason: string }>;
  answers: Record<string, AnswerView>;
  activeQuestionId: string | null;
  usage: {
    sttSeconds: number;
    inputTokens: number;
    outputTokens: number;
    remainingSeconds: number;
  } | null;
  notices: Notice[];
}

const MAX_SEEN = 2048;
const MAX_NOTICES = 20;
const MAX_SEGMENTS = 2000;

export function initialSessionView(sessionId: string): SessionView {
  return {
    sessionId,
    lastSeq: 0,
    seenEventIds: [],
    state: null,
    segments: {},
    segmentOrder: [],
    partials: {},
    questions: {},
    questionOrder: [],
    currentAnswer: {},
    reroutes: {},
    answers: {},
    activeQuestionId: null,
    usage: null,
    notices: [],
  };
}

function omit<T>(obj: Record<string, T>, keys: readonly string[]): Record<string, T> {
  const drop = new Set(keys);
  return Object.fromEntries(Object.entries(obj).filter(([k]) => !drop.has(k)));
}

function pushNotice(v: SessionView, n: Omit<Notice, "id" | "at">, at: number): Notice[] {
  return [...v.notices, { ...n, id: `${at}-${v.notices.length}-${n.code}`, at }].slice(
    -MAX_NOTICES,
  );
}

function upsertSegment(v: SessionView, seg: TranscriptSegment): SessionView {
  const existing = v.segments[seg.segment_id];
  if (existing && existing.revision > seg.revision) return v;
  let segments = { ...v.segments, [seg.segment_id]: seg };
  let order = existing ? v.segmentOrder : [...v.segmentOrder, seg.segment_id];
  if (order.length > MAX_SEGMENTS) {
    segments = omit(segments, order.slice(0, order.length - MAX_SEGMENTS));
    order = order.slice(-MAX_SEGMENTS);
  }
  const partials = omit(v.partials, [seg.segment_id]);
  return { ...v, segments, segmentOrder: order, partials };
}

function upsertQuestion(v: SessionView, q: QuestionDetected): SessionView {
  const existing = v.questions[q.question_id];
  if (existing && existing.revision > q.revision) return v;
  return {
    ...v,
    questions: { ...v.questions, [q.question_id]: q },
    questionOrder: existing ? v.questionOrder : [...v.questionOrder, q.question_id],
    activeQuestionId: q.question_id,
  };
}

function completedToView(base: AnswerView | undefined, c: AnswerCompleted): AnswerView {
  return {
    answerId: c.answer_id,
    questionId: c.question_id,
    revision: c.revision,
    style: base?.style ?? "quick",
    modelLabel: base?.modelLabel ?? "",
    providerMode: base?.providerMode ?? "mock",
    status: "completed",
    text: c.markdown,
    lastDeltaSeq: base?.lastDeltaSeq ?? -1,
    gap: false,
    sections: c.sections,
    evidence: c.evidence,
    missingEvidence: c.missing_evidence,
    firstTokenMs: c.first_token_ms,
    latencyMs: c.latency_ms,
    failure: null,
    cancelReason: null,
    reroute: null,
  };
}

/** True if this answer may still change the visible answer for its question. */
function isCurrent(
  v: SessionView,
  questionId: string,
  answerId: string,
  revision: number,
): boolean {
  const q = v.questions[questionId];
  if (q && revision < q.revision) return false;
  const current = v.currentAnswer[questionId];
  return current === undefined || current === answerId;
}

const GAP_REASONS: Record<string, string> = {
  overflow: "buffer overflow",
  sequence_gap: "frames missing in transit",
  decode_error: "undecodable audio",
  provider_reconnect: "transcription reconnecting",
  client_discontinuity: "capture paused or interrupted on this device",
};

export function applyServerEvent(v: SessionView, e: ServerEvent, now = Date.now()): SessionView {
  if (e.session_id !== v.sessionId) return v;
  if (v.seenEventIds.includes(e.event_id)) return v;
  const seen = [...v.seenEventIds, e.event_id].slice(-MAX_SEEN);
  let next: SessionView = { ...v, seenEventIds: seen, lastSeq: Math.max(v.lastSeq, e.seq) };

  switch (e.type) {
    case "session.state":
      return { ...next, state: e.payload };
    case "session.snapshot": {
      for (const s of e.payload.segments) next = upsertSegment(next, s);
      for (const q of e.payload.questions) next = upsertQuestion(next, q);
      for (const a of e.payload.answers) {
        if (!isCurrent(next, a.question_id, a.answer_id, a.revision)) continue;
        next = {
          ...next,
          answers: {
            ...next.answers,
            [a.answer_id]: completedToView(next.answers[a.answer_id], a),
          },
          currentAnswer: { ...next.currentAnswer, [a.question_id]: a.answer_id },
        };
      }
      return next;
    }
    case "transcript.partial": {
      if (next.segments[e.payload.segment_id]) return next; // already final
      return { ...next, partials: { ...next.partials, [e.payload.segment_id]: e.payload } };
    }
    case "transcript.final":
      return upsertSegment(next, e.payload);
    case "question.detected":
      return upsertQuestion(next, e.payload);
    case "answer.started": {
      const p = e.payload;
      const q = next.questions[p.question_id];
      if (q && p.revision < q.revision) return next; // stale revision
      const view: AnswerView = {
        answerId: p.answer_id,
        questionId: p.question_id,
        revision: p.revision,
        style: p.style,
        modelLabel: p.model_label,
        providerMode: p.provider_mode,
        status: "streaming",
        text: "",
        lastDeltaSeq: -1,
        gap: false,
        sections: [],
        evidence: [],
        missingEvidence: [],
        firstTokenMs: null,
        latencyMs: null,
        failure: null,
        cancelReason: null,
        reroute: next.reroutes[p.answer_id] ?? null,
      };
      return {
        ...next,
        answers: { ...next.answers, [p.answer_id]: view },
        currentAnswer: { ...next.currentAnswer, [p.question_id]: p.answer_id },
      };
    }
    case "answer.rerouted": {
      const p = e.payload;
      const reroute = { from: p.from_label, to: p.to_label, reason: p.reason_code };
      const reroutes = { ...next.reroutes, [p.answer_id]: reroute };
      const a = next.answers[p.answer_id];
      return {
        ...next,
        reroutes,
        answers: a ? { ...next.answers, [p.answer_id]: { ...a, reroute } } : next.answers,
      };
    }
    case "answer.delta": {
      const p = e.payload;
      const a = next.answers[p.answer_id];
      if (!a || a.status !== "streaming" || a.revision !== p.revision) return next;
      if (!isCurrent(next, p.question_id, p.answer_id, p.revision)) return next;
      if (p.delta_seq <= a.lastDeltaSeq) return next; // duplicate / out-of-order
      const gap = a.gap || p.delta_seq !== a.lastDeltaSeq + 1;
      return {
        ...next,
        answers: {
          ...next.answers,
          [p.answer_id]: { ...a, text: a.text + p.text, lastDeltaSeq: p.delta_seq, gap },
        },
      };
    }
    case "answer.completed": {
      const p = e.payload;
      if (!isCurrent(next, p.question_id, p.answer_id, p.revision)) return next;
      return {
        ...next,
        answers: { ...next.answers, [p.answer_id]: completedToView(next.answers[p.answer_id], p) },
        currentAnswer: { ...next.currentAnswer, [p.question_id]: p.answer_id },
      };
    }
    case "answer.cancelled": {
      const a = next.answers[e.payload.answer_id];
      if (!a || a.status !== "streaming") return next;
      return {
        ...next,
        answers: {
          ...next.answers,
          [a.answerId]: { ...a, status: "cancelled", cancelReason: e.payload.reason },
        },
      };
    }
    case "answer.failed": {
      const p = e.payload;
      const a = next.answers[p.answer_id];
      if (!a) return next;
      return {
        ...next,
        answers: {
          ...next.answers,
          [p.answer_id]: {
            ...a,
            status: "failed",
            failure: { code: p.code, message: p.message, retryable: p.retryable },
          },
        },
      };
    }
    case "audio.gap":
      return {
        ...next,
        notices: pushNotice(
          next,
          {
            kind: "gap",
            code: e.payload.reason,
            message: `Audio gap on ${e.payload.source} (${
              Math.round((e.payload.end_ms - e.payload.start_ms) / 100) / 10
            } s) — ${GAP_REASONS[e.payload.reason]}. Nothing was invented for the gap.`,
          },
          now,
        ),
      };
    case "usage.updated":
      return {
        ...next,
        usage: {
          sttSeconds: e.payload.stt_seconds,
          inputTokens: e.payload.llm_input_tokens,
          outputTokens: e.payload.llm_output_tokens,
          remainingSeconds: e.payload.remaining_seconds,
        },
      };
    case "replay.gap":
      return {
        ...next,
        notices: pushNotice(
          next,
          {
            kind: "info",
            code: "replay_gap",
            message: "Some live events were missed while reconnecting; the session was resynced.",
          },
          now,
        ),
      };
    case "error":
      return {
        ...next,
        notices: pushNotice(
          next,
          { kind: "error", code: e.payload.code, message: e.payload.message },
          now,
        ),
      };
    case "pong":
      return next;
  }
}

export function currentAnswerFor(v: SessionView, questionId: string): AnswerView | null {
  const id = v.currentAnswer[questionId];
  return id ? (v.answers[id] ?? null) : null;
}
