import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  onPresenterUpdate,
  presenterSnapshot,
  requestPresenterScreenshot,
  type PresenterFrame,
  type PresenterSnapshot,
} from "../../lib/presenter";
import { PresenterWindow } from "./PresenterWindow";

vi.mock("../../lib/presenter", () => ({
  onPresenterUpdate: vi.fn(),
  presenterSnapshot: vi.fn(),
  requestPresenterScreenshot: vi.fn(),
}));

const stop = vi.fn();
let emit: (snapshot: PresenterSnapshot) => void;
let failRefresh: (error: unknown) => void;

const completedAnswer: NonNullable<PresenterFrame["answer"]> = {
  markdown: "Use a **bounded backoff**.",
  status: "completed",
  model_label: "Example model",
  is_mock: false,
  error: null,
};

const completed: PresenterSnapshot = {
  revision: 3,
  frame: {
    question: "How do you handle retries?",
    answer: completedAnswer,
  },
};

beforeEach(() => {
  stop.mockClear();
  vi.mocked(onPresenterUpdate)
    .mockReset()
    .mockImplementation(async (listener, onError) => {
      emit = listener;
      failRefresh = (error) => onError?.(error);
      return stop;
    });
  vi.mocked(presenterSnapshot).mockReset().mockResolvedValue(null);
  vi.mocked(requestPresenterScreenshot).mockReset().mockResolvedValue(null);
});

afterEach(cleanup);

