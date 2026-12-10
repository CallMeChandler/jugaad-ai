/** REST response contracts (`/v1`) — mirror of services/api/app/contracts/api.py. */
import { z } from "zod";

import { AnswerStyle, AudioSource, ProviderMode, SessionMode, SessionStatus } from "./events";

export const ErrorBody = z.object({
  code: z.string(),
  message: z.string(),
  request_id: z.string().nullable(),
  retryable: z.boolean(),
});
export type ErrorBody = z.infer<typeof ErrorBody>;

export const Quota = z.object({
  plan: z.string(),
  period: z.string(),
  practice_seconds_limit: z.int(),
  practice_seconds_used: z.int(),
  llm_tokens_used: z.int(),
  remaining_seconds: z.int(),
  llm_tokens_limit: z.int().default(0),
  runner_seconds_used: z.int().default(0),
  runner_seconds_limit: z.int().default(0),
  warnings: z.array(z.string()).default([]),
});
export type Quota = z.infer<typeof Quota>;

export const Health = z.object({
  status: z.enum(["ok", "degraded", "unavailable"]),
  checks: z.record(z.string(), z.string()).default({}),
  provider_mode: ProviderMode,
  version: z.string(),
});
export type Health = z.infer<typeof Health>;

export const Preferences = z.object({ allow_provider_fallback: z.boolean().default(false) });
export type Preferences = z.infer<typeof Preferences>;

export const ByokProvider = z.enum(["openai", "anthropic"]);
export type ByokProvider = z.infer<typeof ByokProvider>;

export const Features = z.object({
  code_runner: z.enum(["disabled", "local"]).default("disabled"),
  github: z.enum(["disabled", "mock", "app"]).default("disabled"),
  billing: z.enum(["disabled", "mock", "stripe"]).default("disabled"),
  provider_fallback: z.string().nullable().default(null),
  byok: z.array(ByokProvider).default([]),
});
export type Features = z.infer<typeof Features>;

export const Me = z.object({
  id: z.uuid(),
  display_name: z.string(),
  auth: z.enum(["mock", "oidc"]),
  provider_mode: ProviderMode,
  quota: Quota,
  plan: z.string().default("free"),
  preferences: Preferences.default({ allow_provider_fallback: false }),
  features: Features.default({
    code_runner: "disabled",
    github: "disabled",
    billing: "disabled",
    provider_fallback: null,
    byok: [],
  }),
});
export type Me = z.infer<typeof Me>;

export const AccountDeleteRequest = z.object({ confirm: z.literal("DELETE") });
export type AccountDeleteRequest = z.infer<typeof AccountDeleteRequest>;

export const AccountDeleted = z.object({
  sessions_deleted: z.number().int().nonnegative(),
  documents_deleted: z.number().int().nonnegative(),
  originals_queued: z.number().int().nonnegative(),
  github: z.enum(["revoked", "not_confirmed", "not_connected"]),
  retained: z.array(z.string()),
});
export type AccountDeleted = z.infer<typeof AccountDeleted>;

export const AnswerLength = z.enum(["short", "medium", "long"]);
export const CodeLanguage = z.enum(["python", "cpp", "java", "javascript"]);
export type AnswerLength = z.infer<typeof AnswerLength>;
export type CodeLanguage = z.infer<typeof CodeLanguage>;

export const SessionFlow = z.enum(["coaching", "mock_interview"]);
export type SessionFlow = z.infer<typeof SessionFlow>;

export const ConsentState = z.object({
  consent_version: z.string(),
  consented_at: z.string(),
  sources: z.array(AudioSource),
  screen_snapshots: z.boolean(),
  presenter_privacy: z.boolean().default(false),
});

export const SessionOut = z.object({
  id: z.uuid(),
  mode: SessionMode,
  status: SessionStatus,
  role: z.string(),
  company: z.string().nullable(),
  language: z.string(),
  answer_length: AnswerLength,
  default_style: AnswerStyle,
  code_language: CodeLanguage,
  document_ids: z.array(z.uuid()),
  save_content: z.boolean(),
  auto_suggest: z.boolean(),
  retention_days: z.int(),
  flow: SessionFlow,
  consent: ConsentState.nullable(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  ended_at: z.string().nullable(),
  question_count: z.int(),
  provider_mode: ProviderMode,
});
export type SessionOut = z.infer<typeof SessionOut>;

export const SessionList = z.object({
  items: z.array(SessionOut),
  next_cursor: z.string().nullable(),
});
export type SessionList = z.infer<typeof SessionList>;

export interface SessionCreate {
  mode: SessionMode;
  role: string;
  company?: string | null;
  job_description?: string | null;
  language?: string;
  answer_length?: AnswerLength;
  default_style?: AnswerStyle;
  code_language?: CodeLanguage;
  document_ids?: string[];
  save_content?: boolean;
  auto_suggest?: boolean;
  retention_days?: number;
  flow?: SessionFlow;
}

export interface ConsentRequest {
  consent_version: string;
  organizer_permits_ai: boolean;
  participants_consent: boolean;
  sources: ("mic" | "system")[];
  screen_snapshots: boolean;
  presenter_privacy?: boolean;
}

export const ConnectTicket = z.object({
  ticket: z.string(),
  expires_at: z.string(),
  ws_path: z.string(),
  protocol_version: z.int(),
});
export type ConnectTicket = z.infer<typeof ConnectTicket>;

export const SnapshotOut = z.object({
  id: z.uuid(),
  mime: z.enum(["image/png", "image/jpeg"]),
  width: z.int().min(1),
  height: z.int().min(1),
  bytes: z.int().min(1),
  expires_at: z.string(),
});
export type SnapshotOut = z.infer<typeof SnapshotOut>;

export const DocumentSource = z.object({
  kind: z.literal("github"),
  repo: z.string(),
  ref: z.string(),
  commit: z.string(),
  html_url: z.string(),
  files_indexed: z.int().default(0),
  files_skipped: z.int().default(0),
  truncated: z.boolean().default(false),
});
export type DocumentSource = z.infer<typeof DocumentSource>;

export const DocumentOut = z.object({
  id: z.uuid(),
  filename: z.string(),
  doc_type: z.enum(["resume", "job_description", "notes", "other", "repository"]),
  mime: z.string(),
  size: z.int(),
  sha256: z.string(),
  parse_status: z.enum(["pending", "parsing", "ready", "failed"]),
  error: z.string().nullable(),
  page_count: z.int().nullable(),
  chunk_count: z.int(),
  created_at: z.string(),
  synthetic: z.boolean(),
  source: DocumentSource.nullable().optional(),
});
export type DocumentOut = z.infer<typeof DocumentOut>;

export const DocumentList = z.object({ items: z.array(DocumentOut) });

export const ChunkList = z.object({
  items: z.array(
    z.object({
      ordinal: z.int(),
      section: z.string(),
      location: z.string(),
      text: z.string(),
      embedded: z.boolean(),
    }),
  ),
});
export type ChunkList = z.infer<typeof ChunkList>;

export const UsageOut = z.object({ quota: Quota, provider_mode: ProviderMode });
