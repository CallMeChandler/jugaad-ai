"use client";

import { isSafeExternalUrl } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";

import { PageTitle, StateBox } from "@/components/AppShell";
import { api, describeError } from "@/lib/api";

const BTN =
  "rounded-lg bg-accent px-4 py-1.5 text-sm font-semibold text-accent-fg disabled:opacity-50";
const BTN2 = "rounded-lg border border-line px-3 py-1.5 text-sm disabled:opacity-50";

export default function IntegrationsPage() {
  const qc = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const status = useQuery({ queryKey: ["github"], queryFn: api.github, retry: false });
  const active = status.data?.status === "active";
  const repos = useQuery({
    queryKey: ["github-repos"],
    queryFn: api.githubRepos,
    enabled: active,
    retry: false,
  });
  const set = (data: unknown) => qc.setQueryData(["github"], data);
  const onError = (e: unknown) => setNotice(describeError(e));
  const connect = useMutation({ mutationFn: api.githubConnect, onSuccess: set, onError });
  const disconnect = useMutation({
    mutationFn: api.githubDisconnect,
    onSuccess: (d) => {
      set(d);
      setNotice(d.message ?? "GitHub disconnected and access revoked.");
    },
    onError,
  });
  const importRepo = useMutation({
    mutationFn: api.githubImport,
    onSuccess: (doc) => {
      const src = doc.source;
      setNotice(
        `Imported ${doc.filename}: ${src?.files_indexed ?? 0} files indexed, ${src?.files_skipped ?? 0} skipped (secrets, binaries, vendored code). Select it in a session from Knowledge.`,
      );
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
    onError,
  });

  // Poll while the device code is pending, at GitHub's interval (the server enforces it too).
  const pending = status.data?.status === "pending";
  const interval = (status.data?.interval_s ?? 5) * 1000;
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => {
      api.githubPoll().then(set, onError);
    }, interval);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, interval]);

  if (status.isPending) return <StateBox>Loading…</StateBox>;
  if (status.isError) return <StateBox tone="danger">{describeError(status.error)}</StateBox>;
  const s = status.data;
  return (
    <>
      <PageTitle title="Integrations" />
      <div className="max-w-2xl space-y-6">
        {notice && <StateBox>{notice}</StateBox>}
        <section className="rounded-2xl border border-line bg-surface p-6 text-sm">
          <h2 className="text-base font-semibold">GitHub (read-only)</h2>
          <p className="mt-1 text-muted">
            Import your own repositories as interview evidence. Jugaad only reads code you grant to
            its GitHub App; secrets files, binaries and vendored code are skipped, and nothing is
            ever executed.{" "}
            {s.mode === "mock" && "Mock mode: a synthetic demo repository, no network."}
          </p>
          {s.mode === "disabled" && <p className="mt-3">GitHub is not enabled on this server.</p>}
          {(s.status === "disconnected" || s.status === "revoked" || s.status === "error") &&
            s.mode !== "disabled" && (
              <div className="mt-4 space-y-2">
                {s.message && (
                  <p className="text-warn">
                    <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
                    {s.message}
                  </p>
                )}
                <button
                  type="button"
                  className={BTN}
                  onClick={() => connect.mutate()}
                  disabled={connect.isPending}
                >
                  Connect GitHub
                </button>
              </div>
            )}
          {pending && (
            <div className="mt-4 space-y-2" aria-live="polite">
              <p>
                Open{" "}
                {s.verification_uri && isSafeExternalUrl(s.verification_uri) ? (
                  <a
                    className="underline"
                    href={s.verification_uri}
                    target="_blank"
                    rel="noreferrer noopener"
                  >
                    {s.verification_uri}
                  </a>
                ) : (
                  "github.com/login/device"
                )}{" "}
                and enter this code:
              </p>
              <p className="font-mono text-2xl tracking-widest">{s.user_code}</p>
              <p className="text-muted">Waiting for you to approve on GitHub…</p>
            </div>
          )}
          {active && (
            <div className="mt-4 space-y-3">
              <p>
                Connected as <strong>{s.login ?? "GitHub user"}</strong>.{" "}
                {s.install_url && isSafeExternalUrl(s.install_url) && (
                  <a
                    className="underline"
                    href={s.install_url}
                    target="_blank"
                    rel="noreferrer noopener"
                  >
                    Choose repositories on GitHub
                  </a>
                )}
              </p>
              {repos.isError && <p className="text-danger">{describeError(repos.error)}</p>}
              <ul className="divide-y divide-line rounded-lg border border-line">
                {(repos.data?.items ?? []).map((r) => (
                  <li key={r.full_name} className="flex items-center gap-3 px-3 py-2">
                    <span className="mr-auto">
                      {r.full_name} {r.private && <span className="text-muted">(private)</span>}
                    </span>
                    <button
                      type="button"
                      className={BTN2}
                      disabled={importRepo.isPending}
                      onClick={() => importRepo.mutate(r.full_name)}
                    >
                      Import
                    </button>
                  </li>
                ))}
                {repos.data?.items.length === 0 && (
                  <li className="px-3 py-2 text-muted">No repositories granted.</li>
                )}
              </ul>
              <button
                type="button"
                className={BTN2}
                onClick={() => disconnect.mutate()}
                disabled={disconnect.isPending}
              >
                Disconnect and revoke
              </button>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
