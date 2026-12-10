import { defineConfig, devices } from "@playwright/test";

/** Web dashboard E2E against the real local API in mock mode (production build of the web app). */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:3000",
    trace: "retain-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
  },
  webServer: [
    {
      command:
        "uv run uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000 --ws-max-size 65536",
      cwd: "../../services/api",
      url: "http://127.0.0.1:8000/health/ready",
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: "pnpm build && pnpm start",
      env: { NEXT_TELEMETRY_DISABLED: "1" },
      url: "http://127.0.0.1:3000",
      reuseExistingServer: true,
      timeout: 240_000,
    },
  ],
});
