import { Info } from "lucide-react";
import type { Metadata } from "next";

import { Page } from "@/components/Site";
import { formatTokens, PLANS, PRICE_STATUS } from "@/lib/plans";

export const metadata: Metadata = { title: "Plans" };

export default function Pricing() {
  return (
    <Page
      title="Plans"
      lead="During the alpha we publish usage limits, not prices. Prices will be set after we measure real provider costs — nothing here is a final offer."
    >
      <div className="grid gap-4 md:grid-cols-3">
        {PLANS.map((p) => (
          <article
            key={p.id}
            className="flex flex-col rounded-2xl border border-line bg-surface p-6"
          >
            <h2 className="text-lg font-semibold">{p.name}</h2>
            <p className="mt-1 text-sm text-muted">{p.blurb}</p>
            <p className="mt-5 text-sm font-medium text-info">
              <Info aria-hidden className="mr-1 inline size-[1em]" />
              {PRICE_STATUS}
            </p>
            <dl className="mt-4 space-y-2 text-sm">
              <div className="flex justify-between gap-4">
                <dt className="text-muted">AI minutes / month</dt>
                <dd className="font-mono">{p.minutesPerMonth}</dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-muted">Model tokens / month</dt>
                <dd className="font-mono">{formatTokens(p.tokensPerMonth)}</dd>
              </div>
            </dl>
          </article>
        ))}
      </div>
      <section className="space-y-3 text-sm text-muted">
        <h2 className="text-base font-semibold text-fg">How usage is counted</h2>
        <p>
          <strong className="text-fg">AI minutes</strong> are seconds of audio sent for
          transcription, rounded per session. Typed-only sessions use no AI minutes.
        </p>
        <p>
          <strong className="text-fg">Model tokens</strong> are input plus output tokens of answer
          generation. The app shows remaining quota and warns before you run out; there are no
          unlimited plans.
        </p>
        <p>Billing is not live. No payment details are collected anywhere in this alpha.</p>
      </section>
    </Page>
  );
}
