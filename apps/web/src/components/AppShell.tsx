"use client";

import { Wordmark } from "@jugaad/ui/logo";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  CreditCard,
  FolderGit2,
  History,
  LayoutDashboard,
  TriangleAlert,
  UserRound,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { api, describeError } from "@/lib/api";

const NAV = [
  { href: "/app", label: "Dashboard", icon: LayoutDashboard },
  { href: "/app/history", label: "History", icon: History },
  { href: "/app/knowledge", label: "Knowledge", icon: BookOpen },
  { href: "/app/integrations", label: "Integrations", icon: FolderGit2 },
  { href: "/app/billing", label: "Plan & usage", icon: CreditCard },
  { href: "/app/account", label: "Account & privacy", icon: UserRound },
] as const;

export function AppShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col border-b border-line bg-surface md:w-60 md:border-b-0 md:border-r">
        <Link href="/" className="px-5 py-4" aria-label="jugaad.ai home">
          <Wordmark />
        </Link>
        <nav
          aria-label="Dashboard"
          className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col md:pb-0"
        >
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = path === href;
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={`flex items-center gap-2.5 whitespace-nowrap rounded-lg px-3 py-2 text-sm ${
                  active
                    ? "bg-raised font-medium text-fg"
                    : "text-muted hover:bg-raised hover:text-fg"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden /> {label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-auto hidden border-t border-line p-4 text-xs text-muted md:block">
          {me.data ? (
            <>
              <p className="truncate font-medium text-fg" title={me.data.display_name}>
                {me.data.display_name}
              </p>
              <p className="mt-0.5">
                {me.data.auth === "mock" ? "Local mock sign-in" : "Signed in"} · plan{" "}
                {me.data.quota.plan}
              </p>
            </>
          ) : null}
        </div>
      </aside>
      <main id="main" className="min-w-0 flex-1 px-6 py-8 md:px-10">
        {me.isError ? (
          <div
            role="alert"
            className="mb-6 rounded-xl border border-danger/40 bg-danger/10 p-4 text-sm"
          >
            <p className="font-semibold text-danger">Cannot load your account</p>
            <p className="mt-1 text-muted">{describeError(me.error)}</p>
          </div>
        ) : null}
        {me.data?.provider_mode === "mock" ? (
          <p className="mb-6 inline-flex items-center gap-1.5 rounded-md border border-warn/40 bg-warn/10 px-2.5 py-1 text-xs font-medium text-warn">
            <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
            MOCK MODE — synthetic data and deterministic fixture answers, no real AI
          </p>
        ) : null}
        {children}
      </main>
    </div>
  );
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end gap-3">
      <h1 className="mr-auto text-2xl font-semibold tracking-tight">{title}</h1>
      {children}
    </div>
  );
}

export function StateBox({
  children,
  tone = "muted",
}: {
  children: ReactNode;
  tone?: "muted" | "danger";
}) {
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={`rounded-xl border p-6 text-sm ${tone === "danger" ? "border-danger/40 text-danger" : "border-line text-muted"}`}
    >
      {children}
    </div>
  );
}
