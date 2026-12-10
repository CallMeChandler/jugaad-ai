"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useId, useRef, useState } from "react";

import { PageTitle, StateBox } from "@/components/AppShell";
import { ConfirmButton } from "@/components/ConfirmButton";
import { api, describeError } from "@/lib/api";
import { formatDate } from "@/lib/format";

const TYPES = [
  ["resume", "Resume"],
  ["job_description", "Job description"],
  ["notes", "Notes"],
  ["other", "Other"],
] as const;
type DocType = (typeof TYPES)[number][0];

export default function KnowledgePage() {
  const id = useId();
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [docType, setDocType] = useState<DocType>("resume");
  const [notice, setNotice] = useState<string | null>(null);
  const docs = useQuery({ queryKey: ["documents"], queryFn: api.documents });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["documents"] });
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadDocument(f, docType),
    onSuccess: () => {
      setNotice("Uploaded. Parsing runs in an isolated process.");
      if (file.current) file.current.value = "";
      refresh();
    },
    onError: (e) => setNotice(describeError(e)),
  });
  const remove = useMutation({
    mutationFn: api.deleteDocument,
    onSuccess: () => {
      setNotice("Document and its search index deleted.");
      refresh();
    },
    onError: (e) => setNotice(describeError(e)),
  });

  return (
    <>
      <PageTitle title="Knowledge" />
      <form
        className="mb-6 flex flex-wrap items-end gap-3 rounded-2xl border border-line bg-surface p-5"
        onSubmit={(e) => {
          e.preventDefault();
          const f = file.current?.files?.[0];
          if (f) upload.mutate(f);
        }}
      >
        <div className="flex flex-col gap-1">
          <label htmlFor={`${id}-f`} className="text-sm font-medium">
            File (PDF, DOCX, Markdown or text, up to 20 MB)
          </label>
          <input
            id={`${id}-f`}
            ref={file}
            type="file"
            accept=".pdf,.docx,.md,.txt,application/pdf,text/markdown,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            className="text-sm file:mr-3 file:rounded-lg file:border file:border-line file:bg-raised file:px-3 file:py-1.5 file:text-fg"
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${id}-t`} className="text-sm font-medium">
            Type
          </label>
          <select
            id={`${id}-t`}
            value={docType}
            onChange={(e) => setDocType(e.target.value as DocType)}
            className="rounded-lg border border-line bg-bg px-3 py-1.5 text-sm"
          >
            {TYPES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          disabled={upload.isPending}
          className="rounded-lg bg-accent px-4 py-1.5 text-sm font-semibold text-accent-fg disabled:opacity-50"
        >
          {upload.isPending ? "Uploading…" : "Upload"}
        </button>
      </form>
      {notice ? (
        <p role="status" className="mb-4 text-sm text-muted">
          {notice}
        </p>
      ) : null}
      {docs.isLoading ? (
        <StateBox>Loading documents…</StateBox>
      ) : docs.isError ? (
        <StateBox tone="danger">{describeError(docs.error)}</StateBox>
      ) : !docs.data?.items.length ? (
        <StateBox>No documents yet. Answers will say when they lack evidence.</StateBox>
      ) : (
        <ul className="divide-y divide-line rounded-2xl border border-line bg-surface">
          {docs.data.items.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-3 px-5 py-4">
              <div className="mr-auto min-w-0">
                <p className="truncate font-medium">
                  {d.filename}
                  {d.synthetic ? (
                    <span className="ml-2 rounded border border-warn/40 px-1.5 py-0.5 text-[10px] font-semibold text-warn">
                      <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
                      SYNTHETIC
                    </span>
                  ) : null}
                </p>
                <p className="text-xs text-muted">
                  {TYPES.find(([v]) => v === d.doc_type)?.[1]} · {d.parse_status}
                  {d.parse_status === "ready" ? ` · ${d.chunk_count} sections indexed` : ""}
                  {d.error ? ` · ${d.error}` : ""} · {formatDate(d.created_at)}
                </p>
              </div>
              <ConfirmButton
                onConfirm={() => remove.mutate(d.id)}
                confirmLabel="Confirm delete"
                disabled={remove.isPending}
              >
                Delete
              </ConfirmButton>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
