/**
 * Settings cards added in M9–M11: AI-provider fallback and own keys (OS keyring),
 * read-only GitHub, plan & usage, and whole-account export/deletion.
 */
import { isSafeExternalUrl, type Me } from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { Button } from "../../components/ui/button";
import { Field, Input, Select, Switch } from "../../components/ui/form";
import { Badge, Banner, Card } from "../../components/ui/misc";
import { api, describeError, saveBlob } from "../../lib/api";
import { describeNativeError, isTauri, native, type KeyProvider } from "../../lib/native";

const PROVIDER_LABEL: Record<KeyProvider, string> = { openai: "OpenAI", anthropic: "Anthropic" };

function CopyText({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-label={`Copy ${label}`}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1200);
        });
      }}
    >
      {done ? "Copied" : "Copy"}
    </Button>
  );
}

export function ProvidersCard({ me }: { me: Me | undefined }) {
  const qc = useQueryClient();
  const id = useId();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [provider, setProvider] = useState<KeyProvider>("openai");
  const [key, setKey] = useState("");
  const fallbackName = me?.features.provider_fallback ?? null;
  const byok = (me?.features.byok ?? []) as KeyProvider[];
  const keys = useQuery({
    queryKey: ["byok-keys"],
    queryFn: native.byokKeyStatus,
    enabled: isTauri() && byok.length > 0,
    retry: false,
  });
  const setFallback = useMutation({
    mutationFn: (allow: boolean) => api.setPreferences({ allow_provider_fallback: allow }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["me"] }),
    onError: (e) => setError(describeError(e)),
  });
  const save = useMutation({
    mutationFn: () => native.byokKeySave(provider, key),
    onSuccess: () => {
      setKey("");
      setError(null);
      setNotice(`${PROVIDER_LABEL[provider]} key saved in the OS keyring.`);
      void qc.invalidateQueries({ queryKey: ["byok-keys"] });
    },
    onError: (e) => setError(describeNativeError(e)),
  });
  const forget = useMutation({
    mutationFn: (p: KeyProvider) => native.byokKeyDelete(p),
    onSuccess: (_d, p) => {
      setNotice(`${PROVIDER_LABEL[p]} key removed from the OS keyring.`);
      void qc.invalidateQueries({ queryKey: ["byok-keys"] });
    },
    onError: (e) => setError(describeNativeError(e)),
  });

  return (
    <Card className="space-y-4 p-5 text-sm">
      <h2 className="font-semibold">AI providers</h2>
      {fallbackName ? (
        <Switch
          label={`Allow fallback to ${fallbackName}`}
          checked={me?.preferences.allow_provider_fallback ?? false}
          onCheckedChange={(v) => setFallback.mutate(v)}
          description="If the main provider fails before an answer starts, retry once with this provider. Your question and context are then sent to it too. Every switch is shown on the answer."
        />
      ) : (
        <p className="text-muted">
          No fallback provider is configured on the server; answers use the main provider only.
        </p>
      )}

      <div className="space-y-3 border-t border-line pt-4">
        <h3 className="font-medium">Your own API key</h3>
        {byok.length === 0 ? (
          <p className="text-muted">This server does not accept personal keys.</p>
        ) : !isTauri() ? (
          <p className="text-muted">Saving keys needs the desktop app (OS keyring).</p>
        ) : keys.data && !keys.data.store_available ? (
          <Banner tone="warn" title="No OS keyring available">
            Jugaad stores personal keys only in the system keyring (Secret Service on Linux), and
            none is running. Keys are never written to files.
          </Banner>
        ) : (
          <>
            <p className="text-muted">
              Stored only in the OS keyring on this computer. When you choose to use it in a
              session, it is sent to the Jugaad server, held in that session&apos;s memory and
              discarded when the session ends. Usage on your key is still counted for limits.
            </p>
            {keys.data?.saved.length ? (
              <ul className="space-y-2">
                {keys.data.saved.map((p) => (
                  <li key={p} className="flex items-center justify-between gap-2">
                    <span>
                      {PROVIDER_LABEL[p]} <Badge tone="accent">saved</Badge>
                    </span>
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={forget.isPending}
                      onClick={() => forget.mutate(p)}
                    >
                      Remove
                    </Button>
                  </li>
                ))}
              </ul>
            ) : null}
            <form
              className="grid gap-3 sm:grid-cols-[10rem_1fr_auto] sm:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                if (key.trim()) save.mutate();
              }}
            >
              <Field label="Provider" htmlFor={`${id}-p`}>
                <Select
                  id={`${id}-p`}
                  value={provider}
                  onChange={(e) => setProvider(e.target.value as KeyProvider)}
                >
                  {byok.map((p) => (
                    <option key={p} value={p}>
                      {PROVIDER_LABEL[p]}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="API key" htmlFor={`${id}-k`}>
                <Input
                  id={`${id}-k`}
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
              </Field>
              <Button type="submit" disabled={!key.trim() || save.isPending}>
                Save to keyring
              </Button>
            </form>
          </>
        )}
      </div>
      {notice ? (
        <p role="status" className="text-muted">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-danger">
          {error}
        </p>
      ) : null}
    </Card>
  );
}

