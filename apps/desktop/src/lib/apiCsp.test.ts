import { describe, expect, it } from "vitest";

import { apiConnectSources } from "../../vite.config";

describe("API CSP sources", () => {
  it("keeps the default loopback API when unset", () => {
    expect(apiConnectSources(undefined)).toBe(
      "http://127.0.0.1:8000 ws://127.0.0.1:8000 http://localhost:8000 ws://localhost:8000",
    );
  });
  it("follows a configured API, including its websocket origin", () => {
    expect(apiConnectSources("http://127.0.0.1:8100")).toBe(
      "http://127.0.0.1:8100 ws://127.0.0.1:8100",
    );
    expect(apiConnectSources("https://api.example.com/")).toBe(
      "https://api.example.com wss://api.example.com",
    );
  });
  it("rejects non-http URLs", () => {
    expect(() => apiConnectSources("javascript:alert(1)")).toThrow();
  });
});
