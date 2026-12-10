/**
 * Realtime protocol v1 — TypeScript mirror of services/api/app/contracts/events.py.
 * Both sides are checked against packages/contracts/fixtures/events.v1.json.
 */
import { z } from "zod";

export const PROTOCOL_VERSION = 1 as const;
export const CONSENT_VERSION = "2026-12-08.1";

export const SessionMode = z.enum(["practice", "authorized_live", "restricted"]);
export const SessionStatus = z.enum([
  "created",
  "ready",
  "running",
  "paused",
  "reconnecting",
  "ended",
  "failed",
]);
export const AudioSource = z.enum(["mic", "system", "simulated"]);
export const AnswerStyle = z.enum([
  "quick",
  "detailed",
  "star",
  "technical",
  "code",
  "system_design",
]);
export const QuestionKind = z.enum([
  "behavioral",
  "technical",
  "coding",
  "system_design",
  "personal",
  "other",
]);
export const ProviderMode = z.enum(["mock", "real"]);
export const HealthState = z.enum(["ok", "degraded", "unavailable", "disabled"]);
export const SpeakerLabel = z.enum(["interviewer", "candidate", "unknown"]);

export type SessionMode = z.infer<typeof SessionMode>;
export type SessionStatus = z.infer<typeof SessionStatus>;
export type AudioSource = z.infer<typeof AudioSource>;
export type AnswerStyle = z.infer<typeof AnswerStyle>;
export type QuestionKind = z.infer<typeof QuestionKind>;
export type ProviderMode = z.infer<typeof ProviderMode>;

const uuid = z.uuid();
const nonNeg = z.int().nonnegative();
const revision = z.int().min(1);
const empty = z.strictObject({});

// ---------------------------------------------------------------- client payloads

export const clientPayloads = {
  "session.auth": z.strictObject({
    ticket: z.string().min(16).max(256),
    last_server_seq: nonNeg.nullable().optional(),
    role: z.enum(["control", "audio"]).optional(),
  }),
  "session.start": z.strictObject({ sources: z.array(AudioSource).max(3).default([]) }),
  "session.pause": empty,
  "session.resume": empty,
  "session.stop": empty,
  "question.ask": z.strictObject({
    text: z.string().min(1).max(2000),
    style: AnswerStyle.nullable().optional(),
    snapshot_id: uuid.nullable().optional(),
    question_id: uuid.nullable().optional(),
  }),
  "question.cancel": z.strictObject({ question_id: uuid, revision }),
  "transcript.edit": z.strictObject({
    segment_id: uuid,
    expected_revision: revision,
    text: z.string().min(1).max(4000),
  }),
  "session.ack": z.strictObject({ last_server_seq: nonNeg }),
  ping: empty,
} as const;

export type ClientEventType = keyof typeof clientPayloads;
export type ClientPayload<T extends ClientEventType> = z.input<(typeof clientPayloads)[T]>;

// ---------------------------------------------------------------- server payloads

export const TranscriptSegment = z.strictObject({
  segment_id: uuid,
  source: AudioSource,
  speaker_label: SpeakerLabel,
  start_ms: nonNeg,
  end_ms: nonNeg,
  revision,
  text: z.string(),
  edited: z.boolean().default(false),
  /** Microphone segment repeating a system-audio segment (speaker echo). Hidden in clients. */
  echo_of: uuid.nullable().default(null),
});

export const QuestionDetected = z.strictObject({
  question_id: uuid,
  revision,
  text: z.string(),
  confidence: z.number().min(0).max(1),
  kind: QuestionKind,
  origin: z.enum(["detected", "manual"]),
  segment_ids: z.array(uuid),
  is_follow_up: z.boolean().default(false),
  // Ephemeral snapshot attached when asking (memory-only on the server).
  snapshot_id: uuid.nullable().default(null),
});

export const AnswerSection = z.strictObject({
  kind: z.enum([
    "summary",
    "talking_points",
    "star",
    "approach",
    "code",
    "complexity",
    "edge_cases",
    "tests",
    "design",
    "tradeoffs",
    "clarify",
    "detail",
  ]),
  title: z.string(),
  markdown: z.string(),
});

