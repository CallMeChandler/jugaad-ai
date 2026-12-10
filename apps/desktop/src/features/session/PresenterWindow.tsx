import type { UnlistenFn } from "@tauri-apps/api/event";
import { Camera } from "lucide-react";
import { useEffect, useState } from "react";

import { Markdown } from "../../components/Markdown";
import { Button } from "../../components/ui/button";
import { Badge, Banner, Card, EmptyState, Spinner } from "../../components/ui/misc";
import {
  onPresenterUpdate,
  presenterSnapshot,
  requestPresenterScreenshot,
  type PresenterFrame,
  type PresenterSnapshot,
} from "../../lib/presenter";
import { cn } from "../../lib/utils";
import { questionKindLabel, sourceLabel, speakerLabel } from "./labels";

type Feed =
  | { state: "loading" | "error" | "privacy_preview" }
  | { state: "ready"; frame: PresenterFrame | null };

const ANSWER_STATUS = {
  streaming: { label: "Generating", tone: "info" },
  completed: { label: "Complete", tone: "accent" },
  cancelled: { label: "Stopped", tone: "warn" },
  failed: { label: "Failed", tone: "danger" },
} as const;

function PresenterAnswer({ answer }: { answer: NonNullable<PresenterFrame["answer"]> }) {
  const status = ANSWER_STATUS[answer.status];
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={status.tone} role="status">
          {status.label}
        </Badge>
        {answer.is_mock ? <Badge tone="warn">Simulated</Badge> : null}
        {answer.model_label ? (
          <span className="text-sm text-muted">{answer.model_label}</span>
        ) : null}
      </div>
      {answer.status === "failed" ? (
        <p role="alert" className="text-sm text-danger">
          {answer.error ?? "The answer failed."} Retry from the session window.
        </p>
      ) : null}
      {answer.markdown ? (
        <Markdown text={answer.markdown} />
      ) : answer.status === "streaming" ? (
        <p className="text-sm text-muted">Waiting for answer text…</p>
      ) : null}
    </>
  );
}

function ListeningStatus({ listening }: { listening: PresenterFrame["listening"] }) {
  if (!listening) return null;
  const sources = listening.sources.map(sourceLabel).join(", ");
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 text-sm">
      {listening.capture_active ? (
        <Badge tone="danger">
          <span className="mr-1 inline-block h-2 w-2 rounded-full bg-current" aria-hidden />
          Capturing{sources ? `: ${sources}` : ""}
        </Badge>
      ) : (
        <Badge tone="neutral">Capture off</Badge>
      )}
      <span className="text-muted">
        {listening.auto_suggest
          ? "Questions are detected from the audio automatically."
          : "Automatic suggestions are off. Type questions in the session window."}
      </span>
    </div>
  );
}

function QuestionInfo({ info }: { info: PresenterFrame["question_info"] }) {
  if (!info) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone={info.origin === "detected" ? "accent" : "neutral"}>
        {info.origin === "detected" ? "Detected automatically" : "Typed"}
      </Badge>
      <Badge tone="neutral">{questionKindLabel(info.kind)}</Badge>
      {info.is_follow_up ? <Badge tone="info">Follow-up</Badge> : null}
    </div>
  );
}

