import {
  AccountDeleted,
  ByokStatus,
  ChunkList,
  GitHubRepoList,
  GitHubStatus,
  Preferences,
  RunCapabilities,
  RunOut,
  type RunCreate,
  ConnectTicket,
  DocumentList,
  DocumentOut,
  ErrorBody,
  Health,
  Me,
  SessionList,
  SessionOut,
  PracticeInterview,
  PracticeReview,
  SnapshotOut,
  UsageOut,
  type ConsentRequest,
  type PracticeAnswerIn,
  type PracticeConfig,
  type SessionCreate,
} from "@jugaad/contracts";
import type { z } from "zod";

import { API_URL, DEV_TOKEN } from "./env";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryable: boolean,
    readonly requestId: string | null = null,
  ) {
    super(message);
  }
}

export class NetworkError extends ApiError {
  constructor() {
    super(0, "network_unreachable", "Cannot reach the Jugaad backend.", true);
  }
}

const TIMEOUT_MS = 15_000;

async function request<S extends z.ZodType>(
  schema: S | null,
  path: string,
  init: RequestInit = {},
): Promise<z.infer<S>> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  let res: Response;
  try {
    res = await fetch(new URL(path, API_URL), {
      ...init,
      signal: init.signal ?? controller.signal,
      headers: { Authorization: `Bearer ${DEV_TOKEN}`, ...(init.headers ?? {}) },
    });
  } catch {
    throw new NetworkError();
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    const body = ErrorBody.safeParse(await res.json().catch(() => null));
    if (body.success) {
      throw new ApiError(
        res.status,
        body.data.code,
        body.data.message,
        body.data.retryable,
        body.data.request_id,
      );
    }
    throw new ApiError(res.status, `http_${res.status}`, res.statusText, res.status >= 500);
  }
  if (schema === null || res.status === 204) return undefined as z.infer<S>;
  const json: unknown = await res.json();
  const parsed = schema.safeParse(json);
  if (!parsed.success) {
    throw new ApiError(res.status, "contract_mismatch", "Unexpected response from server.", false);
  }
  return parsed.data;
}

async function downloadBlob(path: string): Promise<Blob> {
  const res = await fetch(new URL(path, API_URL), {
    headers: { Authorization: `Bearer ${DEV_TOKEN}` },
  }).catch(() => {
    throw new NetworkError();
  });
  if (!res.ok) {
    const body = ErrorBody.safeParse(await res.json().catch(() => null));
    throw new ApiError(
      res.status,
      body.success ? body.data.code : `http_${res.status}`,
      body.success ? body.data.message : "Export failed.",
      false,
    );
  }
  return res.blob();
}

/** Save a blob through an ordinary browser download (the user picks where in the OS UI). */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

const jsonInit = (method: string, body: unknown, extra: Record<string, string> = {}) => ({
  method,
  body: JSON.stringify(body),
  headers: { "Content-Type": "application/json", ...extra },
});