export const EvidenceRef = z.strictObject({
  evidence_id: z.string(),
  label: z.string(),
  document_id: uuid.nullable().optional(),
  location: z.string().nullable().optional(),
  url: z
    .string()
    .max(2048)
    .regex(/^https:\/\/github\.com\//)
    .nullable()
    .optional(),
});

export const AnswerCompleted = z.strictObject({
  answer_id: uuid,
  question_id: uuid,
  revision,
  markdown: z.string(),
  sections: z.array(AnswerSection),
  evidence: z.array(EvidenceRef),
  missing_evidence: z.array(z.string()),
  first_token_ms: nonNeg.nullable(),
  latency_ms: nonNeg,
  usage: z.record(z.string(), z.int()),
});

export const SessionState = z.strictObject({
  status: SessionStatus,
  mode: SessionMode,
  active_sources: z.array(AudioSource),
  capture_active: z.boolean(),
  provider_health: z.strictObject({ stt: HealthState, llm: HealthState }),
  provider_mode: ProviderMode,
  persistence: z.boolean(),
  auto_suggest: z.boolean(),
  started_at: z.iso.datetime({ offset: true }).nullable().optional(),
  reason: z.string().nullable().optional(),
});

export const serverPayloads = {
  "session.state": SessionState,
  "session.snapshot": z.strictObject({
    segments: z.array(TranscriptSegment),
    questions: z.array(QuestionDetected),
    answers: z.array(AnswerCompleted),
  }),
  "transcript.partial": TranscriptSegment,
  "transcript.final": TranscriptSegment,
  "question.detected": QuestionDetected,
  "answer.started": z.strictObject({
    answer_id: uuid,
    question_id: uuid,
    revision,
    style: AnswerStyle,
    model_label: z.string(),
    provider_mode: ProviderMode,
  }),
  "answer.rerouted": z.strictObject({
    answer_id: uuid,
    question_id: uuid,
    revision,
    from_label: z.string(),
    to_label: z.string(),
    reason_code: z.string(),
  }),
  "answer.delta": z.strictObject({
    answer_id: uuid,
    question_id: uuid,
    revision,
    delta_seq: nonNeg,
    text: z.string(),
  }),
  "answer.completed": AnswerCompleted,
  "answer.cancelled": z.strictObject({
    answer_id: uuid,
    question_id: uuid,
    revision,
    reason: z.enum(["user", "superseded", "session_stopped", "session_paused"]),
  }),
  "answer.failed": z.strictObject({
    answer_id: uuid,
    question_id: uuid,
    revision,
    code: z.string(),
    message: z.string(),
    retryable: z.boolean(),
  }),
  "audio.gap": z.strictObject({
    source: AudioSource,
    start_ms: nonNeg,
    end_ms: nonNeg,
    reason: z.enum([
      "overflow",
      "sequence_gap",
      "decode_error",
      "provider_reconnect",
      "client_discontinuity",
    ]),
  }),
  "usage.updated": z.strictObject({
    stt_seconds: z.number(),
    llm_input_tokens: z.int(),
    llm_output_tokens: z.int(),
    remaining_seconds: z.int(),
  }),
  "replay.gap": z.strictObject({ first_missing_seq: z.int(), last_missing_seq: z.int() }),
  error: z.strictObject({ code: z.string(), message: z.string(), retryable: z.boolean() }),
  pong: empty,
} as const;

export type ServerEventType = keyof typeof serverPayloads;
export type ServerPayload<T extends ServerEventType> = z.output<(typeof serverPayloads)[T]>;
export type TranscriptSegment = z.output<typeof TranscriptSegment>;
export type QuestionDetected = z.output<typeof QuestionDetected>;
export type AnswerCompleted = z.output<typeof AnswerCompleted>;
export type AnswerSection = z.output<typeof AnswerSection>;
export type EvidenceRef = z.output<typeof EvidenceRef>;
export type SessionState = z.output<typeof SessionState>;

// ---------------------------------------------------------------- envelopes

const envelopeBase = {
  v: z.literal(PROTOCOL_VERSION),
  event_id: uuid,
  session_id: uuid,
  seq: nonNeg,
};

function clientEnvelope<T extends ClientEventType>(type: T) {
  return z.strictObject({ ...envelopeBase, type: z.literal(type), payload: clientPayloads[type] });
}

function serverEnvelope<T extends ServerEventType>(type: T) {
  return z.strictObject({
    ...envelopeBase,
    server_ts: nonNeg,
    type: z.literal(type),
    payload: serverPayloads[type],
  });
}

export const ClientEvent = z.discriminatedUnion("type", [
  clientEnvelope("session.auth"),
  clientEnvelope("session.start"),
  clientEnvelope("session.pause"),
  clientEnvelope("session.resume"),
  clientEnvelope("session.stop"),
  clientEnvelope("question.ask"),
  clientEnvelope("question.cancel"),
  clientEnvelope("transcript.edit"),
  clientEnvelope("session.ack"),
  clientEnvelope("ping"),
]);

export const ServerEvent = z.discriminatedUnion("type", [
  serverEnvelope("session.state"),
  serverEnvelope("session.snapshot"),
  serverEnvelope("transcript.partial"),
  serverEnvelope("transcript.final"),
  serverEnvelope("question.detected"),
  serverEnvelope("answer.started"),
  serverEnvelope("answer.rerouted"),
  serverEnvelope("answer.delta"),
  serverEnvelope("answer.completed"),
  serverEnvelope("answer.cancelled"),
  serverEnvelope("answer.failed"),
  serverEnvelope("audio.gap"),
  serverEnvelope("usage.updated"),
  serverEnvelope("replay.gap"),
  serverEnvelope("error"),
  serverEnvelope("pong"),
]);

export type ClientEvent = z.output<typeof ClientEvent>;
export type ServerEvent = z.output<typeof ServerEvent>;

/** Validate an inbound server message. Returns null (never throws) for invalid input. */
export function parseServerEvent(raw: unknown): ServerEvent | null {
  const result = ServerEvent.safeParse(raw);
  return result.success ? result.data : null;
}

export function makeClientEvent<T extends ClientEventType>(
  type: T,
  sessionId: string,
  seq: number,
  payload: ClientPayload<T>,
  eventId: string = crypto.randomUUID(),
): ClientEvent {
  return ClientEvent.parse({
    v: PROTOCOL_VERSION,
    type,
    event_id: eventId,
    session_id: sessionId,
    seq,
    payload,
  });
}
