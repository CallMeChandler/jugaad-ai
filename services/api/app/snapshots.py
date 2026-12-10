"""Explicitly submitted screen snapshots: validation, isolated sanitizing, ephemeral store.

Privacy rules (docs/API_DATA.md "Screenshot: transient with explicit submission,
no storage by default"):

* A snapshot exists only because the user picked an image, previewed it and
  pressed Attach. The server never requests or schedules captures.
* Bytes are re-encoded in a resource-limited child process (metadata dropped,
  downsized) before anything else touches them.
* Snapshots live only in this process's memory, bounded per session and
  globally, expire after `ttl`, and are dropped when the session ends or is
  deleted. They are never written to the database or object store, even for
  sessions that save content, and never logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import resource
import sys
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from app.errors import ApiError
from app.storage.models import utcnow

_API_ROOT = Path(__file__).resolve().parents[1]

SANITIZE_TIMEOUT_S = 15.0
SANITIZE_MEMORY_BYTES = 1024 * 1024 * 1024
SANITIZE_CPU_SECONDS = 10
SANITIZED_MAX_BYTES = 6 * 1024 * 1024

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


def sniff_image(data: bytes) -> str:
    """Return the MIME type from magic bytes; the client-declared type is ignored."""
    for magic, mime in _SIGNATURES:
        if data.startswith(magic):
            return mime
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ApiError(415, "unsupported_type", "Snapshots must be PNG, JPEG or WebP images.")


ImageMime = Literal["image/png", "image/jpeg"]


@dataclass(frozen=True, slots=True)
class SanitizedImage:
    data: bytes
    mime: ImageMime
    width: int
    height: int


def _limit_child() -> None:  # pragma: no cover - runs in the child process
    resource.setrlimit(resource.RLIMIT_AS, (SANITIZE_MEMORY_BYTES, SANITIZE_MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (SANITIZE_CPU_SECONDS, SANITIZE_CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


async def sanitize_isolated(data: bytes) -> SanitizedImage:
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"}
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        f"import sys; sys.path.insert(0, {str(_API_ROOT)!r}); "
        "from app.image_worker import main; main()",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
        cwd=str(_API_ROOT),
        preexec_fn=_limit_child,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), timeout=SANITIZE_TIMEOUT_S)
    except TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise ApiError(422, "image_timeout", "The image took too long to process.") from exc
    header, sep, body = out.partition(b"\n")
    if proc.returncode != 0 or not sep:
        raise ApiError(422, "image_invalid", "The image could not be read.")
    try:
        meta = json.loads(header)
    except json.JSONDecodeError as exc:
        raise ApiError(422, "image_invalid", "The image could not be read.") from exc
    if "error" in meta:
        code = "image_too_large" if meta["error"] == "image_too_large" else "image_invalid"
        message = (
            "The image has too many pixels."
            if code == "image_too_large"
            else "The image could not be read."
        )
        raise ApiError(422, code, message)
    raw_mime = str(meta.get("mime"))
    width, height = int(meta.get("width", 0)), int(meta.get("height", 0))
    mime: ImageMime = "image/png" if raw_mime == "image/png" else "image/jpeg"
    if (
        raw_mime not in ("image/png", "image/jpeg")
        or not body
        or len(body) > SANITIZED_MAX_BYTES
        or not (0 < width <= 4096 and 0 < height <= 4096)
    ):
        raise ApiError(422, "image_invalid", "The image could not be read.")
    return SanitizedImage(body, mime, width, height)


@dataclass(frozen=True, slots=True)
class Snapshot:
    id: UUID
    user_id: UUID
    session_id: UUID
    image: SanitizedImage
    created_at: datetime
    expires_at: datetime

    @property
    def size(self) -> int:
        return len(self.image.data)


class SnapshotStore:
    """Bounded, expiring, in-memory snapshot holder (never persisted)."""

    def __init__(
        self,
        ttl: timedelta = timedelta(minutes=15),
        per_session: int = 3,
        max_total_bytes: int = 64 * 1024 * 1024,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.ttl = ttl
        self.per_session = per_session
        self.max_total_bytes = max_total_bytes
        self.clock = clock
        self._items: OrderedDict[UUID, Snapshot] = OrderedDict()  # oldest first
        self._bytes = 0
        # Bounds concurrent sanitizer processes (each may use up to 1 GiB / 10 s CPU).
        self.sanitize_slots = asyncio.Semaphore(2)

    def __len__(self) -> int:
        return len(self._items)

    @property
    def total_bytes(self) -> int:
        return self._bytes

    def _remove(self, snapshot_id: UUID) -> None:
        item = self._items.pop(snapshot_id, None)
        if item is not None:
            self._bytes -= item.size

    def purge_expired(self) -> int:
        now = self.clock()
        expired = [k for k, v in self._items.items() if v.expires_at <= now]
        for key in expired:
            self._remove(key)
        return len(expired)

    def add(self, user_id: UUID, session_id: UUID, image: SanitizedImage) -> Snapshot:
        self.purge_expired()
        now = self.clock()
        snap = Snapshot(uuid4(), user_id, session_id, image, now, now + self.ttl)
        own = [k for k, v in self._items.items() if v.session_id == session_id]
        for key in own[: max(0, len(own) - self.per_session + 1)]:
            self._remove(key)
        self._items[snap.id] = snap
        self._bytes += snap.size
        while self._bytes > self.max_total_bytes and len(self._items) > 1:
            oldest = next(iter(self._items))
            if oldest == snap.id:
                break
            self._remove(oldest)
        return snap

    def get(self, user_id: UUID, session_id: UUID, snapshot_id: UUID) -> Snapshot | None:
        self.purge_expired()
        snap = self._items.get(snapshot_id)
        if snap is None or snap.user_id != user_id or snap.session_id != session_id:
            return None
        return snap

    def delete(self, user_id: UUID, session_id: UUID, snapshot_id: UUID) -> bool:
        if self.get(user_id, session_id, snapshot_id) is None:
            return False
        self._remove(snapshot_id)
        return True

    def drop_session(self, session_id: UUID) -> int:
        keys = [k for k, v in self._items.items() if v.session_id == session_id]
        for key in keys:
            self._remove(key)
        return len(keys)
