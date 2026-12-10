import {
  CONSENT_VERSION,
  type PracticeInterview,
  type PracticeQuestion,
  type SessionOut,
} from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Circle,
  CircleDot,
  Flag,
  Lightbulb,
  Mic,
  MicOff,
  Send,
  SkipForward,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Textarea } from "../../components/ui/form";
import {
  Badge,
  Banner,
  Card,
  EmptyState,
  Kbd,
  PageHeader,
  Spinner,
} from "../../components/ui/misc";
import { ApiError, api, describeError } from "../../lib/api";
import { cn } from "../../lib/utils";
import { useNav } from "../../store/nav";
import { formatSeconds, KIND_LABELS, trackLabel } from "./labels";
import { ReviewView } from "./ReviewView";
import { useDictation, type Dictation } from "./useDictation";

const MAX_CHARS = 20_000;

function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

function QuestionTimer({ question }: { question: PracticeQuestion }) {
  const now = useNow();
  if (!question.asked_at) return null;
  const elapsed = (now - Date.parse(question.asked_at)) / 1000;
  const limit = question.time_limit_s;
  const over = limit !== null && elapsed > limit;
  return (
    <span className="inline-flex items-center gap-2 text-sm">
      <span role="timer" aria-label="Time on this question" className="font-mono tabular-nums">
        {formatSeconds(elapsed)}
        {limit !== null ? (
          <span className="text-muted"> / {formatSeconds(limit)} guide</span>
        ) : null}
      </span>
      {over ? <Badge tone="warn">Over the time guide</Badge> : null}
    </span>
  );
}

const STATUS_TEXT: Record<PracticeQuestion["status"], string> = {
  pending: "Not asked yet",
  active: "Current question",
  follow_up: "Follow-up",
  answered: "Answered",
  skipped: "Skipped",
  not_reached: "Not reached",
};

