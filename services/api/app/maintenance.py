"""Periodic housekeeping: retention purge, deletion-job retries, stale budget holds.

Runs inside the API process every `JUGAAD_MAINTENANCE_INTERVAL_S`. Every step is
idempotent, so several API processes may run it concurrently.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.deps import Deps
from app.observability import get_logger
from app.storage.models import utcnow

log = get_logger("maintenance")

# A reservation older than this belongs to a crashed or hung call: charge its worst case.
STALE_HOLD_AFTER = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class MaintenanceReport:
    expired_sessions: int
    idempotency_keys: int
    objects_deleted: int
    stale_holds: int
    expired_runs: int = 0
    stale_quota_holds: int = 0


async def run_once(deps: Deps, now: datetime | None = None) -> MaintenanceReport:
    now = now or utcnow()
    purge = await deps.repo.purge_expired(now)
    deleted = await deps.documents.process_deletions(now)
    stale = await deps.budget.store.sweep_stale(now - STALE_HOLD_AFTER)
    deps.snapshots.purge_expired()
    deps.practice.purge_expired()
    quota_stale = await deps.repo.quota_sweep(now - STALE_HOLD_AFTER)
    report = MaintenanceReport(
        purge.expired_sessions,
        purge.idempotency_keys,
        deleted,
        stale,
        purge.expired_runs,
        quota_stale,
    )
    if (
        any((purge.expired_sessions, purge.idempotency_keys, deleted, stale, purge.expired_runs))
        or quota_stale
    ):
        log.info(
            "maintenance",
            expired_sessions=report.expired_sessions,
            idempotency_keys=report.idempotency_keys,
            objects_deleted=report.objects_deleted,
            stale_holds=report.stale_holds,
            expired_runs=report.expired_runs,
            stale_quota_holds=report.stale_quota_holds,
        )
    return report


async def run_forever(deps: Deps, interval_s: float) -> None:
    while True:
        try:
            await run_once(deps)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep housekeeping alive; next pass retries
            log.warning("maintenance_failed", error=type(exc).__name__)
        await asyncio.sleep(interval_s)
