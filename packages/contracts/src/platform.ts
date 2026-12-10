// M9/M10 REST contracts: code runs, GitHub, BYOK, billing.
// Mirrors services/api/app/contracts/platform.py (checked against the exported
// OpenAPI document in contracts.test.ts).
import { z } from "zod";

import { CodeLanguage, Quota } from "./api";

export const RunTestStatus = z.enum([
  "passed",
  "failed",
  "completed",
  "runtime_error",
  "timeout",
  "memory_limit",
  "output_limit",
  "killed",
  "sandbox_error",
]);

export const RunTestIn = z.object({
  name: z
    .string()
    .max(60)
    .regex(/^[\w .,:()#/-]{1,60}$/)
    .nullable()
    .optional(),
  stdin: z.string().max(16_384).default(""),
  expected_stdout: z.string().max(16_384).nullable().optional(),
});
export type RunTestIn = z.input<typeof RunTestIn>;

export const RunCreate = z.object({
  language: CodeLanguage,
  code: z.string().min(1).max(65_536),
  tests: z.array(RunTestIn).max(10).default([]),
  session_id: z.uuid().nullable().optional(),
});
export type RunCreate = z.input<typeof RunCreate>;

export const RunTestOut = z.object({
  name: z.string(),
  status: RunTestStatus,
  exit_code: z.int().nullable(),
  stdout: z.string(),
  stderr: z.string(),
  truncated: z.boolean(),
  wall_ms: z.int(),
  expected_stdout: z.string().nullable(),
});
export type RunTestOut = z.infer<typeof RunTestOut>;

export const RunOut = z.object({
  id: z.uuid(),
  status: z.enum(["queued", "running", "passed", "failed", "completed", "compile_error", "error"]),
  language: CodeLanguage,
  session_id: z.uuid().nullable(),
  compile: z
    .object({ status: z.string(), stderr: z.string(), wall_ms: z.int() })
    .nullable()
    .default(null),
  tests: z.array(RunTestOut).default([]),
  runner_ms: z.int().default(0),
  error_code: z.string().nullable().default(null),
  message: z.string().nullable().default(null),
  created_at: z.string(),
  finished_at: z.string().nullable().default(null),
  expires_at: z.string(),
});
export type RunOut = z.infer<typeof RunOut>;

export const RunCapabilities = z.object({
  enabled: z.boolean(),
  mode: z.enum(["disabled", "local"]),
  isolation: z.enum(["disabled", "pending", "passed", "failed", "unavailable", "unreachable"]),
  languages: z.array(CodeLanguage),
  reason: z.string().nullable().default(null),
});
export type RunCapabilities = z.infer<typeof RunCapabilities>;

export const GitHubStatus = z.object({
  mode: z.enum(["disabled", "mock", "app"]),
  status: z.enum(["disconnected", "pending", "active", "revoked", "error"]),
  login: z.string().nullable().default(null),
  user_code: z.string().nullable().default(null),
  verification_uri: z.string().nullable().default(null),
  expires_at: z.string().nullable().default(null),
  interval_s: z.int().nullable().default(null),
  install_url: z.string().nullable().default(null),
  message: z.string().nullable().default(null),
});
export type GitHubStatus = z.infer<typeof GitHubStatus>;

export const GitHubRepo = z.object({
  full_name: z.string(),
  private: z.boolean(),
  default_branch: z.string(),
  html_url: z.string(),
});
export const GitHubRepoList = z.object({ items: z.array(GitHubRepo) });
export type GitHubRepo = z.infer<typeof GitHubRepo>;

export const ByokStatus = z.object({
  provider: z.enum(["openai", "anthropic"]).nullable(),
  available: z.array(z.enum(["openai", "anthropic"])),
});
export type ByokStatus = z.infer<typeof ByokStatus>;

export const PlanInfo = z.object({
  id: z.enum(["free", "pro", "power"]),
  ai_seconds: z.int(),
  llm_tokens: z.int(),
  runner_seconds: z.int(),
  purchasable: z.boolean(),
});
export const SubscriptionOut = z.object({
  plan: z.string(),
  status: z.string(),
  cancel_at_period_end: z.boolean(),
  current_period_end: z.string().nullable(),
});
export const BillingOut = z.object({
  mode: z.enum(["disabled", "mock", "stripe"]),
  test_mode: z.boolean(),
  plan: z.string(),
  subscriptions: z.array(SubscriptionOut),
  plans: z.array(PlanInfo),
  quota: Quota,
});
export type BillingOut = z.infer<typeof BillingOut>;
export type PlanInfo = z.infer<typeof PlanInfo>;

export const RedirectOut = z.object({ url: z.string() });

/** Only open provider/GitHub URLs that are https (mock billing pages: loopback http). */
export function isSafeExternalUrl(raw: string): boolean {
  try {
    const u = new URL(raw);
    if (u.protocol === "https:") return true;
    return u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost");
  } catch {
    return false;
  }
}