export function GitHubCard({ me }: { me: Me | undefined }) {
  const qc = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const enabled = (me?.features.github ?? "disabled") !== "disabled";
  const status = useQuery({
    queryKey: ["github"],
    queryFn: api.github,
    enabled,
    retry: false,
  });
  const active = status.data?.status === "active";
  const repos = useQuery({
    queryKey: ["github-repos"],
    queryFn: api.githubRepos,
    enabled: active,
    retry: false,
  });
  const set = (d: unknown) => qc.setQueryData(["github"], d);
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
      setNotice(
        `Imported ${doc.filename}: ${doc.source?.files_indexed ?? 0} files indexed, ${doc.source?.files_skipped ?? 0} skipped. Select it in a session from Knowledge.`,
      );
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
    onError,
  });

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

  const verify = status.data?.verification_uri ?? null;
  return (
    <Card className="space-y-3 p-5 text-sm">
      <h2 className="font-semibold">GitHub (read-only)</h2>
      {!enabled ? (
        <p className="text-muted">GitHub import is not enabled on this server.</p>
      ) : status.isPending ? (
        <p className="text-muted">Loading…</p>
      ) : status.isError ? (
        <p role="alert" className="text-danger">
          {describeError(status.error)}
        </p>
      ) : (
        <>
          {status.data.mode === "mock" ? (
            <Badge tone="warn">mock — synthetic repository, no calls to GitHub</Badge>
          ) : null}
          {status.data.status === "revoked" ? (
            <Banner tone="warn" title="Access was revoked">
              {status.data.message ?? "Connect again to import repositories."}
            </Banner>
          ) : null}
          {pending && status.data.user_code ? (
            <div className="space-y-2 rounded-lg border border-line p-3">
              <p>Open this address in your browser and enter the code:</p>
              {verify && isSafeExternalUrl(verify) ? (
                <p className="flex items-center gap-2">
                  <span className="select-all font-mono text-xs">{verify}</span>
                  <CopyText text={verify} label="address" />
                </p>
              ) : null}
              <p className="flex items-center gap-2">
                <span className="select-all font-mono text-lg tracking-widest">
                  {status.data.user_code}
                </span>
                <CopyText text={status.data.user_code} label="code" />
              </p>
              <p className="text-muted">Waiting for approval…</p>
            </div>
          ) : null}
          {active ? (
            <>
              <p>
                Connected as <strong>{status.data.login}</strong>. Jugaad can read the repositories
                you choose and never writes to GitHub.
              </p>
              {repos.data?.items.length ? (
                <ul className="max-h-48 space-y-1 overflow-auto">
                  {repos.data.items.map((r) => (
                    <li key={r.full_name} className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs">{r.full_name}</span>
                      <Button
                        size="sm"
                        disabled={importRepo.isPending}
                        onClick={() => importRepo.mutate(r.full_name)}
                      >
                        Import
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : repos.isPending ? (
                <p className="text-muted">Loading repositories…</p>
              ) : (
                <p className="text-muted">No repositories are visible to the Jugaad app.</p>
              )}
              <Button
                variant="danger"
                size="sm"
                disabled={disconnect.isPending}
                onClick={() => disconnect.mutate()}
              >
                Disconnect and revoke
              </Button>
            </>
          ) : !pending ? (
            <Button disabled={connect.isPending} onClick={() => connect.mutate()}>
              Connect GitHub
            </Button>
          ) : null}
        </>
      )}
      {notice ? (
        <p role="status" className="text-muted">
          {notice}
        </p>
      ) : null}
    </Card>
  );
}

function Meter({
  label,
  used,
  limit,
  unit,
}: {
  label: string;
  used: number;
  limit: number;
  unit: string;
}) {
  if (limit <= 0) return null;
  const pct = Math.min(100, Math.round((used / limit) * 100));
  return (
    <div>
      <div className="flex justify-between">
        <span>{label}</span>
        <span className="text-muted">
          {used.toLocaleString()} / {limit.toLocaleString()} {unit}
        </span>
      </div>
      <div
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={used}
        className="mt-1 h-1.5 overflow-hidden rounded bg-raised"
      >
        <div
          className={
            pct >= 100 ? "h-full bg-danger" : pct >= 80 ? "h-full bg-warn" : "h-full bg-accent"
          }
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function PlanUsageCard({ me }: { me: Me | undefined }) {
  const q = me?.quota;
  return (
    <Card className="space-y-3 p-5 text-sm">
      <h2 className="font-semibold">Plan &amp; usage</h2>
      {!q ? (
        <p className="text-muted">—</p>
      ) : (
        <>
          <p>
            Plan: <Badge tone="accent">{me.plan}</Badge>{" "}
            <span className="text-muted">({q.period})</span>
          </p>
          <Meter
            label="Session minutes"
            used={Math.round(q.practice_seconds_used / 60)}
            limit={Math.round(q.practice_seconds_limit / 60)}
            unit="min"
          />
          <Meter label="AI tokens" used={q.llm_tokens_used} limit={q.llm_tokens_limit} unit="" />
          <Meter
            label="Code-run seconds"
            used={q.runner_seconds_used}
            limit={q.runner_seconds_limit}
            unit="s"
          />
          {q.warnings.map((w) => (
            <p key={w} role="status" className="text-warn">
              <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
              {w}
            </p>
          ))}
          <p className="text-muted">
            {me.features.billing === "disabled"
              ? "Billing is not enabled on this server."
              : "Change or cancel your plan in the Jugaad web app (Plan & usage)."}
          </p>
        </>
      )}
    </Card>
  );
}

export function AccountDataCard() {
  const qc = useQueryClient();
  const id = useId();
  const [typed, setTyped] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const exportAll = useMutation({
    mutationFn: async () =>
      saveBlob(
        await api.exportAccount(),
        `jugaad-export-${new Date().toISOString().slice(0, 10)}.json`,
      ),
    onSuccess: () => setMessage("Export downloaded."),
    onError: (e) => setMessage(describeError(e)),
  });
  const remove = useMutation({
    mutationFn: api.deleteAccount,
    onSuccess: (out) => {
      setTyped("");
      setMessage(
        `Account deleted: ${out.sessions_deleted} session(s) and ${out.documents_deleted} document(s) removed.` +
          (out.github === "not_confirmed"
            ? " GitHub did not confirm the revocation; review authorized apps on github.com."
            : ""),
      );
      void qc.invalidateQueries();
    },
    onError: (e) => setMessage(describeError(e)),
  });
  return (
    <Card className="space-y-3 p-5 text-sm">
      <h2 className="font-semibold">Your data</h2>
      <Button disabled={exportAll.isPending} onClick={() => exportAll.mutate()}>
        {exportAll.isPending ? "Preparing export…" : "Download all my data (JSON)"}
      </Button>
      <form
        className="space-y-2 border-t border-line pt-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (typed === "DELETE") remove.mutate();
        }}
      >
        <h3 className="font-medium text-danger">Delete account</h3>
        <p className="text-muted">
          Permanently deletes every session, saved transcript, document, code-run record, usage
          counter and the GitHub connection. Cancel any paid plan first. Keys in this
          computer&apos;s keyring are not touched; remove them above.
        </p>
        <Field label="Type DELETE to confirm" htmlFor={`${id}-confirm`}>
          <Input
            id={`${id}-confirm`}
            autoComplete="off"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            className="w-48"
          />
        </Field>
        <Button type="submit" variant="danger" disabled={typed !== "DELETE" || remove.isPending}>
          {remove.isPending ? "Deleting…" : "Delete my account"}
        </Button>
      </form>
      {message ? (
        <p role="status" className="text-muted">
          {message}
        </p>
      ) : null}
    </Card>
  );
}
