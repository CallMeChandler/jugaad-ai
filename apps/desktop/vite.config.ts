import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

const DEFAULT_API_SOURCES =
  "http://127.0.0.1:8000 ws://127.0.0.1:8000 http://localhost:8000 ws://localhost:8000";

/** CSP connect-src entries for the configured API (http/https plus its websocket origin). */
export function apiConnectSources(apiUrl: string | undefined): string {
  if (!apiUrl?.trim()) return DEFAULT_API_SOURCES;
  const url = new URL(apiUrl.trim());
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error("VITE_JUGAAD_API_URL must be an http(s) URL");
  }
  const ws = url.protocol === "https:" ? "wss:" : "ws:";
  return `${url.origin} ${ws}//${url.host}`;
}

/** index.html hard-codes the default API in its CSP; follow VITE_JUGAAD_API_URL instead. */
function apiCsp(mode: string): Plugin {
  return {
    name: "jugaad-api-csp",
    transformIndexHtml(html) {
      const env = { ...loadEnv(mode, process.cwd(), "VITE_"), ...process.env };
      if (!html.includes(DEFAULT_API_SOURCES)) {
        throw new Error("index.html CSP no longer contains the default API sources");
      }
      return html.replace(DEFAULT_API_SOURCES, apiConnectSources(env.VITE_JUGAAD_API_URL));
    },
  };
}

// Tauri expects a fixed dev port; see src-tauri/tauri.conf.json (devUrl).
const host = process.env.TAURI_DEV_HOST;

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), apiCsp(mode)],
  clearScreen: false,
  envPrefix: ["VITE_", "TAURI_ENV_"],
  server: {
    port: 1420,
    strictPort: true,
    host: host || "127.0.0.1",
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    target: "es2023",
    sourcemap: false,
    // Two pages: the main app and the read-only presenter window (ADR 0031).
    rollupOptions: {
      input: { main: "index.html", presenter: "presenter.html" },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
}));
