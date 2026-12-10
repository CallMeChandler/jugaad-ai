/**
 * User-initiated code runs (M9). Code from an answer is never executed
 * automatically: the user opens this dialog from a code block, can edit the code
 * and inputs, and presses Run. The server sends it to the isolated runner (no
 * network, strict limits) only when the runner's isolation self-test passed.
 * Nothing is typed into or submitted to any other application.
 */
import type { RunOut } from "@jugaad/contracts";
import { useMutation, useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Select, Textarea } from "../../components/ui/form";
import { Badge, Banner } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";

export type RunLanguage = "python" | "cpp" | "java" | "javascript";

const ALIASES: Record<string, RunLanguage> = {
  python: "python",
  py: "python",
  python3: "python",
  cpp: "cpp",
  "c++": "cpp",
  cc: "cpp",
  java: "java",
  javascript: "javascript",
  js: "javascript",
  node: "javascript",
};

/** Map a fenced-code language tag to a runnable language, or null. */
export function runnableLanguage(tag: string): RunLanguage | null {
  return ALIASES[tag.toLowerCase()] ?? null;
}

const LABEL: Record<RunLanguage, string> = {
  python: "Python",
  cpp: "C++",
  java: "Java",
  javascript: "JavaScript",
};

interface RunCodeApi {
  open: (language: RunLanguage, code: string) => void;
}

const RunCodeContext = createContext<RunCodeApi | null>(null);

/** Null outside a session: code blocks then show no Run button. */
export function useRunCode(): RunCodeApi | null {
  return useContext(RunCodeContext);
}

export function RunCodeProvider({
  sessionId,
  children,
}: {
  sessionId: string;
  children: ReactNode;
}) {
  const [draft, setDraft] = useState<{ language: RunLanguage; code: string; n: number } | null>(
    null,
  );
  const open = useCallback(
    (language: RunLanguage, code: string) =>
      setDraft((d) => ({ language, code, n: (d?.n ?? 0) + 1 })),
    [],
  );
  const value = useMemo(() => ({ open }), [open]);
  return (
    <RunCodeContext.Provider value={value}>
      {children}
      {draft ? (
        <RunCodeDialog
          key={draft.n}
          sessionId={sessionId}
          initialLanguage={draft.language}
          initialCode={draft.code}
          onClose={() => setDraft(null)}
        />
      ) : null}
    </RunCodeContext.Provider>
  );
}

const DONE = new Set(["passed", "failed", "completed", "compile_error", "error"]);

