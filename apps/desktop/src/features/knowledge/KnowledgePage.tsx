import type { DocumentOut } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Trash2, Upload } from "lucide-react";
import { useId, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Select } from "../../components/ui/form";
import { Badge, Banner, Card, EmptyState, PageHeader, Spinner } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import { formatBytes, formatDate } from "../../lib/utils";

const STATUS_TONE = {
  ready: "accent",
  failed: "danger",
  parsing: "info",
  pending: "neutral",
} as const;
const ERROR_TEXT: Record<string, string> = {
  no_text: "No extractable text — scanned PDFs need OCR, which is not supported yet.",
  parse_timeout: "Parsing took too long and was stopped.",
  encrypted_pdf: "Password-protected PDFs are not supported.",
  too_many_pages: "The document has more than 50 pages.",
};

function ChunksDialog({ doc, onClose }: { doc: DocumentOut; onClose: () => void }) {
  const chunks = useQuery({
    queryKey: ["chunks", doc.id],
    queryFn: () => api.documentChunks(doc.id),
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={doc.filename}
      description="Indexed sections with provenance. This is what answers can cite."
    >
      {chunks.isLoading ? (
        <Spinner />
      ) : chunks.isError ? (
        <Banner title="Could not load sections">{describeError(chunks.error)}</Banner>
      ) : (
        <ol className="space-y-3">
          {chunks.data?.items.map((c) => (
            <li key={c.ordinal} className="rounded-lg border border-line p-3">
              <p className="text-xs text-muted">
                {c.section} · {c.location}
                {c.embedded ? " · embedded" : " · keyword index"}
              </p>
              <p className="mt-1 whitespace-pre-wrap text-sm">{c.text}</p>
            </li>
          ))}
        </ol>
      )}
    </Dialog>
  );
}

export function KnowledgePage() {
  const qc = useQueryClient();
  const id = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const [docType, setDocType] = useState("resume");
  const [viewing, setViewing] = useState<DocumentOut | null>(null);
  const [deleting, setDeleting] = useState<DocumentOut | null>(null);
  const docs = useQuery({ queryKey: ["documents"], queryFn: api.listDocuments });

  const upload = useMutation({
    mutationFn: (file: File) => api.uploadDocument(file, docType),
    onSettled: () => {
      if (fileRef.current) fileRef.current.value = "";
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
  });
  const remove = useMutation({
    mutationFn: (docId: string) => api.deleteDocument(docId),
    onSuccess: () => {
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  return (
    <div>
      <PageHeader
        title="Knowledge"
        description="Your resume, job descriptions and notes. Answers cite only documents you select for a session."
      />
      <Card className="mb-6 p-5">
        <div className="flex flex-wrap items-end gap-4">
          <div className="w-48">
            <Field label="Document type" htmlFor={`${id}-type`}>
              <Select
                id={`${id}-type`}
                value={docType}
                onChange={(e) => setDocType(e.target.value)}
              >
                <option value="resume">Resume</option>
                <option value="job_description">Job description</option>
                <option value="notes">Notes</option>
                <option value="other">Other</option>
              </Select>
            </Field>
          </div>
          <div>
            <input
              ref={fileRef}
              id={`${id}-file`}
              type="file"
              aria-label="Document file to upload"
              // The visible button below opens this picker; keep one tab stop.
              tabIndex={-1}
              accept=".pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown"
              className="sr-only"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) upload.mutate(f);
              }}
            />
            <Button
              variant="primary"
              onClick={() => fileRef.current?.click()}
              disabled={upload.isPending}
            >
              <Upload className="h-4 w-4" aria-hidden />{" "}
              {upload.isPending ? "Uploading and parsing…" : "Upload document"}
            </Button>
          </div>
          <p className="text-xs text-muted">
            PDF, DOCX, TXT or MD · up to 20 MB · macros and archives are rejected.
          </p>
        </div>
        {upload.isError ? (
          <div className="mt-4">
            <Banner title="Upload failed">{describeError(upload.error)}</Banner>
          </div>
        ) : null}
      </Card>

      {docs.isLoading ? (
        <Spinner label="Loading documents" />
      ) : docs.isError ? (
        <Banner title="Documents unavailable">{describeError(docs.error)}</Banner>
      ) : (docs.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          title="No documents"
          body="Upload your resume to get answers grounded in your real experience."
        />
      ) : (
        <Card>
          <ul className="divide-y divide-line">
            {docs.data?.items.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center gap-3 p-4">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{d.filename}</p>
                  <p className="text-xs text-muted">
                    {d.doc_type.replace("_", " ")} · {formatBytes(d.size)} · {d.chunk_count}{" "}
                    sections · {formatDate(d.created_at)}
                  </p>
                  {d.parse_status === "failed" ? (
                    <p className="mt-1 text-xs text-danger">
                      {ERROR_TEXT[d.error ?? ""] ?? `Parsing failed (${d.error}).`}
                    </p>
                  ) : null}
                </div>
                {d.synthetic ? <Badge tone="warn">synthetic demo</Badge> : null}
                <Badge tone={STATUS_TONE[d.parse_status]}>{d.parse_status}</Badge>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setViewing(d)}
                  disabled={d.parse_status !== "ready"}
                >
                  <Eye className="h-4 w-4" aria-hidden /> Sections
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setDeleting(d)}
                  aria-label={`Delete ${d.filename}`}
                >
                  <Trash2 className="h-4 w-4" aria-hidden />
                </Button>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {viewing ? <ChunksDialog doc={viewing} onClose={() => setViewing(null)} /> : null}
      <Dialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete document?"
        description={
          deleting
            ? `“${deleting.filename}”, its indexed sections and stored file will be deleted and removed from every session that uses it. This cannot be undone.`
            : undefined
        }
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
