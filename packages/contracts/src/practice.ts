/** Mock interview contracts — mirror of services/api/app/contracts/practice.py. */
import { z } from "zod";

import { ProviderMode, QuestionKind } from "./events";

export const PracticeTrack = z.enum(["general", "backend", "data", "manager"]);
export const PracticeDifficulty = z.enum(["easy", "medium", "hard", "mixed"]);
export const InterviewerStyle = z.enum(["supportive", "neutral", "challenging"]);
export const AnswerInput = z.enum(["text", "voice"]);
export type PracticeTrack = z.infer<typeof PracticeTrack>;
export type PracticeDifficulty = z.infer<typeof PracticeDifficulty>;
export type InterviewerStyle = z.infer<typeof InterviewerStyle>;
export type AnswerInput = z.infer<typeof AnswerInput>;

export const MAX_PRACTICE_ANSWER_CHARS = 20_000;
export const PRACTICE_KINDS = [
  "personal",
  "behavioral",
  "technical",
  "coding",
  "system_design",
] as const satisfies readonly QuestionKind[];

export const PracticeConfig = z.object({
  track: PracticeTrack,
  difficulty: PracticeDifficulty,
  question_count: z.int().min(1).max(8),
  kinds: z.array(QuestionKind).min(1),
  interviewer_style: InterviewerStyle,
  hints_enabled: z.boolean(),
  follow_ups: z.boolean(),
  time_limits: z.boolean(),
});
export type PracticeConfig = z.infer<typeof PracticeConfig>;

export const AnswerPart = z.object({
  text: z.string(),
  code: z.string().nullable(),
  input: AnswerInput,
  speaking_ms: z.int().nullable(),
  submitted_at: z.string(),
});
export type AnswerPart = z.infer<typeof AnswerPart>;

export const FollowUp = z.object({
  text: z.string(),
  dimension_id: z.string(),
  answer: AnswerPart.nullable(),
});
export type FollowUp = z.infer<typeof FollowUp>;

export const InterviewerTurn = z.object({
  kind: z.enum(["intro", "question", "follow_up", "closing"]),
  question_index: z.int().nullable(),
  text: z.string(),
});
export type InterviewerTurn = z.infer<typeof InterviewerTurn>;

export const QuestionStatus = z.enum([
  "pending",
  "active",
  "follow_up",
  "answered",
  "skipped",
  "not_reached",
]);
export type QuestionStatus = z.infer<typeof QuestionStatus>;

export const PracticeQuestion = z.object({
  index: z.int().min(0),
  bank_id: z.string(),
  kind: QuestionKind,
  difficulty: z.enum(["easy", "medium", "hard"]),
  text: z.string(),
  time_limit_s: z.int().nullable(),
  status: QuestionStatus,
  asked_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  hints_total: z.int().min(0),
  hints_revealed: z.array(z.string()),
  checklist: z.array(z.string()).nullable(),
  checklist_before_answer: z.boolean(),
  answer: AnswerPart.nullable(),
  follow_ups: z.array(FollowUp),
});
export type PracticeQuestion = z.infer<typeof PracticeQuestion>;

export const PracticeInterview = z.object({
  session_id: z.uuid(),
  rubric_version: z.string(),
  bank_version: z.int(),
  config: PracticeConfig,
  status: z.enum(["in_progress", "finished"]),
  current_index: z.int().nullable(),
  started_at: z.string(),
  finished_at: z.string().nullable(),
  notes: z.array(z.string()),
  questions: z.array(PracticeQuestion),
  turns: z.array(InterviewerTurn),
  review_available: z.boolean(),
});
export type PracticeInterview = z.infer<typeof PracticeInterview>;

export interface PracticeAnswerIn {
  question_index: number;
  part: number;
  text: string;
  code?: string | null;
  input: AnswerInput;
  speaking_ms?: number | null;
}

export const Evidence = z.object({ part: z.string(), quote: z.string(), signal: z.string() });
export type Evidence = z.infer<typeof Evidence>;

export const DimensionResult = z.object({
  id: z.string(),
  label: z.string(),
  status: z.enum(["observed", "not_observed", "not_assessed"]),
  evidence: z.array(Evidence),
});
export type DimensionResult = z.infer<typeof DimensionResult>;

export const FillerStats = z.object({
  total: z.int().min(0),
  per_100_words: z.number().nullable(),
  terms: z.record(z.string(), z.int()),
});

export const ReviewQuestion = z.object({
  index: z.int(),
  bank_id: z.string(),
  kind: QuestionKind,
  text: z.string(),
  status: QuestionStatus,
  time_used_s: z.int().nullable(),
  time_limit_s: z.int().nullable(),
  over_time: z.boolean(),
  word_count: z.int(),
  hints_used: z.int(),
  hints_total: z.int(),
  checklist_before_answer: z.boolean(),
  follow_ups_asked: z.int(),
  filler: FillerStats,
  pace_wpm: z.number().nullable(),
  dimensions: z.array(DimensionResult),
  missed: z.array(z.string()),
  drills: z.array(z.string()),
  notes: z.array(z.string()),
});
export type ReviewQuestion = z.infer<typeof ReviewQuestion>;

export const ReviewSummary = z.object({
  questions_total: z.int(),
  answered: z.int(),
  skipped: z.int(),
  not_reached: z.int(),
  dimensions_observed: z.int(),
  dimensions_assessed: z.int(),
  hints_used: z.int(),
  follow_ups_asked: z.int(),
  total_words: z.int(),
  filler_per_100_words: z.number().nullable(),
  pace_wpm: z.number().nullable(),
});
export type ReviewSummary = z.infer<typeof ReviewSummary>;

export const PracticeReview = z.object({
  session_id: z.uuid(),
  rubric_version: z.string(),
  generator: z.literal("rules"),
  model_id: z.string().nullable(),
  provider_mode: ProviderMode,
  created_at: z.string(),
  summary: ReviewSummary,
  questions: z.array(ReviewQuestion),
  study_plan: z.array(z.string()),
  uncertainty: z.array(z.string()),
});
export type PracticeReview = z.infer<typeof PracticeReview>;
