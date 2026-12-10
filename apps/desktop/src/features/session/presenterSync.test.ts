import type { QuestionDetected, SessionState, TranscriptSegment } from "@jugaad/contracts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type * as PresenterModule from "../../lib/presenter";
import {
  emptyPresenterFrame,
  MAX_TRANSCRIPT_LINE_BYTES,
  MAX_TRANSCRIPT_LINES,
} from "../../lib/presenter";
import { useSession } from "../../store/session";
import { initialSessionView, type AnswerView } from "../../store/sessionReducer";
import {
  canPresentPrivately,
  canPresentSession,
  connectPresenter,
  readPresenterRedaction,
  savePresenterRedaction,
  tailText,
  type PresenterState,
} from "./presenterSync";

const bridge = vi.hoisted(() => ({
  open: vi.fn(),
  openPrivate: vi.fn(),
  verifyPrivacy: vi.fn(),
  redact: vi.fn(),
  close: vi.fn(),
  update: vi.fn(),
  listen: vi.fn<(receive: (event: { session_id: string }) => void) => Promise<() => void>>(),
}));

vi.mock("../../lib/presenter", async (importOriginal) => ({
  ...(await importOriginal<typeof PresenterModule>()),
  presenterOpen: bridge.open,
  presenterOpenPrivate: bridge.openPrivate,
  presenterVerifyPrivacy: bridge.verifyPrivacy,
  presenterRedact: bridge.redact,
  presenterClose: bridge.close,
  presenterUpdate: bridge.update,
  onPresenterClosed: bridge.listen,
}));

const SESSION = "practice-session";
const LIVE: SessionState = {
  status: "running",
  mode: "authorized_live",
  active_sources: [],
  capture_active: false,
  provider_health: { stt: "ok", llm: "ok" },
  provider_mode: "mock",
  persistence: false,
  auto_suggest: false,
};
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
  const previous = useSession.getState().view;
  useSession.setState({
    view: {
      ...initialSessionView(sessionId),
      state: previous?.sessionId === sessionId ? previous.state : null,
      activeQuestionId: question.question_id,
      questions: { [question.question_id]: question },
      answers: { [ANSWER.answerId]: { ...ANSWER, text } },
      currentAnswer: { [question.question_id]: ANSWER.answerId },
    },
  });
}

function setLive(status: SessionState["status"] = "running") {
  const previous = useSession.getState().view ?? initialSessionView(SESSION);
  useSession.setState({ conn: "open", view: { ...previous, state: { ...LIVE, status } } });
}

it("keeps only the redaction latch for the same session until cleared", () => {
  expect(readPresenterRedaction(SESSION)).toBe(false);
  savePresenterRedaction(SESSION, true);
  expect(readPresenterRedaction(SESSION)).toBe(true);
  expect(readPresenterRedaction("another-session")).toBe(false);
  expect(sessionStorage.getItem(`jugaad.presenter.redacted.${SESSION}`)).toBe("true");
  savePresenterRedaction(SESSION, false);
  expect(readPresenterRedaction(SESSION)).toBe(false);
});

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
            presenter_privacy: false,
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

  it("allows privacy only during approved authorized live coaching", () => {
    const live = {
      ...session,
      mode: "authorized_live",
      consent: {
        consent_version: "2026-12-08.1",
        consented_at: "2026-12-09T00:00:00Z",
        sources: [],
        screen_snapshots: false,
        presenter_privacy: true,
      },
    } as const;
    expect(
      canPresentPrivately(
        { ...live, consent: { ...live.consent, sources: [] } },
        "running",
        "authorized_live",
      ),
    ).toBe(true);
    expect(
      canPresentPrivately(
        { ...live, consent: { ...live.consent, sources: [], presenter_privacy: false } },
        "running",
        "authorized_live",
      ),
    ).toBe(false);
    expect(
      canPresentPrivately(
        { ...live, consent: { ...live.consent, sources: [] } },
        "paused",
        "authorized_live",
      ),
    ).toBe(false);
    expect(
      canPresentPrivately(
        { ...live, consent: { ...live.consent, sources: [] } },
        "running",
        "practice",
      ),
    ).toBe(false);
  });
});

