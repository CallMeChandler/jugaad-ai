"""Locate rubric evidence in the candidate's own text.

Signals are author-written phrases from the question bank. Matching is a transparent
heuristic: a hit means the candidate *used* a phrase associated with a rubric
dimension, not that the statement was correct. Every quote returned is an exact
substring of the text that was searched, so evidence can never be invented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

NUMBER = "<number>"
MAX_QUOTE = 220

_NUMBER_RE = re.compile(
    r"(?<![\w.])\d+(?:[.,]\d+)?"
    r"(?:\s?(?:%|percent|x|ms|seconds?|minutes?|hours?|days?|weeks?|k|m)\b)?(?![\w])",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


@lru_cache(maxsize=2048)
def signal_regex(signal: str) -> re.Pattern[str]:
    if signal == NUMBER:
        return _NUMBER_RE
    wildcard = signal.endswith("*")
    core = signal[:-1] if wildcard else signal
    core = core.strip()
    if not core:
        raise ValueError("empty signal")
    body = r"\s+".join(re.escape(part) for part in core.split())
    prefix = r"(?<!\w)" if core[0].isalnum() else ""
    if wildcard:
        suffix = r"[\w-]*"
    elif core[-1].isalnum():
        suffix = r"(?!\w)"
    else:
        suffix = ""
    return re.compile(prefix + body + suffix, re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Hit:
    signal: str
    start: int
    end: int


def find_hits(text: str, signals: tuple[str, ...]) -> list[Hit]:
    hits: list[Hit] = []
    for signal in signals:
        m = signal_regex(signal).search(text)
        if m is not None:
            hits.append(Hit(signal, m.start(), m.end()))
    hits.sort(key=lambda h: h.start)
    return hits


def quote_for(text: str, hit: Hit, *, line_mode: bool = False) -> str:
    """The sentence (or code line) containing the hit, as an exact substring."""
    if line_mode:
        start = text.rfind("\n", 0, hit.start) + 1
        end = text.find("\n", hit.end)
        end = len(text) if end == -1 else end
    else:
        start = 0
        end = len(text)
        for boundary in _SENTENCE_END.finditer(text):
            if boundary.end() <= hit.start:
                start = boundary.end()
            elif boundary.start() >= hit.end:
                end = boundary.start()
                break
    if end - start > MAX_QUOTE:
        half = (MAX_QUOTE - (hit.end - hit.start)) // 2
        start = max(start, hit.start - max(half, 0))
        end = min(end, start + MAX_QUOTE)
        if hit.end > end:  # very long match: keep the match itself
            start, end = hit.start, hit.end
    return text[start:end].strip()


FILLERS: tuple[str, ...] = (
    "um",
    "uh",
    "erm",
    "uhm",
    "hmm",
    "you know",
    "i mean",
    "kind of",
    "sort of",
    "basically",
    "literally",
)


def filler_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for term in FILLERS:
        n = len(signal_regex(term).findall(text))
        if n:
            counts[term] = n
    return counts


_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")


def word_count(text: str) -> int:
    return len(_WORD.findall(text))
