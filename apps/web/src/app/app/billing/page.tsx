"use client";

import { isSafeExternalUrl, type Quota } from "@jugaad/contracts";
import { useMutation, useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { PageTitle, StateBox } from "@/components/AppShell";
import { api, describeError } from "@/lib/api";
import { formatDate } from "@/lib/format";

const BTN =
  "rounded-lg bg-accent px-4 py-1.5 text-sm font-semibold text-accent-fg disabled:opacity-50";
const BTN2 = "rounded-lg border border-line px-4 py-1.5 text-sm disabled:opacity-50";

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
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div>
      <div className="flex justify-between text-sm">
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
        className="mt-1 h-2 rounded-full bg-line"
      >
        <div
          className={`h-2 rounded-full ${pct >= 100 ? "bg-danger" : pct >= 80 ? "bg-warn" : "bg-accent"}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

const WARNINGS: Record<string, string> = {
  ai_seconds_80: "80% of this month's AI listening time is used.",
  ai_seconds_exhausted: "This month's AI listening time is used up.",
  llm_tokens_80: "80% of this month's AI answer allowance is used.",
  llm_tokens_exhausted: "This month's AI answer allowance is used up.",
  runner_seconds_80: "80% of this month's code-run time is used.",
  runner_seconds_exhausted: "This month's code-run time is used up.",
};

function Usage({ quota }: { quota: Quota }) {
  return (
    <section className="space-y-4 rounded-2xl border border-line bg-surface p-6">
      <h2 className="font-semibold">Usage this month ({quota.period})</h2>
      {quota.warnings.length > 0 && (
        <ul role="status" className="space-y-1 text-sm text-warn">
          {quota.warnings.map((w) => (
            <li key={w}>
              <TriangleAlert aria-hidden className="mr-1 inline size-[1em]" />
              {WARNINGS[w] ?? w}
            </li>
          ))}
        </ul>
      )}
      <Meter
        label="AI listening"
        used={Math.round(quota.practice_seconds_used / 60)}
        limit={Math.round(quota.practice_seconds_limit / 60)}
        unit="min"
      />
      <Meter
        label="AI answers"
        used={quota.llm_tokens_used}
        limit={quota.llm_tokens_limit}
        unit="tokens"
      />
      <Meter
        label="Code runs"
        used={Math.round(quota.runner_seconds_used / 60)}
        limit={Math.round(quota.runner_seconds_limit / 60)}
        unit="min"
      />
    </section>
  );
}

function BillingInner() {
  const params = useSearchParams();
  const [error, setError] = useState<string | null>(null);
  const billing = useQuery({ queryKey: ["billing"], queryFn: api.billing, retry: false });
  const go = (url: string) => {
    if (isSafeExternalUrl(url)) window.location.assign(url);
    else setError("The billing provider returned an unexpected address.");
  };
  const checkout = useMutation({
    mutationFn: api.checkout,
    onSuccess: (r) => go(r.url),
    onError: (e) => setError(describeError(e)),
  });
  const portal = useMutation({
    mutationFn: api.portal,
    onSuccess: (r) => go(r.url),
    onError: (e) => setError(describeError(e)),
  });
  if (billing.isPending) return <StateBox>Loading plan…</StateBox>;
  if (billing.isError) return <StateBox tone="danger">{describeError(billing.error)}</StateBox>;
  const b = billing.data;
  const status = params.get("checkout");
  const active = b.subscriptions.find((s) => ["active", "trialing", "past_due"].includes(s.status));
  return (
    <div className="max-w-2xl space-y-6">
      {status === "processing" && (
        <StateBox>
          Payment submitted. Your plan changes once the payment provider confirms it (this page
          never assumes success).
        </StateBox>
      )}
      {status === "cancelled" && <StateBox>Checkout cancelled. Nothing was charged.</StateBox>}
      {error && <StateBox tone="danger">{error}</StateBox>}
      <section className="rounded-2xl border border-line bg-surface p-6">
        <h2 className="font-semibold">
          Current plan: <span className="capitalize">{b.plan}</span>
        </h2>
        <p className="mt-1 text-sm text-muted">
          {b.mode === "disabled"
            ? "Billing is not enabled on this server. No payment details are collected."
            : b.mode === "mock"
              ? "Mock billing: simulated checkout, no money moves, no card details are asked for."
              : "Stripe test mode: test cards only. Live payments are not enabled."}
        </p>
        {active && (
          <p className="mt-2 text-sm">
            Status: {active.status}
            {active.current_period_end &&
              ` · ${active.cancel_at_period_end ? "ends" : "renews"} ${formatDate(active.current_period_end)}`}
          </p>
        )}
        {b.mode !== "disabled" && (
          <div className="mt-4 flex flex-wrap gap-2">
            {!active &&
              b.plans
                .filter((p) => p.purchasable)
                .map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className={BTN}
                    disabled={checkout.isPending}
                    onClick={() => checkout.mutate(p.id as "pro" | "power")}
                  >
                    Upgrade to <span className="capitalize">{p.id}</span>
                  </button>
                ))}
            {b.subscriptions.length > 0 && (
              <button
                type="button"
                className={BTN2}
                disabled={portal.isPending}
                onClick={() => portal.mutate()}
              >
                Manage subscription
              </button>
            )}
          </div>
        )}
      </section>
      <Usage quota={b.quota} />
    </div>
  );
}

export default function BillingPage() {
  return (
    <>
      <PageTitle title="Plan & usage" />
      <Suspense fallback={<StateBox>Loading…</StateBox>}>
        <BillingInner />
      </Suspense>
    </>
  );
}
