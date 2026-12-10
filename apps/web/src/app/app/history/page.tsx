"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { PageTitle, StateBox } from "@/components/AppShell";
import { ConfirmButton } from "@/components/ConfirmButton";
import { api, describeError, saveBlob } from "@/lib/api";
import { formatDate, MODE_LABEL, plural } from "@/lib/format";

export default function HistoryPage() {
  const qc = useQueryClient();
  const sessions = useQuery({ queryKey: ["sessions"], queryFn: api.sessions });
  const [notice, setNotice] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: api.deleteSession,
    onSuccess: () => {
      setNotice("Session deleted.");
      void qc.invalidateQueries({ queryKey: ["sessions"] });
    },
    onError: (e) => setNotice(describeError(e)),
  });
  const exportMd = useMutation({
    mutationFn: async (id: string) => {
      saveBlob(await api.exportSession(id), `jugaad-session-${id.slice(0, 8)}.md`);
    },
    onError: (e) => setNotice(describeError(e)),
  });

  return (
    <>
      <PageTitle title="History" />
      {notice ? (
        <p role="status" className="mb-4 text-sm text-muted">
          {notice}
        </p>
      ) : null}
      {sessions.isLoading ? (
        <StateBox>Loading sessions…</StateBox>
      ) : sessions.isError ? (
        <StateBox tone="danger">{describeError(sessions.error)}</StateBox>
      ) : !sessions.data?.items.length ? (
        <StateBox>No sessions yet.</StateBox>
      ) : (
        <ul className="divide-y divide-line rounded-2xl border border-line bg-surface">
          {sessions.data.items.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center gap-3 px-5 py-4">
              <div className="mr-auto min-w-0">
                <p className="truncate font-medium">
                  {s.role}
                  {s.company ? <span className="text-muted"> · {s.company}</span> : null}
                </p>
                <p className="text-xs text-muted">
                  {MODE_LABEL[s.mode] ?? s.mode} · {formatDate(s.created_at)} ·{" "}
                  {plural(s.question_count, "question")} ·{" "}
                  {s.save_content ? "content saved (opt-in)" : "content not saved"}
                </p>
              </div>
              <span className="rounded border border-line px-2 py-0.5 text-xs text-muted">
                {s.status}
              </span>
              <button
                type="button"
                onClick={() => exportMd.mutate(s.id)}
                disabled={exportMd.isPending}
                className="rounded-lg border border-line px-3 py-1.5 text-sm hover:bg-raised disabled:opacity-50"
              >
                Export
              </button>
              <ConfirmButton
                onConfirm={() => remove.mutate(s.id)}
                confirmLabel="Confirm delete"
                disabled={remove.isPending}
              >
                Delete
              </ConfirmButton>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-4 text-xs text-muted">
        Export works while content is still available: saved sessions, or unsaved ones within 15
        minutes of ending.
      </p>
    </>
  );
}
