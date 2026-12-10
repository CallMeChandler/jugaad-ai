# ADR 0028: Billing by webhook reconciliation; Stripe test mode only

Status: accepted (2026-12-09) · Milestone M10

## Decision
- Provider-neutral `BillingProvider`: `mock` (local pages, signed mock webhooks, no
  money) and `stripe` (raw HTTP, `Stripe-Version` pinned, **test keys only**; live
  keys and `livemode: true` events are refused).
- Plans change only from a verified webhook: raw-body HMAC (`t`, `v1`, 300 s
  tolerance) → dedupe by event id (`billing_events`) → refetch the subscription from
  the provider → map price → plan → recompute the user's plan from all entitled
  subscriptions (`active`, `trialing`, `past_due`). Duplicates and out-of-order events
  therefore converge on the provider's current state. Client "success" is never
  trusted. Provider outages return 503 so the provider retries.
- No name/email is sent to the provider; customers carry only an opaque user id.

## Consequences
No real checkout until the provider and merchant jurisdiction are verified (BUSINESS.md).
Prices for plans are configuration, not decided here.
