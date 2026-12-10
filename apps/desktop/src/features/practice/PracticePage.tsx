import {
  PRACTICE_KINDS,
  type InterviewerStyle,
  type PracticeConfig,
  PracticeDifficulty,
  PracticeTrack,
  type QuestionKind,
} from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useId, useMemo, useState } from "react";

import { Button } from "../../components/ui/button";
import { Checkbox, Field, Select, Switch } from "../../components/ui/form";
import { Banner, Card, PageHeader } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import { useNav } from "../../store/nav";
import { KIND_LABELS, TRACKS, trackLabel } from "./labels";

const STYLES: { value: InterviewerStyle; label: string; help: string }[] = [
  { value: "supportive", label: "Supportive", help: "Friendly phrasing, at most one follow-up." },
  { value: "neutral", label: "Neutral", help: "Plain phrasing, at most one follow-up." },
  {
    value: "challenging",
    label: "Challenging",
    help: "Presses on gaps with up to two follow-ups.",
  },
];

const COACHING_PRESETS = [
  { role: "Backend engineer", focus: "APIs, databases, caching, idempotency" },
  { role: "Software engineer (new grad)", focus: "Coding fundamentals and behavioral basics" },
];

function MockInterviewSetup() {
  const go = useNav((s) => s.go);
  const qc = useQueryClient();
  const id = useId();
  const [track, setTrack] = useState<PracticeTrack>("backend");
  const [difficulty, setDifficulty] = useState<PracticeDifficulty>("mixed");
  const [count, setCount] = useState(3);
  const [kinds, setKinds] = useState<QuestionKind[]>([...PRACTICE_KINDS]);
  const [style, setStyle] = useState<InterviewerStyle>("neutral");
  const [hints, setHints] = useState(true);
  const [followUps, setFollowUps] = useState(true);
  const [timeLimits, setTimeLimits] = useState(true);
  const [save, setSave] = useState(false);
  // One idempotency key per attempt: a retry after a network error reuses the session.
  const [attemptKey, setAttemptKey] = useState(() => crypto.randomUUID());

  const config: PracticeConfig = {
    track,
    difficulty,
    question_count: count,
    kinds,
    interviewer_style: style,
    hints_enabled: hints,
    follow_ups: followUps,
    time_limits: timeLimits,
  };
  const start = useMutation({
    mutationFn: async () => {
      const session = await api.createSession(
        {
          mode: "practice",
          flow: "mock_interview",
          role: trackLabel(track),
          save_content: save,
          auto_suggest: false,
        },
        `${attemptKey}:${save ? "s" : "n"}:${track}`,
      );
      await api.startInterview(session.id, config);
      return session;
    },
    onSuccess: (s) => {
      setAttemptKey(crypto.randomUUID());
      void qc.invalidateQueries({ queryKey: ["sessions"] });
      go({ name: "mock", sessionId: s.id });
    },
  });
  const toggleKind = (k: QuestionKind, on: boolean) =>
    setKinds((cur) =>
      on ? PRACTICE_KINDS.filter((x) => x === k || cur.includes(x)) : cur.filter((x) => x !== k),
    );

  return (
    <Card className="p-6">
      <h2 className="text-lg font-semibold">Mock interview</h2>
      <p className="mt-1 text-sm text-muted">
        A simulated interviewer asks questions from Jugaad&apos;s original practice bank. You answer
        in your own words; nothing is suggested to you. Afterwards a rule-based review shows which
        rubric points your answers covered, quoting what you wrote.
      </p>
      <form
        className="mt-5 grid gap-5 md:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (kinds.length > 0 && !start.isPending) start.mutate();
        }}
      >
        <Field label="Role track" htmlFor={`${id}-track`}>
          <Select
            id={`${id}-track`}
            value={track}
            onChange={(e) => setTrack(PracticeTrack.parse(e.target.value))}
          >
            {TRACKS.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Difficulty" htmlFor={`${id}-difficulty`}>
          <Select
            id={`${id}-difficulty`}
            value={difficulty}
            onChange={(e) => setDifficulty(PracticeDifficulty.parse(e.target.value))}
          >
            <option value="mixed">Mixed</option>
            <option value="easy">Easy</option>
            <option value="medium">Medium</option>
            <option value="hard">Hard</option>
          </Select>
        </Field>
        <Field
          label="Number of questions"
          htmlFor={`${id}-count`}
          hint="If the bank has fewer matching questions, the interview says so."
        >
          <Select
            id={`${id}-count`}
            value={String(count)}
            onChange={(e) => setCount(Number(e.target.value))}
          >
            {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </Select>
        </Field>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 text-sm font-medium">Question types</legend>
          {PRACTICE_KINDS.map((k) => (
            <Checkbox key={k} checked={kinds.includes(k)} onChange={(v) => toggleKind(k, v)}>
              {KIND_LABELS[k]}
            </Checkbox>
          ))}
          {kinds.length === 0 ? (
            <p role="alert" className="text-xs text-danger">
              Choose at least one question type.
            </p>
          ) : null}
        </fieldset>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 text-sm font-medium">Interviewer style</legend>
          {STYLES.map((s) => (
            <div key={s.value} className="flex items-start gap-3">
              <input
                type="radio"
                id={`${id}-style-${s.value}`}
                name={`${id}-style`}
                value={s.value}
                checked={style === s.value}
                onChange={() => setStyle(s.value)}
                className="mt-0.5 h-4 w-4 accent-[var(--j-accent)]"
              />
              <label htmlFor={`${id}-style-${s.value}`} className="text-sm leading-snug">
                {s.label} <span className="text-muted">— {s.help}</span>
              </label>
            </div>
          ))}
        </fieldset>
        <div className="flex flex-col gap-4">
          <Switch
            checked={hints}
            onCheckedChange={setHints}
            label="Hints"
            description="A hint ladder per question, ending with the rubric checklist."
          />
          <Switch
            checked={followUps}
            onCheckedChange={setFollowUps}
            label="Follow-up questions"
            description="Asked about rubric points your answer did not mention."
          />
          <Switch
            checked={timeLimits}
            onCheckedChange={setTimeLimits}
            label="Time guides"
            description="Shows a suggested time per question. Nothing is cut off."
          />
          <Switch
            checked={save}
            onCheckedChange={setSave}
            label="Save this interview"
            description="Off: answers stay in server memory for up to two hours, then are dropped. On: kept for 30 days so you can export the report later."
          />
        </div>
        <div className="md:col-span-2 flex flex-wrap items-center gap-3">
          <Button
            type="submit"
            variant="primary"
            className="meter-flag"
            disabled={kinds.length === 0 || start.isPending}
          >
            <Play className="h-4 w-4" aria-hidden />
            {start.isPending ? "Starting…" : "Start mock interview"}
          </Button>
          {start.isError ? (
            <div className="w-full">
              <Banner title="Could not start the interview">{describeError(start.error)}</Banner>
            </div>
          ) : null}
        </div>
      </form>
    </Card>
  );
}

