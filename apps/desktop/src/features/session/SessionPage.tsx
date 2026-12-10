import type { AudioSource, SessionOut } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mic, MicOff, Pause, Play, Square, TriangleAlert, Wifi, WifiOff, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Checkbox } from "../../components/ui/form";
import { Badge, Banner, Spinner } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import { isTauri } from "../../lib/native";
import { SessionTimer } from "./SessionTimer";
import "./session.css";
import { useNav } from "../../store/nav";
import { useSession } from "../../store/session";
import { ByokControl } from "./ByokControl";
import { CoachingPanel } from "./CoachingPanel";
import { Composer } from "./Composer";
import { modeLabel, sourceLabel, statusTone } from "./labels";
import { PresenterControl } from "./PresenterControl";
import {
  canPresentPrivately,
  canPresentSession,
  readPresenterRedaction,
  savePresenterRedaction,
} from "./presenterSync";
import { TranscriptPanel } from "./TranscriptPanel";
import { usePrefs } from "../../store/prefs";
import { useNativeCapture, type NativeCapture } from "./useNativeCapture";

function CaptureIndicator({
  active,
  sources,
  natives,
}: {
  active: boolean;
  sources: AudioSource[];
  natives: Partial<Record<"mic" | "system", NativeCapture>>;
}) {
  const capture = sources.filter((s) => s !== "simulated");
  const nativeFor = (s: AudioSource) => (s === "mic" || s === "system" ? natives[s] : undefined);
  // Red "on" only when every requested device is really open (native says capturing),
  // never on intent alone.
  const allOpen = capture.every((s) => {
    const n = nativeFor(s);
    return n !== undefined && n.phase === "on" && n.status?.state === "capturing";
  });
  const starting = capture.find((s) => nativeFor(s)?.phase === "starting");
  const failed = capture.find((s) => nativeFor(s)?.phase === "failed");
  if (active && capture.length > 0 && allOpen) {
    const levels = capture
      .map((s) => nativeFor(s)?.status?.level_dbfs)
      .filter((l): l is number => l != null);
    const level = levels.length ? Math.max(...levels) : null;
    return (
      <span
        role="status"
        className="inline-flex items-center gap-2 rounded-md border border-danger/50 bg-danger/15 px-2.5 py-1 text-xs font-semibold text-danger"
      >
        <span className="relative flex h-2.5 w-2.5" aria-hidden>
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-danger opacity-60" />
          <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-danger" />
        </span>
        CAPTURE ON · {capture.map(sourceLabel).join(" + ")}
        {level != null ? (
          <span className="h-1.5 w-10 overflow-hidden rounded bg-danger/20" aria-hidden>
            <span
              className="block h-full bg-danger transition-[width] duration-100"
              style={{ width: `${Math.max(0, Math.min(100, ((level + 60) / 60) * 100))}%` }}
            />
          </span>
        ) : null}
      </span>
    );
  }
  if (failed) {
    return (
      <span
        role="status"
        className="inline-flex items-center gap-1.5 rounded-md border border-danger/50 px-2.5 py-1 text-xs text-danger"
        title={nativeFor(failed)?.error ?? undefined}
      >
        <MicOff className="h-3 w-3" aria-hidden /> {sourceLabel(failed)} not capturing
      </span>
    );
  }
  if (starting) {
    return (
      <span
        role="status"
        className="inline-flex items-center gap-1.5 rounded-md border border-warn/50 px-2.5 py-1 text-xs text-warn"
      >
        <Mic className="h-3 w-3" aria-hidden /> Opening {sourceLabel(starting).toLowerCase()}…
      </span>
    );
  }
  return (
    <span
      role="status"
      className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1 text-xs text-muted"
    >
      <MicOff className="h-3 w-3" aria-hidden /> Capture off
    </span>
  );
}

