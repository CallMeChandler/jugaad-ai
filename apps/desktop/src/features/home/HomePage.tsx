import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, Circle, FileText, GraduationCap, Radio } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "../../components/ui/button";
import { Badge, Card, EmptyState, PageHeader, Spinner } from "../../components/ui/misc";
import { api } from "../../lib/api";
import { isTauri } from "../../lib/native";
import { formatDate } from "../../lib/utils";
import { useNav } from "../../store/nav";
import { modeLabel, statusTone } from "../session/labels";

function ActionCard({
  icon,
  title,
  body,
  cta,
  onClick,
}: {
  icon: ReactNode;
  title: string;
  body: string;
  cta: string;
  onClick: () => void;
}) {
  return (
    <Card className="flex flex-col gap-3 p-5">
      <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-accent/15 text-accent">
        {icon}
      </div>
      <div>
        <h2 className="font-semibold">{title}</h2>
        <p className="mt-1 text-sm text-muted">{body}</p>
      </div>
      <Button variant="secondary" className="mt-auto self-start" onClick={onClick}>
        {cta} <ArrowRight className="h-4 w-4" aria-hidden />
      </Button>
    </Card>
  );
}

function Check({ done, children }: { done: boolean; children: ReactNode }) {
  return (
    <li className="flex items-center gap-2 text-sm">
      {done ? (
        <CheckCircle2 className="h-4 w-4 text-accent" aria-label="Done" />
      ) : (
        <Circle className="h-4 w-4 text-muted" aria-label="Not done" />
      )}
      <span className={done ? "text-muted line-through" : ""}>{children}</span>
    </li>
  );
}

export function HomePage() {
  const go = useNav((s) => s.go);
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, retry: false });
  const sessions = useQuery({
    queryKey: ["sessions"],
    queryFn: () => api.listSessions(),
    retry: false,
  });
  const docs = useQuery({ queryKey: ["documents"], queryFn: api.listDocuments, retry: false });

  const items = sessions.data?.items ?? [];
  const hasResume = (docs.data?.items ?? []).some(
    (d) => d.doc_type === "resume" && d.parse_status === "ready",
  );
  const completedPractice = items.some(
    (s) => s.mode === "practice" && s.status === "ended" && s.question_count > 0,
  );

  return (
    <div>
      <PageHeader
        title="Welcome back"
        description="Practice with an AI interviewer, or get coaching in interviews that explicitly allow AI assistance."
      />
      <div className="grid gap-4 md:grid-cols-3">
        <ActionCard
          icon={<GraduationCap className="h-5 w-5" />}
          title="Start a mock interview"
          body="A simulated interviewer asks questions from the practice bank, with optional hints, follow-ups and a rule-based review of your own answers."
          cta="Practice"
          onClick={() => go({ name: "practice" })}
        />
        <ActionCard
          icon={<Radio className="h-5 w-5" />}
          title="Authorized live session"
          body="Only when the interviewer permits AI and everyone consents to capture."
          cta="Set up"
          onClick={() => go({ name: "new-session", mode: "authorized_live" })}
        />
        <ActionCard
          icon={<FileText className="h-5 w-5" />}
          title="Add your resume"
          body="Answers cite your own documents and flag missing evidence — never invented facts."
          cta="Knowledge"
          onClick={() => go({ name: "knowledge" })}
        />
      </div>

      <div className="mt-8 grid gap-4 md:grid-cols-3">
        <Card className="p-5 md:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="font-semibold">Recent sessions</h2>
            <Button size="sm" variant="ghost" onClick={() => go({ name: "history" })}>
              View all
            </Button>
          </div>
          {sessions.isLoading ? (
            <Spinner />
          ) : sessions.isError ? (
            <p className="text-sm text-muted">
              Sessions are unavailable while the backend is offline.
            </p>
          ) : items.length === 0 ? (
            <EmptyState
              title="No sessions yet"
              body="Start a practice session to see it here. Content is not saved unless you turn on saving."
            />
          ) : (
            <ul className="divide-y divide-line">
              {items.slice(0, 5).map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">
                      {s.role}
                      {s.company ? ` · ${s.company}` : ""}
                    </p>
                    <p className="text-xs text-muted">
                      {modeLabel(s.mode)} · {formatDate(s.created_at)} · {s.question_count}{" "}
                      {s.question_count === 1 ? "question" : "questions"}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge tone={statusTone(s.status)}>{s.status}</Badge>
                    {s.status !== "ended" && s.status !== "failed" && s.mode !== "restricted" ? (
                      <Button size="sm" onClick={() => go({ name: "session", sessionId: s.id })}>
                        Open
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card className="p-5">
          <h2 className="mb-3 font-semibold">Getting started</h2>
          <ul className="space-y-2">
            <Check done={health.isSuccess}>Backend reachable</Check>
            <Check done={hasResume}>Resume added</Check>
            <Check done={completedPractice}>First practice session completed</Check>
          </ul>
          <div className="mt-5 border-t border-line pt-4 text-xs text-muted">
            <p className="font-medium text-fg">Microphone</p>
            {isTauri() ? (
              <p className="mt-1">Test your microphone in Settings → Audio devices.</p>
            ) : (
              <p className="mt-1">
                Native capture needs the desktop app. In this browser preview, use typed questions
                and the simulated interviewer.
              </p>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
