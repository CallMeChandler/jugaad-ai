import { PracticeInterview, PracticeReview } from "@jugaad/contracts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import fixture from "../../../../../packages/contracts/fixtures/practice.v1.json";

const { api, saveBlob, sessionState } = vi.hoisted(() => ({
  api: {
    getSession: vi.fn(),
    getInterview: vi.fn(),
    answerInterview: vi.fn(),
    interviewHint: vi.fn(),
    interviewSkip: vi.fn(),
    createReview: vi.fn(),
    exportPractice: vi.fn(),
    consent: vi.fn(),
  },
  saveBlob: vi.fn(),
  sessionState: {
    view: null,
    conn: "idle",
    connDetail: null,
    lastCommandError: null,
    open: vi.fn(),
    close: vi.fn(),
    start: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
  },
}));
vi.mock("../../lib/api", () => ({
  api,
  saveBlob: (...a: unknown[]) => saveBlob(...a) as unknown,
  describeError: (e: unknown) => (e instanceof Error ? e.message : "error"),
  ApiError: class ApiError extends Error {
    constructor(
      readonly status: number,
      readonly code: string,
      message: string,
    ) {
      super(message);
    }
  },
}));
vi.mock("../../lib/native", () => ({
  isTauri: () => false,
  native: {},
  describeNativeError: () => "native error",
}));
vi.mock("../../store/session", () => ({
  useSession: Object.assign(
    (sel?: (s: typeof sessionState) => unknown) => (sel ? sel(sessionState) : sessionState),
    { getState: () => sessionState },
  ),
}));

import { conversation, MockInterviewPage } from "./MockInterviewPage";
import { ReviewView } from "./ReviewView";

const SID = "6f1c2a3e-8a7b-4c2d-9e10-000000000001";
const finished = PracticeInterview.parse(fixture.interview);
const review = PracticeReview.parse(fixture.review);

const SESSION = {
  id: SID,
  mode: "practice",
  status: "ready",
  role: "Backend engineer",
  company: null,
  language: "en",
  answer_length: "medium",
  default_style: "quick",
  code_language: "python",
  document_ids: [],
  save_content: false,
  auto_suggest: false,
  retention_days: 30,
  flow: "mock_interview",
  consent: null,
  created_at: "2026-01-01T12:00:00Z",
  started_at: "2026-01-01T12:00:00Z",
  ended_at: null,
  question_count: 1,
  provider_mode: "mock",
};

function inProgress(): PracticeInterview {
  const now = new Date().toISOString();
  return {
    ...finished,
    status: "in_progress",
    current_index: 0,
    finished_at: null,
    review_available: false,
    notes: [],
    turns: [
      { kind: "intro", question_index: null, text: "This is a practice interview." },
      { kind: "question", question_index: 0, text: "Tell me about a disagreement." },
    ],
    questions: finished.questions.map((q, i) => ({
      ...q,
      status: i === 0 ? "active" : "pending",
      asked_at: i === 0 ? now : null,
      completed_at: null,
      hints_revealed: [],
      hints_total: 2,
      checklist: null,
      checklist_before_answer: false,
      answer: null,
      follow_ups: [],
    })),
  };
}

function withFollowUp(iv: PracticeInterview): PracticeInterview {
  const [first, ...rest] = iv.questions;
  if (!first) throw new Error("fixture has no questions");
  return {
    ...iv,
    turns: [
      ...iv.turns,
      { kind: "follow_up", question_index: 0, text: "Follow-up: What was at stake?" },
    ],
    questions: [
      {
        ...first,
        status: "follow_up",
        answer: {
          text: "My answer.",
          code: null,
          input: "text",
          speaking_ms: null,
          submitted_at: new Date().toISOString(),
        },
        follow_ups: [{ text: "What was at stake?", dimension_id: "situation", answer: null }],
      },
      ...rest,
    ],
  };
}

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  saveBlob.mockReset();
  api.getSession.mockResolvedValue(SESSION);
});
afterEach(cleanup);

describe("conversation()", () => {
  it("interleaves interviewer turns with the candidate's submitted answers", () => {
    const entries = conversation(finished);
    expect(entries[0]?.who).toBe("interviewer");
    const yours = entries.filter((e) => e.who === "you");
    const first = finished.questions[0]?.answer;
    expect(yours[0]?.text).toBe(first?.text);
    expect(yours[0]?.voice).toBe(first?.input === "voice");
    // Skipped questions add no candidate entry.
    const answered = finished.questions.filter((q) => q.answer).length;
    const followUpAnswers = finished.questions
      .flatMap((q) => q.follow_ups)
      .filter((f) => f.answer).length;
    expect(yours).toHaveLength(answered + followUpAnswers);
  });
});

