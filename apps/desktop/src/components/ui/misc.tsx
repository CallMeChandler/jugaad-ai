import { CircleAlert, Info, TriangleAlert } from "lucide-react";
import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("rounded-[var(--radius-panel)] border border-line bg-surface", className)}
      {...props}
    />
  );
}

type Tone = "neutral" | "accent" | "danger" | "warn" | "info";
const statusIcons = {
  neutral: null,
  accent: null,
  danger: CircleAlert,
  warn: TriangleAlert,
  info: Info,
};
const tones: Record<Tone, string> = {
  neutral: "bg-raised text-muted border-line",
  accent: "bg-accent/15 text-accent border-accent/40",
  danger: "bg-danger/15 text-danger border-danger/40",
  warn: "bg-warn/15 text-warn border-warn/40",
  info: "bg-info/15 text-info border-info/40",
};

export function Badge({
  tone = "neutral",
  className,
  children,
  ...props
}: HTMLAttributes<HTMLSpanElement> & { tone?: Tone }) {
  const Icon = statusIcons[tone];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium",
        tones[tone],
        className,
      )}
      {...props}
    >
      {Icon ? <Icon aria-hidden className="size-[1em] shrink-0" /> : null}
      {children}
    </span>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="rounded border border-line bg-raised px-1.5 py-0.5 font-mono text-[0.7rem] text-muted">
      {children}
    </kbd>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-muted">
      <span
        aria-hidden
        className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-accent"
      />
      {label}
    </span>
  );
}

export function EmptyState({
  title,
  body,
  action,
}: {
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-[var(--radius-panel)] border border-dashed border-line px-5 py-8 text-center">
      <p className="font-medium">{title}</p>
      <p className="max-w-md text-sm text-muted">{body}</p>
      {action}
    </div>
  );
}

export function Banner({
  tone = "danger",
  title,
  children,
  action,
}: {
  tone?: Tone;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const Icon = statusIcons[tone];
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={cn(
        "flex items-start justify-between gap-4 rounded-lg border p-3 text-sm",
        tones[tone],
      )}
    >
      <div>
        <p className="flex items-start gap-2 font-semibold">
          {Icon ? <Icon aria-hidden className="mt-0.5 size-4 shrink-0" /> : null}
          {title}
        </p>
        {children ? <div className="mt-1 text-fg/80">{children}</div> : null}
      </div>
      {action}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-heading">
      <div className="min-w-0">
        <h1>{title}</h1>
        {description ? (
          <p className="mt-2 max-w-[65ch] text-sm leading-relaxed text-muted">{description}</p>
        ) : null}
      </div>
      {actions}
    </header>
  );
}
