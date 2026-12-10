"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { PageTitle, StateBox } from "@/components/AppShell";
import { api, describeError } from "@/lib/api";
import { formatDate, MODE_LABEL, plural } from "@/lib/format";

export default function Dashboard() {
  const usage = useQuery({ queryKey: ["usage"], queryFn: api.usage });
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: api.sessions });
  const q = usage.data?.quota;
  const pct = q
    ? Math.min(100, (q.practice_seconds_used / Math.max(1, q.practice_seconds_limit)) * 100)
    : 0;

  return (
    <>
      <PageTitle title="Dashboard" />
      <div className="grid gap-4 lg:grid-cols-3">
        <section
          aria-labelledby="usage-h"
          className="rounded-2xl border border-line bg-surface p-6"
        >
          <h2 id="usage-h" className="font-semibold">
            Usage this period
          </h2>
          {usage.isLoading ? (
            <p className="mt-3 text-sm text-muted">Loading…</p>
          ) : usage.isError ? (
            <p className="mt-3 text-sm text-danger">{describeError(usage.error)}</p>
          ) : q ? (
            <>
              <p className="mt-3 text-3xl font-semibold tabular-nums">
                {Math.floor(q.remaining_seconds / 60)}
                <span className="text-base font-normal text-muted"> min left</span>
              </p>
              <div
                className="mt-3 h-2 overflow-hidden rounded bg-raised"
                role="meter"
                aria-label="AI minutes used"
                aria-valuemin={0}
                aria-valuemax={q.practice_seconds_limit}
                aria-valuenow={q.practice_seconds_used}
              >
                <div className="h-full bg-accent" style={{ width: `${pct}%` }} />
              </div>
              <p className="mt-2 text-xs text-muted">
                Plan {q.plan} · period {q.period} · {q.llm_tokens_used.toLocaleString("en-US")}{" "}
                tokens used
              </p>
            </>
          ) : null}
        </section>

        <section
          aria-labelledby="recent-h"
          className="rounded-2xl border border-line bg-surface p-6 lg:col-span-2"
        >
          <div className="flex items-center">
            <h2 id="recent-h" className="mr-auto font-semibold">
              Recent sessions
            </h2>
            <Link href="/app/history" className="text-sm text-muted hover:text-fg">
              View all
            </Link>
          </div>
          {sessions.isLoading ? (
            <p className="mt-3 text-sm text-muted">Loading…</p>
          ) : sessions.isError ? (
            <p className="mt-3 text-sm text-danger">{describeError(sessions.error)}</p>
          ) : sessions.data && sessions.data.items.length > 0 ? (
            <ul className="mt-3 divide-y divide-line">
              {sessions.data.items.slice(0, 5).map((s) => (
                <li key={s.id} className="py-3">
                  <p className="font-medium">{s.role}</p>
                  <p className="text-xs text-muted">
                    {MODE_LABEL[s.mode] ?? s.mode} · {formatDate(s.created_at)} ·{" "}
                    {plural(s.question_count, "question")} · {s.status}
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <StateBox>No sessions yet. Sessions are started from the desktop app.</StateBox>
          )}
        </section>
      </div>
      <p className="mt-6 text-sm text-muted">
        Live capture is desktop-only. The web dashboard never asks for microphone or screen access.
      </p>
    </>
  );
}
