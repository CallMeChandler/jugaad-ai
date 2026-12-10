/** Original jugaad.ai mark: interlocking brackets with a spark. */
export function Logo({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden>
      <path
        d="M24 14h-6a4 4 0 0 0-4 4v28a4 4 0 0 0 4 4h6"
        fill="none"
        stroke="var(--j-accent)"
        strokeWidth="5"
        strokeLinecap="round"
      />
      <path
        d="M40 14h6a4 4 0 0 1 4 4v28a4 4 0 0 1-4 4h-6"
        fill="none"
        stroke="var(--j-text)"
        strokeWidth="5"
        strokeLinecap="round"
      />
      <path
        d="M32 22l2.6 7.4L42 32l-7.4 2.6L32 42l-2.6-7.4L22 32l7.4-2.6z"
        fill="var(--j-accent)"
      />
    </svg>
  );
}

export function Wordmark() {
  return (
    <span className="flex items-center gap-2">
      <Logo />
      <span className="text-lg font-semibold tracking-tight">
        jugaad<span className="text-accent">.ai</span>
      </span>
    </span>
  );
}
