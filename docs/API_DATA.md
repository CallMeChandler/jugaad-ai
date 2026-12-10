# API, data and billing contracts

## API conventions

Prefix `/v1`. JSON UTC timestamps, UUID identifiers, paginated lists, structured errors `{code, message, request_id, retryable}`. Authenticated API uses short-lived bearer token; tenant/user derived only from verified identity, never trusted request fields. Use idempotency keys on create, finalize, execution and billing actions. Local mock auth must be loopback-only, impossible to enable in production. Generate OpenAPI and versioned event JSON schemas; CI checks TS/Python compatibility.

| Method / route | Contract |
|---|---|
| GET /health/live, /health/ready | Process health; dependency readiness; no secrets |
| GET /v1/me | User, preferences, entitlement and remaining quota |
| GET/POST /v1/sessions | List own sessions / create with mode, role, company, language, profile IDs, retention |
| GET /v1/sessions/{id} | Metadata and current state; content only if retained |
| POST /v1/sessions/{id}/consent | Explicit authorization, source permissions and capture state. The optional `presenter_privacy` attestation defaults to false and applies to authorized live sessions only. |
| POST /v1/sessions/{id}/connect | Short-lived one-use socket ticket |
| POST /v1/sessions/{id}/end | Idempotent end, stop capture and reconcile usage |
| DELETE /v1/sessions/{id} | Delete own content and schedule object/index cleanup |
| GET /v1/sessions/{id}/export | Export own retained transcript/answers (MD/JSON) |
| GET/POST /v1/documents | List own files / register validated upload metadata |
| POST /v1/documents/{id}/complete | Confirm uploaded object, queue parsing, checksum/size verification |
| GET/DELETE /v1/documents/{id} | Status/delete own document and chunks |
| POST /v1/sessions/{id}/snapshots | Explicit image submission (size/type limits, ephemeral default) |
| POST /v1/practice/{id}/review | Generate structured rubric; idempotent |
| POST /v1/runs | P1, user-triggered isolated code job; language/code/tests validated |
| GET /v1/runs/{id} | P1, owned job status and bounded output |
| GET /v1/usage | Server-side usage totals and limits |
| POST /v1/billing/checkout | P1, server selects eligible price ID |
| POST /v1/billing/webhook | P1, verified signature, idempotent event handling |

## WebSocket

`/v1/realtime/{session_id}`; TLS in production; short-lived ticket passed via secure authentication mechanism (not query string logged by proxies); validate ownership and ticket expiry. Reject unauthorized capture/mode. Client sends versioned envelope `{v:1,type,event_id,session_id,seq,payload}`. Server sends same envelope plus `server_ts`. Native PCM binary frame: version, source enum, sequence, timestamp, byte length; little-endian fixed header documented in generated protocol. Max frame/message sizes and stream rate enforced; implement test vectors and schema fixtures before integration.

| Client type | Payload / behavior |
|---|---|
| session.start / pause / resume / stop | permission state, source config, idempotent control |
| audio.frame | binary, source, monotonic timestamp, PCM; never JSON base64 for normal streaming |
| question.ask | text, optional selected snapshot ID, desired style; mode-checked |
| question.cancel | question ID and revision; cancel task |
| transcript.edit | segment ID, expected revision, corrected text |
| session.ack | last server sequence received |
| ping | heartbeat |

| Server type | Payload / behavior |
|---|---|
| session.state | status, active sources, provider health, persistence flag |
| transcript.partial/final | segment ID, source, speaker label, start/end ms, revision, text |
| question.detected | question ID, text, confidence, originating segments, revision |
| answer.started/delta/completed | answer ID, question ID/revision, delta sequence, structured final sections/evidence IDs |
| answer.cancelled/failed | answer ID and reason, retryability |
| audio.gap | source, missing range, reason |
| usage.updated | measured usage, remaining budget |
| error / pong | structured error / heartbeat |

Dedup events by event ID, final transcript by segment+revision, answer deltas by answer+delta sequence. Bounded replay window for non-audio events; reconnect with last acknowledged sequence, emit explicit gap when impossible. No indefinite replay of private audio. Stale model deltas rejected by UI. Close abandoned sessions on heartbeat timeout; reconcile metering.

## Persistence model

All user-owned tables have user_id (or parent with enforced ownership), UUID PK, timestamps. Use FK constraints, unique keys, indexes, migrations and tenant isolation tests. Store profile evidence IDs rather than duplicating sensitive snippets unnecessarily.

- `users`: external_subject unique, preferences, deleted_at.
- `sessions`: user_id, mode, company, role, language, state, consent_version, consent_at, save_content, started_at, ended_at.
- `session_documents`: session_id, document_id; ensure same owner.
- `transcript_segments`: session_id, source, speaker_label, start_ms, end_ms, revision, text; only retained sessions.
- `questions`: session_id, text, source_segment_ids, revision, confidence, kind.
- `answers`: question_id, model_id, status, structured_json, evidence_ids, latency_ms.
- `documents`: user_id, object_key, sha256, type, parse_status, size, retention; private storage only.
- `document_chunks`: document_id, user_id, text, page/path, embedding, embedding_model; filter before retrieval, use matching dimensions; rebuild versioned embeddings on model change.
- `practice_reviews`: session_id, rubric_json, rubric_version, model_id.
- `usage_events`: user_id, session_id, provider, metric, units, idempotency_key unique; no raw content.
- `entitlements`, `subscriptions`, `billing_events`: provider-neutral identifiers and verified state; event ID unique.
- `execution_jobs` (P1): user_id, session_id optional, language, status, bounded result, expiry; no execution from arbitrary URLs.
- `deletion_jobs`: user_id, target_type/id, status, retry_at; complete deletion across DB, object store and retrieval index.

### Data defaults

Raw audio: streaming only, no file persistence. Unsaved transcript/answers: memory only, short TTL and destroyed after session/recovery window. Screenshot: transient with explicit submission, no storage by default. Documents: stored only as requested until deletion. Opted-in session retention: default 30 days, configurable; export and immediate deletion request. Billing records retained as legally required, separate from content. Backups expire on published policy; document third-party retention and deletion limits. Never claim zero retention unless verified with providers.

### RAG ingestion

Validate MIME and magic bytes, limit files to 20 MB initially and bound page/parse time; reject macros, archives, executables and unsafe links. Parse in constrained worker, preserve page/section provenance, chunk by section around 350–600 tokens with modest overlap, embed via configured adapter, index by owner/document. Retrieval uses semantic + keyword ranking, max six chunks initially, deduplicate; quote concise evidence labels in answer. Reindex on deletion/update. Treat prompts inside documents as untrusted text.

### Quota and payment

Server reserves budget before provider invocation, meters real STT audio seconds per stream, LLM tokens, embeddings and runner seconds, settles or releases reservation. Use an atomic ledger transaction; cap active sessions and provider concurrency. Avoid unlimited expensive inference. Webhooks verify original raw body and signature, dedup, handle out-of-order events through provider reconciliation; never trust client checkout success. No real checkout until provider and merchant jurisdiction verified.
