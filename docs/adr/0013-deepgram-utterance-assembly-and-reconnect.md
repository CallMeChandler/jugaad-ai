# ADR 0013 — Deepgram adapter: utterance assembly, bounded reconnect, coalesced gaps

Status: accepted (2026-12-08)

## Context
Deepgram live STT (protocol checked against the official docs on 2026-12-08) emits `is_final` fragments, and `speech_final` only at endpoints. Treating each fragment as a transcript segment would split questions mid-sentence and degrade question detection. Network drops happen mid-interview. Deepgram closes idle streams after about 10–12 s without data.

## Decision
- **Assembly.** `is_final` fragments are accumulated and emitted as one final `SttResult` on `speech_final` or `UtteranceEnd`. Partials show the accumulated finals plus the current interim. Parameters:
  - `interim_results=true`, `endpointing=300`, `utterance_end_ms=1000`;
  - `smart_format` and `punctuate` on;
  - `linear16`, 16 kHz, mono.
- **Auth.** Header `Authorization: Token …` only; the key never appears in URLs, logs or errors. HTTP 401/403 → `stt_auth_failed`; 400 → `stt_bad_request`. Neither is retryable.
- **Reconnect.** On an unexpected close, reconnect with backoff 0.25/1/2 s.
  - The attempt budget resets only when the server actually sends data. A server that accepts and immediately drops us therefore ends in a retryable `stt_unavailable` instead of looping.
  - Audio during the outage is held in a 5 s replay buffer and replayed in order.
  - Overflow drops the oldest audio. It is reported as **one** coalesced `SttGap`, which the runtime emits as `audio.gap` with reason `provider_reconnect`.
  - Timestamps stay on the session timeline: Deepgram's per-connection `start` is offset by the audio delivered on earlier connections.
- **Keepalive and close.** `{"type":"KeepAlive"}` is sent when no audio has gone out for 4 s. `close()` sends `{"type":"CloseStream"}` and waits up to 3 s for trailing finals.
- **Latency.** Each final logs `lag_ms`: audio sent minus utterance end, i.e. how far behind live audio finals arrive. No transcript text is logged.
- **Not adopted.** The `/v2/listen` "Flux" endpoint mentioned in Deepgram's docs was not evaluated.

## Consequences
Finals arrive at utterance granularity, so detection sees whole questions. An outage longer than 5 s loses audio, and that loss is always marked. Real mode still can't start until the M4 LLM provider exists.