function CoachingPractice() {
  const go = useNav((s) => s.go);
  const qc = useQueryClient();
  const docs = useQuery({ queryKey: ["documents"], queryFn: api.listDocuments, retry: false });
  const keys = useMemo(() => COACHING_PRESETS.map(() => crypto.randomUUID()), []);
  const start = useMutation({
    mutationFn: (i: number) =>
      api.createSession(
        {
          mode: "practice",
          role: COACHING_PRESETS[i]?.role ?? "Software engineer",
          auto_suggest: true,
          document_ids: (docs.data?.items ?? [])
            .filter((d) => d.parse_status === "ready")
            .map((d) => d.id),
        },
        keys[i] ?? crypto.randomUUID(),
      ),
    onSuccess: (s) => {
      void qc.invalidateQueries({ queryKey: ["sessions"] });
      go({ name: "session", sessionId: s.id });
    },
  });
  return (
    <section aria-labelledby="coaching-practice" className="mt-8">
      <h2 id="coaching-practice" className="text-lg font-semibold">
        Coaching practice
      </h2>
      <p className="mt-1 text-sm text-muted">
        Type questions (or play the scripted interviewer in mock mode) and read suggested answers.
        For microphone practice or custom settings, use New session.
      </p>
      {start.isError ? (
        <div className="mt-3">
          <Banner title="Could not start">{describeError(start.error)}</Banner>
        </div>
      ) : null}
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        {COACHING_PRESETS.map((p, i) => (
          <Card key={p.role} className="flex items-center justify-between gap-4 p-5">
            <div>
              <h3 className="font-semibold">{p.role}</h3>
              <p className="text-sm text-muted">{p.focus}</p>
            </div>
            <Button onClick={() => start.mutate(i)} disabled={start.isPending}>
              <Play className="h-4 w-4" aria-hidden /> Start coaching
            </Button>
          </Card>
        ))}
      </div>
    </section>
  );
}

export function PracticePage() {
  return (
    <div>
      <PageHeader
        title="Practice"
        description="Run a mock interview with a simulated interviewer, or practise with suggested answers."
      />
      <MockInterviewSetup />
      <CoachingPractice />
    </div>
  );
}
