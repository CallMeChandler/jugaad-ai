# ADR 0029: Shared quota holds, capacity limits and Prometheus metrics

Status: accepted (2026-12-09) · Milestone M10

## Decision
- Plan-quota reservations move from per-process memory to `quota_holds` in the
  repository. Postgres locks the user's row (`FOR UPDATE`) while checking recorded
  usage + outstanding holds, so concurrent requests on any number of API processes
  cannot exceed the plan. Stale holds (crashed process) are swept after 30 min.
- Capacity: a database-counted global active-session cap (503 `at_capacity`), a
  provider-stream semaphore, and in-process per-user rate limits (snapshots, runs,
  GitHub imports, billing). Rate limits are per process by design (documented).
- Quota warnings at 80 % / 100 % are returned in `Quota.warnings`.
- `/metrics` (prometheus-client, private registry): bounded labels only (route
  templates, status class, provider, outcome). Served to loopback peers on a loopback
  bind, otherwise only with `JUGAAD_METRICS_TOKEN`; 404 otherwise.
