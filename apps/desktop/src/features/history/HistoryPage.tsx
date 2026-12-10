import type { SessionOut } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Trash2 } from "lucide-react";
import { useId, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Input, Select } from "../../components/ui/form";
import { Badge, Banner, Card, EmptyState, PageHeader, Spinner } from "../../components/ui/misc";
import { api, describeError, saveBlob } from "../../lib/api";
import { formatDate } from "../../lib/utils";
import { useNav } from "../../store/nav";
import { modeLabel, statusTone } from "../session/labels";

async function download(session: SessionOut, format: "md" | "json") {
  const mock = session.flow === "mock_interview";
  const blob = mock
    ? await api.exportPractice(session.id, format)
    : await api.exportSession(session.id, format);
  saveBlob(blob, `jugaad-${mock ? "practice" : "session"}-${session.id.slice(0, 8)}.${format}`);
}

export function HistoryPage() {
  const qc = useQueryClient();
  const go = useNav((s) => s.go);
  const id = useId();
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("all");
  const [deleting, setDeleting] = useState<SessionOut | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: () => api.listSessions() });
  const remove = useMutation({
    mutationFn: (sid: string) => api.deleteSession(sid),
    onSuccess: () => {
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["sessions"] });
    },
  });

  const q = query.trim().toLowerCase();
  const items = (sessions.data?.items ?? []).filter(
    (s) =>
      (mode === "all" ||
        s.mode === mode ||
        (mode === "mock_interview" && s.flow === "mock_interview")) &&
      (!q || s.role.toLowerCase().includes(q) || (s.company ?? "").toLowerCase().includes(q)),
  );

  return (
    <div>
      <PageHeader
        title="History"
        description="Sessions are listed with metadata. Transcripts are kept only for sessions where you turned saving on."
      />
      <div className="mb-4 flex flex-wrap gap-3">
        <label htmlFor={`${id}-q`} className="sr-only">
          Search sessions
        </label>
        <Input
          id={`${id}-q`}
          placeholder="Search role or company"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="max-w-xs"
        />
        <label htmlFor={`${id}-mode`} className="sr-only">
          Filter by mode
        </label>
        <Select
          id={`${id}-mode`}
          value={mode}
          onChange={(e) => setMode(e.target.value)}
          className="w-48"
        >
          <option value="all">All modes</option>
          <option value="mock_interview">Mock interviews</option>
          <option value="practice">Practice</option>
          <option value="authorized_live">Authorized live</option>
          <option value="restricted">Preparation only</option>
        </Select>
      </div>
      {exportError ? (
        <div className="mb-4">
          <Banner
            title="Export unavailable"
            action={
              <Button size="sm" onClick={() => setExportError(null)}>
                Dismiss
              </Button>
            }
          >
            {exportError}
          </Banner>
        </div>
      ) : null}
      {sessions.isLoading ? (
        <Spinner label="Loading sessions" />
      ) : sessions.isError ? (
        <Banner title="History unavailable">{describeError(sessions.error)}</Banner>
      ) : items.length === 0 ? (
        <EmptyState
          title="Nothing here"
          body={
            q || mode !== "all"
              ? "No sessions match the filter."
              : "Your sessions will appear here."
          }
        />
      ) : (
        <Card>
          <ul className="divide-y divide-line">
            {items.map((s) => (
              <li key={s.id} className="flex flex-wrap items-center gap-3 p-4">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">
                    {s.role}
                    {s.company ? <span className="text-muted"> · {s.company}</span> : null}
                  </p>
                  <p className="text-xs text-muted">
                    {s.flow === "mock_interview" ? "Mock interview" : modeLabel(s.mode)} ·{" "}
                    {formatDate(s.created_at)} · {s.question_count}{" "}
                    {s.question_count === 1 ? "question" : "questions"} ·{" "}
                    {s.save_content ? `saved ${s.retention_days} days` : "not saved"}
                  </p>
                </div>
                <Badge tone={statusTone(s.status)}>{s.status}</Badge>
                {s.flow === "mock_interview" ? (
                  <Button size="sm" onClick={() => go({ name: "mock", sessionId: s.id })}>
                    {s.status === "ended" ? "Review" : "Open"}
                  </Button>
                ) : s.status !== "ended" && s.status !== "failed" && s.mode !== "restricted" ? (
                  <Button size="sm" onClick={() => go({ name: "session", sessionId: s.id })}>
                    Open
                  </Button>
                ) : null}
                {s.mode !== "restricted" ? (
                  <>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        download(s, "md").catch((e: unknown) => setExportError(describeError(e)))
                      }
                    >
                      <Download className="h-4 w-4" aria-hidden /> MD
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        download(s, "json").catch((e: unknown) => setExportError(describeError(e)))
                      }
                    >
                      <Download className="h-4 w-4" aria-hidden /> JSON
                    </Button>
                  </>
                ) : null}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setDeleting(s)}
                  aria-label={`Delete session ${s.role}`}
                >
                  <Trash2 className="h-4 w-4" aria-hidden />
                </Button>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Dialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete session?"
        description="The session record and any saved transcript, answers, mock interview and review will be permanently deleted."
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleting(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => deleting && remove.mutate(deleting.id)}
            >
              Delete permanently
            </Button>
          </>
        }
      >
        {remove.isError ? (
          <Banner title="Delete failed">{describeError(remove.error)}</Banner>
        ) : null}
      </Dialog>
    </div>
  );
}
