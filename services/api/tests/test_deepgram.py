"""Deepgram adapter against a local fake server that speaks the documented protocol.

Message shapes follow https://developers.deepgram.com/reference/speech-to-text/listen-streaming
(checked 2026-12-08). No network access and no real key are used.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr
from websockets.asyncio.server import Request, Response, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from app.contracts.audio_frame import AudioFrame
from app.contracts.common import AudioSource
from app.providers.base import ProviderError, SttEvent, SttGap, SttResult
from app.providers.deepgram_stt import DeepgramOptions, DeepgramStream, DeepgramStt

KEY = "dg-test-key-not-real"
FRAME = b"\x01\x00" * 1600  # 100 ms of s16 mono at 16 kHz


def results(
    text: str, start: float, duration: float, *, final: bool, speech_final: bool = False
) -> str:
    return json.dumps(
        {
            "type": "Results",
            "channel_index": [0, 1],
            "duration": duration,
            "start": start,
            "is_final": final,
            "speech_final": speech_final,
            "channel": {"alternatives": [{"transcript": text, "confidence": 0.98, "words": []}]},
            "metadata": {"request_id": "req-1", "model_info": {}, "model_uuid": "m"},
        }
    )


@dataclass
class Conn:
    path: str
    auth: str | None
    audio: bytearray = field(default_factory=bytearray)
    texts: list[str] = field(default_factory=list)


Script = Callable[[ServerConnection, Conn, int], Awaitable[None]]


class FakeDeepgram:
    def __init__(self, script: Script) -> None:
        self.script = script
        self.conns: list[Conn] = []
        self.port = 0

    def process_request(self, conn: ServerConnection, req: Request) -> Response | None:
        if req.headers.get("Authorization") != f"Token {KEY}":
            return conn.respond(HTTPStatus.UNAUTHORIZED, "bad key\n")
        return None

    async def handler(self, ws: ServerConnection) -> None:
        assert ws.request is not None
        c = Conn(ws.request.path, ws.request.headers.get("Authorization"))
        self.conns.append(c)
        await self.script(ws, c, len(self.conns) - 1)

    def options(self, **kw: Any) -> DeepgramOptions:
        base: dict[str, Any] = {
            "url": f"ws://127.0.0.1:{self.port}/v1/listen",
            "reconnect_delays_s": (0.01, 0.01, 0.01),
            "close_timeout_s": 2.0,
        }
        base.update(kw)
        return DeepgramOptions(**base)


async def recv_until(ws: ServerConnection, c: Conn, pred: Callable[[], bool]) -> None:
    """Record client frames until `pred()` holds (or the client goes away)."""
    while not pred():
        try:
            msg = await ws.recv()
        except ConnectionClosed:
            return
        if isinstance(msg, bytes):
            c.audio.extend(msg)
        else:
            c.texts.append(msg)


async def drain(ws: ServerConnection, c: Conn, _i: int = 0) -> None:
    await recv_until(ws, c, lambda: False)


@pytest.fixture
async def fake() -> AsyncIterator[Callable[[Script], Awaitable[FakeDeepgram]]]:
    servers: list[Any] = []

    async def start(script: Script) -> FakeDeepgram:
        fd = FakeDeepgram(script)
        server = await serve(fd.handler, "127.0.0.1", 0, process_request=fd.process_request)
        fd.port = next(iter(server.sockets)).getsockname()[1]
        servers.append(server)
        return fd

    yield start
    for s in servers:
        s.close()
        await s.wait_closed()


def frame(seq: int) -> AudioFrame:
    return AudioFrame(AudioSource.MIC, seq, seq * 100_000, FRAME)


async def collect(stream: DeepgramStream, n: int | None = None) -> list[SttEvent]:
    out: list[SttEvent] = []
    async for r in stream.results():
        out.append(r)
        if n is not None and len(out) >= n:
            break
    return out


async def test_query_parameters_and_header_auth(fake: Any) -> None:
    fd = await fake(drain)
    stt = DeepgramStt(SecretStr(KEY), "nova-3", fd.options())
    stream = await stt.open(AudioSource.MIC, "en")
    await stream.close()
    c = fd.conns[0]
    q = {k: v[0] for k, v in parse_qs(urlsplit(c.path).query).items()}
    assert q["encoding"] == "linear16"
    assert q["sample_rate"] == "16000"
    assert q["channels"] == "1"
    assert q["model"] == "nova-3"
    assert q["language"] == "en"
    assert q["interim_results"] == "true"
    assert q["utterance_end_ms"] == "1000"
    assert q["endpointing"] == "300"
    assert c.auth == f"Token {KEY}"
    assert KEY not in c.path, "key must never be in the URL"


async def test_fragments_assemble_into_one_utterance(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, _i: int) -> None:
        await recv_until(ws, c, lambda: len(c.audio) > 0)
        await ws.send(results("Tell me", 0.0, 0.5, final=False))
        await ws.send(results("Tell me about", 0.0, 1.0, final=True))
        await ws.send(results("a time you", 1.0, 0.5, final=False))
        await ws.send(results("a time you failed?", 1.0, 1.2, final=True, speech_final=True))
        await drain(ws, c)

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    await stream.send(frame(0))
    got = await asyncio.wait_for(collect(stream, 4), 5)
    await stream.close()
    assert [(r.is_final, r.text) for r in got if isinstance(r, SttResult)] == [
        (False, "Tell me"),
        (False, "Tell me about"),
        (False, "Tell me about a time you"),
        (True, "Tell me about a time you failed?"),
    ]
    final = got[-1]
    assert isinstance(final, SttResult)
    assert (final.start_ms, final.end_ms) == (0, 2200)


async def test_utterance_end_flushes_pending_fragments(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, _i: int) -> None:
        await recv_until(ws, c, lambda: len(c.audio) > 0)
        await ws.send(results("How would you", 0.0, 0.8, final=True))
        await ws.send(results("shard this table", 0.8, 0.9, final=True))
        await ws.send(json.dumps({"type": "UtteranceEnd", "channel": [0, 1], "last_word_end": 1.7}))
        await drain(ws, c)

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    await stream.send(frame(0))
    got = await asyncio.wait_for(collect(stream, 3), 5)
    await stream.close()
    finals = [r for r in got if isinstance(r, SttResult) and r.is_final]
    assert [f.text for f in finals] == ["How would you shard this table"]


async def test_close_sends_closestream_and_drains_trailing_final(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, _i: int) -> None:
        await recv_until(ws, c, lambda: any("CloseStream" in t for t in c.texts))
        await ws.send(results("Thanks, that's all.", 0.0, 1.0, final=True, speech_final=True))
        await ws.close()

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    await stream.send(frame(0))
    collector = asyncio.create_task(collect(stream))
    await stream.close()
    got = await asyncio.wait_for(collector, 5)
    assert json.loads(fd.conns[0].texts[-1]) == {"type": "CloseStream"}
    assert [r.text for r in got if isinstance(r, SttResult) and r.is_final] == [
        "Thanks, that's all."
    ]


async def test_bad_key_fails_fast_and_is_not_retryable(fake: Any) -> None:
    fd = await fake(drain)
    stt = DeepgramStt(SecretStr("wrong-key"), "nova-3", fd.options())
    with pytest.raises(ProviderError) as exc:
        await stt.open(AudioSource.MIC, "en")
    assert exc.value.code == "stt_auth_failed"
    assert exc.value.retryable is False
    assert "wrong-key" not in exc.value.message
    assert fd.conns == []


async def test_unreachable_is_retryable() -> None:
    opts = DeepgramOptions(url="ws://127.0.0.1:9/v1/listen", connect_timeout_s=1)
    with pytest.raises(ProviderError) as exc:
        await DeepgramStt(SecretStr(KEY), "nova-3", opts).open(AudioSource.MIC, "en")
    assert exc.value.retryable is True


async def test_reconnect_replays_buffer_and_keeps_timeline(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, i: int) -> None:
        if i == 0:
            await recv_until(ws, c, lambda: len(c.audio) >= 2 * len(FRAME))
            await ws.close(code=1011)
            return
        await recv_until(ws, c, lambda: len(c.audio) >= 3 * len(FRAME))
        # Deepgram's `start` is relative to this connection's audio.
        await ws.send(results("Second connection.", 0.0, 0.3, final=True, speech_final=True))
        await drain(ws, c)

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    for seq in range(5):
        await stream.send(frame(seq))
        await asyncio.sleep(0.02)
    got = await asyncio.wait_for(collect(stream, 1), 5)
    await stream.close()
    assert len(fd.conns) == 2
    total = len(fd.conns[0].audio) + len(fd.conns[1].audio)
    assert total == 5 * len(FRAME), "no audio lost across the reconnect"
    final = got[0]
    assert isinstance(final, SttResult)
    assert final.start_ms == 200, "offset by the 200 ms delivered on the first connection"


async def test_reconnect_overflow_reports_gap(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, i: int) -> None:
        if i == 0:
            await recv_until(ws, c, lambda: len(c.audio) >= len(FRAME))
            await ws.close(code=1011)
            return
        await drain(ws, c)

    fd = await fake(script)
    opts = fd.options(reconnect_delays_s=(0.4,), replay_buffer_ms=200)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", opts).open(AudioSource.MIC, "en")
    await stream.send(frame(0))
    await asyncio.sleep(0.1)  # server drops us; reconnect waits 0.4 s
    for seq in range(1, 6):
        await stream.send(frame(seq))  # 500 ms into a 200 ms buffer → 300 ms dropped
    got = await asyncio.wait_for(collect(stream, 1), 5)
    await stream.close()
    gap = got[0]
    assert isinstance(gap, SttGap)
    assert gap.reason == "provider_reconnect"
    assert gap.end_ms - gap.start_ms == 300


async def test_server_that_keeps_dropping_us_gives_up(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, _i: int) -> None:
        await ws.close(code=1011)

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    with pytest.raises(ProviderError) as exc:
        await asyncio.wait_for(collect(stream), 5)
    assert exc.value.code == "stt_unavailable"
    assert exc.value.retryable is True
    assert len(fd.conns) == 4  # initial + 3 bounded retries
    await stream.close()


async def test_keepalive_when_idle(fake: Any) -> None:
    fd = await fake(drain)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options(keepalive_s=0.2)).open(
        AudioSource.MIC, "en"
    )
    await asyncio.sleep(0.7)
    await stream.close()
    kinds = [json.loads(t)["type"] for t in fd.conns[0].texts]
    assert kinds.count("KeepAlive") >= 2
    assert kinds[-1] == "CloseStream"


def test_model_must_be_explicit() -> None:
    with pytest.raises(ValueError, match="explicitly"):
        DeepgramStt(SecretStr(KEY), "")


async def test_final_latency_is_measured_without_content(fake: Any) -> None:
    async def script(ws: ServerConnection, c: Conn, _i: int) -> None:
        await recv_until(ws, c, lambda: len(c.audio) >= 5 * len(FRAME))
        # Utterance ended at 0.3 s of audio; client has already sent 0.5 s → lag 200 ms.
        await ws.send(results("Hello there.", 0.0, 0.3, final=True, speech_final=True))
        await drain(ws, c)

    fd = await fake(script)
    stream = await DeepgramStt(SecretStr(KEY), "nova-3", fd.options()).open(AudioSource.MIC, "en")
    for seq in range(5):
        await stream.send(frame(seq))
    await asyncio.wait_for(collect(stream, 1), 5)
    await stream.close()
    assert stream.stats["finals"] == 1
    assert stream.stats["last_final_lag_ms"] == pytest.approx(200, abs=1)


def test_factory_builds_deepgram_in_real_mode_and_fakes_in_mock() -> None:
    from app.providers.factory import build_stt
    from app.providers.fake_stt import FakeStt
    from tests.conftest import make_settings, real_settings

    assert isinstance(build_stt(make_settings()), FakeStt)
    real = real_settings()
    stt = build_stt(real)
    assert isinstance(stt, DeepgramStt)
    assert stt.mode.value == "real"
