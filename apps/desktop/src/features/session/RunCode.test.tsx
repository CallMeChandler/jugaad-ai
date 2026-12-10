import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const runCapabilities = vi.fn();
const createRun = vi.fn();
const getRun = vi.fn();
vi.mock("../../lib/api", () => ({
  api: {
    runCapabilities: () => runCapabilities() as unknown,
    createRun: (...a: unknown[]) => createRun(...a) as unknown,
    getRun: (...a: unknown[]) => getRun(...a) as unknown,
  },
  describeError: (e: unknown) => (e instanceof Error ? e.message : "error"),
}));

import { Markdown } from "../../components/Markdown";
import { RunCodeProvider, runnableLanguage } from "./RunCode";

const SID = "6a1f2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const ANSWER = "Try this:\n\n```python\nprint(1 + 2)\n```\n\n```text\nnot code\n```\n";
const RUN = {
  id: "11111111-2222-4333-8444-555555555555",
  language: "python",
  session_id: SID,
  compile: null,
  runner_ms: 40,
  error_code: null,
  message: null,
  created_at: "2026-12-09T10:00:00Z",
  finished_at: "2026-12-09T10:00:01Z",
  expires_at: "2026-12-09T11:00:00Z",
};

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={qc}>
      <RunCodeProvider sessionId={SID}>{children}</RunCodeProvider>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  runCapabilities.mockReset().mockResolvedValue({
    enabled: true,
    mode: "local",
    isolation: "passed",
    languages: ["python", "cpp"],
    reason: null,
  });
  createRun.mockReset().mockResolvedValue({ ...RUN, status: "queued", tests: [] });
  getRun.mockReset().mockResolvedValue({
    ...RUN,
    status: "passed",
    tests: [
      {
        name: "Run",
        status: "passed",
        exit_code: 0,
        stdout: "3\n",
        stderr: "",
        truncated: false,
        wall_ms: 12,
        expected_stdout: "3",
      },
    ],
  });
});
afterEach(cleanup);

describe("runnableLanguage", () => {
  it("maps fence tags and rejects others", () => {
    expect(runnableLanguage("py")).toBe("python");
    expect(runnableLanguage("C++")).toBe("cpp");
    expect(runnableLanguage("js")).toBe("javascript");
    expect(runnableLanguage("bash")).toBeNull();
    expect(runnableLanguage("text")).toBeNull();
  });
});

describe("Run code", () => {
  it("is offered only on finished answers inside a session", () => {
    render(wrap(<Markdown text={ANSWER} />));
    expect(screen.queryByRole("button", { name: /run this code/i })).toBeNull();
    cleanup();
    render(<Markdown text={ANSWER} runnable />); // no session provider
    expect(screen.queryByRole("button", { name: /run this code/i })).toBeNull();
    cleanup();
    render(wrap(<Markdown text={ANSWER} runnable />));
    // Only the python block is runnable.
    expect(screen.getAllByRole("button", { name: /run this code/i })).toHaveLength(1);
  });

  it("never runs until the user presses Run, and sends the edited code", async () => {
    const user = userEvent.setup();
    render(wrap(<Markdown text={ANSWER} runnable />));
    await user.click(screen.getByRole("button", { name: /run this code/i }));
    const code = await screen.findByLabelText("Code");
    expect((code as HTMLTextAreaElement).value).toBe("print(1 + 2)");
    expect(createRun).not.toHaveBeenCalled();
    await user.clear(code);
    await user.type(code, "print(3)");
    await user.type(screen.getByLabelText("Expected output"), "3");
    await waitFor(() => expect(screen.getByRole("button", { name: "Run" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Run" }));
    expect(createRun).toHaveBeenCalledTimes(1);
    const [body, key] = createRun.mock.calls[0] as [Record<string, unknown>, string];
    expect(body).toEqual({
      language: "python",
      code: "print(3)",
      session_id: SID,
      tests: [{ stdin: "", expected_stdout: "3" }],
    });
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
    expect(await screen.findByText("3", { selector: "pre" }, { timeout: 3000 })).toBeVisible();
    expect(screen.getByText("passed", { selector: "span" })).toBeVisible();
  });

  it("explains why runs are unavailable and keeps Run disabled", async () => {
    runCapabilities.mockResolvedValue({
      enabled: false,
      mode: "disabled",
      isolation: "disabled",
      languages: [],
      reason: "Code execution is disabled on this server.",
    });
    const user = userEvent.setup();
    render(wrap(<Markdown text={ANSWER} runnable />));
    await user.click(screen.getByRole("button", { name: /run this code/i }));
    expect(await screen.findByText("Code execution is disabled on this server.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
  });
});