function RunCodeDialog({
  sessionId,
  initialLanguage,
  initialCode,
  onClose,
}: {
  sessionId: string;
  initialLanguage: RunLanguage;
  initialCode: string;
  onClose: () => void;
}) {
  const id = useId();
  const [language, setLanguage] = useState<RunLanguage>(initialLanguage);
  const [code, setCode] = useState(initialCode);
  const [stdin, setStdin] = useState("");
  const [expected, setExpected] = useState("");
  const [run, setRun] = useState<RunOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const caps = useQuery({ queryKey: ["run-caps"], queryFn: api.runCapabilities, retry: false });

  const start = useMutation({
    mutationFn: () =>
      api.createRun(
        {
          language,
          code,
          session_id: sessionId,
          tests: [{ stdin, expected_stdout: expected.trim() ? expected : null }],
        },
        crypto.randomUUID(),
      ),
    onSuccess: (r) => {
      setError(null);
      setRun(r);
    },
    onError: (e) => setError(describeError(e)),
  });

  // Poll until the run finishes (bounded: the server's own limits end every run).
  const runId = run?.id;
  const finished = run ? DONE.has(run.status) : true;
  useEffect(() => {
    if (!runId || finished) return;
    let alive = true;
    const t = setInterval(() => {
      api.getRun(runId).then(
        (r) => alive && setRun(r),
        (e: unknown) => alive && setError(describeError(e)),
      );
    }, 500);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [runId, finished]);

  const available = caps.data?.enabled === true && caps.data.languages.includes(language);
  const busy = start.isPending || (run !== null && !finished);
  return (
    <Dialog
      open
      onOpenChange={(o) => (!o ? onClose() : undefined)}
      title="Run code in the sandbox"
      description="Review or edit the code first. It runs only when you press Run, in an isolated sandbox with no network access."
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          <Button
            variant="primary"
            disabled={!available || busy || !code.trim()}
            onClick={() => start.mutate()}
          >
            {busy ? "Running…" : "Run"}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        {caps.isPending ? <p className="text-muted">Checking the code runner…</p> : null}
        {caps.isError ? (
          <Banner tone="danger" title="Cannot reach the code runner">
            {describeError(caps.error)}
          </Banner>
        ) : null}
        {caps.data && !caps.data.enabled ? (
          <Banner tone="warn" title="Code runs are unavailable">
            {caps.data.reason ?? "Code execution is disabled on this server."}
          </Banner>
        ) : null}
        {caps.data?.enabled && !caps.data.languages.includes(language) ? (
          <Banner tone="warn" title={`${LABEL[language]} is not available on this runner`} />
        ) : null}
        <Field label="Language" htmlFor={`${id}-lang`}>
          <Select
            id={`${id}-lang`}
            value={language}
            onChange={(e) => setLanguage(e.target.value as RunLanguage)}
          >
            {(Object.keys(LABEL) as RunLanguage[]).map((l) => (
              <option key={l} value={l}>
                {LABEL[l]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Code" htmlFor={`${id}-code`}>
          <Textarea
            id={`${id}-code`}
            className="min-h-48 font-mono text-xs"
            spellCheck={false}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Input (stdin)" htmlFor={`${id}-in`} hint="Optional.">
            <Textarea
              id={`${id}-in`}
              className="font-mono text-xs"
              value={stdin}
              onChange={(e) => setStdin(e.target.value)}
            />
          </Field>
          <Field
            label="Expected output"
            htmlFor={`${id}-exp`}
            hint="Optional. Trailing spaces and trailing blank lines are ignored."
          >
            <Textarea
              id={`${id}-exp`}
              className="font-mono text-xs"
              value={expected}
              onChange={(e) => setExpected(e.target.value)}
            />
          </Field>
        </div>
        {error ? (
          <p role="alert" className="text-danger">
            {error}
          </p>
        ) : null}
        {run ? <RunResult run={run} /> : null}
      </div>
    </Dialog>
  );
}

function RunResult({ run }: { run: RunOut }) {
  const tone =
    run.status === "passed" || run.status === "completed"
      ? "accent"
      : run.status === "queued" || run.status === "running"
        ? "neutral"
        : "danger";
  return (
    <div role="status" className="space-y-2 rounded-lg border border-line p-3">
      <p className="flex items-center gap-2">
        Result: <Badge tone={tone}>{run.status.replace("_", " ")}</Badge>
        {run.runner_ms ? <span className="text-muted">{run.runner_ms} ms</span> : null}
      </p>
      {run.message ? <p className="text-muted">{run.message}</p> : null}
      {run.compile && run.compile.stderr ? (
        <pre className="max-h-40 overflow-auto rounded bg-bg p-2 font-mono text-xs">
          {run.compile.stderr}
        </pre>
      ) : null}
      {run.tests.map((t) => (
        <div key={t.name} className="space-y-1">
          <p className="text-xs text-muted">
            {t.name}: {t.status.replace("_", " ")}
            {t.exit_code !== null ? ` · exit ${t.exit_code}` : ""} · {t.wall_ms} ms
            {t.truncated ? " · output truncated" : ""}
          </p>
          {t.stdout ? (
            <pre
              aria-label="Standard output"
              className="max-h-40 overflow-auto rounded bg-bg p-2 font-mono text-xs"
            >
              {t.stdout}
            </pre>
          ) : null}
          {t.stderr ? (
            <pre
              aria-label="Standard error"
              className="max-h-40 overflow-auto rounded bg-bg p-2 font-mono text-xs text-danger"
            >
              {t.stderr}
            </pre>
          ) : null}
        </div>
      ))}
    </div>
  );
}
