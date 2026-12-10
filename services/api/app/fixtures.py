"""Loader for synthetic fixtures in the repository `fixtures/` directory."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(
    os.environ.get("JUGAAD_FIXTURES_DIR", Path(__file__).resolve().parents[3] / "fixtures")
)


@dataclass(frozen=True, slots=True)
class RubricDimension:
    id: str
    label: str
    signals: tuple[str, ...]
    probe: str
    drill: str


@dataclass(frozen=True, slots=True)
class BankQuestion:
    id: str
    kind: str
    difficulty: str
    roles: tuple[str, ...]
    text: str
    hints: tuple[str, ...]
    rubric: tuple[RubricDimension, ...]


@dataclass(frozen=True, slots=True)
class DialogueLine:
    speaker: str
    text: str
    is_question: bool
    kind: str | None
    follow_up: bool


def _read_json(rel: str) -> Any:
    return json.loads((FIXTURES_DIR / rel).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def question_bank() -> tuple[BankQuestion, ...]:
    data = _read_json("questions/bank.json")
    return tuple(
        BankQuestion(
            id=q["id"],
            kind=q["kind"],
            difficulty=q["difficulty"],
            roles=tuple(q["roles"]),
            text=q["text"],
            hints=tuple(q["hints"]),
            rubric=tuple(
                RubricDimension(
                    id=r["id"],
                    label=r["label"],
                    signals=tuple(r["signals"]),
                    probe=r["probe"],
                    drill=r["drill"],
                )
                for r in q["rubric"]
            ),
        )
        for q in data["questions"]
    )


@lru_cache(maxsize=1)
def bank_version() -> int:
    return int(_read_json("questions/bank.json")["version"])


@lru_cache(maxsize=1)
def bank_tracks() -> dict[str, str]:
    return dict(_read_json("questions/bank.json")["tracks"])


@lru_cache(maxsize=1)
def canned_answers() -> dict[str, str]:
    data = _read_json("answers/canned.json")
    return dict(data["answers"])


@lru_cache(maxsize=4)
def dialogue(name: str = "backend-screen") -> tuple[DialogueLine, ...]:
    data = _read_json(f"dialogues/{name}.json")
    return tuple(
        DialogueLine(
            speaker=line["speaker"],
            text=line["text"],
            is_question=bool(line["is_question"]),
            kind=line.get("kind"),
            follow_up=bool(line.get("follow_up", False)),
        )
        for line in data["lines"]
    )


def profile_text(name: str) -> str:
    return (FIXTURES_DIR / "profile" / name).read_text(encoding="utf-8")
