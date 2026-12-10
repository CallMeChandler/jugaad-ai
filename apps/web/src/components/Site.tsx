import { Wordmark } from "@jugaad/ui/logo";
import Link from "next/link";
import type { ReactNode } from "react";

const NAV = [
  { href: "/pricing", label: "Plans" },
  { href: "/privacy", label: "Privacy" },
  { href: "/support", label: "Support" },
] as const;

export function SiteHeader() {
  return (
    <header className="border-b border-line">
      <div className="mx-auto flex max-w-6xl items-center gap-6 px-6 py-4">
        <Link href="/" aria-label="jugaad.ai home">
          <Wordmark />
        </Link>
        <nav aria-label="Site" className="ml-auto flex items-center gap-5 text-sm text-muted">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} className="hover:text-fg">
              {n.label}
            </Link>
          ))}
          <Link
            href="/sign-in"
            className="rounded-lg border border-line px-3 py-1.5 font-medium text-fg hover:bg-raised"
          >
            Sign in
          </Link>
        </nav>
      </div>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="mt-24 border-t border-line">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-6 py-8 text-xs text-muted">
        <span>© 2026 jugaad.ai — alpha</span>
        <Link href="/terms" className="hover:text-fg">
          Terms (draft)
        </Link>
        <span className="ml-auto">
          Interview practice and explicitly permitted live coaching. Visible by design.
        </span>
      </div>
    </footer>
  );
}

export function Page({
  title,
  lead,
  children,
}: {
  title: string;
  lead?: string;
  children: ReactNode;
}) {
  return (
    <>
      <SiteHeader />
      <main id="main" className="mx-auto max-w-3xl px-6 py-14">
        <h1 className="text-3xl font-semibold tracking-tight">{title}</h1>
        {lead ? <p className="mt-3 text-lg text-muted">{lead}</p> : null}
        <div className="mt-10 space-y-8 leading-relaxed">{children}</div>
      </main>
      <SiteFooter />
    </>
  );
}
