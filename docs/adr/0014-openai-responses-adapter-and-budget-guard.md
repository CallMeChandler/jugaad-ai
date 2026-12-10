# ADR 0014 — OpenAI Responses adapter, model routing, operator budget guard

Status: accepted (2026-12-08)

## Context
M4 needs a real streaming LLM, cancellation, timeouts and an enforced daily budget. The wire protocol was checked on 2026-12-08 against developers.openai.com and the official `openai-python` SDK type files, which are generated from OpenAI's API spec. Model IDs and prices change often and must not be guessed (CLAUDE.md).

## Decision
- **API.** Use the Responses API (`POST {base}/responses`) with `stream: true`, over plain `httpx` rather than the OpenAI SDK.
  - This keeps one HTTP stack, lets tests run against an in-process `MockTransport`, and gives direct control of cancellation (closing the response closes the connection).
  - The body carries:
    - the fenced system prompt as `instructions`;
    - the untrusted question/evidence block as a `user` input message;
    - `max_output_tokens`;
    - `store: false`, so OpenAI does not keep the response for later retrieval.
  - No `temperature` is sent; some models reject it.
- **Events handled.**
  - `response.output_text.delta` streams text.
  - `response.refusal.delta` is shown, labelled as a refusal.
  - `response.completed` provides real `usage`, including `cached_tokens`.
  - `response.incomplete`:
    - `max_output_tokens` appends a visible "cut off" note;
    - `content_filter` reports usage first, then fails non-retryably.
  - `response.failed` and top-level `error` map to typed errors.
  - A stream that ends without a terminal event is `llm_stream_truncated` (retryable).
- **Errors.** HTTP status and error code map to stable codes: `llm_auth_failed`, `llm_model_not_found`, `llm_rate_limited` (with the `Retry-After` hint), `llm_provider_quota` (insufficient_quota and the spend/usage-limit codes), `llm_bad_request`, `llm_unavailable` and `llm_timeout`.
  - Provider error text is never shown or logged, because it can echo the key prefix or user content. Only the HTTP status, error code and `x-request-id` are logged.
  - **No automatic retries.** The user sees whether retrying makes sense, and every retry is a visible new revision.
- **Model routing.** `JUGAAD_OPENAI_FAST_MODEL` serves most questions. `JUGAAD_OPENAI_STRONG_MODEL` serves coding and system-design (by question kind or answer style), and falls back to the fast model when unset. The UI label is `openai:<model id>`.
- **Timeouts and cancel.** The runtime's first-token and idle timeouts (`JUGAAD_PROVIDER_TIMEOUT_S`) and the user's cancel/supersede all close the async generator, which closes the HTTP stream so nothing more is received. Whether OpenAI stops generating (and billing) on disconnect was not verified, so a cut-short call is charged an estimate.
- **Budget guard (`app/budget.py`).** It is operator-level, in USD, and resets at 00:00 UTC.
  - Prices come only from config: `JUGAAD_OPENAI_PRICES` (JSON, per million tokens, optional cached-input rate) and `JUGAAD_DEEPGRAM_USD_PER_MINUTE`. Real mode refuses to start without a price for each configured chat model.
  - Each LLM call **reserves** its worst case (estimated input plus `max_output_tokens`) before anything is sent, and is refused if that does not fit. Afterwards it **settles** to the reported usage, or to an estimate when the call was cut short.
  - STT is charged at each metering flush (every 10 s). Once the budget is spent, the session is **paused**, which closes paid STT and makes the desktop release the microphone. Start and resume are refused with `budget_exhausted` until the next UTC day.
  - This is separate from per-user plan quotas (`UsageService`), which still apply.

## Consequences
- The ledger is in memory and per process. Restarts reset it, and several API instances would each enforce their own limit. M5/M10 must move it to Postgres before any multi-instance deployment.
- The overshoot is bounded: at most one STT flush interval of audio past the limit, plus estimation error on cancelled calls.
- Embeddings (`/v1/embeddings`) are not wired until M5. Retrieval stays BM25 in real mode.
- Not verified against the live API (no key in this environment). `tests/test_openai_live.py` is the opt-in check.
