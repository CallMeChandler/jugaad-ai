# ADR 0004 — WebSocket auth via one-use ticket in the first message

Status: accepted (2026-12-08)

## Context
Browsers can't set headers on WebSocket requests, and query-string tokens end up in logs and proxies.

## Decision
- `POST /v1/sessions/{id}/connect` (bearer-authenticated) returns a random ticket. It has a 60 s TTL and is bound to one session and one user. The server stores only its SHA-256 hash.
- The client opens `/v1/realtime` and must send `session.auth {ticket, last_server_seq?}` within 5 s.
- Otherwise the server closes with 4408 (timeout), 4400 (malformed) or 4401 (bad or used ticket).
- The Origin allowlist is enforced before accept (4403).

## Consequences
Every reconnect needs a fresh ticket (the client does this automatically). Tickets never appear in URLs or logs.
