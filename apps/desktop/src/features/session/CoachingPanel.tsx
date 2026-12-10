import type { AnswerStyle, QuestionDetected } from "@jugaad/contracts";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FileText,
  PanelLeftOpen,
  RotateCcw,
  Square,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Markdown } from "../../components/Markdown";
import { Button } from "../../components/ui/button";
import { Badge, Banner, EmptyState } from "../../components/ui/misc";
import { cn } from "../../lib/utils";
import { usePrefs } from "../../store/prefs";
import { useSession } from "../../store/session";
import { currentAnswerFor, type AnswerView } from "../../store/sessionReducer";
import { STYLE_OPTIONS } from "./labels";
import { RunCodeProvider } from "./RunCode";

const FAILURE_TITLES: Partial<Record<string, string>> = {
  quota_exhausted: "Usage quota reached",
  budget_exhausted: "Daily AI budget used up",
};

function QuestionChip({
  q,
  active,
  onClick,
}: {
  q: QuestionDetected;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={cn(
        "w-full rounded-lg border px-3 py-2 text-left text-sm transition-colors",
        active ? "border-accent bg-accent/10" : "border-line hover:bg-raised",
      )}
    >
      <span className="line-clamp-2">{q.text}</span>
      <span className="mt-1 flex flex-wrap gap-1 text-[0.7rem] text-muted">
        <span>{q.kind.replace("_", " ")}</span>
        {q.is_follow_up ? <span>· follow-up</span> : null}
        {q.snapshot_id ? <span>· with screenshot</span> : null}
        <span>
          · {q.origin === "manual" ? "typed" : `detected ${Math.round(q.confidence * 100)}%`}
        </span>
      </span>
    </button>
  );
}

