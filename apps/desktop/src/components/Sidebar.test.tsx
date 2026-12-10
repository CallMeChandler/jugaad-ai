import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TrayHideResult } from "../lib/native";
import { Sidebar } from "./Sidebar";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({ invoke }));
vi.mock("../lib/api", () => ({
  api: { me: () => Promise.resolve({ display_name: "Demo", provider_mode: "mock" }) },
}));

beforeEach(() => {
  invoke.mockReset();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderSidebar(desktop = true) {
  if (desktop) vi.stubGlobal("__TAURI_INTERNALS__", {});
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Sidebar />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("Minimize to tray", () => {
  it("invokes the main native command once and prevents duplicate requests while pending", async () => {
    let finishHide!: (result: TrayHideResult) => void;
    invoke.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishHide = resolve;
        }),
    );
    const user = renderSidebar();
    const button = screen.getByRole("button", { name: "Minimize to tray" });
    await user.click(button);
    expect(button).toBeDisabled();
    await user.click(button);
    expect(invoke).toHaveBeenCalledExactlyOnceWith("hide_main_to_tray", undefined);

    await act(async () => finishHide({ status: "hidden" }));
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each(["unavailable", "error"] as const)("reports a tray %s result inline", async (status) => {
    invoke.mockResolvedValue({ status, reason: "The desktop tray is unavailable." });
    const user = renderSidebar();
    await user.click(screen.getByRole("button", { name: "Minimize to tray" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The desktop tray is unavailable.");
    expect(screen.getByRole("button", { name: "Minimize to tray" })).toBeEnabled();
  });

  it("reports native command rejection without affecting navigation", async () => {
    invoke.mockRejectedValue({ code: "internal", message: "Could not minimize the window." });
    const user = renderSidebar();
    await user.click(screen.getByRole("button", { name: "Minimize to tray" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not minimize the window.");
    expect(screen.getByRole("button", { name: /Settings/ })).toBeEnabled();
  });

  it("preserves browser preview navigation without a tray control", () => {
    renderSidebar(false);
    expect(screen.queryByRole("button", { name: "Minimize to tray" })).toBeNull();
    expect(screen.getByRole("button", { name: /Settings/ })).toBeEnabled();
    expect(invoke).not.toHaveBeenCalled();
  });
});
