import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const deleteAccount = vi.fn();
const setPreferences = vi.fn();
vi.mock("../../lib/api", () => ({
  api: {
    deleteAccount: () => deleteAccount() as unknown,
    exportAccount: vi.fn(),
    setPreferences: (...a: unknown[]) => setPreferences(...a) as unknown,
  },
  describeError: (e: unknown) => (e instanceof Error ? e.message : "error"),
  saveBlob: vi.fn(),
}));

const byokKeySave = vi.fn();
const byokKeyStatus = vi.fn();
let tauri = true;
vi.mock("../../lib/native", () => ({
  isTauri: () => tauri,
  native: {
    byokKeySave: (...a: unknown[]) => byokKeySave(...a) as unknown,
    byokKeyStatus: () => byokKeyStatus() as unknown,
    byokKeyDelete: vi.fn(),
  },
  describeNativeError: (e: { message?: string }) => e.message ?? "native error",
}));

import { AccountDataCard, ProvidersCard } from "./AccountCards";

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const ME = {
  id: "6a1f2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
  display_name: "Demo",
  auth: "mock" as const,
  provider_mode: "mock" as const,
  plan: "free",
  quota: {
    plan: "free",
    period: "2026-12",
    practice_seconds_limit: 3600,
    practice_seconds_used: 0,
    llm_tokens_used: 0,
    remaining_seconds: 3600,
    llm_tokens_limit: 0,
    runner_seconds_used: 0,
    runner_seconds_limit: 0,
    warnings: [],
  },
  preferences: { allow_provider_fallback: false },
  features: {
    code_runner: "disabled" as const,
    github: "disabled" as const,
    billing: "disabled" as const,
    provider_fallback: "anthropic",
    byok: ["openai" as const],
  },
};

beforeEach(() => {
  tauri = true;
  deleteAccount.mockReset().mockResolvedValue({
    sessions_deleted: 2,
    documents_deleted: 1,
    originals_queued: 1,
    github: "not_connected",
    retained: ["x"],
  });
  setPreferences.mockReset().mockResolvedValue({ allow_provider_fallback: true });
  byokKeySave.mockReset().mockResolvedValue(null);
  byokKeyStatus.mockReset().mockResolvedValue({ store_available: true, saved: [] });
});
afterEach(cleanup);

describe("AccountDataCard", () => {
  it("deletes only after the exact word is typed", async () => {
    const user = userEvent.setup();
    render(wrap(<AccountDataCard />));
    const button = screen.getByRole("button", { name: "Delete my account" });
    expect(button).toBeDisabled();
    await user.type(screen.getByLabelText("Type DELETE to confirm"), "delete");
    expect(button).toBeDisabled();
    await user.clear(screen.getByLabelText("Type DELETE to confirm"));
    await user.type(screen.getByLabelText("Type DELETE to confirm"), "DELETE");
    await user.click(button);
    expect(deleteAccount).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/2 session\(s\) and 1 document\(s\) removed/)).toBeVisible();
  });
});

describe("ProvidersCard", () => {
  it("toggles fallback consent and saves a key only to the OS keyring", async () => {
    const user = userEvent.setup();
    render(wrap(<ProvidersCard me={ME} />));
    await user.click(screen.getByRole("switch", { name: /Allow fallback to anthropic/ }));
    expect(setPreferences).toHaveBeenCalledWith({ allow_provider_fallback: true });
    await user.type(await screen.findByLabelText("API key"), "sk-test-0123456789abcdefghij");
    await user.click(screen.getByRole("button", { name: "Save to keyring" }));
    expect(byokKeySave).toHaveBeenCalledWith("openai", "sk-test-0123456789abcdefghij");
    expect(await screen.findByText("OpenAI key saved in the OS keyring.")).toBeVisible();
    expect(screen.getByLabelText("API key")).toHaveValue("");
  });

  it("explains when no keyring is available", async () => {
    byokKeyStatus.mockResolvedValue({ store_available: false, saved: [] });
    render(wrap(<ProvidersCard me={ME} />));
    expect(await screen.findByText("No OS keyring available")).toBeVisible();
    expect(screen.queryByLabelText("API key")).toBeNull();
  });

  it("does not offer key storage in the browser preview", () => {
    tauri = false;
    render(wrap(<ProvidersCard me={ME} />));
    expect(screen.getByText(/needs the desktop app/)).toBeVisible();
  });
});
