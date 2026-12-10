# Observability

- **Logs:** structured JSON with request ids; content-like and secret-like fields are
  redacted by name (`app/observability.py`). No prompts, transcripts, documents,
  screenshots, keys or provider error text.
- **Metrics:** `GET /metrics` (Prometheus text). Loopback peers on a loopback bind, or
  `Authorization: Bearer $JUGAAD_METRICS_TOKEN`; otherwise 404.

| Metric | Labels |
|---|---|
| `jugaad_http_requests_total`, `jugaad_http_request_duration_seconds` | method, route template, status class |
| `jugaad_answers_total` | provider, outcome |
| `jugaad_answer_first_token_seconds` | provider |
| `jugaad_llm_failovers_total` | from_provider, to_provider, reason |
| `jugaad_llm_streams_in_flight`, `jugaad_session_runtimes` | — |
| `jugaad_code_runs_total` | status |
| `jugaad_billing_webhooks_total` | provider, outcome |
| `jugaad_quota_rejections_total`, `jugaad_rate_limited_total` | metric / action |

No user ids, session ids or text ever become labels (tested).

- **Health:** `/health/live`; `/health/ready` reports storage, llm (degraded while its
  circuit is open), llm_fallback, code_runner, github, billing, embeddings.
- **Suggested alerts:** 5xx rate > 1 % for 5 min; p95 first-token > 2.5 s (PRD target)
  with real providers; any `llm_failovers_total` burst; webhook `invalid_signature`
  spikes; `at_capacity` responses.
- **SLO run:** `scripts/slo_run.py` (see STATUS for the latest mock-mode result).