function LiveTranscript({ lines }: { lines: NonNullable<PresenterFrame["transcript"]> }) {
  return (
    <Card className="space-y-2 p-4 [overflow-wrap:anywhere] sm:p-5">
      <h2 className="text-sm font-medium text-muted">Live transcript</h2>
      {lines.length ? (
        // Not a live region: partial lines change many times a second.
        <ol aria-live="off" className="space-y-1.5 text-sm">
          {lines.map((line, index) => (
            <li key={index} className={cn(line.partial && "opacity-60")}>
              <span
                className={cn(
                  "mr-2 text-xs font-medium",
                  line.speaker === "candidate" ? "text-info" : "text-accent",
                )}
              >
                {speakerLabel(line.speaker, line.source)}
              </span>
              <span>{line.text}</span>
              {line.partial ? <span className="sr-only"> (still transcribing)</span> : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-muted">No speech transcribed yet.</p>
      )}
    </Card>
  );
}

function PresenterScreenshotButton() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function request() {
    setPending(true);
    setError(null);
    try {
      await requestPresenterScreenshot();
    } catch {
      setError("Could not open screenshot controls. Check the session window.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-1">
      <Button size="sm" onClick={() => void request()} disabled={pending}>
        <Camera className="h-4 w-4" aria-hidden />
        {pending ? "Opening screenshot controls…" : "Capture screen…"}
      </Button>
      <p className="text-xs text-muted">Choose and preview one image in the session window.</p>
      {error ? (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function PresenterWindow() {
  const [feed, setFeed] = useState<Feed>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let disposed = false;
    let unlisten: UnlistenFn | undefined;
    let revision = -1;
    let refreshErrors = 0;

    function receive(snapshot: PresenterSnapshot) {
      if (disposed || snapshot.revision <= revision) return;
      revision = snapshot.revision;
      setFeed(
        snapshot.privacy_preview
          ? { state: "privacy_preview" }
          : { state: "ready", frame: snapshot.frame },
      );
    }

    function failRefresh() {
      if (disposed) return;
      refreshErrors += 1;
      setFeed({ state: "error" });
    }

    async function connect() {
      try {
        // Subscribe first so an update sent while reading the snapshot is still received.
        const remove = await onPresenterUpdate(receive, failRefresh);
        if (disposed) {
          remove();
          return;
        }
        unlisten = remove;
        const errorsBeforeRead = refreshErrors;
        const initial = await presenterSnapshot();
        // A read started before a refresh failure cannot restore the cleared view.
        if (refreshErrors !== errorsBeforeRead) return;
        if (initial) receive(initial);
        else if (!disposed && revision === -1) setFeed({ state: "ready", frame: null });
      } catch {
        if (!disposed && revision === -1) setFeed({ state: "error" });
      }
    }

    void connect();
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [attempt]);

  const frame = feed.state === "ready" ? feed.frame : null;
  return (
    <main className="min-h-screen bg-bg px-4 py-5 text-fg sm:px-6">
      <div className="mx-auto max-w-3xl space-y-5">
        <header className="space-y-1">
          <h1 className="text-xl font-semibold">Presenter</h1>
          <p className="text-sm text-muted">
            Check your meeting app’s audience preview before displaying answers. Screen sharing this
            display can include Presenter.
          </p>
        </header>
        {feed.state === "loading" ? (
          <Spinner label="Connecting to the session" />
        ) : feed.state === "error" ? (
          <Banner
            title="Could not read the session"
            action={
              <Button
                size="sm"
                onClick={() => {
                  setFeed({ state: "loading" });
                  setAttempt((current) => current + 1);
                }}
              >
                Retry
              </Button>
            }
          >
            Retry or reopen Presenter from the session window.
          </Banner>
        ) : feed.state === "privacy_preview" ? (
          <Card role="status" className="space-y-3 border-warn/50 bg-warn/15 p-5 sm:p-8">
            <h2 className="text-2xl font-semibold text-warn">Presenter visibility test</h2>
            <p className="text-base">
              If you see this card on your phone or in the audience view, this share includes
              Presenter. Keep answers redacted.
            </p>
          </Card>
        ) : (
          <>
            {frame?.screenshot_allowed ? <PresenterScreenshotButton /> : null}
            <ListeningStatus listening={frame?.listening ?? null} />
            {frame?.question ? (
              <>
                <Card className="space-y-2 p-4 [overflow-wrap:anywhere] sm:p-5">
                  <h2 className="text-sm font-medium text-muted">Current question</h2>
                  <QuestionInfo info={frame.question_info ?? null} />
                  <p className="whitespace-pre-wrap font-medium">{frame.question}</p>
                </Card>
                <Card className="space-y-3 p-4 [overflow-wrap:anywhere] sm:p-5">
                  <h2 className="font-semibold">Answer</h2>
                  {frame.answer ? (
                    <PresenterAnswer answer={frame.answer} />
                  ) : (
                    <p className="text-sm text-muted">Waiting for an answer.</p>
                  )}
                </Card>
              </>
            ) : (
              <EmptyState
                title="Waiting for a question"
                body={
                  frame?.listening?.auto_suggest === false
                    ? "Type a question in the session window. Its answer appears here."
                    : "Questions detected in the interview audio, or typed in the session window, appear here with their answers."
                }
              />
            )}
            {frame?.listening ? <LiveTranscript lines={frame.transcript ?? []} /> : null}
          </>
        )}
      </div>
    </main>
  );
}