function StartDialog({
  open,
  onOpenChange,
  session,
  providerMode,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  session: SessionOut;
  providerMode: "mock" | "real";
}) {
  const start = useSession((s) => s.start);
  const systemDevice = usePrefs((p) => p.systemDeviceId);
  const consented = session.consent?.sources ?? [];
  const [chosen, setChosen] = useState<AudioSource[]>(providerMode === "mock" ? ["simulated"] : []);
  const native = isTauri();
  const toggle = (s: AudioSource, on: boolean) =>
    setChosen((c) => (on ? [...new Set([...c, s])] : c.filter((x) => x !== s)));
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Start session"
      description="Choose inputs. You can type questions with or without audio."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            variant="primary"
            className="meter-flag"
            onClick={() => {
              start(chosen);
              onOpenChange(false);
            }}
          >
            <Play className="h-4 w-4" aria-hidden /> Start
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {providerMode === "mock" ? (
          <Checkbox checked={chosen.includes("simulated")} onChange={(v) => toggle("simulated", v)}>
            Simulated interviewer — plays a scripted synthetic interview (mock mode only, no
            capture).
          </Checkbox>
        ) : null}
        {consented.map((s) => (
          <div key={s}>
            <Checkbox
              checked={chosen.includes(s)}
              onChange={(v) => toggle(s, v)}
              disabled={!native || (s === "system" && !systemDevice)}
            >
              {sourceLabel(s)} (consented)
            </Checkbox>
            {!native ? (
              <p className="ml-7 flex items-start gap-1.5 text-xs text-warn">
                <TriangleAlert aria-hidden className="mt-0.5 size-3 shrink-0" />
                Needs the desktop app — not available in the browser preview.
              </p>
            ) : s === "system" && !systemDevice ? (
              <p className="ml-7 flex items-start gap-1.5 text-xs text-warn">
                <TriangleAlert aria-hidden className="mt-0.5 size-3 shrink-0" />
                Choose which output to capture in Settings → Audio devices first (Linux with
                PulseAudio or PipeWire only).
              </p>
            ) : s === "system" ? (
              <p className="ml-7 text-xs text-muted">
                Captures only the sound playing on the output chosen in Settings, while the session
                runs. Pausing or ending stops it.
              </p>
            ) : (
              <p className="ml-7 text-xs text-muted">
                Uses the microphone chosen in Settings. Pausing or ending releases the device.
              </p>
            )}
          </div>
        ))}
        {consented.length === 0 ? (
          <p className="text-xs text-muted">
            No capture consent recorded — this is a typed/simulated session.
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}

export function SessionPage({ sessionId }: { sessionId: string }) {
  const go = useNav((s) => s.go);
  const qc = useQueryClient();
  const { view, conn, connDetail, open, close, pause, resume, stop } = useSession();
  const collapsed = usePrefs((s) => s.transcriptCollapsed);
  const [answersRedacted, setAnswersRedacted] = useState(() => readPresenterRedaction(sessionId));
  const session = useQuery({
    queryKey: ["session", sessionId],
    queryFn: () => api.getSession(sessionId),
    refetchInterval: answersRedacted ? 5_000 : false,
  });
  const [startOpen, setStartOpen] = useState(false);
  const [confirmEnd, setConfirmEnd] = useState(false);

  useEffect(() => {
    open(sessionId);
    return () => close();
  }, [sessionId, open, close]);

  const end = useMutation({
    mutationFn: async () => {
      stop();
      return api.endSession(sessionId);
    },
    onSuccess: () => {
      savePresenterRedaction(sessionId, false);
      void qc.invalidateQueries({ queryKey: ["sessions"] });
      void qc.invalidateQueries({ queryKey: ["me"] });
      setConfirmEnd(false);
      go({ name: "history" });
    },
  });

  const state = view?.state ?? null;
  const status = state?.status ?? session.data?.status ?? "ready";
  // The realtime state carries the start time. The persisted record also has the final end time.
  const finished = status === "ended" || status === "failed";
  const persistedStatus = session.data?.status;
  const { refetch } = session;
  useEffect(() => {
    if (finished && persistedStatus && persistedStatus !== status) void refetch();
  }, [finished, persistedStatus, status, refetch]);
  const providerMode = state?.provider_mode ?? session.data?.provider_mode ?? "mock";
  const mic = useNativeCapture(sessionId, state, "mic");
  const system = useNativeCapture(sessionId, state, "system");

  // Keyboard: Ctrl+Shift+P pause/resume, Ctrl+Shift+E end.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || !e.shiftKey) return;
      if (e.key.toLowerCase() === "p") {
        e.preventDefault();
        if (status === "running") pause();
        else if (status === "paused") resume();
      } else if (e.key.toLowerCase() === "e") {
        e.preventDefault();
        setConfirmEnd(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [status, pause, resume]);

  const connBanner = useMemo(() => {
    if (conn === "open" || conn === "idle" || conn === "connecting" || conn === "closed")
      return null;
    if (conn === "refused")
      return { tone: "danger" as const, title: "Session unavailable", body: connDetail };
    return {
      tone: "warn" as const,
      title: conn === "offline" ? "Backend offline" : "Reconnecting…",
      body: "Typed text is kept. Missed events are replayed on reconnect; nothing is fabricated for gaps.",
    };
  }, [conn, connDetail]);

  if (session.isLoading) {
    return (
      <div className="p-8">
        <Spinner label="Loading session" />
      </div>
    );
  }
  if (!session.data || (session.isError && !answersRedacted)) {
    return (
      <div className="p-8">
        <Banner
          title="Could not open session"
          action={<Button onClick={() => go({ name: "home" })}>Home</Button>}
        >
          {describeError(session.error)}
        </Banner>
      </div>
    );
  }
  const s = session.data;
  const showPresenter =
    conn !== "refused" &&
    conn !== "closed" &&
    !end.isPending &&
    !end.isSuccess &&
    canPresentSession(s, status, state?.mode);
  const privateApproved =
    showPresenter &&
    !session.isError &&
    conn === "open" &&
    canPresentPrivately(s, status, state?.mode);
  const snapshotBlocked =
    s.mode === "restricted"
      ? "Restricted sessions are preparation-only."
      : s.mode === "authorized_live" && !s.consent?.screen_snapshots
        ? "Screenshots were not included in this session's consent."
        : null;
  const screenshotAllowed =
    showPresenter &&
    !session.isError &&
    conn === "open" &&
    snapshotBlocked === null &&
    (status === "ready" ||
      status === "running" ||
      status === "paused" ||
      status === "reconnecting");

  async function refreshPresenterApproval() {
    const current = await session.refetch({ cancelRefetch: false });
    const realtime = useSession.getState();
    const live = realtime.view?.sessionId === sessionId ? realtime.view.state : null;
    return (
      current.isSuccess &&
      realtime.conn === "open" &&
      !!live &&
      canPresentPrivately(current.data, live.status, live.mode)
    );
  }

  function changeAnswersRedaction(redacted: boolean) {
    savePresenterRedaction(sessionId, redacted);
    setAnswersRedacted(redacted);
  }

  return (
    <div className="session-workspace flex h-full flex-col">
      <header className="session-header bg-surface">
        <div className="session-header__primary">
          <div className="mr-auto min-w-0">
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <p className="text-xs font-medium text-muted">{modeLabel(s.mode)}</p>
              {providerMode === "mock" ? (
                <Badge tone="warn" title="Deterministic offline fixtures — not a real model">
                  MOCK AI
                </Badge>
              ) : null}
            </div>
            <h1 className="break-words text-xl font-semibold leading-tight tracking-tight">
              {s.role}
              {s.company ? <span className="text-muted"> · {s.company}</span> : null}
            </h1>
          </div>
          <div className="session-header__run">
            <SessionTimer
              startedAt={state?.started_at ?? s.started_at}
              endedAt={s.ended_at}
              status={status}
            />
            {status === "ready" ? (
              <Button
                variant="primary"
                size="sm"
                className="meter-flag"
                onClick={() => setStartOpen(true)}
                disabled={conn !== "open"}
              >
                <Play className="h-4 w-4" aria-hidden /> Start
              </Button>
            ) : null}
            {status === "running" ? (
              <Button
                size="sm"
                onClick={pause}
                disabled={conn !== "open"}
                aria-keyshortcuts="Control+Shift+P"
              >
                <Pause className="h-4 w-4" aria-hidden /> Pause
              </Button>
            ) : null}
            {status === "paused" || status === "reconnecting" ? (
              <Button
                size="sm"
                onClick={resume}
                disabled={conn !== "open"}
                aria-keyshortcuts="Control+Shift+P"
              >
                <Play className="h-4 w-4" aria-hidden /> Resume
              </Button>
            ) : null}
            {status === "ended" ? (
              <Button size="sm" onClick={() => go({ name: "history" })}>
                <X className="h-4 w-4" aria-hidden /> Close
              </Button>
            ) : (
              <Button
                variant="danger"
                size="sm"
                onClick={() => setConfirmEnd(true)}
                aria-keyshortcuts="Control+Shift+E"
              >
                <Square className="h-4 w-4" aria-hidden /> End
              </Button>
            )}
          </div>
        </div>
        <div className="session-header__tools">
          <CaptureIndicator
            active={state?.capture_active ?? false}
            sources={state?.active_sources ?? []}
            natives={{ mic, system }}
          />
          <Badge tone={statusTone(status)}>{status}</Badge>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {status !== "ended" ? <ByokControl sessionId={sessionId} /> : null}
            {showPresenter || answersRedacted ? (
              <PresenterControl
                sessionId={sessionId}
                available={showPresenter}
                privateApproved={privateApproved}
                answersRedacted={answersRedacted}
                onAnswersRedacted={changeAnswersRedaction}
                refreshApproval={refreshPresenterApproval}
                screenshotAllowed={screenshotAllowed}
              />
            ) : null}
          </div>
        </div>
      </header>

      {connBanner ? (
        <div className="px-5 pt-3">
          <Banner tone={connBanner.tone} title={connBanner.title}>
            {connBanner.body}
          </Banner>
        </div>
      ) : null}

      {(
        [
          ["mic", mic],
          ["system", system],
        ] as const
      ).map(([src, cap]) =>
        cap.phase === "failed" && cap.error ? (
          <div key={src} className="px-5 pt-3">
            <Banner
              tone="danger"
              title={`${sourceLabel(src)} is not capturing`}
              action={
                <Button size="sm" onClick={cap.retry} disabled={status !== "running"}>
                  Retry {sourceLabel(src).toLowerCase()}
                </Button>
              }
            >
              {cap.error} The device has been released. Typed questions still work.
            </Banner>
          </div>
        ) : null,
      )}

      <div className="session-workspace__body flex min-h-0 flex-1">
        {!collapsed ? (
          <section
            aria-label="Transcript"
            className="session-transcript flex min-h-0 min-w-0 flex-col border-r border-line"
          >
            <TranscriptPanel />
          </section>
        ) : null}
        <section aria-label="Coaching" className="flex min-h-0 min-w-0 flex-1 flex-col">
          <CoachingPanel sessionId={sessionId} answersRedacted={answersRedacted} />
        </section>
      </div>

      <Composer
        sessionId={sessionId}
        disabled={conn !== "open" || status === "ended"}
        providerMode={providerMode}
        snapshotBlocked={snapshotBlocked}
        presenterScreenshotAllowed={screenshotAllowed}
      />

      <footer className="flex flex-wrap items-center gap-4 border-t border-line bg-surface px-5 py-1.5 text-xs text-muted">
        <span className="inline-flex items-center gap-1.5">
          {conn === "open" ? (
            <Wifi aria-hidden className="size-3.5 text-accent" />
          ) : (
            <WifiOff aria-hidden className="size-3.5 text-warn" />
          )}
          Connection: <span className={conn === "open" ? "text-accent" : "text-warn"}>{conn}</span>
        </span>
        <span>
          STT {state?.provider_health.stt ?? "–"} · LLM {state?.provider_health.llm ?? "–"}
        </span>
        <span>{state?.persistence ? "Saving content (opt-in)" : "Not saved — memory only"}</span>
        {(
          [
            ["Mic", mic],
            ["System", system],
          ] as const
        ).map(([label, cap]) =>
          cap.status && cap.phase !== "off" ? (
            <span key={label}>
              {label} {cap.status.frames_sent} frames sent
              {cap.status.frames_dropped > 0 ? ` · ${cap.status.frames_dropped} dropped` : ""}
            </span>
          ) : null,
        )}
        {view?.usage ? (
          <span>
            Audio {view.usage.sttSeconds.toFixed(1)} s · tokens{" "}
            {view.usage.inputTokens + view.usage.outputTokens}
            {providerMode === "mock" ? " (estimated, mock)" : ""}
          </span>
        ) : null}
        <span className="ml-auto">Ctrl+Shift+P pause · Ctrl+Shift+E end · Esc stop answer</span>
      </footer>

      <StartDialog
        open={startOpen}
        onOpenChange={setStartOpen}
        session={s}
        providerMode={providerMode}
      />
      <Dialog
        open={confirmEnd}
        onOpenChange={setConfirmEnd}
        title="End this session?"
        description={
          s.save_content
            ? "Capture stops. Transcript and answers are saved because you opted in."
            : "Capture stops. Unsaved content stays in memory for 15 minutes for export, then it is discarded."
        }
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmEnd(false)}>
              Keep going
            </Button>
            <Button variant="danger" onClick={() => end.mutate()} disabled={end.isPending}>
              End session
            </Button>
          </>
        }
      >
        {end.isError ? (
          <Banner title="Could not end session">{describeError(end.error)}</Banner>
        ) : null}
      </Dialog>
    </div>
  );
}
