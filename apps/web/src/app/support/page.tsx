import type { Metadata } from "next";

import { Page } from "@/components/Site";

export const metadata: Metadata = { title: "Support" };

export default function Support() {
  return (
    <Page title="Support">
      <section id="desktop">
        <h2 className="text-lg font-semibold">Desktop app</h2>
        <p className="mt-2 text-muted">
          There are no signed installers yet, so none are linked here. During the alpha the desktop
          app is built from source; see the repository README for exact commands. Microphone capture
          has been tested on Linux (PipeWire) only. Windows and macOS support is written but has not
          yet been built or tested on those systems; the app shows it as &ldquo;Not yet tested on
          this OS&rdquo; in Settings &rarr; Platform support.
        </p>
      </section>
      <section>
        <h2 className="text-lg font-semibold">Known limitations</h2>
        <ul className="mt-2 list-disc space-y-1.5 pl-5 text-muted">
          <li>
            System-audio capture (authorized live sessions only) works on Linux with PulseAudio or
            PipeWire, from one output you choose. Windows (WASAPI loopback) and macOS 14.6+ (system
            audio recording) support is untested.
          </li>
          <li>
            Screenshots are always chosen and previewed by you. The desktop app uses your
            desktop&apos;s own screenshot dialog on Linux and the app&apos;s screen picker elsewhere
            (untested); you can always choose or paste an image file. Screenshots are kept in server
            memory for at most 15 minutes and are never saved.
          </li>
          <li>
            Hosted sign-in is not configured; the dashboard works against a local backend in mock
            mode.
          </li>
          <li>
            With the default in-memory storage, restarting the backend clears everything. With
            PostgreSQL storage, your documents and session list persist; transcripts and answers are
            kept only for sessions where you turned on saving, and only for the retention period you
            chose.
          </li>
        </ul>
      </section>
      <section>
        <h2 className="text-lg font-semibold">Self-service</h2>
        <ul className="mt-2 list-disc space-y-1.5 pl-5 text-muted">
          <li>Download all your data, or delete your account: Account &amp; privacy.</li>
          <li>Disconnect GitHub and revoke access: Integrations.</li>
          <li>Change or cancel a plan: Plan &amp; usage.</li>
        </ul>
      </section>
      <section>
        <h2 className="text-lg font-semibold">Contact</h2>
        <p className="mt-2 text-muted">
          A support address and response times will be published before any hosted launch. When you
          report a server error, include the request ID shown with it. Never send passwords, API
          keys or payment details to support.
        </p>
      </section>
    </Page>
  );
}
