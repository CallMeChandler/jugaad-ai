# Incident response procedure

Applies to any hosted Jugaad environment (staging or production). None exists yet. This procedure needs a named on-call owner and a status page before launch. Both are open items in `docs/RELEASE_READINESS.md`.

The legal notification duties below must be confirmed by counsel for each market. This document is not legal advice.

## Severity

| Level | Examples | Response |
|---|---|---|
| SEV1 | <ul><li>Cross-tenant data exposure.</li><li>A leaked secret or provider key.</li><li>A code-runner escape.</li><li>Capture continuing after the user stopped it.</li><li>Payment data mishandled.</li></ul> | Page the owner immediately. Contain within 1 hour. |
| SEV2 | <ul><li>Service down.</li><li>Answers failing for everyone.</li><li>A billing webhook backlog.</li><li>Deletion jobs failing.</li></ul> | Start within 1 hour. |
| SEV3 | <ul><li>Degraded latency.</li><li>A single provider down while fallback works.</li><li>A UI defect with a workaround.</li></ul> | Next business day. |

## First hour (SEV1/SEV2)

1. **Declare.** Open an incident record: time, reporter, severity, owner. Use a private channel. Never paste user content, tokens or keys into it.
2. **Contain.** Use the switch that matches the incident. None of them needs a code change.

| Incident | Containment |
|---|---|
| Runner escape or sandbox doubt | Set `JUGAAD_CODE_RUNNER=disabled` and restart the API. Stop the runner service. |
| Leaked provider key | Revoke it at the provider console, then rotate the `.env` or secret store and restart. The budget guard caps further spend. |
| Leaked `JUGAAD_SECRETS_KEY` | Rotate the key. Stored GitHub tokens then fail to decrypt, so users reconnect. Also revoke the GitHub App's client secret. |
| GitHub App compromise | Suspend the App on GitHub, which revokes all installations, and set `JUGAAD_GITHUB=disabled`. |
| Billing fraud or webhook abuse | Roll `JUGAAD_STRIPE_WEBHOOK_SECRET` and keep test or live keys separate. Webhooks are idempotent, so replay is safe. |
| Tenant leak | Take the API offline with the load balancer/ingress (no hosted ingress configured yet). Preserve database state: snapshot before any fix. |
| Overload or cost spike | Lower `JUGAAD_MAX_ACTIVE_SESSIONS_GLOBAL` and `JUGAAD_BUDGET_USD_PER_DAY`. |

3. **Preserve evidence.**
   - Keep content-free logs and metrics (`docs/OBSERVABILITY.md`) and the request IDs.
   - Logs contain no content by design. Do not turn on content logging to investigate.
4. **Communicate.** Update the status page. For SEV1, prepare user notification once the scope is known.

## After containment

- **Scope.** Which users, which data types, what time window. Use the request IDs and the `user_id` fields in logs.
- **Notify.** Notify affected users and authorities within the deadlines counsel set for each market (for example, the Indian DPDP rules and the GDPR 72-hour rule where they apply). Record each decision.
- **Fix.** Ship the fix with a regression test (repository convention), and record an ADR if the design changed.
- **Post-incident review.** Complete it within 5 business days. Cover the timeline, root cause, what detected it, what slowed the response, and action items with owners. Blameless.

## Drills

Before launch, rehearse each containment switch above on staging. Record the date and the time taken in `docs/STATUS.md`.