describe("presenter synchronization", () => {
  let connection: ReturnType<typeof connectPresenter>;
  let report: ReturnType<typeof vi.fn<(state: PresenterState) => void>>;
  let approved: boolean;
  let screenshotAllowed: boolean;

  beforeEach(async () => {
    vi.useFakeTimers();
    bridge.open.mockReset().mockResolvedValue(undefined);
    bridge.openPrivate
      .mockReset()
      .mockResolvedValue({ support: "manual", reason: "Check the preview" });
    bridge.verifyPrivacy.mockReset().mockResolvedValue(undefined);
    bridge.redact.mockReset().mockResolvedValue(undefined);
    bridge.close.mockReset().mockResolvedValue(undefined);
    bridge.update.mockReset().mockResolvedValue(true);
    bridge.listen.mockReset().mockResolvedValue(vi.fn());
    useSession.setState({ view: null, conn: "idle" });
    report = vi.fn();
    approved = false;
    screenshotAllowed = false;
    connection = connectPresenter(
      SESSION,
      report,
      () => approved,
      () => screenshotAllowed,
    );
    await Promise.resolve();
  });

  afterEach(async () => {
    connection.dispose();
    await vi.advanceTimersByTimeAsync(0);
    useSession.setState({ view: null, conn: "idle" });
    vi.useRealTimers();
  });

  it("sends only the selected question and answer, including the newest batched text", async () => {
    setSelected("Start");
    await expect(connection.open()).resolves.toBe(true);
    expect(bridge.open).toHaveBeenCalledWith(SESSION, {
      question: QUESTION.text,
      screenshot_allowed: false,
      question_info: { origin: "manual", kind: "system_design", is_follow_up: false },
      listening: null,
      transcript: [],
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
      screenshot_allowed: false,
      question_info: { origin: "manual", kind: "system_design", is_follow_up: false },
      listening: null,
      transcript: [],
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
    expect(bridge.update).toHaveBeenLastCalledWith(SESSION, emptyPresenterFrame());
  });

  it("withdraws the screenshot action on consent or connection loss", async () => {
    screenshotAllowed = true;
    setLive();
    await connection.open();
    expect(bridge.open).toHaveBeenCalledWith(
      SESSION,
      expect.objectContaining({ screenshot_allowed: true }),
    );

    screenshotAllowed = false;
    connection.refreshScreenshotPermission();
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.update).toHaveBeenLastCalledWith(
      SESSION,
      expect.objectContaining({ screenshot_allowed: false }),
    );

    screenshotAllowed = true;
    connection.refreshScreenshotPermission();
    await vi.advanceTimersByTimeAsync(80);
    useSession.setState({ conn: "reconnecting" });
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.update).toHaveBeenLastCalledWith(
      SESSION,
      expect.objectContaining({ screenshot_allowed: false }),
    );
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
      screenshot_allowed: false,
      question_info: { origin: "manual", kind: "system_design", is_follow_up: false },
      listening: null,
      transcript: [],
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

  it("sends listening state and the newest transcript lines, without echoes", async () => {
    const seg = (n: number, extra: Partial<TranscriptSegment> = {}): TranscriptSegment => ({
      segment_id: `seg-${n}`,
      source: "system",
      speaker_label: "unknown",
      start_ms: n * 1000,
      end_ms: n * 1000 + 900,
      revision: 1,
      text: `line ${n}`,
      edited: false,
      echo_of: null,
      ...extra,
    });
    const finals = Array.from({ length: 10 }, (_, n) => seg(n));
    const echo = seg(10, { source: "mic", echo_of: "seg-9", text: "line 9" });
    const blank = seg(11, { text: "   " });
    const partial = seg(12, { source: "mic", speaker_label: "candidate", text: "so I would" });
    const segments = [...finals, echo, blank];
    const view = initialSessionView(SESSION);
    useSession.setState({
      conn: "open",
      view: {
        ...view,
        state: {
          ...LIVE,
          mode: "practice",
          capture_active: true,
          active_sources: ["system", "mic"],
          auto_suggest: true,
        },
        segments: Object.fromEntries(segments.map((s) => [s.segment_id, s])),
        segmentOrder: segments.map((s) => s.segment_id),
        partials: { [partial.segment_id]: partial },
      },
    });

    await connection.open();
    const sent = bridge.open.mock.calls[0]?.[1];
    expect(sent).toMatchObject({
      question: null,
      question_info: null,
      answer: null,
      listening: { capture_active: true, sources: ["system", "mic"], auto_suggest: true },
    });
    expect(sent?.transcript).toEqual([
      ...[3, 4, 5, 6, 7, 8, 9].map((n) => ({
        source: "system",
        speaker: "unknown",
        text: `line ${n}`,
        partial: false,
      })),
      { source: "mic", speaker: "candidate", text: "so I would", partial: true },
    ]);
    expect(sent?.transcript).toHaveLength(MAX_TRANSCRIPT_LINES);

    // A growing partial line pushes a fresh frame.
    const current = useSession.getState().view;
    if (!current) throw new Error("view not set");
    useSession.setState({
      view: {
        ...current,
        partials: { [partial.segment_id]: { ...partial, text: "so I would shard it" } },
      },
    });
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.update.mock.calls.at(-1)?.[1].transcript.at(-1)).toEqual({
      source: "mic",
      speaker: "candidate",
      text: "so I would shard it",
      partial: true,
    });
  });

  it("keeps the newest words of a long transcript line within the byte limit", () => {
    const long = `${"🧪".repeat(400)}end`;
    const bounded = tailText(long, MAX_TRANSCRIPT_LINE_BYTES);
    expect(new TextEncoder().encode(bounded).length).toBeLessThanOrEqual(MAX_TRANSCRIPT_LINE_BYTES);
    expect(bounded.startsWith("…🧪")).toBe(true);
    expect(bounded.endsWith("end")).toBe(true);
    expect(bounded).not.toContain("\uFFFD");
    expect(tailText("short", MAX_TRANSCRIPT_LINE_BYTES)).toBe("short");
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

  it("sends no real frames before approved preview verification and stops on recheck", async () => {
    setLive();
    setSelected("Private answer");
    await connection.openPrivate();
    expect(bridge.openPrivate).not.toHaveBeenCalled();

    approved = true;
    await connection.openPrivate();
    expect(bridge.openPrivate).toHaveBeenCalledWith(SESSION);
    expect(report).toHaveBeenLastCalledWith(
      expect.objectContaining({ phase: "awaiting_verification" }),
    );
    setSelected("Updated private answer");
    await vi.advanceTimersByTimeAsync(160);
    expect(bridge.update).not.toHaveBeenCalled();

    await expect(connection.verifyPrivacy()).resolves.toBe(true);
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.verifyPrivacy).toHaveBeenCalledWith(SESSION);
    expect(bridge.update).toHaveBeenCalledWith(
      SESSION,
      expect.objectContaining({
        answer: expect.objectContaining({ markdown: "Updated private answer" }),
      }),
    );

    await connection.redactPrivacy();
    setSelected("Still private");
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.redact).toHaveBeenCalledWith(SESSION);
    expect(bridge.update).toHaveBeenCalledTimes(1);
    expect(report).toHaveBeenLastCalledWith(
      expect.objectContaining({ phase: "awaiting_verification" }),
    );
  });

  it("closes a verified private window when live activity is lost", async () => {
    approved = true;
    setLive();
    setSelected("Private answer");
    await connection.openPrivate();
    await connection.verifyPrivacy();

    setLive("paused");
    await vi.advanceTimersByTimeAsync(80);
    expect(bridge.close).toHaveBeenCalledWith(SESSION);
    expect(bridge.update).not.toHaveBeenCalled();
    expect(report).toHaveBeenLastCalledWith(expect.objectContaining({ phase: "closed" }));
  });
});