function QuestionQueue({ interview }: { interview: PracticeInterview }) {
  return (
    <nav aria-label="Question queue">
      <h2 className="mb-2 text-sm font-semibold">Questions</h2>
      <ol className="space-y-2">
        {interview.questions.map((q) => {
          const current = q.index === interview.current_index;
          const Icon =
            q.status === "answered"
              ? Check
              : current
                ? CircleDot
                : q.status === "skipped"
                  ? SkipForward
                  : Circle;
          return (
            <li
              key={q.index}
              aria-current={current ? "step" : undefined}
              className={cn(
                "flex items-start gap-2 rounded-lg border p-2 text-sm",
                current ? "border-accent/60 bg-accent/10" : "border-line",
              )}
            >
              <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              <span>
                <span className="font-medium">
                  {q.index + 1}. {KIND_LABELS[q.kind]}
                </span>{" "}
                <span className="text-muted">· {q.difficulty}</span>
                <span className="block text-xs text-muted">{STATUS_TEXT[q.status]}</span>
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

interface Entry {
  key: string;
  who: "interviewer" | "you";
  text: string;
  code?: string | null;
  voice?: boolean;
}

/** Interviewer turns interleaved with the candidate's submitted answers. */
export function conversation(interview: PracticeInterview): Entry[] {
  const out: Entry[] = [];
  const followUpSeen = new Map<number, number>();
  interview.turns.forEach((t, i) => {
    out.push({ key: `t${i}`, who: "interviewer", text: t.text });
    if (t.question_index === null) return;
    const q = interview.questions[t.question_index];
    if (!q) return;
    let part = q.answer;
    if (t.kind === "follow_up") {
      const n = followUpSeen.get(q.index) ?? 0;
      followUpSeen.set(q.index, n + 1);
      part = q.follow_ups[n]?.answer ?? null;
    }
    if (part) {
      out.push({
        key: `a${i}`,
        who: "you",
        text: part.text,
        code: part.code,
        voice: part.input === "voice",
      });
    }
  });
  return out;
}

function Conversation({ interview }: { interview: PracticeInterview }) {
  const entries = conversation(interview);
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [entries.length]);
  return (
    <section aria-label="Interview conversation" className="space-y-3">
      {entries.map((e) => (
        <div
          key={e.key}
          className={cn(
            "rounded-lg border p-3 text-sm",
            e.who === "interviewer" ? "border-line bg-raised" : "ml-8 border-accent/40 bg-accent/5",
          )}
        >
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">
            {e.who === "interviewer" ? "Interviewer (simulated)" : "You"}
            {e.voice ? " · dictated" : ""}
          </p>
          {e.text ? <p className="whitespace-pre-wrap">{e.text}</p> : null}
          {e.code ? (
            <pre className="mt-2 overflow-x-auto rounded bg-bg p-2 font-mono text-xs">{e.code}</pre>
          ) : null}
        </div>
      ))}
      <div ref={endRef} />
    </section>
  );
}

function DictationControls({
  dictation,
  session,
  onInsert,
}: {
  dictation: Dictation;
  session: SessionOut;
  onInsert: (text: string, speakingMs: number) => void;
}) {
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const consented = session.consent?.sources.includes("mic") ?? false;
  const consent = useMutation({
    mutationFn: () =>
      api.consent(session.id, {
        consent_version: CONSENT_VERSION,
        organizer_permits_ai: false,
        participants_consent: false,
        sources: ["mic"],
        screen_snapshots: false,
      }),
    onSuccess: (s) => {
      qc.setQueryData(["session", session.id], s);
      setAsking(false);
      dictation.begin();
    },
  });
  if (!dictation.available) {
    return (
      <p className="text-xs text-muted">
        Voice answers need the desktop app; in the browser preview, type your answer.
      </p>
    );
  }
  const insert = () => {
    const segs = dictation.draft;
    if (segs.length === 0) return;
    onInsert(
      segs.map((s) => s.text).join(" "),
      segs.reduce((ms, s) => ms + Math.max(0, s.end_ms - s.start_ms), 0),
    );
    dictation.consume(segs.map((s) => s.segment_id));
  };
  return (
    <div className="space-y-2 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        {dictation.wanted ? (
          <Button size="sm" onClick={dictation.end}>
            <MicOff className="h-4 w-4" aria-hidden /> Stop dictation
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={() => (consented ? dictation.begin() : setAsking(true))}
            disabled={session.status === "ended" || session.status === "failed"}
          >
            <Mic className="h-4 w-4" aria-hidden /> Dictate
          </Button>
        )}
        <span role="status" className="text-xs text-muted">
          {dictation.wanted
            ? dictation.native.phase === "on"
              ? "Microphone on — speak your answer."
              : "Starting microphone…"
            : "Microphone off."}
        </span>
      </div>
      {session.provider_mode === "mock" ? (
        <p className="text-xs text-warn">
          <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
          Mock mode cannot transcribe speech: dictation produces a placeholder describing the audio
          received, not your words.
        </p>
      ) : null}
      {dictation.error ? <p className="text-xs text-danger">{dictation.error}</p> : null}
      {dictation.draft.length > 0 || dictation.interim ? (
        <div className="space-y-2">
          <p className="text-xs font-medium">Transcribed (check before inserting)</p>
          <p className="whitespace-pre-wrap rounded bg-bg p-2 text-sm">
            {dictation.draft.map((s) => s.text).join(" ")}
            {dictation.interim ? (
              <span className="text-muted"> {dictation.interim} (draft)</span>
            ) : null}
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={insert} disabled={dictation.draft.length === 0}>
              Insert into answer
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => dictation.consume(dictation.draft.map((s) => s.segment_id))}
              disabled={dictation.draft.length === 0}
            >
              Discard
            </Button>
          </div>
        </div>
      ) : null}
      <Dialog
        open={asking}
        onOpenChange={setAsking}
        title="Use your microphone for answers?"
        description="Your microphone is captured only while dictation is on, streamed for transcription, and never recorded to a file. The transcript is shown to you before anything is added to your answer."
        footer={
          <>
            <Button variant="ghost" onClick={() => setAsking(false)}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => consent.mutate()} disabled={consent.isPending}>
              Allow microphone for this interview
            </Button>
          </>
        }
      >
        {consent.isError ? (
          <Banner title="Could not record consent">{describeError(consent.error)}</Banner>
        ) : null}
      </Dialog>
    </div>
  );
}

function AnswerForm({
  interview,
  question,
  session,
  busy,
  onSubmit,
  onHint,
  onSkip,
  dictation,
}: {
  interview: PracticeInterview;
  question: PracticeQuestion;
  session: SessionOut;
  busy: boolean;
  onSubmit: (text: string, code: string | null, speakingMs: number | null) => void;
  onHint: () => void;
  onSkip: () => void;
  dictation: Dictation;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [code, setCode] = useState("");
  const [speakingMs, setSpeakingMs] = useState(0);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const inFollowUp = question.status === "follow_up";
  const isCoding = question.kind === "coding";
  const canSubmit = (text.trim() || code.trim()) && !busy;

  useEffect(() => {
    textRef.current?.focus();
  }, []);

  const submit = () => {
    if (!canSubmit) return;
    onSubmit(text, isCoding && code.trim() ? code : null, speakingMs > 0 ? speakingMs : null);
  };
  const hintsLeft = question.hints_revealed.length < question.hints_total;
  const checklistLeft = interview.config.hints_enabled && question.checklist === null;
  const hintLabel = hintsLeft
    ? `Hint ${question.hints_revealed.length + 1} of ${question.hints_total}`
    : checklistLeft
      ? "Show rubric checklist"
      : "No more hints";

  return (
    <form
      aria-label={inFollowUp ? "Answer the follow-up" : `Answer question ${question.index + 1}`}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          submit();
        }
      }}
      className="space-y-3"
    >
      <Field
        label={
          inFollowUp
            ? "Your answer to the follow-up"
            : `Your answer to question ${question.index + 1}`
        }
        htmlFor={`${id}-text`}
        hint="Answer in your own words. Ctrl+Enter submits."
      >
        <Textarea
          ref={textRef}
          id={`${id}-text`}
          rows={7}
          maxLength={MAX_CHARS}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </Field>
      {isCoding && !inFollowUp ? (
        <Field
          label="Code (optional)"
          htmlFor={`${id}-code`}
          hint="Code is reviewed as text only; it is never run. Tab moves focus as usual."
        >
          <Textarea
            id={`${id}-code`}
            rows={10}
            maxLength={MAX_CHARS}
            spellCheck={false}
            className="font-mono text-xs"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
      ) : null}
      <DictationControls
        dictation={dictation}
        session={session}
        onInsert={(t, ms) => {
          setText((cur) => (cur.trim() ? `${cur.trimEnd()} ${t}` : t));
          setSpeakingMs((cur) => cur + ms);
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" disabled={!canSubmit}>
          <Send className="h-4 w-4" aria-hidden /> Submit answer
        </Button>
        {interview.config.hints_enabled ? (
          <Button onClick={onHint} disabled={busy || (!hintsLeft && !checklistLeft)}>
            <Lightbulb className="h-4 w-4" aria-hidden /> {hintLabel}
          </Button>
        ) : null}
        <Button variant="ghost" onClick={onSkip} disabled={busy}>
          <SkipForward className="h-4 w-4" aria-hidden />{" "}
          {inFollowUp ? "Skip follow-up" : "Skip question"}
        </Button>
        <span className="text-xs text-muted">
          <Kbd>Ctrl</Kbd> + <Kbd>Enter</Kbd> to submit
        </span>
      </div>
    </form>
  );
}

function HintPanel({ question }: { question: PracticeQuestion }) {
  if (question.hints_revealed.length === 0 && !question.checklist) return null;
  return (
    <aside aria-label="Hints" className="rounded-lg border border-info/40 bg-info/5 p-3 text-sm">
      {question.hints_revealed.length > 0 ? (
        <>
          <h3 className="font-semibold">Hints</h3>
          <ol className="mt-1 list-decimal space-y-1 pl-5">
            {question.hints_revealed.map((h) => (
              <li key={h}>{h}</li>
            ))}
          </ol>
        </>
      ) : null}
      {question.checklist ? (
        <>
          <h3 className="mt-2 font-semibold">Rubric checklist</h3>
          <ul className="mt-1 list-disc space-y-1 pl-5">
            {question.checklist.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </>
      ) : null}
    </aside>
  );
}

function InterviewRunner({
  interview,
  session,
}: {
  interview: PracticeInterview;
  session: SessionOut;
}) {
  const qc = useQueryClient();
  const sid = interview.session_id;
  const dictation = useDictation(sid);
  const [confirmEnd, setConfirmEnd] = useState(false);
  const setInterview = (iv: PracticeInterview) => qc.setQueryData(["interview", sid], iv);
  const onError = (e: unknown) => {
    if (e instanceof ApiError && (e.code === "out_of_order" || e.code === "session_ended")) {
      void qc.invalidateQueries({ queryKey: ["interview", sid] });
      void qc.invalidateQueries({ queryKey: ["session", sid] });
    }
  };
  const step = useMutation({
    mutationFn: (fn: () => Promise<PracticeInterview>) => fn(),
    onSuccess: (iv) => {
      setInterview(iv);
      if (iv.status === "finished") {
        dictation.end();
        void qc.invalidateQueries({ queryKey: ["session", sid] });
        void qc.invalidateQueries({ queryKey: ["sessions"] });
      }
    },
    onError,
  });
  const finish = useMutation({
    mutationFn: () => api.createReview(sid),
    onSuccess: (review) => {
      dictation.end();
      qc.setQueryData(["review", sid], review);
      setConfirmEnd(false);
      void qc.invalidateQueries({ queryKey: ["interview", sid] });
      void qc.invalidateQueries({ queryKey: ["session", sid] });
      void qc.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const index = interview.current_index;
  const question = index !== null ? interview.questions[index] : undefined;
  if (!question || index === null) return <Spinner label="Loading question" />;
  const part = question.status === "follow_up" ? question.follow_ups.length : 0;
  const lastTurn = interview.turns[interview.turns.length - 1];

  return (
    <div>
      <PageHeader
        title={`Mock interview · ${trackLabel(interview.config.track)}`}
        description={`Question ${index + 1} of ${interview.questions.length} · ${KIND_LABELS[question.kind]} · ${question.difficulty}`}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <Badge tone="info">Simulated interviewer</Badge>
            <QuestionTimer question={question} />
            <Button variant="danger" onClick={() => setConfirmEnd(true)}>
              <Flag className="h-4 w-4" aria-hidden /> End and review
            </Button>
          </div>
        }
      />
      {/* Announce each new interviewer turn once (not every keystroke or timer tick). */}
      <div aria-live="polite" className="sr-only">
        {lastTurn ? `Interviewer: ${lastTurn.text}` : ""}
      </div>
      {interview.notes.map((n) => (
        <div key={n} className="mb-3">
          <Banner tone="info" title="About this interview">
            {n}
          </Banner>
        </div>
      ))}
      {step.isError ? (
        <div className="mb-3">
          <Banner title="That did not go through">{describeError(step.error)}</Banner>
        </div>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[14rem_1fr]">
        <QuestionQueue interview={interview} />
        <div className="min-w-0 space-y-4">
          <Card className="p-4">
            <Conversation interview={interview} />
          </Card>
          <HintPanel question={question} />
          <Card className="p-4">
            <AnswerForm
              key={`${index}-${part}`}
              interview={interview}
              question={question}
              session={session}
              busy={step.isPending || finish.isPending}
              dictation={dictation}
              onSubmit={(text, code, speakingMs) =>
                step.mutate(() =>
                  api.answerInterview(sid, {
                    question_index: index,
                    part,
                    text,
                    code,
                    input: speakingMs ? "voice" : "text",
                    speaking_ms: speakingMs,
                  }),
                )
              }
              onHint={() => step.mutate(() => api.interviewHint(sid, index))}
              onSkip={() => step.mutate(() => api.interviewSkip(sid, index))}
            />
          </Card>
        </div>
      </div>
      <Dialog
        open={confirmEnd}
        onOpenChange={setConfirmEnd}
        title="End the interview and see the review?"
        description="The current question keeps any answer you already submitted. Questions not yet asked are marked as not reached. You cannot continue afterwards."
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmEnd(false)}>
              Keep going
            </Button>
            <Button variant="primary" onClick={() => finish.mutate()} disabled={finish.isPending}>
              End and review
            </Button>
          </>
        }
      >
        {finish.isError ? (
          <Banner title="Could not end the interview">{describeError(finish.error)}</Banner>
        ) : null}
      </Dialog>
    </div>
  );
}

export function MockInterviewPage({ sessionId }: { sessionId: string }) {
  const go = useNav((s) => s.go);
  const session = useQuery({
    queryKey: ["session", sessionId],
    queryFn: () => api.getSession(sessionId),
  });
  const interview = useQuery({
    queryKey: ["interview", sessionId],
    queryFn: () => api.getInterview(sessionId),
    retry: false,
  });
  if (interview.isLoading || session.isLoading) return <Spinner label="Loading interview" />;
  if (interview.isError || session.isError || !interview.data || !session.data) {
    const err = interview.error ?? session.error;
    const gone = err instanceof ApiError && err.status === 404;
    return gone ? (
      <EmptyState
        title="This interview is not available"
        body="Unsaved interviews stay in memory for up to two hours after your last answer and are dropped when the server restarts. Saved interviews are kept for their retention period."
        action={
          <Button variant="primary" onClick={() => go({ name: "practice" })}>
            Start a new mock interview
          </Button>
        }
      />
    ) : (
      <Banner title="Interview unavailable">{describeError(err)}</Banner>
    );
  }
  if (interview.data.status === "finished") {
    return <ReviewView interview={interview.data} />;
  }
  return <InterviewRunner interview={interview.data} session={session.data} />;
}