export const api = {
  health: () => request(Health, "/health/ready", { headers: {} }),
  me: () => request(Me, "/v1/me"),
  usage: () => request(UsageOut, "/v1/usage"),
  listSessions: (cursor?: string) =>
    request(
      SessionList,
      `/v1/sessions?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
    ),
  getSession: (id: string) => request(SessionOut, `/v1/sessions/${id}`),
  createSession: (body: SessionCreate, idempotencyKey: string) =>
    request(
      SessionOut,
      "/v1/sessions",
      jsonInit("POST", body, { "Idempotency-Key": idempotencyKey }),
    ),
  consent: (id: string, body: ConsentRequest) =>
    request(SessionOut, `/v1/sessions/${id}/consent`, jsonInit("POST", body)),
  connect: (id: string) => request(ConnectTicket, `/v1/sessions/${id}/connect`, { method: "POST" }),
  endSession: (id: string) => request(SessionOut, `/v1/sessions/${id}/end`, { method: "POST" }),
  deleteSession: (id: string) => request(null, `/v1/sessions/${id}`, { method: "DELETE" }),
  exportSession: (id: string, format: "md" | "json") =>
    downloadBlob(`/v1/sessions/${id}/export?format=${format}`),
  startInterview: (sessionId: string, config: PracticeConfig) =>
    request(PracticeInterview, `/v1/practice/${sessionId}/interview`, jsonInit("POST", config)),
  getInterview: (sessionId: string) =>
    request(PracticeInterview, `/v1/practice/${sessionId}/interview`),
  answerInterview: (sessionId: string, body: PracticeAnswerIn) =>
    request(
      PracticeInterview,
      `/v1/practice/${sessionId}/interview/answer`,
      jsonInit("POST", body),
    ),
  interviewHint: (sessionId: string, questionIndex: number) =>
    request(
      PracticeInterview,
      `/v1/practice/${sessionId}/interview/hint`,
      jsonInit("POST", { question_index: questionIndex }),
    ),
  interviewSkip: (sessionId: string, questionIndex: number) =>
    request(
      PracticeInterview,
      `/v1/practice/${sessionId}/interview/skip`,
      jsonInit("POST", { question_index: questionIndex }),
    ),
  createReview: (sessionId: string) =>
    request(PracticeReview, `/v1/practice/${sessionId}/review`, { method: "POST" }),
  getReview: (sessionId: string) => request(PracticeReview, `/v1/practice/${sessionId}/review`),
  exportPractice: (sessionId: string, format: "md" | "json") =>
    downloadBlob(`/v1/practice/${sessionId}/export?format=${format}`),

  listDocuments: () => request(DocumentList, "/v1/documents"),
  uploadDocument: (file: File, docType: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("doc_type", docType);
    return request(DocumentOut, "/v1/documents", { method: "POST", body: form });
  },
  /** Upload one explicitly chosen, previewed image (raw body; memory-only on the server). */
  submitSnapshot: (sessionId: string, image: Blob) =>
    request(SnapshotOut, `/v1/sessions/${sessionId}/snapshots`, {
      method: "POST",
      body: image,
      headers: {
        "Content-Type": ["image/png", "image/jpeg", "image/webp"].includes(image.type)
          ? image.type
          : "application/octet-stream",
      },
    }),
  deleteSnapshot: (sessionId: string, snapshotId: string) =>
    request(null, `/v1/sessions/${sessionId}/snapshots/${snapshotId}`, { method: "DELETE" }),
  documentChunks: (id: string) => request(ChunkList, `/v1/documents/${id}/chunks`),
  deleteDocument: (id: string) => request(null, `/v1/documents/${id}`, { method: "DELETE" }),

  // M9/M10/M11: preferences, own keys, GitHub, code runs, account data.
  setPreferences: (prefs: Preferences) =>
    request(Preferences, "/v1/me/preferences", jsonInit("PUT", prefs)),
  byokStatus: (sessionId: string) => request(ByokStatus, `/v1/sessions/${sessionId}/byok`),
  byokAttach: (sessionId: string, provider: "openai" | "anthropic", apiKey: string) =>
    request(
      ByokStatus,
      `/v1/sessions/${sessionId}/byok`,
      jsonInit("PUT", { provider, api_key: apiKey }),
    ),
  byokDetach: (sessionId: string) =>
    request(ByokStatus, `/v1/sessions/${sessionId}/byok`, { method: "DELETE" }),
  github: () => request(GitHubStatus, "/v1/integrations/github"),
  githubConnect: () => request(GitHubStatus, "/v1/integrations/github/connect", { method: "POST" }),
  githubPoll: () => request(GitHubStatus, "/v1/integrations/github/poll", { method: "POST" }),
  githubDisconnect: () => request(GitHubStatus, "/v1/integrations/github", { method: "DELETE" }),
  githubRepos: () => request(GitHubRepoList, "/v1/integrations/github/repos"),
  githubImport: (repo: string) =>
    request(DocumentOut, "/v1/integrations/github/import", jsonInit("POST", { repo })),
  runCapabilities: () => request(RunCapabilities, "/v1/runs/capabilities"),
  createRun: (body: RunCreate, idempotencyKey: string) =>
    request(RunOut, "/v1/runs", jsonInit("POST", body, { "Idempotency-Key": idempotencyKey })),
  getRun: (id: string) => request(RunOut, `/v1/runs/${id}`),
  exportAccount: () => downloadBlob("/v1/me/export"),
  deleteAccount: () => request(AccountDeleted, "/v1/me", jsonInit("DELETE", { confirm: "DELETE" })),
};

export function describeError(err: unknown): string {
  if (err instanceof NetworkError)
    return "The Jugaad backend is not reachable. Start it with `uv run uvicorn …` (see README) and retry.";
  if (err instanceof ApiError) return withRequestId(err.message, err.status, err.requestId);
  return "Something went wrong.";
}

/** Server faults carry the request ID so support can find the (content-free) log line. */
export function withRequestId(message: string, status: number, requestId: string | null): string {
  return status >= 500 && requestId ? `${message} (request ID ${requestId})` : message;
}
