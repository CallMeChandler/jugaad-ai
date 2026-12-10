# ADR 0026: Bring-your-own-key held only in session memory

Status: accepted (2026-12-09) · Milestone M9

## Decision
- Real mode with `JUGAAD_BYOK_ENABLED=true` only. `PUT /v1/sessions/{id}/byok` accepts
  an OpenAI or Anthropic key (format check only, no network call), keeps it in API
  process memory bound to that session and user, and drops it on stop, delete,
  dispose or `DELETE …/byok`. It is never persisted, logged, echoed or cached.
- BYOK answers use only the user's key with operator-configured model IDs; no
  fallback onto operator-paid providers. Usage is recorded as `byok_*` metrics and
  does not count against plan tokens or the operator budget.

## Consequences / not done
The desktop keyring UI (store key in the OS keyring, send it per session) is not
built yet; the API is complete and tested. Keys do not survive API restarts (by design).
