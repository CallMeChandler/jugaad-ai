import type { QuestionDetected } from "@jugaad/contracts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useSession } from "../../store/session";
import { initialSessionView, type AnswerView } from "../../store/sessionReducer";
import { canPresentSession, connectPresenter, type PresenterState } from "./presenterSync";

const bridge = vi.hoisted(() => ({
  open: vi.fn(),
  close: vi.fn(),
  update: vi.fn(),
  listen: vi.fn<(receive: (event: { session_id: string }) => void) => Promise<() => void>>(),
}));

vi.mock("../../lib/presenter", () => ({
  presenterOpen: bridge.open,
  presenterClose: bridge.close,
  presenterUpdate: bridge.update,
  onPresenterClosed: bridge.listen,
}));

const SESSION = "practice-session";
const QUESTION: QuestionDetected = {
  question_id: "question",
  revision: 1,
  text: "Design a cache",
  confidence: 1,
  kind: "system_design",
  origin: "manual",
  segment_ids: [],
  is_follow_up: false,
  snapshot_id: null,
};
const ANSWER: AnswerView = {
  answerId: "answer",
  questionId: QUESTION.question_id,
  revision: 1,
  style: "quick",
  modelLabel: "Mock",
  providerMode: "mock",
  status: "streaming",
  text: "",
  lastDeltaSeq: 0,
  gap: false,
  sections: [],
  evidence: [],
  missingEvidence: [],
  firstTokenMs: null,
  latencyMs: null,
  failure: null,
  cancelReason: null,
  reroute: null,
};

function setSelected(text: string, question = QUESTION, sessionId = SESSION) {
  useSession.setState({
    view: {
      ...initialSessionView(sessionId),
      activeQuestionId: question.question_id,
      questions: { [question.question_id]: question },
      answers: { [ANSWER.answerId]: { ...ANSWER, text } },
      currentAnswer: { [question.question_id]: ANSWER.answerId },
    },
  });
}

describe("presenter eligibility", () => {
  const session = {
    mode: "practice",
    status: "running",
    flow: "coaching",
    consent: null,
  } as const;

  it("requires a consent record for authorized live and excludes restricted or finished sessions", () => {
    expect(canPresentSession(session, "running")).toBe(true);
    expect(canPresentSession({ ...session, mode: "restricted" }, "running")).toBe(false);
    expect(canPresentSession({ ...session, mode: "authorized_live" }, "running")).toBe(false);
    expect(
      canPresentSession(
        {
          ...session,
          mode: "authorized_live",
          consent: {
            consent_version: "2026-12-08.1",
            consented_at: "2026-12-09T00:00:00Z",
            sources: [],
            screen_snapshots: false,
          },
        },
        "running",
        "authorized_live",
      ),
    ).toBe(true);
    expect(canPresentSession(session, "running", "restricted")).toBe(false);
    expect(canPresentSession(session, "ended")).toBe(false);
    expect(canPresentSession({ ...session, status: "failed" }, "running")).toBe(false);
  });
});

describe("presenter synchronization", () => {
  let connection: ReturnType<typeof connectPresenter>;
  let report: ReturnType<typeof vi.fn<(state: PresenterState) => void>>;

  beforeEach(async () => {
    vi.useFakeTimers();
    bridge.open.mockReset().mockResolvedValue(undefined);
    bridge.close.mockReset().mockResolvedValue(undefined);
    bridge.update.mockReset().mockResolvedValue(true);
    bridge.listen.mockReset().mockResolvedValue(vi.fn());
    useSession.setState({ view: null });
    report = vi.fn();
    connection = connectPresenter(SESSION, report);
    await Promise.resolve();
  });

  afterEach(async () => {
    connection.dispose();
    await vi.advanceTimersByTimeAsync(0);
    useSession.setState({ view: null });
    vi.useRealTimers();
  });

  it("sends only the selected question and answer, including the newest batched text", async () => {
    setSelected("Start");
    await expect(connection.open()).resolves.toBe(true);
    expect(bridge.open).toHaveBeenCalledWith(SESSION, {
      question: QUESTION.text,
      answer: {
        markdown: "Start",
        status: "streaming",
        model_label: "Mock",
        is_mock: true,
        error: null,
      },
    });

    setSelected("Start here");
    setSelected("Start here, then continue");
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.update).toHaveBeenCalledTimes(1);
    expect(bridge.update).toHaveBeenLastCalledWith(SESSION, {
      question: QUESTION.text,
      answer: {
        markdown: "Start here, then continue",
        status: "streaming",
        model_label: "Mock",
        is_mock: true,
        error: null,
      },
    });

    setSelected("Unrelated", QUESTION, "another-session");
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.update).toHaveBeenLastCalledWith(SESSION, { question: null, answer: null });
  });

  it("sends the failure reason, not partial text, for a failed answer", async () => {
    setSelected("partial text");
    const view = useSession.getState().view;
    if (!view) throw new Error("view not set");
    useSession.setState({
      view: {
        ...view,
        answers: {
          [ANSWER.answerId]: {
            ...ANSWER,
            text: "partial text",
            status: "failed",
            failure: {
              code: "provider_timeout",
              message: "The AI provider timed out.",
              retryable: true,
            },
          },
        },
      },
    });
    await connection.open();
    expect(bridge.open).toHaveBeenCalledWith(SESSION, {
      question: QUESTION.text,
      answer: {
        markdown: "",
        status: "failed",
        model_label: "Mock",
        is_mock: true,
        error: "The AI provider timed out.",
      },
    });
  });

  it("bounds UTF-8 text at complete characters", async () => {
    setSelected("a", { ...QUESTION, text: `a${"🧪".repeat(1024)}` });
    await connection.open();
    expect(bridge.open).toHaveBeenCalledWith(
      SESSION,
      expect.objectContaining({ question: `a${"🧪".repeat(1023)}` }),
    );
  });

  it("closes the native window after disposal during an in-flight open", async () => {
    let finishOpen: (() => void) | undefined;
    bridge.open.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          finishOpen = resolve;
        }),
    );
    const open = connection.open();
    await vi.advanceTimersByTimeAsync(0);
    expect(bridge.open).toHaveBeenCalledTimes(1);

    connection.dispose();
    finishOpen?.();
    await expect(open).resolves.toBe(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(bridge.close).toHaveBeenCalledWith(SESSION);
    expect(bridge.update).not.toHaveBeenCalled();
  });

  it("recognizes a title-bar close and permits reopening", async () => {
    await connection.open();
    bridge.update.mockResolvedValue(false);
    bridge.listen.mock.calls[0]?.[0]({ session_id: SESSION });
    await vi.advanceTimersByTimeAsync(80);
    expect(report).toHaveBeenLastCalledWith({ phase: "closed", error: null });
    await expect(connection.open()).resolves.toBe(true);
  });
});
