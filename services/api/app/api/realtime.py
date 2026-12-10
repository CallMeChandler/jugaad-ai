"""Realtime WebSocket gateway: `/v1/realtime/{session_id}`.

Protocol: the first client message must be `session.auth` carrying a one-use
ticket from POST /v1/sessions/{id}/connect (tickets never travel in URLs). After
auth the server replays buffered events after `last_server_seq` (or sends
`replay.gap` + `session.snapshot`), then streams live events.

Close codes: 4400 bad first message, 4401 auth failed, 4403 origin refused,
4408 auth/heartbeat timeout, 4409 session not connectable, 4429 rate limited,
1009 message too large.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.contracts.audio_frame import FrameError, decode_frame
from app.contracts.common import SessionMode, SessionStatus, Strict
from app.contracts.events import (
    Empty,
    ErrorEvent,
    QuestionAsk,
    QuestionCancel,
    ReplayGap,
    SessionAck,
    SessionAuth,
    SessionStart,
    TranscriptEdit,
    parse_client_event,
)
from app.deps import Deps
from app.errors import ApiError
from app.observability import get_logger
from app.sessions.runtime import SessionRuntime

router = APIRouter()
log = get_logger("realtime")


class _RateLimiter:
    def __init__(self, per_second: float, burst: float) -> None:
        self.rate = per_second
        self.capacity = burst
        self.tokens = burst
        self.updated = time.monotonic()

    def allow(self, cost: float = 1.0) -> bool:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= cost:
            self.tokens -= cost
            return True
        return False


class _Connection:
    def __init__(self, ws: WebSocket, runtime: SessionRuntime) -> None:
        self.ws = ws
        self.runtime = runtime
        self.send_lock = asyncio.Lock()
        self.last_sent = 0

    async def send_raw(self, text: str) -> None:
        async with self.send_lock:
            await self.ws.send_text(text)

    async def send_error(self, code: str, message: str, retryable: bool = False) -> None:
        await self.send_raw(
            self.runtime.log.oneshot(
                "error",
                ErrorEvent(code=code, message=message, retryable=retryable),
                self.last_sent,
            )
        )

    async def writer(self) -> None:
        log_ = self.runtime.log
        while True:
            changed = log_.changed()
            items, gap = log_.since(self.last_sent)
            if gap is not None:
                first_available = items[0][0] if items else log_.seq + 1
                self.last_sent = first_available - 1
                await self.send_raw(
                    log_.oneshot(
                        "replay.gap",
                        ReplayGap(first_missing_seq=gap, last_missing_seq=first_available - 1),
                        self.last_sent,
                    )
                )
                await self.send_raw(
                    log_.oneshot("session.snapshot", self.runtime.snapshot(), self.last_sent)
                )
            for seq, text in items:
                await self.send_raw(text)
                self.last_sent = seq
            if log_.closed:
                return
            if not items:
                await changed.wait()


_AUDIO_ROLE_EVENTS = frozenset({"ping"})


async def _dispatch(conn: _Connection, type_: str, payload: Strict) -> None:
    runtime = conn.runtime
    if type_ == "ping":
        runtime.last_seen = time.monotonic()
        await conn.send_raw(runtime.log.oneshot("pong", Empty(), conn.last_sent))
    elif type_ == "session.ack":
        assert isinstance(payload, SessionAck)
        runtime.last_seen = time.monotonic()
    elif type_ == "session.start":
        assert isinstance(payload, SessionStart)
        await runtime.start(list(dict.fromkeys(payload.sources)))
    elif type_ == "session.pause":
        await runtime.pause()
    elif type_ == "session.resume":
        await runtime.resume()
    elif type_ == "session.stop":
        await runtime.stop("stopped_by_user")
    elif type_ == "question.ask":
        assert isinstance(payload, QuestionAsk)
        if len(payload.text) > runtime.deps.settings.max_question_chars:
            raise ApiError(422, "validation_error", "Question is too long.")
        await runtime.ask(payload)
    elif type_ == "question.cancel":
        assert isinstance(payload, QuestionCancel)
        runtime.cancel(payload.question_id, payload.revision)
    elif type_ == "transcript.edit":
        assert isinstance(payload, TranscriptEdit)
        await runtime.edit_transcript(payload)
    elif type_ == "session.auth":
        raise ApiError(400, "already_authenticated", "Socket is already authenticated.")


@router.websocket("/v1/realtime/{session_id}")
async def realtime(ws: WebSocket, session_id: UUID) -> None:
    deps: Deps = ws.app.state.deps
    settings = deps.settings
    origin = ws.headers.get("origin")
    if origin is not None and origin not in settings.cors_origins:
        await ws.close(code=4403)
        return
    await ws.accept()

    # ---- authenticate (first message, bounded wait) ----
    try:
        first = await asyncio.wait_for(ws.receive_text(), timeout=settings.ws_auth_timeout_s)
    except (TimeoutError, WebSocketDisconnect, KeyError, RuntimeError):
        with contextlib.suppress(Exception):
            await ws.close(code=4408)
        return
    if len(first.encode()) > settings.ws_max_text_bytes:
        await ws.close(code=1009)
        return
    try:
        env = parse_client_event(first)
    except ValidationError:
        await ws.close(code=4400)
        return
    payload = env.payload  # type: ignore[attr-defined]
    if env.type != "session.auth" or env.session_id != session_id:  # type: ignore[attr-defined]
        await ws.close(code=4400)
        return
    assert isinstance(payload, SessionAuth)
    user_id = deps.manager.redeem_ticket(payload.ticket, session_id)
    if user_id is None:
        await ws.close(code=4401)
        return
    user = await deps.repo.get_user(user_id)
    record = await deps.repo.get_session(user_id, session_id) if user else None
    if user is None or record is None:
        await ws.close(code=4401)
        return
    if record.mode == SessionMode.RESTRICTED or record.status in (
        SessionStatus.ENDED,
        SessionStatus.FAILED,
        SessionStatus.CREATED,
    ):
        await ws.close(code=4409)
        return

    runtime = deps.manager.ensure(record, user)
    conn = _Connection(ws, runtime)
    audio_only = payload.role == "audio"
    writer: asyncio.Task[None] | None = None
    if audio_only:
        # Errors still reach the uplink as one-shots; the event log is not streamed.
        conn.last_sent = runtime.log.seq
    else:
        conn.last_sent = payload.last_server_seq or 0
        runtime.on_connect()
        if runtime.log.seq == 0 or payload.last_server_seq is None:
            runtime.emit_state("connected")
        writer = asyncio.create_task(conn.writer(), name=f"ws-writer-{session_id}")
    messages = _RateLimiter(settings.max_messages_per_second, settings.max_messages_per_second * 2)
    # Audio budget: 2 sources × 32 kB/s plus headroom.
    audio_bytes = _RateLimiter(96_000, 192_000)
    log.info("ws_connected", session_id=str(session_id), role=payload.role)
    try:
        while True:
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=settings.heartbeat_timeout_s)
            except TimeoutError:
                await ws.close(code=4408)
                break
            if message["type"] == "websocket.disconnect":
                break
            runtime.last_seen = time.monotonic()
            data_bytes = message.get("bytes")
            data_text = message.get("text")
            if not messages.allow():
                await conn.send_error("rate_limited", "Too many messages.", retryable=True)
                await ws.close(code=4429)
                break
            if data_bytes is not None:
                if len(data_bytes) > settings.ws_max_binary_bytes:
                    await ws.close(code=1009)
                    break
                if not audio_bytes.allow(len(data_bytes)):
                    await conn.send_error("audio_rate_limited", "Audio exceeds the allowed rate.")
                    continue
                try:
                    frame = decode_frame(data_bytes)
                    await runtime.ingest_audio(frame)
                except FrameError:
                    await conn.send_error("bad_audio_frame", "Malformed audio frame.")
                except ApiError as exc:
                    await conn.send_error(exc.code, exc.message, exc.retryable)
                continue
            if data_text is None:
                continue
            if len(data_text.encode()) > settings.ws_max_text_bytes:
                await ws.close(code=1009)
                break
            try:
                env = parse_client_event(data_text)
            except ValidationError as exc:
                fields = sorted({".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()})
                await conn.send_error("invalid_event", "Invalid event: " + ", ".join(fields[:5]))
                continue
            if env.session_id != session_id:  # type: ignore[attr-defined]
                await conn.send_error("invalid_event", "Event is for a different session.")
                continue
            if audio_only and env.type not in _AUDIO_ROLE_EVENTS:  # type: ignore[attr-defined]
                await conn.send_error("forbidden_for_role", "Audio uplink may only send frames.")
                continue
            try:
                await _dispatch(conn, env.type, env.payload)  # type: ignore[attr-defined]
            except ApiError as exc:
                await conn.send_error(exc.code, exc.message, exc.retryable)
    except WebSocketDisconnect:
        pass
    finally:
        if writer is not None:
            writer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await writer
            runtime.on_disconnect()
        log.info("ws_disconnected", session_id=str(session_id), role=payload.role)
