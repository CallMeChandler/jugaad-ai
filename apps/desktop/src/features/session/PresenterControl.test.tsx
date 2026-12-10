import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

let desktop: "kde" | "gnome" | "other" | null = null;
vi.mock("../../lib/native", () => ({ isTauri: () => true }));
vi.mock("../../lib/platform", () => ({ usePlatform: () => ({ data: { desktop } }) }));
vi.mock("./presenterSync", () => ({
  connectPresenter: (_id: string, report: (s: { phase: string; error: null }) => void) => {
    report({ phase: "closed", error: null });
    return { open: vi.fn(), close: vi.fn(), dispose: vi.fn() };
  },
}));

import { PresenterControl } from "./PresenterControl";

afterEach(cleanup);

async function openDialog() {
  render(<PresenterControl sessionId="01995230-aaaa-4666-9b30-0123456789ab" />);
  await userEvent.click(screen.getByRole("button", { name: /Presenter view/ }));
}

describe("PresenterControl instructions", () => {
  it("gives general sharing guidance and no KDE steps outside KDE", async () => {
    desktop = "gnome";
    await openDialog();
    expect(screen.getByText("Choose what your meeting shares")).toBeInTheDocument();
    expect(screen.getByText(/shows Presenter to everyone in the meeting/)).toBeInTheDocument();
    expect(screen.queryByText(/Share virtual screen/)).toBeNull();
  });

  it("adds the virtual-screen steps on KDE Plasma", async () => {
    desktop = "kde";
    await openDialog();
    expect(screen.getByText("Choose what your meeting shares")).toBeInTheDocument();
    expect(screen.getByText("KDE Plasma: share a virtual screen")).toBeInTheDocument();
  });
});
