"""Mock interview (practice) contracts: `/v1/practice/{session_id}/...`.

The interview state *is* `PracticeInterviewOut`: the server mutates it in memory and,
only for sessions with `save_content`, persists it with the review so it can be
exported later. Review output is rule-based evidence, never a model's opinion.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.contracts.common import ProviderMode, QuestionKind, Strict

PracticeTrack = Literal["general", "backend", "data", "manager"]
PracticeDifficulty = Literal["easy", "medium", "hard", "mixed"]
InterviewerStyle = Literal["supportive", "neutral", "challenging"]
AnswerInput = Literal["text", "voice"]

RUBRIC_VERSION = "rules-v1"
MAX_ANSWER_CHARS = 20_000

ASKABLE_KINDS = (
    QuestionKind.PERSONAL,
    QuestionKind.BEHAVIORAL,
    QuestionKind.TECHNICAL,
    QuestionKind.CODING,
    QuestionKind.SYSTEM_DESIGN,
)


class PracticeConfig(Strict):
    track: PracticeTrack
    difficulty: PracticeDifficulty = "mixed"
    question_count: int = Field(default=3, ge=1, le=8)
    kinds: list[QuestionKind] = Field(default_factory=lambda: list(ASKABLE_KINDS), min_length=1)
    interviewer_style: InterviewerStyle = "neutral"
    hints_enabled: bool = True
    follow_ups: bool = True
    time_limits: bool = True

    @model_validator(mode="after")
    def _kinds(self) -> PracticeConfig:
        if QuestionKind.OTHER in self.kinds:
            raise ValueError("kind 'other' cannot be practised")
        if len(set(self.kinds)) != len(self.kinds):
            raise ValueError("duplicate kinds")
        return self


class AnswerPart(Strict):
    text: str = Field(max_length=MAX_ANSWER_CHARS)
    code: str | None = Field(default=None, max_length=MAX_ANSWER_CHARS)
    input: AnswerInput = "text"
    # Voice only: speech duration reported by the client from transcript timing.
    speaking_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    submitted_at: datetime


class FollowUp(Strict):
    text: str
    dimension_id: str
    answer: AnswerPart | None = None


class InterviewerTurn(Strict):
    kind: Literal["intro", "question", "follow_up", "closing"]
    question_index: int | None
    text: str


QuestionStatus = Literal["pending", "active", "follow_up", "answered", "skipped", "not_reached"]


class PracticeQuestionOut(Strict):
    index: int = Field(ge=0)
    bank_id: str
    kind: QuestionKind
    difficulty: Literal["easy", "medium", "hard"]
    text: str
    time_limit_s: int | None
    status: QuestionStatus
    asked_at: datetime | None = None
    completed_at: datetime | None = None
    hints_total: int = Field(ge=0)
    hints_revealed: list[str] = Field(default_factory=list)
    # Final hint-ladder step: the rubric dimensions, revealed on request or after the end.
    checklist: list[str] | None = None
    checklist_before_answer: bool = False
    answer: AnswerPart | None = None
    follow_ups: list[FollowUp] = Field(default_factory=list)


class PracticeInterviewOut(Strict):
    session_id: UUID
    rubric_version: str
    bank_version: int
    config: PracticeConfig
    status: Literal["in_progress", "finished"]
    current_index: int | None
    started_at: datetime
    finished_at: datetime | None = None
    notes: list[str] = Field(default_factory=list)
    questions: list[PracticeQuestionOut]
    turns: list[InterviewerTurn]
    review_available: bool = False


class PracticeAnswerIn(Strict):
    question_index: int = Field(ge=0, le=7)
    # Which prompt this answers: 0 = the main question, n = the n-th follow-up.
    part: int = Field(default=0, ge=0, le=2)
    text: str = Field(default="", max_length=MAX_ANSWER_CHARS)
    code: str | None = Field(default=None, max_length=MAX_ANSWER_CHARS)
    input: AnswerInput = "text"
    speaking_ms: int | None = Field(default=None, ge=0, le=3_600_000)

    @model_validator(mode="after")
    def _not_empty(self) -> PracticeAnswerIn:
        if not self.text.strip() and not (self.code or "").strip():
            raise ValueError("answer is empty")
        if self.input == "text" and self.speaking_ms is not None:
            raise ValueError("speaking_ms is only for voice answers")
        return self


class PracticeStepIn(Strict):
    question_index: int = Field(ge=0, le=7)


class Evidence(Strict):
    """An exact excerpt of the candidate's own submitted text."""

    part: str
    quote: str
    signal: str


class DimensionResult(Strict):
    id: str
    label: str
    status: Literal["observed", "not_observed", "not_assessed"]
    evidence: list[Evidence] = Field(default_factory=list)


class FillerStats(Strict):
    total: int = Field(ge=0)
    per_100_words: float | None
    terms: dict[str, int] = Field(default_factory=dict)


class ReviewQuestion(Strict):
    index: int
    bank_id: str
    kind: QuestionKind
    text: str
    status: QuestionStatus
    time_used_s: int | None
    time_limit_s: int | None
    over_time: bool
    word_count: int
    hints_used: int
    hints_total: int
    checklist_before_answer: bool
    follow_ups_asked: int
    filler: FillerStats
    pace_wpm: float | None
    dimensions: list[DimensionResult]
    missed: list[str]
    drills: list[str]
    notes: list[str]


class ReviewSummary(Strict):
    questions_total: int
    answered: int
    skipped: int
    not_reached: int
    dimensions_observed: int
    dimensions_assessed: int
    hints_used: int
    follow_ups_asked: int
    total_words: int
    filler_per_100_words: float | None
    pace_wpm: float | None


class PracticeReviewOut(Strict):
    session_id: UUID
    rubric_version: str
    generator: Literal["rules"]
    model_id: str | None
    provider_mode: ProviderMode
    created_at: datetime
    summary: ReviewSummary
    questions: list[ReviewQuestion]
    study_plan: list[str]
    uncertainty: list[str]
