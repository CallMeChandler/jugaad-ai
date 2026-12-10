# ADR 0009 — Backend venv on CPython 3.12

Status: accepted (2026-12-08)

## Context
The system Python is 3.14. Some pinned dependencies (asyncpg, pgvector tooling) have the most proven wheels and CI coverage on 3.12.

## Decision
`requires-python = ">=3.12"`, and `services/api/.python-version` pins 3.12 so uv provisions 3.12 locally without touching the system Python. Newer interpreters are allowed but not tested.

## Consequences
Revisit once the dependency set publishes 3.13/3.14 wheels.
