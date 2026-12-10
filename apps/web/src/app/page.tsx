import { BookOpenCheck, Eye, FileText, GraduationCap, Radio, ShieldCheck } from "lucide-react";
import Link from "next/link";

import { SiteFooter, SiteHeader } from "@/components/Site";

const PILLARS = [
  {
    icon: GraduationCap,
    title: "Mock interviews that push back",
    body: "Behavioral, coding, technical and system-design rounds with hints, follow-ups and a rubric review afterwards.",
  },
  {
    icon: FileText,
    title: "Answers grounded in your resume",
    body: "Every suggestion cites the line of your resume or notes it came from — and says so plainly when there is no evidence.",
  },
  {
    icon: Radio,
    title: "Live coaching, only where allowed",
    body: "For calls where the interviewer explicitly permits AI assistance and everyone consents to capture. Restricted assessments stay preparation-only.",
  },
] as const;

const NEVER = [
  "Hide from screen sharing, recording or proctoring software",
  "Capture audio or your screen without a visible indicator",
  "Type or submit answers for you",
  "Invent metrics, employers or projects you never had",
] as const;

export default function Landing() {
  return (
    <>
      <SiteHeader />
      <main id="main">
        <section className="mx-auto max-w-6xl px-6 pb-16 pt-20">
          <p className="mb-4 inline-flex items-center gap-2 rounded-full border border-line px-3 py-1 text-xs text-muted">
            <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden /> Alpha · desktop app
            builds from source
          </p>
          <h1 className="max-w-3xl text-5xl font-semibold leading-[1.1] tracking-tight">
            Interview practice that <span className="text-accent">shows its work.</span>
          </h1>
          <p className="mt-6 max-w-2xl text-lg text-muted">
            jugaad.ai is a desktop copilot for rehearsing interviews and for live technical calls
            where AI help is explicitly allowed. It listens only when you say so, cites your own
            experience, and never pretends to be invisible.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link
              href="/sign-in"
              className="rounded-lg bg-accent px-5 py-2.5 font-semibold text-accent-fg hover:opacity-90"
            >
              Open the dashboard
            </Link>
            <Link
              href="/support#desktop"
              className="rounded-lg border border-line px-5 py-2.5 font-medium hover:bg-raised"
            >
              Get the desktop app
            </Link>
          </div>
        </section>

        <section aria-labelledby="pillars" className="mx-auto max-w-6xl px-6">
          <h2 id="pillars" className="sr-only">
            What it does
          </h2>
          <div className="grid gap-4 md:grid-cols-3">
            {PILLARS.map(({ icon: Icon, title, body }) => (
              <article key={title} className="rounded-2xl border border-line bg-surface p-6">
                <span className="mb-4 inline-flex h-10 w-10 items-center justify-center rounded-lg bg-accent/15 text-accent">
                  <Icon className="h-5 w-5" aria-hidden />
                </span>
                <h3 className="font-semibold">{title}</h3>
                <p className="mt-2 text-sm text-muted">{body}</p>
              </article>
            ))}
          </div>
        </section>

        <section
          aria-labelledby="visible"
          className="mx-auto mt-16 grid max-w-6xl gap-8 px-6 md:grid-cols-2"
        >
          <div>
            <span className="mb-3 inline-flex items-center gap-2 text-sm font-medium text-accent">
              <Eye className="h-4 w-4" aria-hidden /> Visible by design
            </span>
            <h2 id="visible" className="text-2xl font-semibold tracking-tight">
              Built to be used openly
            </h2>
            <p className="mt-3 text-muted">
              Plenty of tools sell &ldquo;undetectable&rdquo;. We think that is the wrong product.
              Jugaad is an ordinary window with a clear capture indicator, so you can use it where
              it is welcome and leave it closed where it is not.
            </p>
          </div>
          <div className="rounded-2xl border border-line bg-surface p-6">
            <h3 className="flex items-center gap-2 font-semibold">
              <ShieldCheck className="h-5 w-5 text-accent" aria-hidden /> Jugaad will never
            </h3>
            <ul className="mt-4 space-y-2.5 text-sm text-muted">
              {NEVER.map((n) => (
                <li key={n} className="flex gap-2">
                  <span aria-hidden className="text-danger">
                    ✕
                  </span>
                  {n}
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section aria-labelledby="how" className="mx-auto mt-16 max-w-6xl px-6">
          <h2 id="how" className="text-2xl font-semibold tracking-tight">
            How a practice session works
          </h2>
          <ol className="mt-6 grid gap-4 md:grid-cols-4">
            {[
              [
                "Add your resume",
                "Parsed locally into sections; you can see exactly what will be cited.",
              ],
              [
                "Pick a round",
                "Behavioral, coding, technical or system design, with your target role.",
              ],
              [
                "Answer out loud",
                "Questions are detected from the transcript, or type them yourself.",
              ],
              [
                "Review",
                "Suggestions cite evidence like [E2]; gaps are flagged instead of filled with fiction.",
              ],
            ].map(([t, b], i) => (
              <li key={t} className="rounded-2xl border border-line p-5">
                <span className="font-mono text-xs text-accent">0{i + 1}</span>
                <h3 className="mt-1 font-semibold">{t}</h3>
                <p className="mt-1.5 text-sm text-muted">{b}</p>
              </li>
            ))}
          </ol>
          <p className="mt-6 flex items-center gap-2 text-sm text-muted">
            <BookOpenCheck className="h-4 w-4" aria-hidden /> Content is not saved unless you opt in
            per session.
          </p>
        </section>
      </main>
      <SiteFooter />
    </>
  );
}
