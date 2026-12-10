# ADR 0025: Model routing with visible, user-approved, bounded failover

Status: accepted (2026-12-09) · Milestone M9

## Decision
- Primary = the operator's configured provider. A fallback (currently Anthropic, via
  the official `anthropic` SDK 2.18, `max_retries=0`) is used only when the operator
  configured it **and** the user enabled `allow_provider_fallback` (default off).
- Failover happens only for retryable errors/timeouts **before the first token**, at
  most once per answer, so output from two models is never spliced. Each switch emits
  `answer.rerouted {from_label, to_label, reason_code}` before the new
  `answer.started`; the desktop shows it on the answer.
- A per-provider circuit breaker (3 failures → 60 s open) routes straight to an
  approved fallback (still announced, reason `circuit_open`); without opt-in the
  primary is still tried and fails visibly.
- Each attempt reserves and settles its own operator-budget hold; prices are keyed by
  (provider, model). A process-wide semaphore caps concurrent provider streams
  (`llm_busy` when saturated).
- No server-side model fallback features are requested: the model shown is the model
  that answered.

## Consequences
Practice-review and other non-live LLM uses stay on the primary only.
