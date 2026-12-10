"""In-memory mock interview state, bounded and time-limited.

Unsaved practice answers live only here (like unsaved transcripts in a runtime) and
are dropped after `ttl` of inactivity, on session delete, or when the store is full.
Sessions with `save_content` are additionally persisted through the repository.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from app.contracts.practice import PracticeInterviewOut, PracticeReviewOut


@dataclass(slots=True)
class PracticeEntry:
    user_id: UUID
    interview: PracticeInterviewOut
    review: PracticeReviewOut | None = None
    touched: float = 0.0


class PracticeStore:
    def __init__(
        self,
        ttl: timedelta = timedelta(hours=2),
        max_entries: int = 1000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_s = ttl.total_seconds()
        self.max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[UUID, PracticeEntry] = OrderedDict()
        self._locks: dict[UUID, asyncio.Lock] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def session_lock(self, session_id: UUID) -> asyncio.Lock:
        """Serializes mutations of one session's interview (including creation)."""
        lock = self._locks.get(session_id)
        if lock is None:
            if len(self._locks) > self.max_entries * 2:
                for sid in [s for s, lk in self._locks.items() if not lk.locked()]:
                    if sid not in self._entries:
                        del self._locks[sid]
            lock = self._locks.setdefault(session_id, asyncio.Lock())
        return lock

    def get(self, user_id: UUID, session_id: UUID) -> PracticeEntry | None:
        entry = self._entries.get(session_id)
        if entry is None or entry.user_id != user_id:
            return None
        if self._clock() - entry.touched > self.ttl_s:
            self.drop(session_id)
            return None
        return entry

    def put(
        self,
        user_id: UUID,
        interview: PracticeInterviewOut,
        review: PracticeReviewOut | None = None,
    ) -> PracticeEntry:
        entry = PracticeEntry(user_id=user_id, interview=interview, review=review)
        self._entries[interview.session_id] = entry
        self.touch(entry)
        while len(self._entries) > self.max_entries:
            oldest, _ = self._entries.popitem(last=False)
            self._locks.pop(oldest, None)
        return entry

    def touch(self, entry: PracticeEntry) -> None:
        entry.touched = self._clock()
        self._entries.move_to_end(entry.interview.session_id)

    def drop(self, session_id: UUID) -> None:
        self._entries.pop(session_id, None)

    def purge_expired(self) -> int:
        now = self._clock()
        expired = [sid for sid, e in self._entries.items() if now - e.touched > self.ttl_s]
        for sid in expired:
            self.drop(sid)
        return len(expired)
