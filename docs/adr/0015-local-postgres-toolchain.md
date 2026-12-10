# ADR 0015 — Project-local PostgreSQL 18 + pgvector for development and tests

Status: accepted (2026-12-08)

## Context
M5 requires migrations and tenant-isolation tests against a real PostgreSQL with pgvector. The dev host has no Docker, no Podman and no system Postgres. The agent may not use `sudo` (CLAUDE.md), and an untested Postgres path must not be presented as verified. The available PyPI bundles were rejected: `pgserver` was last released in 2024 and `postgresql-wheel` is Postgres 14.

## Decision
- **Packages.** Use the host distribution's official packages, extracted into the gitignored `.toolchain/postgres` without installing them. This mirrors the project-local Rust toolchain (ADR 0002). Steps:
  - `pacman -Sp postgresql postgresql-libs pgvector` prints the mirror URLs; it needs no root.
  - Each package is checked against the SHA-256 in pacman's synced database (`/var/lib/pacman/sync/extra.db`).
  - Each package's PGP signature is verified against the Arch keyring (`/usr/share/pacman/keyrings/archlinux.gpg`). For `pgvector` the mirror had no detached `.sig`, so the signature embedded in the sync database was used.
  - Versions used: PostgreSQL 18.7, pgvector 0.8.7. These match `infra/compose.yml` (`pgvector/pgvector:0.8.7-pg18`).
- **Running it.** `scripts/local-postgres.sh` (`init | start | stop | status | url`) runs the cluster from `.toolchain/pgdata`.
  - It listens only on a Unix socket in a 0700 directory under `$XDG_RUNTIME_DIR`. TCP is disabled.
  - Local socket auth is `trust`. Only the owning OS user can reach the socket, so no password exists to leak.
- **Tests.** Postgres tests need `JUGAAD_TEST_DATABASE_URL`, and the database name must end in `_test` because the schema is dropped and re-migrated. CI uses the pgvector service container.

## Consequences
- Postgres is verified on this Linux host only. Compose remains unexercised locally.
- The extraction steps are Arch-specific. Other developers use Docker (compose), or a system Postgres 16+ with pgvector, by setting `JUGAAD_DATABASE_URL`.
- Nothing is installed system-wide. Deleting `.toolchain/postgres` and `.toolchain/pgdata` removes everything.
