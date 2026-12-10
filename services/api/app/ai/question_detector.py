"""Deterministic question / follow-up detector for finalized interviewer turns.

Heuristic scoring (interrogative openers, imperative prompts, question marks)
with chatter suppression and near-duplicate suppression. Thresholds are tunable
and evaluated against the labeled golden dialogue in fixtures/dialogues/.
A lightweight learned classifier can be layered on later (see docs/STATUS.md).
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass

from app.contracts.common import QuestionKind

_WORD = re.compile(r"[a-z0-9']+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.?!])\s+")
_DISCOURSE = (
    "so",
    "and",
    "now",
    "okay",
    "ok",
    "alright",
    "well",
    "then",
    "to start",
    "next",
    "let's say",
    "lets say",
    "great",
    "right",
)


def _strip_discourse(t: str) -> str:
    """Remove leading discourse markers: "so to start tell me" → "tell me"."""
    changed = True
    while changed:
        changed = False
        for marker in _DISCOURSE:
            if t.startswith(marker + " "):
                t = t[len(marker) + 1 :]
                changed = True
    return t


_CHATTER = [
    re.compile(p)
    for p in (
        r"\bcan you hear me\b",
        r"\bhear me (okay|ok|alright|fine)\b",
        r"\bam i audible\b",
        r"\bshare my screen\b",
        r"\bsee my screen\b",
        r"\byou cut out\b",
        r"\byou(?:'re| are) breaking up\b",
        r"\b(any|have) questions for (me|us)\b",
        r"\blet me (just )?(share|pull up|check|find)\b",
        r"\bcan you see\b.*\bscreen\b",
        r"^(okay|ok|great|thanks|thank you|mm-?hmm|right|sure|cool|got it|makes sense)"
        r"[\s,.!]*(thanks|thank you|makes sense|great|cool)?[\s,.!]*$",
    )
]

_OPENERS = (
    "what",
    "how",
    "why",
    "when",
    "where",
    "which",
    "who",
    "can you",
    "could you",
    "would you",
    "will you",
    "do you",
    "did you",
    "have you",
    "are you",
    "is there",
    "is it",
    "should",
    "would",
)

_IMPERATIVES = (
    "tell me",
    "walk me through",
    "describe",
    "explain",
    "design",
    "implement",
    "write",
    "give me",
    "talk about",
    "given",
    "compare",
    "estimate",
)

_FOLLOW_UP_CUES = (
    "and what",
    "and how",
    "and why",
    "what if",
    "how about",
    "what about",
    "what happens",
    "why not",
    "can you elaborate",
    "so what",
    "then what",
    "your approach",
    "your solution",
    "that approach",
)

_KIND_RULES: list[tuple[QuestionKind, tuple[str, ...]]] = [
    (
        QuestionKind.PERSONAL,
        (
            "tell me about yourself",
            "why do you want",
            "your strengths",
            "your weaknesses",
            "where do you see yourself",
            "why should we hire",
        ),
    ),
    (
        QuestionKind.BEHAVIORAL,
        (
            "tell me about a time",
            "describe a situation",
            "a time you",
            "a time when",
            "disagreed",
            "conflict",
            "walk me through how you",
            "how you made",
            "how did you handle",
            "production incident you",
            "your biggest",
            "mistake",
        ),
    ),
    (
        QuestionKind.CODING,
        (
            "array",
            "string",
            "linked list",
            "binary tree",
            "write a function",
            "implement",
            "return the",
            "given an",
            "algorithm",
            "integers",
            "o(1)",
            "leetcode",
        ),
    ),
    (
        QuestionKind.SYSTEM_DESIGN,
        (
            "design a",
            "design an",
            "how would you design",
            "architecture",
            "scale to",
            "shard",
            "url shortener",
            "rate limiter",
            "distributed",
            "cache for",
        ),
    ),
    (
        QuestionKind.TECHNICAL,
        (
            "difference between",
            "explain",
            "what is",
            "how does",
            "complexity",
            "locking",
            "idempotent",
            "transaction",
            "index",
        ),
    ),
]


@dataclass(frozen=True, slots=True)
class Detection:
    is_question: bool
    confidence: float
    kind: QuestionKind
    is_follow_up: bool
    reason: str


def normalize(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def classify_kind(text: str) -> QuestionKind:
    t = normalize(text)
    for kind, cues in _KIND_RULES:
        if any(cue in t for cue in cues):
            return kind
    return QuestionKind.OTHER


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


class QuestionDetector:
    def __init__(
        self,
        threshold: float = 0.6,
        duplicate_similarity: float = 0.85,
        duplicate_window_ms: int = 120_000,
        follow_up_window_ms: int = 180_000,
    ) -> None:
        self.threshold = threshold
        self.duplicate_similarity = duplicate_similarity
        self.duplicate_window_ms = duplicate_window_ms
        self.follow_up_window_ms = follow_up_window_ms
        self._recent: deque[tuple[int, str, QuestionKind]] = deque(maxlen=32)

    def score(self, text: str) -> tuple[float, str]:
        """Score the turn as the max over its sentences."""
        raw = text.strip()
        if not normalize(raw):
            return 0.0, "empty"
        if any(p.search(normalize(raw)) for p in _CHATTER):
            return 0.05, "chatter"
        best = (0.0, "none")
        for sentence in _SENTENCE_SPLIT.split(raw):
            s = self._score_sentence(sentence)
            if s[0] > best[0]:
                best = s
        return best

    @staticmethod
    def _score_sentence(sentence: str) -> tuple[float, str]:
        raw = sentence.strip()
        t = _strip_discourse(normalize(raw))
        words = t.split()
        if not words:
            return 0.0, "empty"
        if any(p.search(t) for p in _CHATTER):
            return 0.05, "chatter"
        score = 0.0
        reasons: list[str] = []
        if raw.endswith("?"):
            score += 0.5
            reasons.append("question_mark")
        if any(t.startswith(o + " ") for o in _OPENERS):
            score += 0.4
            reasons.append("opener")
        if any(t.startswith(imp + " ") for imp in _IMPERATIVES):
            score += 0.65
            reasons.append("imperative")
        elif any(f" {imp} " in f" {t} " for imp in _IMPERATIVES):
            score += 0.3
            reasons.append("imperative_late")
        if any(t.startswith(c + " ") for c in _FOLLOW_UP_CUES):
            score += 0.2
            reasons.append("follow_up_cue")
        if len(words) < 4:
            score -= 0.3
            reasons.append("short")
        return max(0.0, min(1.0, score)), ",".join(reasons) or "none"

    def detect(self, text: str, at_ms: int) -> Detection:
        confidence, reason = self.score(text)
        t = normalize(text)
        kind = classify_kind(text)
        is_follow_up = False
        previous = self._recent[-1] if self._recent else None
        if (
            previous is not None
            and at_ms - previous[0] <= self.follow_up_window_ms
            and any(t.startswith(c) or f" {c} " in f" {t} " for c in _FOLLOW_UP_CUES)
        ):
            is_follow_up = True
            if kind == QuestionKind.OTHER:
                kind = previous[2]
        is_question = confidence >= self.threshold
        if is_question:
            for ts, prev_text, _ in self._recent:
                if at_ms - ts <= self.duplicate_window_ms and (
                    prev_text == t or _jaccard(prev_text, t) >= self.duplicate_similarity
                ):
                    return Detection(False, confidence, kind, is_follow_up, "duplicate")
            self._recent.append((at_ms, t, kind))
        return Detection(is_question, confidence, kind, is_follow_up, reason)

    def remember_manual(self, text: str, at_ms: int, kind: QuestionKind) -> None:
        """Manual asks also feed follow-up context and duplicate suppression."""
        self._recent.append((at_ms, normalize(text), kind))
