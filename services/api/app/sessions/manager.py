"""Session runtime registry, one-use socket tickets and the janitor loop."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.contracts.common import SessionStatus
from app.deps import Deps
from app.observability import get_logger
from app.sessions.runtime import RuntimeOptions, SessionRuntime
from app.storage.models import SessionRecord, UserRecord

log = get_logger("manager")


@dataclass(slots=True)
class _Ticket:
    user_id: UUID
    session_id: UUID
    expires_at: float


def _hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


class SessionManager:
    def __init__(self, deps: Deps, options: RuntimeOptions | None = None) -> None:
        self.deps = deps
        self.options = options
        self.runtimes: dict[UUID, SessionRuntime] = {}
        self._ended_at: dict[UUID, float] = {}
        self._tickets: dict[str, _Ticket] = {}
        self._janitor: asyncio.Task[None] | None = None

    # ------------------------------------------------------------- tickets

    def issue_ticket(self, user_id: UUID, session_id: UUID) -> tuple[str, datetime]:
        self._purge_tickets()
        ticket = secrets.token_urlsafe(32)
        ttl = self.deps.settings.ticket_ttl_s
        self._tickets[_hash(ticket)] = _Ticket(user_id, session_id, time.monotonic() + ttl)
        return ticket, datetime.now(UTC) + timedelta(seconds=ttl)

    def redeem_ticket(self, ticket: str, session_id: UUID) -> UUID | None:
        """One-use: the ticket is removed whether or not it matches."""
        entry = self._tickets.pop(_hash(ticket), None)
        if entry is None or entry.expires_at < time.monotonic():
            return None
        if entry.session_id != session_id:
            return None
        return entry.user_id

    def _purge_tickets(self) -> None:
        now = time.monotonic()
        for key in [k for k, t in self._tickets.items() if t.expires_at < now]:
            del self._tickets[key]

    # ------------------------------------------------------------- runtimes

    def get(self, session_id: UUID) -> SessionRuntime | None:
        return self.runtimes.get(session_id)

    def runtimes_for(self, user_id: UUID) -> list[SessionRuntime]:
        return [r for r in self.runtimes.values() if r.user.id == user_id and not r.disposed]

    def ensure(self, record: SessionRecord, user: UserRecord) -> SessionRuntime:
        runtime = self.runtimes.get(record.id)
        if runtime is None or runtime.disposed:
            runtime = SessionRuntime(record, user, self.deps, self.options)
            self.runtimes[record.id] = runtime
        return runtime

    async def end(self, record: SessionRecord) -> None:
        runtime = self.runtimes.get(record.id)
        if runtime is not None:
            await runtime.stop("ended")
            self._ended_at[record.id] = time.monotonic()
        elif record.status not in (SessionStatus.ENDED, SessionStatus.FAILED):
            record.status = SessionStatus.ENDED
            record.ended_at = datetime.now(UTC)
            await self.deps.repo.update_session(record)
        await self.deps.byok.clear(record.id)

    async def discard(self, session_id: UUID) -> None:
        runtime = self.runtimes.pop(session_id, None)
        self._ended_at.pop(session_id, None)
        if runtime is not None:
            await runtime.dispose()
        await self.deps.byok.clear(session_id)

    # ------------------------------------------------------------- janitor

    def start(self) -> None:
        if self._janitor is None:
            self._janitor = asyncio.create_task(self._janitor_loop(), name="session-janitor")

    async def shutdown(self) -> None:
        if self._janitor is not None:
            self._janitor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._janitor
            self._janitor = None
        for session_id in list(self.runtimes):
            await self.discard(session_id)

    async def sweep(self) -> None:
        s = self.deps.settings
        now = time.monotonic()
        self._purge_tickets()
        for sid, runtime in list(self.runtimes.items()):
            status = runtime.status
            # Any live runtime with no client past the grace period is ended: not
            # only RECONNECTING (dropped while running) but also READY or PAUSED
            # sessions whose client went away, which would otherwise stay in
            # memory indefinitely.
            if (
                runtime.connected == 0
                and status not in (SessionStatus.ENDED, SessionStatus.FAILED)
                and now - runtime.last_seen > s.reconnect_grace_s
            ):
                log.info("session_reconnect_expired", session_id=str(sid), status=str(status))
                await runtime.stop("reconnect_timeout")
                self._ended_at[sid] = now
            if (
                status in (SessionStatus.RUNNING, SessionStatus.PAUSED)
                and runtime.record.started_at
            ):
                age = (datetime.now(UTC) - runtime.record.started_at).total_seconds()
                if age > s.max_session_duration_s:
                    await runtime.stop("max_duration")
                    self._ended_at[sid] = now
            if runtime.status in (SessionStatus.ENDED, SessionStatus.FAILED):
                self._ended_at.setdefault(sid, now)
                if now - self._ended_at[sid] > s.unsaved_session_ttl_s and runtime.connected == 0:
                    await self.discard(sid)

    async def _janitor_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await self.sweep()
            except Exception as exc:
                log.error("janitor_error", error_type=type(exc).__name__)
