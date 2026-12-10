/** Public, non-secret client configuration. Never put credentials in VITE_ variables. */
const raw = import.meta.env.VITE_JUGAAD_API_URL as string | undefined;

export const API_URL = (raw && raw.trim()) || "http://127.0.0.1:8000";

export function wsUrl(path: string): string {
  const u = new URL(path, API_URL);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  return u.toString();
}

/**
 * Local development uses loopback-only mock auth (the server refuses it elsewhere).
 * Production builds will use OIDC via the system browser (PKCE) — not implemented yet.
 */
export const DEV_TOKEN = "mock-local-dev";
