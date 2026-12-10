"""Acoustic echo detection between the microphone and system-audio transcripts.

Without headphones the laptop microphone also hears the call playing on the
speakers, so the interviewer's words are transcribed twice: once from system audio
(correct, "other participants") and once from the mic (wrongly "candidate"). The
audio-level fix is OS echo cancellation; this is the transcript-level backstop.

A mic segment is treated as an echo of a system-audio segment when their times
overlap (with slack for per-stream segmentation) and their words nearly match.
Echo segments are kept and flagged (`echo_of`), never silently deleted.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from app.contracts.events import TranscriptSegment

# Per-stream endpointing splits utterances at different points, so allow slack.
TIME_SLACK_MS = 2500
MIN_SIMILARITY = 0.75
MIN_CHARS = 6  # "ok" / "yes" are too short to call an echo safely

_WORD = re.compile(r"[a-z0-9']+")


def normalise(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def is_echo(mic: TranscriptSegment, system: TranscriptSegment) -> bool:
    if mic.end_ms + TIME_SLACK_MS < system.start_ms or system.end_ms + TIME_SLACK_MS < mic.start_ms:
        return False
    a, b = normalise(mic.text), normalise(system.text)
    if len(a) < MIN_CHARS or len(b) < MIN_CHARS:
        return False
    if a in b:  # the mic caught part of the system utterance
        return True
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= MIN_SIMILARITY
