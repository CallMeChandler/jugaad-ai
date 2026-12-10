"""Binary PCM audio frame, protocol v1 (little-endian, 24-byte header).

| Offset | Size | Field        | Notes                                            |
|-------:|-----:|--------------|--------------------------------------------------|
| 0      | 2    | magic        | ASCII "JA" (0x4A 0x41)                           |
| 2      | 1    | version      | 1                                                |
| 3      | 1    | source       | 0 = mic, 1 = system                              |
| 4      | 1    | format       | 1 = PCM signed 16-bit LE, 16 000 Hz, mono        |
| 5      | 1    | flags        | bit 0 = discontinuity (frames dropped before it) |
| 6      | 2    | reserved     | must be 0                                        |
| 8      | 4    | sequence     | u32, per source, increments by 1                 |
| 12     | 8    | timestamp_us | u64, monotonic capture clock, µs since start     |
| 20     | 4    | payload_len  | u32, bytes; even; ≤ MAX_PAYLOAD_BYTES            |
| 24     | n    | payload      | PCM samples                                      |

Shared test vectors live in packages/contracts/fixtures/audio-frame-vectors.json and
are checked by the Rust, Python and TypeScript test suites.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from app.contracts.common import AudioSource

MAGIC = b"JA"
VERSION = 1
FORMAT_PCM_S16LE_16K_MONO = 1
SAMPLE_RATE = 16_000
BYTES_PER_SAMPLE = 2
HEADER = struct.Struct("<2sBBBBHIQI")
HEADER_SIZE = HEADER.size  # 24
MAX_PAYLOAD_BYTES = 8192  # 256 ms of 16 kHz mono s16le
FLAG_DISCONTINUITY = 0x01

_SOURCE_CODES = {AudioSource.MIC: 0, AudioSource.SYSTEM: 1}
_CODE_SOURCES = {v: k for k, v in _SOURCE_CODES.items()}


class FrameError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class AudioFrame:
    source: AudioSource
    sequence: int
    timestamp_us: int
    payload: bytes
    flags: int = 0

    @property
    def discontinuity(self) -> bool:
        return bool(self.flags & FLAG_DISCONTINUITY)

    @property
    def duration_ms(self) -> float:
        return len(self.payload) / BYTES_PER_SAMPLE / SAMPLE_RATE * 1000


def encode_frame(frame: AudioFrame) -> bytes:
    if frame.source not in _SOURCE_CODES:
        raise FrameError("source not encodable")
    if len(frame.payload) % 2 or len(frame.payload) > MAX_PAYLOAD_BYTES:
        raise FrameError("invalid payload length")
    header = HEADER.pack(
        MAGIC,
        VERSION,
        _SOURCE_CODES[frame.source],
        FORMAT_PCM_S16LE_16K_MONO,
        frame.flags & 0xFF,
        0,
        frame.sequence & 0xFFFFFFFF,
        frame.timestamp_us,
        len(frame.payload),
    )
    return header + frame.payload


def decode_frame(data: bytes) -> AudioFrame:
    if len(data) < HEADER_SIZE:
        raise FrameError("frame shorter than header")
    magic, version, source, fmt, flags, reserved, seq, ts, length = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise FrameError("bad magic")
    if version != VERSION:
        raise FrameError("unsupported version")
    if fmt != FORMAT_PCM_S16LE_16K_MONO:
        raise FrameError("unsupported format")
    if reserved != 0:
        raise FrameError("reserved bits set")
    if source not in _CODE_SOURCES:
        raise FrameError("unknown source")
    if length % 2 or length > MAX_PAYLOAD_BYTES:
        raise FrameError("invalid payload length")
    if len(data) != HEADER_SIZE + length:
        raise FrameError("length mismatch")
    return AudioFrame(
        source=_CODE_SOURCES[source],
        sequence=seq,
        timestamp_us=ts,
        payload=bytes(data[HEADER_SIZE:]),
        flags=flags,
    )
