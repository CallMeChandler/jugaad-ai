# ADR 0021 — `sessions.flow` separates coaching sessions from mock interviews

Status: accepted (2026-12-08)

## Context
Practice-mode sessions were all "coaching" sessions: the candidate (or the scripted interviewer) asks, and the model suggests answers. A mock interview is the opposite: the app asks, and the candidate answers with no suggestions. History and export must tell the two apart, and server policy must not allow coaching inside a mock interview.

## Decision
- Add `flow` (`coaching` | `mock_interview`, default `coaching`) to `SessionCreate`, `SessionOut` and the `sessions` table.
  - Alembic `0002` adds the column with a server default, so existing rows become `coaching`.
  - A check constraint `ck_sessions_flow_known` restricts the values.
  - `SCHEMA_REVISION` is now `0002`.
- `flow = mock_interview` is accepted only with `mode = practice` (422 otherwise). Such sessions also get:
  - `auto_suggest` forced off;
  - realtime start limited to the mic;
  - `question.ask` and snapshots refused.
- Interview endpoints require `flow = mock_interview` (`409 not_mock_interview` otherwise).
- History labels these sessions "Mock interview", opens the interview or its review, and exports via `/v1/practice/{id}/export`.

## Consequences
- One more column and a migration; a migration test checks the backfill and the constraint.
- The flow is fixed at creation, so a coaching session cannot later become a mock interview.
