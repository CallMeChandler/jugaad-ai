import { defineConfig, devices } from "@playwright/test";

/**
 * The E2E API always runs in deterministic mock mode on its own port. Environment
 * variables override the repo `.env`, which may hold real-provider settings for local
 * use; without this the suite would call paid providers or attach to a dev server.
 */
const API_PORT = 8100;
const UI_PORT = 1520;
const mockApiEnv: Record<string, string> = {
  JUGAAD_ENVIRONMENT: "local",
  JUGAAD_PROVIDER_MODE: "mock",
  JUGAAD_AUTH_MODE: "mock",
  JUGAAD_STORAGE: "memory",
  JUGAAD_GITHUB: "mock",
  JUGAAD_BILLING: "mock",
  JUGAAD_CODE_RUNNER: "disabled",
  JUGAAD_BYOK_ENABLED: "false",
  JUGAAD_LLM_FALLBACK: "none",
  JUGAAD_CORS_ORIGINS: `http://127.0.0.1:${UI_PORT},http://localhost:${UI_PORT}`,
  JUGAAD_PUBLIC_BASE_URL: `http://127.0.0.1:${API_PORT}`,
  JUGAAD_BILLING_RETURN_URL: `http://127.0.0.1:${UI_PORT}/app/billing`,
};

/**
 * Browser E2E for the desktop UI (web preview, mock mode). Starts the API and the
 * Vite dev server unless already running. Native capture is not exercised here.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    trace: "retain-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
  },
  webServer: [
    {
      command: `uv run uvicorn app.main:app_factory --factory --host 127.0.0.1 --port ${API_PORT} --ws-max-size 65536`,
      cwd: "../../services/api",
      env: mockApiEnv,
      url: `http://127.0.0.1:${API_PORT}/health/ready`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `pnpm exec vite --port ${UI_PORT} --strictPort`,
      env: { VITE_JUGAAD_API_URL: `http://127.0.0.1:${API_PORT}` },
      url: `http://127.0.0.1:${UI_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
