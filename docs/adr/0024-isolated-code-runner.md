# ADR 0024: Isolated code runner as a separate, disabled-by-default service

Status: accepted (2026-12-09) · Milestone M9

## Context
CLAUDE.md: "No automatic model-generated code execution. Sandbox stays disabled until
isolation gate passes." QA_SECURITY: ordinary containers alone are not a sufficient
hostile multi-tenant boundary; use a reviewed sandbox/microVM service or disable execution.

## Decision
- `services/runner` is a separate, stdlib-only process (its own trust boundary, no
  database, no secrets, no network). The API talks to it over a 0600 Unix socket
  (NDJSON, one request per connection).
- Each job runs in bubblewrap (`--unshare-all --disable-userns --clearenv`, uid 65534,
  read-only `/usr`, 32 MB tmpfs `/tmp`, job dir read-only for runs) inside a transient
  systemd user scope (`MemoryMax`, `MemorySwapMax=0`, `TasksMax`, `CPUQuota`), with a
  seccomp-BPF deny-list (x86_64), rlimits, a wall timeout and output caps.
- The runner refuses jobs until a 16-check isolation self-test passes (network/DNS
  denied, host files hidden, uid, env cleared, read-only mounts, ptrace/namespaces
  denied, tasks/memory/time/output limits). The API also checks the reported isolation.
- `JUGAAD_CODE_RUNNER=local` is accepted only in local/test. Staging/production refuse
  it until an independent review (`docs/security/RUNNER_REVIEW.md`) approves a
  production-grade isolation layer (e.g. a microVM service).
- Only code the user typed and clicked Run on is executed; the source is never stored
  (SHA-256 only), results expire after 1 h, runtime is metered (`runner_seconds`).

## Consequences
Linux-only for now; no production code execution. The deny-list seccomp filter is
weaker than an allow-list; documented in the review.
