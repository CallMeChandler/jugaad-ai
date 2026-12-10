# ADR 0005 — In-memory repository for local mock mode until Postgres is available

Status: accepted (2026-12-08)

## Context
M0 asks for Postgres with pgvector via Compose. The development host has neither Docker nor Postgres, and the rules forbid privileged installs.

## Decision
- All persistence goes through the `Repository` protocol (`app/storage/base.py`). Every method takes the owner `user_id` and checks it (tenant scoping).
- `JUGAAD_STORAGE=memory` (default) uses `MemoryRepository`. Data is lost on restart, which matches the "no retention by default" requirement.
- `JUGAAD_STORAGE=postgres` raises `NotImplementedError` until M5 adds the SQLAlchemy/Alembic implementation. It never falls back to memory silently.

## Consequences
History persists only while the process runs. Migrations are **not** claimed as passing.
