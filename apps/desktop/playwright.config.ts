import { defineConfig, devices } from "@playwright/test";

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
    baseURL: "http://127.0.0.1:1420",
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
      command: "pnpm exec vite --port 1420 --strictPort",
      url: "http://127.0.0.1:1420",
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
