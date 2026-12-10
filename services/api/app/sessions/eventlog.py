"""Bounded per-session event log with monotonic server sequence numbers.

Every outbound event is appended here; connection writers stream from it. This
gives replay on reconnect (bounded window) and natural backpressure handling: a
slow client that falls behind the window receives `replay.gap` + a snapshot
instead of unbounded buffering. Private audio is never placed in the log.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from uuid import UUID, uuid4

from app.contracts.common import PROTOCOL_VERSION, Strict
from app.contracts.events import SERVER_PAYLOADS


def now_ms() -> int:
    return int(time.time() * 1000)


class EventLog:
    def __init__(self, session_id: UUID, maxlen: int) -> None:
        self.session_id = session_id
        self.seq = 0
        self._buffer: deque[tuple[int, str]] = deque(maxlen=maxlen)
        self._changed = asyncio.Event()
        self.closed = False

    def _envelope(self, type_: str, payload: Strict, seq: int) -> str:
        expected = SERVER_PAYLOADS[type_]
        if not isinstance(payload, expected):
            raise TypeError(f"payload for {type_} must be {expected.__name__}")
        return json.dumps(
            {
                "v": PROTOCOL_VERSION,
                "type": type_,
                "event_id": str(uuid4()),
                "session_id": str(self.session_id),
                "seq": seq,
                "server_ts": now_ms(),
                "payload": payload.model_dump(mode="json"),
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def emit(self, type_: str, payload: Strict) -> int:
        self.seq += 1
        self._buffer.append((self.seq, self._envelope(type_, payload, self.seq)))
        self._signal()
        return self.seq

    def oneshot(self, type_: str, payload: Strict, seq: int) -> str:
        """Per-connection event (pong, error reply, snapshot, gap): not buffered.

        `seq` must be the last sequence actually delivered to that connection, so a
        client acking it never skips buffered events it has not received yet.
        """
        return self._envelope(type_, payload, seq)

    def since(self, after: int) -> tuple[list[tuple[int, str]], int | None]:
        """Events with seq > after, plus the first missing seq if the window was exceeded."""
        if not self._buffer:
            return [], None
        first = self._buffer[0][0]
        gap = after + 1 if after + 1 < first else None
        return [item for item in self._buffer if item[0] > after], gap

    def changed(self) -> asyncio.Event:
        return self._changed

    def close(self) -> None:
        self.closed = True
        self._signal()

    def _signal(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()
