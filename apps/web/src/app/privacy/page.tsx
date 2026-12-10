import type { Metadata } from "next";

import { Page } from "@/components/Site";

export const metadata: Metadata = { title: "Privacy" };

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="mt-2 space-y-2 text-muted">{children}</div>
    </section>
  );
}

export default function Privacy() {
  return (
    <Page
      title="Privacy"
      lead="Plain-language description of what the alpha actually does with your data. Draft: not yet reviewed by counsel for any market, and not a legal policy."
    >
      <Section title="Capture">
        <p>
          Audio is captured only by the desktop app, only after you start a session and choose a
          source, and only while a red indicator is shown. Pausing or ending releases the
          microphone. Live sessions with other people require explicit permission from the organiser
          and consent from participants, recorded with a timestamp. Raw audio is streamed for
          transcription and never written to disk.
        </p>
      </Section>
      <Section title="What is kept, and for how long">
        <ul className="list-disc space-y-1.5 pl-5">
          <li>
            Transcripts and answers: only for sessions where you turn on saving, for the retention
            period you chose (30 days by default), then deleted automatically. Unsaved content stays
            in memory for up to 15 minutes after a session ends so you can export it, then is
            discarded.
          </li>
          <li>
            Screenshots: only ones you choose and preview; held in memory for at most 15 minutes and
            never saved.
          </li>
          <li>Documents and imported GitHub code: kept until you delete them or your account.</li>
          <li>
            Code you run in the sandbox: never stored. Only a fingerprint (hash) and the result are
            kept, for one hour.
          </li>
          <li>
            Usage counters (minutes, token counts, run seconds): kept for quotas and billing. They
            contain no content.
          </li>
          <li>
            GitHub access: tokens are encrypted at rest and deleted when you disconnect. Jugaad asks
            GitHub to revoke them.
          </li>
          <li>
            Your own AI key, if you add one: stored only in your computer&apos;s keyring. When you
            use it in a session it is held in server memory for that session only.
          </li>
          <li>
            Payments: handled by the payment provider. Jugaad never sees card details and stores
            only your plan, subscription status and the provider&apos;s event IDs.
          </li>
        </ul>
      </Section>
      <Section title="Export and deletion">
        <p>
          You can export any saved session, and download everything held about your account as one
          JSON file, from Account &amp; privacy. Deleting a session or document removes it at once.
          Deleting your account removes all sessions, transcripts, documents, code-run records,
          usage counters and the GitHub connection; stored uploads are erased by a background job
          within minutes. Payment-provider event IDs and invoices held by the payment provider are
          kept as required for accounting.
        </p>
      </Section>
      <Section title="AI providers">
        <p>
          The default local mode makes no external AI calls. When real AI mode is enabled by the
          operator, audio goes to a speech-to-text provider and text to a language-model provider,
          from the backend only. A second provider is used only if the operator configured one and
          you turned on fallback; every switch is shown on the answer. Each provider&apos;s
          retention and data-use terms will be listed here, by name, before any hosted launch.
        </p>
      </Section>
      <Section title="Logs">
        <p>
          Operational logs and metrics never contain transcripts, documents, screenshots, prompts,
          answers, audio or keys. They use random identifiers.
        </p>
      </Section>
    </Page>
  );
}
