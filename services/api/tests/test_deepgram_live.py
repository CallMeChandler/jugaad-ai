"""Opt-in check against the REAL Deepgram API (costs ~1 s of streaming audio).

Skipped unless all are set in the environment (never commit them):
  JUGAAD_RUN_PROVIDER_TESTS=1  JUGAAD_DEEPGRAM_API_KEY=...  JUGAAD_DEEPGRAM_MODEL=...
Run: uv run pytest -m provider tests/test_deepgram_live.py
It verifies auth + query parameters are accepted and the stream opens/closes
cleanly. Silence produces no transcript, so no words are asserted.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from pydantic import SecretStr

from app.contracts.audio_frame import AudioFrame
from app.contracts.common import AudioSource
from app.providers.deepgram_stt import DeepgramStt

pytestmark = [
    pytest.mark.provider,
    pytest.mark.skipif(
        not (
            os.environ.get("JUGAAD_RUN_PROVIDER_TESTS") == "1"
            and os.environ.get("JUGAAD_DEEPGRAM_API_KEY")
            and os.environ.get("JUGAAD_DEEPGRAM_MODEL")
        ),
        reason="real-provider test: set JUGAAD_RUN_PROVIDER_TESTS=1 plus Deepgram key/model",
    ),
]


async def test_real_deepgram_accepts_stream_and_closes_cleanly() -> None:
    stt = DeepgramStt(
        SecretStr(os.environ["JUGAAD_DEEPGRAM_API_KEY"]), os.environ["JUGAAD_DEEPGRAM_MODEL"]
    )
    stream = await stt.open(AudioSource.MIC, "en")
    for seq in range(10):  # 1 s of silence
        await stream.send(AudioFrame(AudioSource.MIC, seq, seq * 100_000, b"\x00\x00" * 1600))
        await asyncio.sleep(0.1)
    collector = asyncio.create_task(_drain(stream))
    await stream.close()
    await asyncio.wait_for(collector, 10)


async def _drain(stream: object) -> None:
    async for _ in stream.results():  # type: ignore[attr-defined]
        pass
