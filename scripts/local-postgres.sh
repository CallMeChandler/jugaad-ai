#!/usr/bin/env bash
# Project-local PostgreSQL 18 + pgvector for development and tests (no sudo, no Docker).
#
# Uses binaries extracted from signature-verified Arch Linux packages into
# .toolchain/postgres (see docs/adr/0015-local-postgres-toolchain.md). If you have
# Docker, `infra/compose.yml` is the equivalent; if you have a system Postgres with
# pgvector, just point JUGAAD_DATABASE_URL at it instead.
#
# The cluster listens on a Unix socket only (no TCP), in a 0700 directory under
# $XDG_RUNTIME_DIR, so only your OS user can connect; no password is involved.
#
#   scripts/local-postgres.sh init     # once: create cluster + databases jugaad, jugaad_test
#   scripts/local-postgres.sh start | stop | status
#   scripts/local-postgres.sh url [db] # print the SQLAlchemy URL (no secrets in it)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG="$ROOT/.toolchain/postgres/usr"
DATA="$ROOT/.toolchain/pgdata"
SOCK="${XDG_RUNTIME_DIR:-/tmp}/jugaad-pg-$(id -u)"
LOG="$ROOT/.toolchain/postgres.log"
export LD_LIBRARY_PATH="$PG/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

need_bin() {
  if [[ ! -x "$PG/bin/postgres" ]]; then
    echo "No local Postgres in .toolchain/postgres. See docs/adr/0015-local-postgres-toolchain.md" >&2
    exit 1
  fi
}

url() {
  echo "postgresql+asyncpg://jugaad@/${1:-jugaad}?host=$SOCK"
}

case "${1:-}" in
  init)
    need_bin
    if [[ -f "$DATA/PG_VERSION" ]]; then echo "cluster exists: $DATA"; exit 0; fi
    mkdir -p "$SOCK" && chmod 700 "$SOCK"
    # trust is limited to the Unix socket in a 0700 directory (TCP disabled below).
    "$PG/bin/initdb" -D "$DATA" -U jugaad --auth-local=trust --auth-host=reject \
      --encoding=UTF8 --locale=C.UTF-8 >/dev/null
    cat >>"$DATA/postgresql.conf" <<EOF
listen_addresses = ''
unix_socket_directories = '$SOCK'
unix_socket_permissions = 0700
EOF
    "$0" start
    for db in jugaad jugaad_test; do "$PG/bin/createdb" -h "$SOCK" -U jugaad "$db"; done
    echo "initialised. DATABASE_URL: $(url)"
    ;;
  start)
    need_bin
    mkdir -p "$SOCK" && chmod 700 "$SOCK"
    if "$PG/bin/pg_ctl" -D "$DATA" status >/dev/null 2>&1; then echo "already running"; exit 0; fi
    "$PG/bin/pg_ctl" -D "$DATA" -l "$LOG" -w start >/dev/null
    echo "running (socket $SOCK)"
    ;;
  stop)
    need_bin
    "$PG/bin/pg_ctl" -D "$DATA" -m fast -w stop >/dev/null && echo "stopped"
    ;;
  status)
    need_bin
    "$PG/bin/pg_ctl" -D "$DATA" status
    ;;
  url)
    url "${2:-jugaad}"
    ;;
  *)
    sed -n '2,15p' "$0"
    exit 2
    ;;
esac
