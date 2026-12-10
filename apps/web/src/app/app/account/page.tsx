"use client";

import type { AccountDeleted } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";

import { PageTitle } from "@/components/AppShell";
import { api, describeError, saveBlob } from "@/lib/api";

export default function AccountPage() {
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  const [notice, setNotice] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [deleted, setDeleted] = useState<AccountDeleted | null>(null);
  const confirmId = useId();

  const exportAll = useMutation({
    mutationFn: async () => {
      const blob = await api.exportAccount();
      saveBlob(blob, `jugaad-export-${new Date().toISOString().slice(0, 10)}.json`);
    },
    onSuccess: () => setNotice("Export downloaded."),
    onError: (e) => setNotice(describeError(e)),
  });
  const remove = useMutation({
    mutationFn: api.deleteAccount,
    onSuccess: (out) => {
      setDeleted(out);
      setTyped("");
      setNotice(null);
      void qc.invalidateQueries();
    },
    onError: (e) => setNotice(describeError(e)),
  });
  const fallback = useMutation({
    mutationFn: (allow: boolean) => api.setPreferences({ allow_provider_fallback: allow }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["me"] }),
    onError: (e) => setNotice(describeError(e)),
  });
  const fallbackProvider = me.data?.features.provider_fallback ?? null;

  return (
    <>
      <PageTitle title="Account & privacy" />
      <div className="max-w-2xl space-y-6">
        {notice ? (
          <p role="status" className="text-sm text-muted">
            {notice}
          </p>
        ) : null}
        <section className="rounded-2xl border border-line bg-surface p-6">
          <h2 className="font-semibold">Account</h2>
          <dl className="mt-3 grid grid-cols-[10rem_1fr] gap-y-2 text-sm">
            <dt className="text-muted">Name</dt>
            <dd>{me.data?.display_name ?? "—"}</dd>
            <dt className="text-muted">Sign-in</dt>
            <dd>
              {me.data
                ? me.data.auth === "mock"
                  ? "Local mock (this machine only)"
                  : "OIDC"
                : "—"}
            </dd>
            <dt className="text-muted">AI mode</dt>
            <dd>
              {me.data?.provider_mode === "real"
                ? "Real providers"
                : "Mock fixtures (no external AI calls)"}
            </dd>
            <dt className="text-muted">Plan</dt>
            <dd>{me.data?.quota.plan ?? "—"}</dd>
          </dl>
        </section>

        <section className="rounded-2xl border border-line bg-surface p-6 text-sm">
          <h2 className="font-semibold">AI provider fallback</h2>
          {fallbackProvider ? (
            <label className="mt-3 flex items-start gap-3">
              <input
                type="checkbox"
                className="mt-1"
                checked={me.data?.preferences.allow_provider_fallback ?? false}
                disabled={fallback.isPending}
                onChange={(e) => fallback.mutate(e.target.checked)}
              />
              <span>
                If the main AI provider fails before an answer starts, retry once with{" "}
                <strong>{fallbackProvider}</strong>. Your question and context are then sent to that
                provider too. Every switch is shown on the answer.
              </span>
            </label>
          ) : (
            <p className="mt-2 text-muted">
              No fallback provider is configured on this server. Answers only ever use the main
              provider.
            </p>
          )}
        </section>

        <section className="rounded-2xl border border-line bg-surface p-6 text-sm">
          <h2 className="font-semibold">Your data</h2>
          <ul className="mt-3 list-disc space-y-1.5 pl-5 text-muted">
            <li>Session content is saved only when you opt in for that session.</li>
            <li>
              Delete single sessions in{" "}
              <Link className="underline" href="/app/history">
                History
              </Link>{" "}
              and documents in{" "}
              <Link className="underline" href="/app/knowledge">
                Knowledge
              </Link>
              .
            </li>
          </ul>
          <button
            type="button"
            className="mt-4 rounded-lg border border-line px-3 py-1.5 hover:bg-raised disabled:opacity-50"
            disabled={exportAll.isPending}
            onClick={() => exportAll.mutate()}
          >
            {exportAll.isPending ? "Preparing export…" : "Download all my data (JSON)"}
          </button>
        </section>

        <section
          className="rounded-2xl border border-danger/40 bg-surface p-6 text-sm"
          aria-labelledby="delete-account"
        >
          <h2 id="delete-account" className="font-semibold">
            Delete account
          </h2>
          {deleted ? (
            <div role="status" className="mt-3 space-y-2">
              <p>
                Account deleted: {deleted.sessions_deleted} session(s) and{" "}
                {deleted.documents_deleted} document(s) removed.{" "}
                {deleted.github === "not_confirmed"
                  ? "GitHub did not confirm the token revocation; review authorized apps on github.com."
                  : deleted.github === "revoked"
                    ? "GitHub access was revoked."
                    : ""}
              </p>
              <p className="text-muted">Kept on purpose:</p>
              <ul className="list-disc pl-5 text-muted">
                {deleted.retained.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
          ) : (
            <form
              className="mt-3 space-y-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (typed === "DELETE") remove.mutate();
              }}
            >
              <p className="text-muted">
                Permanently deletes every session, saved transcript, document, code-run record,
                usage counter and the GitHub connection. Cancel any paid plan first. This cannot be
                undone; download your data above if you want a copy.
              </p>
              <label htmlFor={confirmId} className="block">
                Type <strong>DELETE</strong> to confirm
              </label>
              <input
                id={confirmId}
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                autoComplete="off"
                className="w-48 rounded-lg border border-line bg-raised px-3 py-1.5"
              />
              <div>
                <button
                  type="submit"
                  disabled={typed !== "DELETE" || remove.isPending}
                  className="rounded-lg border border-danger bg-danger/15 px-3 py-1.5 font-medium text-danger disabled:opacity-50"
                >
                  {remove.isPending ? "Deleting…" : "Delete my account"}
                </button>
              </div>
            </form>
          )}
        </section>

        <section className="rounded-2xl border border-line bg-surface p-6 text-sm">
          <h2 className="font-semibold">Billing</h2>
          <p className="mt-2 text-muted">
            Plans, usage and (test-mode) billing are in{" "}
            <Link className="underline" href="/app/billing">
              Plan &amp; usage
            </Link>
            . No live payments; no card details are collected by Jugaad.
          </p>
        </section>
      </div>
    </>
  );
}
