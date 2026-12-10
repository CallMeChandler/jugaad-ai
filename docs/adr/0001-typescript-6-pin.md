# ADR 0001 — Pin TypeScript 6.0.3 instead of 7.x

Status: accepted (2026-12-08)

## Context
TypeScript 7.0.2 is the newest release. typescript-eslint 8.75.0, the newest version, declares `typescript: ">=4.8.4 <6.1.0"`. Running lint with an unsupported compiler means type-aware rules may break silently.

## Decision
Pin `typescript@6.0.3` across the workspace. Revisit once typescript-eslint supports 7.x.

## Consequences
We miss the 7.x compiler speedups. Lint and type rules stay on a supported combination.
