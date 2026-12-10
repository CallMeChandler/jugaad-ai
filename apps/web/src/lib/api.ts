/** Browser-side API client. Only the public API URL is used here: no secrets in the web bundle. */
import {
  AccountDeleted,
  BillingOut,
  DocumentList,
  DocumentOut,
  ErrorBody,
  GitHubRepoList,
  GitHubStatus,
  Me,
  Preferences,
  RedirectOut,
  SessionList,
  UsageOut,
} from "@jugaad/contracts";
import type { z } from "zod";

export const API_URL = process.env.NEXT_PUBLIC_JUGAAD_API_URL?.trim() || "http://127.0.0.1:8000";
/** Accepted by the API only in local mock-auth mode on loopback. Not a secret. */
const MOCK_TOKEN = "mock-local-dev";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId: string | null = null,
  ) {
    super(message);
  }
}

async function request<S extends z.ZodType>(
  schema: S | null,
  path: string,
  init: RequestInit = {},
): Promise<z.infer<S>> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15_000);
  let res: Response;
  try {
    res = await fetch(new URL(path, API_URL), {
      ...init,
      signal: controller.signal,
      headers: { Authorization: `Bearer ${MOCK_TOKEN}`, ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "network_unreachable", `Cannot reach the Jugaad API at ${API_URL}.`);
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    const body = ErrorBody.safeParse(await res.json().catch(() => null));
    throw body.success
      ? new ApiError(res.status, body.data.code, body.data.message, body.data.request_id)
      : new ApiError(res.status, "http_error", `Request failed (${res.status}).`);
  }
  if (schema === null || res.status === 204) return undefined as z.infer<S>;
  const parsed = schema.safeParse(await res.json());
  if (!parsed.success)
    throw new ApiError(res.status, "contract_mismatch", "Unexpected response from the API.");
  return parsed.data;
}

export const api = {
  me: () => request(Me, "/v1/me"),
  usage: () => request(UsageOut, "/v1/usage"),
  sessions: () => request(SessionList, "/v1/sessions?limit=50"),
  deleteSession: (id: string) => request(null, `/v1/sessions/${id}`, { method: "DELETE" }),
  exportSession: (id: string) => download(`/v1/sessions/${id}/export?format=md`),
  exportAccount: () => download("/v1/me/export"),
  deleteAccount: () => request(AccountDeleted, "/v1/me", json("DELETE", { confirm: "DELETE" })),
  documents: () => request(DocumentList, "/v1/documents"),
  deleteDocument: (id: string) => request(null, `/v1/documents/${id}`, { method: "DELETE" }),
  uploadDocument: (file: File, docType: "resume" | "job_description" | "notes" | "other") => {
    const form = new FormData();
    form.set("file", file);
    form.set("doc_type", docType);
    return request(null, "/v1/documents", { method: "POST", body: form });
  },
  billing: () => request(BillingOut, "/v1/billing"),
  checkout: (plan: "pro" | "power") =>
    request(RedirectOut, "/v1/billing/checkout", json("POST", { plan })),
  portal: () => request(RedirectOut, "/v1/billing/portal", { method: "POST" }),
  github: () => request(GitHubStatus, "/v1/integrations/github"),
  githubConnect: () => request(GitHubStatus, "/v1/integrations/github/connect", { method: "POST" }),
  githubPoll: () => request(GitHubStatus, "/v1/integrations/github/poll", { method: "POST" }),
  githubDisconnect: () => request(GitHubStatus, "/v1/integrations/github", { method: "DELETE" }),
  githubRepos: () => request(GitHubRepoList, "/v1/integrations/github/repos"),
  githubImport: (repo: string) =>
    request(DocumentOut, "/v1/integrations/github/import", json("POST", { repo })),
  reindex: (id: string) => request(DocumentOut, `/v1/documents/${id}/reindex`, { method: "POST" }),
  setPreferences: (prefs: Preferences) =>
    request(Preferences, "/v1/me/preferences", json("PUT", prefs)),
};

async function download(path: string): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(new URL(path, API_URL), {
      headers: { Authorization: `Bearer ${MOCK_TOKEN}` },
    });
  } catch {
    throw new ApiError(0, "network_unreachable", `Cannot reach the Jugaad API at ${API_URL}.`);
  }
  if (!res.ok) {
    const body = ErrorBody.safeParse(await res.json().catch(() => null));
    throw new ApiError(
      res.status,
      body.success ? body.data.code : "http_error",
      body.success ? body.data.message : "Export failed.",
    );
  }
  return res.blob();
}

/** Save a blob through an ordinary browser download (user-initiated). */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function json(method: string, body: unknown): RequestInit {
  return { method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" } };
}

export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 401)
      return "Not signed in. Hosted sign-in (OIDC) is not configured in this build.";
    return e.status >= 500 && e.requestId ? `${e.message} (request ID ${e.requestId})` : e.message;
  }
  return e instanceof Error ? e.message : "Something went wrong.";
}
