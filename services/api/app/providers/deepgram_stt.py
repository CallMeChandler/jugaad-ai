"""Deepgram live speech-to-text adapter (real mode only).

Protocol per the official docs (checked 2026-12-08):
https://developers.deepgram.com/reference/speech-to-text/listen-streaming
- `wss://api.deepgram.com/v1/listen`, header `Authorization: Token <key>`.
- Raw PCM: `encoding=linear16&sample_rate=16000&channels=1`.
- `interim_results=true` + `endpointing=<ms>` + `utterance_end_ms` (needs interim results).
- Server messages: `Results` (`is_final`, `speech_final`, `start`, `duration`,
  `channel.alternatives[0].transcript`), `UtteranceEnd`, `Metadata`, `Error`.
- Client control: `{"type":"KeepAlive"}` every 3–5 s when idle (server closes
  after ~10–12 s without data), `{"type":"CloseStream"}` to flush and close.

Utterance assembly: `is_final` fragments are accumulated and emitted as one
final when `speech_final` or `UtteranceEnd` arrives, so question detection sees
whole utterances. Partials show accumulated finals + the current interim.

The key is only ever placed in the Authorization header; it never appears in
URLs, logs or errors.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from pydantic import SecretStr
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from app.contracts.audio_frame import AudioFrame
from app.contracts.common import AudioSource, ProviderMode
from app.observability import StructuredLogger
from app.providers.base import ProviderError, SttEvent, SttGap, SttResult

log = StructuredLogger("app.providers.deepgram")

DEFAULT_URL = "wss://api.deepgram.com/v1/listen"
SAMPLE_RATE = 16_000
BYTES_PER_MS = SAMPLE_RATE * 2 // 1000  # s16 mono


@dataclass(frozen=True, slots=True)
class DeepgramOptions:
    url: str = DEFAULT_URL
    endpointing_ms: int = 300
    utterance_end_ms: int = 1000
    keepalive_s: float = 4.0
    connect_timeout_s: float = 10.0
    close_timeout_s: float = 3.0
    reconnect_delays_s: tuple[float, ...] = (0.25, 1.0, 2.0)
    replay_buffer_ms: int = 5000
    results_queue: int = 256


def listen_url(opts: DeepgramOptions, model: str, language: str) -> str:
    params = {
        "model": model,
        "language": language,
        "encoding": "linear16",
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
        "interim_results": "true",
        "endpointing": opts.endpointing_ms,
        "utterance_end_ms": opts.utterance_end_ms,
        "smart_format": "true",
        "punctuate": "true",
    }
    return f"{opts.url}?{urlencode(params)}"


class DeepgramStream:
    def __init__(
        self,
        api_key: SecretStr,
        url: str,
        opts: DeepgramOptions,
        connector: Callable[..., Any] = connect,
    ) -> None:
        self._key = api_key
        self._url = url
        self._opts = opts
        self._connect = connector
        self._ws: ClientConnection | None = None
        self._queue: asyncio.Queue[SttEvent | ProviderError | None] = asyncio.Queue(
            maxsize=opts.results_queue
        )
        self._send_lock = asyncio.Lock()
        self._closing = False
        self._closed = asyncio.Event()
        self._recv_task: asyncio.Task[None] | None = None
        self._keepalive_task: asyncio.Task[None] | None = None
        self._last_send = time.monotonic()
        # Audio time bookkeeping (ms of audio delivered to Deepgram so far).
        self._sent_ms = 0.0
        self._conn_offset_ms = 0.0
        # Frames held while reconnecting (bounded; oldest dropped → SttGap).
        self._pending: deque[bytes] = deque()
        self._pending_ms = 0.0
        self._gap_start: int | None = None  # coalesced drop window for this outage
        self._gap_end = 0
        self._reconnecting = False
        # Consecutive reconnect attempts; reset only when the server sends data, so a
        # server that accepts and immediately drops us cannot cause an endless loop.
        self._attempt = 0
        # Latency: audio-time lag between an utterance's end and its final arriving
        # (how far behind live audio finals are). Content-free, safe to log.
        self.stats: dict[str, float] = {
            "finals": 0,
            "max_final_lag_ms": 0.0,
            "last_final_lag_ms": 0.0,
        }
        # Utterance assembly.
        self._acc: list[str] = []
        self._acc_start: int | None = None
        self._acc_end = 0

    # ------------------------------------------------------------ connection

    async def connect(self) -> None:
        self._ws = await self._open()
        self._conn_offset_ms = self._sent_ms
        self._recv_task = asyncio.create_task(self._receive_loop(), name="deepgram-recv")
        self._keepalive_task = asyncio.create_task(self._keepalive_loop(), name="deepgram-ka")

    async def _open(self) -> ClientConnection:
        try:
            ws: ClientConnection = await self._connect(
                self._url,
                additional_headers={"Authorization": f"Token {self._key.get_secret_value()}"},
                open_timeout=self._opts.connect_timeout_s,
                compression=None,
                user_agent_header="jugaad-api",
                max_size=2**20,
            )
            return ws
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise ProviderError(
                    "stt_auth_failed", "Deepgram rejected the API key.", retryable=False
                ) from None
            if status == 400:
                raise ProviderError(
                    "stt_bad_request",
                    "Deepgram rejected the stream parameters (check JUGAAD_DEEPGRAM_MODEL).",
                    retryable=False,
                ) from None
            raise ProviderError(
                "stt_unavailable", f"Deepgram returned HTTP {status}.", retryable=True
            ) from None
        except (TimeoutError, OSError, WebSocketException) as exc:
            raise ProviderError(
                "stt_unavailable", f"Cannot reach Deepgram ({type(exc).__name__}).", retryable=True
            ) from None

    async def _reconnect(self) -> bool:
        """Reconnect with bounded backoff, replaying buffered audio. False if it gave up."""
        self._reconnecting = True
        self._flush_utterance()
        try:
            delays = self._opts.reconnect_delays_s
            while self._attempt < len(delays):
                delay = delays[self._attempt]
                self._attempt += 1
                if self._closing:
                    return False
                await asyncio.sleep(delay)
                try:
                    ws = await self._open()
                except ProviderError as exc:
                    if not exc.retryable:
                        await self._push(exc)
                        return False
                    log.warning("deepgram_reconnect_failed", code=exc.code)
                    continue
                self._ws = ws
                self._conn_offset_ms = self._sent_ms
                async with self._send_lock:
                    while self._pending:
                        chunk = self._pending.popleft()
                        await ws.send(chunk)
                        self._sent_ms += len(chunk) / BYTES_PER_MS
                    self._pending_ms = 0
                    self._last_send = time.monotonic()
                log.info("deepgram_reconnected")
                return True
            await self._push(
                ProviderError(
                    "stt_unavailable",
                    "Lost connection to Deepgram; retries exhausted.",
                    retryable=True,
                )
            )
            return False
        finally:
            self._reconnecting = False
            self._emit_gap()

    # ------------------------------------------------------------ sending

    async def send(self, frame: AudioFrame) -> None:
        if self._closing:
            return
        payload = frame.payload
        if self._reconnecting or self._ws is None:
            self._buffer(payload)
            return
        async with self._send_lock:
            try:
                await self._ws.send(payload)
            except ConnectionClosed:
                self._buffer(payload)
                return
            self._sent_ms += len(payload) / BYTES_PER_MS
            self._last_send = time.monotonic()

    def _buffer(self, payload: bytes) -> None:
        ms = len(payload) / BYTES_PER_MS
        self._pending.append(payload)
        self._pending_ms += ms
        dropped_ms = 0.0
        while self._pending_ms > self._opts.replay_buffer_ms and self._pending:
            old = self._pending.popleft()
            d = len(old) / BYTES_PER_MS
            self._pending_ms -= d
            dropped_ms += d
        if dropped_ms:
            # Dropped audio never reaches Deepgram; keep it on the timeline and report
            # one coalesced gap when the outage ends (see _emit_gap).
            if self._gap_start is None:
                self._gap_start = int(self._sent_ms)
            self._sent_ms += dropped_ms
            self._gap_end = int(self._sent_ms)

    def _emit_gap(self) -> None:
        if self._gap_start is not None:
            self._try_push(SttGap(self._gap_start, self._gap_end, "provider_reconnect"))
            self._gap_start = None

    async def _keepalive_loop(self) -> None:
        msg = json.dumps({"type": "KeepAlive"})
        while not self._closing:
            await asyncio.sleep(self._opts.keepalive_s / 2)
            if self._reconnecting or self._ws is None:
                continue
            if time.monotonic() - self._last_send >= self._opts.keepalive_s:
                async with self._send_lock:
                    with contextlib.suppress(ConnectionClosed):
                        await self._ws.send(msg)
                        self._last_send = time.monotonic()

    # ------------------------------------------------------------ receiving

    async def _receive_loop(self) -> None:
        try:
            while True:
                ws = self._ws
                if ws is None:
                    return
                try:
                    async for raw in ws:
                        if isinstance(raw, str):
                            await self._handle(raw)
                except ConnectionClosed:
                    pass
                if self._closing:
                    return
                log.warning("deepgram_connection_lost")
                if not await self._reconnect():
                    return
        finally:
            self._flush_utterance()
            self._emit_gap()
            self._closed.set()
            await self._push(None)

    async def _handle(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        self._attempt = 0
        kind = msg.get("type")
        if kind == "Results":
            self._on_results(msg)
        elif kind == "UtteranceEnd":
            self._flush_utterance()
        elif kind == "Error":
            # Description may echo client input; log only the variant.
            log.warning("deepgram_error", variant=str(msg.get("variant", "unknown")))

    def _on_results(self, msg: dict[str, Any]) -> None:
        try:
            alt = msg["channel"]["alternatives"][0]
            text = str(alt.get("transcript", "")).strip()
            start_ms = int(self._conn_offset_ms + float(msg.get("start", 0)) * 1000)
            end_ms = int(
                self._conn_offset_ms
                + (float(msg.get("start", 0)) + float(msg.get("duration", 0))) * 1000
            )
        except (KeyError, IndexError, TypeError, ValueError):
            return
        if msg.get("is_final"):
            if text:
                if self._acc_start is None:
                    self._acc_start = start_ms
                self._acc.append(text)
                self._acc_end = end_ms
            if msg.get("speech_final"):
                self._flush_utterance()
            elif text:
                self._emit_partial("")
        elif text:
            if self._acc_start is None:
                self._emit(SttResult(False, text, start_ms, end_ms))
            else:
                self._emit_partial(text, end_ms)

    def _emit_partial(self, interim: str, end_ms: int | None = None) -> None:
        text = " ".join([*self._acc, interim]).strip()
        if text and self._acc_start is not None:
            self._emit(SttResult(False, text, self._acc_start, end_ms or self._acc_end))

    def _flush_utterance(self) -> None:
        if self._acc and self._acc_start is not None:
            lag = max(0.0, self._sent_ms - self._acc_end)
            self.stats["finals"] += 1
            self.stats["last_final_lag_ms"] = lag
            self.stats["max_final_lag_ms"] = max(self.stats["max_final_lag_ms"], lag)
            log.info(
                "deepgram_final", lag_ms=round(lag), words=sum(len(t.split()) for t in self._acc)
            )
            self._emit(SttResult(True, " ".join(self._acc), self._acc_start, self._acc_end))
        self._acc = []
        self._acc_start = None

    def _emit(self, result: SttEvent) -> None:
        self._try_push(result)

    def _try_push(self, item: SttEvent) -> None:
        # Bounded: when the consumer lags, drop partials (never finals or gaps).
        if self._queue.full():
            if isinstance(item, SttResult) and not item.is_final:
                return
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
        self._queue.put_nowait(item)

    async def _push(self, item: SttEvent | ProviderError | None) -> None:
        if self._queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._queue.get_nowait()
        await self._queue.put(item)

    async def results(self) -> AsyncIterator[SttEvent]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if isinstance(item, ProviderError):
                raise item
            yield item

    # ------------------------------------------------------------ shutdown

    async def close(self) -> None:
        """Flush (CloseStream → trailing finals) then close. Idempotent, bounded."""
        if self._closing:
            return
        self._closing = True
        if self._keepalive_task is not None:
            self._keepalive_task.cancel()
        ws = self._ws
        if ws is not None:
            async with self._send_lock:
                with contextlib.suppress(ConnectionClosed):
                    await ws.send(json.dumps({"type": "CloseStream"}))
            try:
                await asyncio.wait_for(self._closed.wait(), timeout=self._opts.close_timeout_s)
            except TimeoutError:
                log.warning("deepgram_close_timeout")
            with contextlib.suppress(Exception):
                await ws.close()
        if self._recv_task is not None and not self._recv_task.done():
            self._recv_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._recv_task
        if not self._closed.is_set():
            self._flush_utterance()
            self._closed.set()
            await self._push(None)


class DeepgramStt:
    name = "deepgram"
    mode = ProviderMode.REAL

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        opts: DeepgramOptions | None = None,
        connector: Callable[..., Any] = connect,
    ) -> None:
        if not model:
            raise ValueError("Deepgram model must be configured explicitly")
        self._key = api_key
        self._model = model
        self._opts = opts or DeepgramOptions()
        self._connect = connector

    async def open(self, source: AudioSource, language: str) -> DeepgramStream:
        stream = DeepgramStream(
            self._key, listen_url(self._opts, self._model, language), self._opts, self._connect
        )
        await stream.connect()
        log.info("deepgram_stream_opened", source=source.value, model=self._model)
        return stream