describe("Presenter window", () => {
  it("requests screenshot controls only for a frame with permission", async () => {
    const user = userEvent.setup();
    render(<PresenterWindow />);
    expect(await screen.findByText("Waiting for a question")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Capture screen…" })).toBeNull();

    act(() => emit({ revision: 1, frame: { ...completed.frame, screenshot_allowed: true } }));
    await user.click(screen.getByRole("button", { name: "Capture screen…" }));
    expect(requestPresenterScreenshot).toHaveBeenCalledExactlyOnceWith();

    act(() =>
      emit({
        revision: 2,
        privacy_preview: true,
        frame: { ...completed.frame, screenshot_allowed: true },
      }),
    );
    expect(screen.queryByRole("button", { name: "Capture screen…" })).toBeNull();
  });

  it("waits for a question and follows the active question without controls", async () => {
    render(<PresenterWindow />);
    expect(screen.getByText("Connecting to the session")).toBeVisible();
    expect(await screen.findByText("Waiting for a question")).toBeVisible();

    act(() => emit({ revision: 1, frame: { question: "Explain retries", answer: null } }));
    expect(screen.getByText("Explain retries")).toBeVisible();
    expect(screen.getByText("Waiting for an answer.")).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("shows capture state, how the question was found and the live transcript", async () => {
    render(<PresenterWindow />);
    expect(await screen.findByText("Waiting for a question")).toBeVisible();

    const listening = {
      capture_active: true,
      sources: ["system", "mic"],
      auto_suggest: true,
    } as const;
    act(() =>
      emit({
        revision: 1,
        frame: {
          question: null,
          answer: null,
          listening: { ...listening, sources: [...listening.sources] },
          transcript: [
            { source: "system", speaker: "unknown", text: "How would you", partial: true },
          ],
        },
      }),
    );
    expect(screen.getByRole("status")).toHaveTextContent("Capturing: System audio, Microphone");
    expect(screen.getByText(/detected in the interview audio/)).toBeVisible();
    expect(screen.getByRole("heading", { name: "Live transcript" })).toBeVisible();
    expect(screen.getByText("Other participants")).toBeVisible();
    expect(screen.getByText("How would you")).toBeVisible();
    expect(screen.getByText("(still transcribing)", { exact: false })).toBeInTheDocument();

    act(() =>
      emit({
        revision: 2,
        frame: {
          question: "How would you shard a cache?",
          question_info: { origin: "detected", kind: "system_design", is_follow_up: true },
          answer: completedAnswer,
          listening: { ...listening, sources: [...listening.sources] },
          transcript: [
            {
              source: "system",
              speaker: "unknown",
              text: "How would you shard a cache?",
              partial: false,
            },
          ],
        },
      }),
    );
    expect(screen.getByRole("heading", { name: "Current question" })).toBeVisible();
    expect(screen.getByText("Detected automatically")).toBeVisible();
    expect(screen.getByText("System design")).toBeVisible();
    expect(screen.getByText("Follow-up")).toBeVisible();
    expect(screen.getByText("bounded backoff")).toBeVisible();
    expect(screen.queryByText("(still transcribing)", { exact: false })).toBeNull();

    act(() =>
      emit({
        revision: 3,
        frame: {
          question: null,
          answer: null,
          listening: { capture_active: false, sources: [], auto_suggest: false },
          transcript: [],
        },
      }),
    );
    expect(screen.getByText("Capture off")).toBeVisible();
    expect(screen.getByText(/Automatic suggestions are off/)).toBeVisible();
    expect(screen.getByText("No speech transcribed yet.")).toBeVisible();
  });

  it("renders a standalone privacy test marker and clears a previous answer on retest", async () => {
    const preview: PresenterSnapshot = {
      revision: 1,
      privacy_preview: true,
      frame: { question: "Presenter visibility test", answer: null },
    };
    vi.mocked(presenterSnapshot).mockResolvedValue(preview);
    render(<PresenterWindow />);
    expect(await screen.findByRole("heading", { name: "Presenter visibility test" })).toBeVisible();
    expect(screen.getByText(/If you see this card on your phone/)).toHaveTextContent(
      "Keep answers redacted.",
    );
    expect(screen.queryByRole("heading", { name: "Current question" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Answer" })).toBeNull();
    expect(screen.queryByText("Waiting for an answer.")).toBeNull();

    act(() => emit(completed));
    expect(screen.queryByRole("heading", { name: "Presenter visibility test" })).toBeNull();
    expect(screen.getByText("bounded backoff")).toBeVisible();

    act(() => emit({ ...preview, revision: 4 }));
    expect(screen.getByRole("heading", { name: "Presenter visibility test" })).toBeVisible();
    expect(screen.queryByText("bounded backoff")).toBeNull();
  });

  it("shows streamed, completed, stopped and failed answers and marks simulated output", async () => {
    const answer = {
      markdown: "",
      status: "streaming" as const,
      model_label: "Example model",
      is_mock: true,
      error: null,
    };
    vi.mocked(presenterSnapshot).mockResolvedValue({
      revision: 1,
      frame: { question: "Explain retries", answer },
    });
    render(<PresenterWindow />);
    expect(await screen.findByText("Waiting for answer text…")).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("Generating");
    expect(screen.getByText("Simulated")).toBeVisible();

    act(() =>
      emit({
        revision: 2,
        frame: { question: "Explain retries", answer: { ...answer, markdown: "Use jitter." } },
      }),
    );
    expect(screen.getByText("Use jitter.")).toBeVisible();

    act(() => emit(completed));
    expect(screen.getByRole("status")).toHaveTextContent("Complete");
    expect(screen.getByText("bounded backoff").tagName).toBe("STRONG");
    expect(screen.queryByText("Simulated")).toBeNull();

    act(() =>
      emit({
        revision: 4,
        frame: { question: "Explain retries", answer: { ...answer, status: "cancelled" } },
      }),
    );
    expect(screen.getByRole("status")).toHaveTextContent("Stopped");

    act(() =>
      emit({
        revision: 5,
        frame: {
          question: "Explain retries",
          answer: { ...answer, status: "failed", error: "The AI provider timed out." },
        },
      }),
    );
    expect(screen.getByRole("status")).toHaveTextContent("Failed");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The AI provider timed out. Retry from the session window.",
    );
  });

  it("keeps model links, images and runnable code inert", async () => {
    vi.mocked(presenterSnapshot).mockResolvedValue({
      revision: 1,
      frame: {
        ...completed.frame,
        answer: {
          ...completedAnswer,
          markdown:
            "[External link](https://example.com)\n\n![External image](https://example.com/image)\n\n```python\nprint('hello')\n```",
        },
      },
    });
    const { container } = render(<PresenterWindow />);
    expect(await screen.findByText("External link", { exact: false })).toBeVisible();
    expect(screen.getByText("print('hello')")).toBeVisible();
    expect(container.querySelector("a, img")).toBeNull();
    expect(screen.queryByRole("button", { name: /review and run/i })).toBeNull();
  });

  it("does not let a stale snapshot replace a newer event and clears on a newer empty frame", async () => {
    let resolveInitial!: (snapshot: PresenterSnapshot) => void;
    vi.mocked(presenterSnapshot).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveInitial = resolve;
        }),
    );
    render(<PresenterWindow />);
    await waitFor(() => expect(presenterSnapshot).toHaveBeenCalledTimes(1));
    act(() => emit(completed));
    expect(screen.getByText("bounded backoff")).toBeVisible();

    await act(async () =>
      resolveInitial({ revision: 1, frame: { question: "Old question", answer: null } }),
    );
    expect(screen.queryByText("Old question")).toBeNull();
    expect(screen.getByText("bounded backoff")).toBeVisible();

    act(() => emit({ revision: 4, frame: { question: null, answer: null } }));
    expect(screen.queryByText("bounded backoff")).toBeNull();
    expect(screen.getByText("Waiting for a question")).toBeVisible();
  });

  it("reports a connection error and retries the read-only feed", async () => {
    const user = userEvent.setup();
    vi.mocked(onPresenterUpdate).mockRejectedValueOnce(new Error("Unavailable"));
    render(<PresenterWindow />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not read the session");
    expect(presenterSnapshot).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Waiting for a question")).toBeVisible();
  });

  it("clears stale content on refresh failure and recovers on a newer update", async () => {
    let resolveInitial!: (snapshot: PresenterSnapshot) => void;
    vi.mocked(presenterSnapshot).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveInitial = resolve;
        }),
    );
    render(<PresenterWindow />);
    await waitFor(() => expect(presenterSnapshot).toHaveBeenCalledTimes(1));
    act(() => emit(completed));
    expect(screen.getByText("bounded backoff")).toBeVisible();

    act(() => failRefresh(new Error("Unavailable")));
    expect(screen.getByRole("alert")).toHaveTextContent("Could not read the session");
    expect(screen.queryByText("bounded backoff")).toBeNull();

    await act(async () => resolveInitial({ ...completed, revision: 4 }));
    expect(screen.getByRole("alert")).toBeVisible();
    expect(screen.queryByText("bounded backoff")).toBeNull();

    act(() => emit({ revision: 5, frame: { question: "A new question", answer: null } }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("A new question")).toBeVisible();
  });

  it("unsubscribes registrations that resolve after StrictMode cleanup", async () => {
    const { unmount } = render(
      <StrictMode>
        <PresenterWindow />
      </StrictMode>,
    );
    expect(await screen.findByText("Waiting for a question")).toBeVisible();
    expect(onPresenterUpdate).toHaveBeenCalledTimes(2);
    expect(stop).toHaveBeenCalledTimes(1);
    expect(presenterSnapshot).toHaveBeenCalledTimes(1);
    unmount();
    expect(stop).toHaveBeenCalledTimes(2);
  });
});
