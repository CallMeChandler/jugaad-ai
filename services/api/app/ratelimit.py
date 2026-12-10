"""Per-user, per-action fixed-window rate limits (in-process, bounded).

This protects one API process from bursts (snapshots, code runs, GitHub imports).
It is not a global limit across replicas: the shared limits that must hold across
processes (plan quotas, operator budget, active sessions) live in the database.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from collections.abc import Callable
from uuid import UUID

from app.errors import ApiError

MAX_KEYS = 100_000


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._windows: OrderedDict[tuple[str, UUID], tuple[float, int]] = OrderedDict()

    def retry_after(self, action: str, user_id: UUID, limit: int, window_s: float) -> float:
        """Count one hit; return 0 if allowed, else seconds until the window resets."""
        now = self._clock()
        key = (action, user_id)
        start, count = self._windows.get(key, (now, 0))
        if now - start >= window_s:
            start, count = now, 0
        if count >= limit:
            return window_s - (now - start)
        self._windows[key] = (start, count + 1)
        self._windows.move_to_end(key)
        while len(self._windows) > MAX_KEYS:
            self._windows.popitem(last=False)
        return 0.0

    def check(self, action: str, user_id: UUID, limit: int, window_s: float) -> None:
        wait = self.retry_after(action, user_id, limit, window_s)
        if wait > 0:
            from app import metrics

            metrics.RATE_LIMITED.labels(action).inc()
            raise ApiError(
                429,
                "rate_limited",
                f"Too many requests. Try again in {math.ceil(wait)} s.",
                retryable=True,
            )
