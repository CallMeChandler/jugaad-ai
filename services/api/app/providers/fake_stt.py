"""Mock STT for real audio input in offline mode.

It cannot transcribe, and it does not pretend to: it reports how much audio was
received and its level, clearly labelled. Speech-like transcripts in mock mode
come only from the `simulated` scripted-dialogue source.
"""

from __future__ import annotations

import asyncio
import math
from array import array
from collections.abc import AsyncIterator

from app.contracts.audio_frame import AudioFrame
from app.contracts.common import AudioSource, ProviderMode
from app.providers.base import SttEvent, SttResult

UTTERANCE_MS = 4000
PARTIAL_EVERY_MS = 1000


def pcm_dbfs(payload: bytes) -> float:
    samples = array("h")
    samples.frombytes(payload[: len(payload) - len(payload) % 2])
    if not samples:
        return -120.0
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    return 20 * math.log10(rms / 32768) if rms > 0 else -120.0


class FakeSttStream:
    def __init__(self, source: AudioSource) -> None:
        self.source = source
        self._queue: asyncio.Queue[SttResult | None] = asyncio.Queue(maxsize=64)
        self._utt_start_ms: int | None = None
        self._utt_audio_ms = 0.0
        self._last_partial_ms = 0.0
        self._peak_db = -120.0
        self._closed = False

    async def send(self, frame: AudioFrame) -> None:
        if self._closed:
            return
        now_ms = frame.timestamp_us // 1000
        if self._utt_start_ms is None:
            self._utt_start_ms = now_ms
            self._utt_audio_ms = 0.0
            self._last_partial_ms = 0.0
            self._peak_db = -120.0
        self._utt_audio_ms += frame.duration_ms
        self._peak_db = max(self._peak_db, pcm_dbfs(frame.payload))
        start = self._utt_start_ms
        end = now_ms + int(frame.duration_ms)
        if self._utt_audio_ms >= UTTERANCE_MS:
            text = (
                f"[mock STT — no transcription] {self._utt_audio_ms / 1000:.1f} s of "
                f"{self.source.value} audio received, peak {self._peak_db:.0f} dBFS"
            )
            await self._put(SttResult(True, text, start, end))
            self._utt_start_ms = None
        elif self._utt_audio_ms - self._last_partial_ms >= PARTIAL_EVERY_MS:
            self._last_partial_ms = self._utt_audio_ms
            text = (
                f"[mock STT] receiving {self.source.value} audio… {self._utt_audio_ms / 1000:.1f} s"
            )
            await self._put(SttResult(False, text, start, end))

    async def _put(self, result: SttResult) -> None:
        # Bounded: if the consumer is slow, drop the oldest *partial* first.
        if self._queue.full():
            try:
                dropped = self._queue.get_nowait()
                if dropped is not None and dropped.is_final:
                    # Never drop finals silently — put it back and drop the new partial.
                    self._queue.put_nowait(dropped)
                    if not result.is_final:
                        return
            except asyncio.QueueEmpty:
                pass
        await self._queue.put(result)

    async def results(self) -> AsyncIterator[SttEvent]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except asyncio.QueueFull:
            _ = self._queue.get_nowait()
            self._queue.put_nowait(None)


class FakeStt:
    name = "mock"
    mode = ProviderMode.MOCK

    async def open(self, source: AudioSource, language: str) -> FakeSttStream:
        return FakeSttStream(source)