describe("MockInterviewPage (keyboard and flow)", () => {
  it("runs a question with the keyboard only: type, Ctrl+Enter, then the follow-up", async () => {
    const iv = inProgress();
    api.getInterview.mockResolvedValue(iv);
    api.answerInterview.mockResolvedValue(withFollowUp(iv));
    const user = userEvent.setup();
    wrap(<MockInterviewPage sessionId={SID} />);

    const box = await screen.findByLabelText("Your answer to question 1");
    expect(box).toHaveFocus();
    expect(screen.getByText("Simulated interviewer")).toBeInTheDocument();
    // Upcoming questions are listed by type only, never by text.
    const queue = screen.getByRole("navigation", { name: "Question queue" });
    const second = finished.questions[1];
    if (second) expect(within(queue).queryByText(second.text)).not.toBeInTheDocument();
    expect(screen.getByRole("timer", { name: "Time on this question" })).toBeInTheDocument();

    await user.keyboard("I proposed a pilot.");
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(api.answerInterview).toHaveBeenCalledWith(SID, {
      question_index: 0,
      part: 0,
      text: "I proposed a pilot.",
      code: null,
      input: "text",
      speaking_ms: null,
    });
    const followUpBox = await screen.findByLabelText("Your answer to the follow-up");
    expect(followUpBox).toHaveValue("");
    expect(followUpBox).toHaveFocus();
    expect(screen.getByText("Follow-up: What was at stake?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Skip follow-up/ })).toBeInTheDocument();

    // Tab order reaches Submit; Enter activates it.
    await user.keyboard("The launch date.");
    await user.tab();
    expect(screen.getByRole("button", { name: /Submit answer/ })).toHaveFocus();
    api.answerInterview.mockResolvedValue(withFollowUp(iv));
    await user.keyboard("{Enter}");
    expect(api.answerInterview).toHaveBeenLastCalledWith(SID, expect.objectContaining({ part: 1 }));
  });

  it("does not submit an empty answer", async () => {
    api.getInterview.mockResolvedValue(inProgress());
    const user = userEvent.setup();
    wrap(<MockInterviewPage sessionId={SID} />);
    await screen.findByLabelText("Your answer to question 1");
    expect(screen.getByRole("button", { name: /Submit answer/ })).toBeDisabled();
    await user.keyboard("   {Control>}{Enter}{/Control}");
    expect(api.answerInterview).not.toHaveBeenCalled();
  });

  it("offers the hint ladder and skip", async () => {
    const iv = inProgress();
    api.getInterview.mockResolvedValue(iv);
    const hinted = structuredClone(iv);
    const q0 = hinted.questions[0];
    if (q0) q0.hints_revealed = ["Use STAR."];
    api.interviewHint.mockResolvedValue(hinted);
    api.interviewSkip.mockResolvedValue(iv);
    const user = userEvent.setup();
    wrap(<MockInterviewPage sessionId={SID} />);
    await user.click(await screen.findByRole("button", { name: /Hint 1 of 2/ }));
    expect(api.interviewHint).toHaveBeenCalledWith(SID, 0);
    expect(await screen.findByRole("complementary", { name: "Hints" })).toHaveTextContent(
      "Use STAR.",
    );
    expect(screen.getByRole("button", { name: /Hint 2 of 2/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Skip question/ }));
    expect(api.interviewSkip).toHaveBeenCalledWith(SID, 0);
  });

  it("explains that voice answers need the desktop app in the browser", async () => {
    api.getInterview.mockResolvedValue(inProgress());
    wrap(<MockInterviewPage sessionId={SID} />);
    expect(await screen.findByText(/Voice answers need the desktop app/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Dictate/ })).not.toBeInTheDocument();
  });

  it("asks for confirmation before ending early", async () => {
    api.getInterview.mockResolvedValue(inProgress());
    api.createReview.mockResolvedValue(review);
    const user = userEvent.setup();
    wrap(<MockInterviewPage sessionId={SID} />);
    await user.click(await screen.findByRole("button", { name: /End and review/ }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("not reached");
    await user.click(within(dialog).getByRole("button", { name: "Keep going" }));
    expect(api.createReview).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: /End and review/ }));
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "End and review" }),
    );
    expect(api.createReview).toHaveBeenCalledWith(SID);
  });

  it("explains when an unsaved interview has expired", async () => {
    const { ApiError } = await import("../../lib/api");
    api.getInterview.mockRejectedValue(new ApiError(404, "interview_not_found", "gone", false));
    wrap(<MockInterviewPage sessionId={SID} />);
    expect(await screen.findByText("This interview is not available")).toBeInTheDocument();
  });
});

describe("ReviewView", () => {
  it("shows rubric results as text with verbatim evidence, limits and export", async () => {
    api.createReview.mockResolvedValue(review);
    api.exportPractice.mockResolvedValue(new Blob(["# report"]));
    const user = userEvent.setup();
    wrap(<ReviewView interview={finished} />);
    expect(await screen.findByRole("heading", { name: /Review · Backend engineer/ })).toBeVisible();
    // Status is conveyed by text, not colour alone.
    expect(screen.getAllByText("Evidence found").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Not assessed").length).toBeGreaterThan(0);
    // Every quote shown is an exact excerpt of something the candidate submitted.
    const submitted = finished.questions
      .flatMap((q) => [q.answer, ...q.follow_ups.map((f) => f.answer)])
      .flatMap((a) => (a ? [a.text, a.code ?? ""] : []));
    const quotes = review.questions.flatMap((q) => q.dimensions.flatMap((d) => d.evidence));
    expect(quotes.length).toBeGreaterThan(0);
    for (const e of quotes) {
      expect(submitted.some((t) => t.includes(e.quote))).toBe(true);
      expect(screen.getAllByText(e.quote).length).toBeGreaterThan(0);
    }
    expect(screen.getByRole("heading", { name: "Limits of this review" })).toBeVisible();
    expect(screen.getByText(/No confidence, emotion or personality inference/)).toBeVisible();
    expect(screen.queryByText(/score/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Export Markdown/ }));
    await waitFor(() => expect(saveBlob).toHaveBeenCalled());
    expect(api.exportPractice).toHaveBeenCalledWith(SID, "md");
  });
});
