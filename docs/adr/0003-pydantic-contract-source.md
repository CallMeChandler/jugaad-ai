# ADR 0003 — Pydantic models are the contract source of truth; TS mirrors are fixture-checked

Status: accepted (2026-12-08)

## Context
The PRD requires typed, versioned contracts shared by the Python backend, TS clients and the Rust native layer. Code generators add toolchain weight and produce unidiomatic Zod.

## Decision
- `services/api/app/contracts` (Pydantic) is the source.
- `scripts/export_contracts.py` writes the JSON Schema and OpenAPI into `packages/contracts/schema/`. `--check` fails on drift and runs in CI.
- `packages/contracts/src` holds hand-written Zod mirrors.
- Both sides parse the same `fixtures/events.v1.json` (valid and invalid cases) and `audio-frame-vectors.json`. A mismatch in either direction fails a test.
- Envelope version is `v: 1`. Breaking changes require a v2 schema and support for both during migration.

## Consequences
A mirror can drift only for fields the fixtures don't exercise. New event fields need a fixture case.