function Sections({ answer }: { answer: AnswerView }) {
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const [first, ...rest] = answer.sections;
  if (!first) return <Markdown text={answer.text} runnable />;
  const showFirst = first.kind === "summary";
  const items = showFirst ? rest : answer.sections;
  return (
    <div className="space-y-2">
      {showFirst ? (
        <div className="rounded-lg border border-line bg-surface p-3">
          <Markdown text={first.markdown} runnable />
        </div>
      ) : null}
      {items.map((sec, i) => {
        const isOpen = open[i] ?? true;
        return (
          <div key={`${sec.title}-${i}`} className="rounded-lg border border-line">
            <button
              type="button"
              aria-expanded={isOpen}
              onClick={() => setOpen((o) => ({ ...o, [i]: !isOpen }))}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-medium hover:bg-raised"
            >
              {isOpen ? (
                <ChevronDown className="h-4 w-4" aria-hidden />
              ) : (
                <ChevronRight className="h-4 w-4" aria-hidden />
              )}
              {sec.title}
            </button>
            {isOpen ? (
              <div className="border-t border-line px-3 py-2">
                <Markdown text={sec.markdown} runnable />
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

function AnswerBody({ q, answer }: { q: QuestionDetected; answer: AnswerView | null }) {
  const { ask, cancel } = useSession();
  const regenerate = (style?: AnswerStyle) => ask(q.text, style ?? null, q.question_id);

  if (!answer) {
    return (
      <div className="flex flex-col items-start gap-3">
        <p className="text-sm text-muted">No answer requested for this question yet.</p>
        <Button variant="primary" onClick={() => regenerate()}>
          Answer this
        </Button>
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <Badge tone={answer.providerMode === "mock" ? "warn" : "neutral"}>
          {answer.modelLabel || "model"}
        </Badge>
        {answer.reroute ? (
          <Badge tone="warn">
            Switched from {answer.reroute.from} ({answer.reroute.reason.replaceAll("_", " ")})
          </Badge>
        ) : null}
        <span>style: {answer.style.replace("_", " ")}</span>
        <span>· revision {answer.revision}</span>
        {answer.firstTokenMs !== null ? <span>· first text {answer.firstTokenMs} ms</span> : null}
        {answer.latencyMs !== null ? (
          <span>· total {(answer.latencyMs / 1000).toFixed(1)} s</span>
        ) : null}
      </div>

      {answer.status === "streaming" ? (
        <>
          <Markdown text={answer.text || "…"} />
          <Button
            size="sm"
            onClick={() => cancel(answer.questionId, answer.revision)}
            aria-keyshortcuts="Escape"
          >
            <Square className="h-3 w-3" aria-hidden /> Stop generating
          </Button>
        </>
      ) : null}

      {answer.status === "completed" ? <Sections answer={answer} /> : null}

      {answer.status === "cancelled" ? (
        <>
          {answer.text ? <Markdown text={answer.text} /> : null}
          <Banner
            tone="neutral"
            title={
              answer.cancelReason === "user"
                ? "Stopped"
                : answer.cancelReason === "session_paused"
                  ? "Stopped because the session was paused"
                  : "Replaced by a newer request"
            }
            action={
              <Button size="sm" onClick={() => regenerate()}>
                <RotateCcw className="h-3 w-3" aria-hidden /> Regenerate
              </Button>
            }
          />
        </>
      ) : null}

      {answer.status === "failed" && answer.failure ? (
        <Banner
          title={FAILURE_TITLES[answer.failure.code] ?? "The answer failed"}
          action={
            answer.failure.retryable ? (
              <Button size="sm" onClick={() => regenerate()}>
                <RotateCcw className="h-3 w-3" aria-hidden /> Retry
              </Button>
            ) : undefined
          }
        >
          {answer.failure.message}
        </Banner>
      ) : null}

      {answer.missingEvidence.length > 0 ? (
        <div role="note" className="rounded-lg border border-warn/40 bg-warn/10 p-3 text-sm">
          <p className="flex items-center gap-2 font-medium text-warn">
            <AlertTriangle className="h-4 w-4" aria-hidden /> Check before using
          </p>
          <ul className="mt-1 list-disc pl-5 text-fg/80">
            {answer.missingEvidence.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {answer.evidence.length > 0 ? (
        <div>
          <p className="mb-1 text-xs font-medium text-muted">Sources from your documents</p>
          <div className="flex flex-wrap gap-1.5">
            {answer.evidence.map((e) => (
              <span
                key={e.evidence_id}
                className="inline-flex items-center gap-1 rounded-md border border-line bg-raised px-2 py-0.5 text-xs"
                title={e.location ?? undefined}
              >
                <FileText className="h-3 w-3 text-accent" aria-hidden />
                <span className="font-mono text-accent">{e.evidence_id}</span> {e.label}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {answer.status !== "streaming" ? (
        <div
          className="flex flex-wrap gap-1.5 border-t border-line pt-3"
          role="group"
          aria-label="Regenerate in a different style"
        >
          {STYLE_OPTIONS.map((o) => (
            <Button key={o.value} size="sm" variant="ghost" onClick={() => regenerate(o.value)}>
              {o.label}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function CoachingPanel({
  sessionId,
  answersRedacted,
}: {
  sessionId: string;
  answersRedacted: boolean;
}) {
  const view = useSession((s) => s.view);
  const setActive = useSession((s) => s.setActiveQuestion);
  const ask = useSession((s) => s.ask);
  const cancel = useSession((s) => s.cancel);
  const notices = view?.notices ?? [];
  const { transcriptCollapsed, toggleTranscript } = usePrefs();
  const questions = view
    ? view.questionOrder.map((id) => view.questions[id]).filter((q): q is QuestionDetected => !!q)
    : [];
  const active = view?.activeQuestionId ? (view.questions[view.activeQuestionId] ?? null) : null;
  const answer = view && active ? currentAnswerFor(view, active.question_id) : null;
  // Announce status changes only — never individual tokens.
  const announce = answer
    ? {
        streaming: "Answer started",
        completed: "Answer complete",
        failed: "Answer failed",
        cancelled: "Answer stopped",
      }[answer.status]
    : "";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && answer?.status === "streaming") {
        cancel(answer.questionId, answer.revision);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [answer, cancel]);

  const lastNotice = notices.at(-1);

  return (
    <div className="session-coaching flex min-h-0 flex-1">
      <div className="session-questions flex min-h-0 min-w-0 shrink-0 flex-col border-r border-line">
        <div className="flex items-center justify-between border-b border-line px-4 py-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold">
            Questions
            {questions.length > 0 ? (
              <span className="text-xs font-normal tabular-nums text-muted">
                {questions.length}
              </span>
            ) : null}
          </h2>
          {transcriptCollapsed ? (
            <Button
              size="icon"
              variant="ghost"
              onClick={toggleTranscript}
              aria-label="Show transcript"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </Button>
          ) : null}
        </div>
        <div className="session-questions__list flex-1 overflow-auto p-2">
          {questions.length === 0 ? (
            <p className="p-2 text-sm text-muted">Questions appear here when detected or typed.</p>
          ) : (
            [...questions]
              .reverse()
              .map((q) => (
                <QuestionChip
                  key={q.question_id}
                  q={q}
                  active={q.question_id === active?.question_id}
                  onClick={() => setActive(q.question_id)}
                />
              ))
          )}
        </div>
      </div>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="sr-only" aria-live="polite">
          {announce}
        </div>
        <div className="flex-1 overflow-y-auto p-5">
          {answersRedacted ? (
            <div className="mb-4">
              <Banner tone="info" title="AI coaching answers redacted">
                Use Presenter privacy controls to review or restore answers.
              </Banner>
            </div>
          ) : null}
          {lastNotice ? (
            <div className="mb-4" aria-live="polite">
              <Banner
                tone={lastNotice.kind === "error" ? "danger" : "warn"}
                title={lastNotice.kind === "gap" ? "Audio gap" : "Notice"}
              >
                {lastNotice.message}
              </Banner>
            </div>
          ) : null}
          {active ? (
            <article aria-label="Current question and answer">
              <p className="text-xs font-medium uppercase tracking-wide text-muted">
                Current question
              </p>
              <h3 className="mt-1 text-lg font-semibold leading-snug">{active.text}</h3>
              {answersRedacted ? (
                <div className="mt-4">
                  {answer?.status === "streaming" ? (
                    <Button size="sm" onClick={() => cancel(answer.questionId, answer.revision)}>
                      <Square className="h-3 w-3" aria-hidden /> Stop generating
                    </Button>
                  ) : (
                    <Button size="sm" onClick={() => ask(active.text, null, active.question_id)}>
                      {answer ? "Regenerate answer" : "Answer this"}
                    </Button>
                  )}
                </div>
              ) : (
                <div className="mt-4">
                  <RunCodeProvider sessionId={sessionId}>
                    <AnswerBody q={active} answer={answer} />
                  </RunCodeProvider>
                </div>
              )}
            </article>
          ) : (
            <EmptyState
              title="Ask anything about the interview"
              body={
                answersRedacted
                  ? "Type or select a question. Open Presenter privacy controls to review answers."
                  : "Type a question below, or start the simulated interviewer. Answers stream here with sources from your documents."
              }
            />
          )}
        </div>
      </div>
    </div>
  );
}
