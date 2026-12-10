"""Shared enums and base models for versioned contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    """Base for inbound/outbound contract models: unknown fields rejected."""

    model_config = ConfigDict(extra="forbid", frozen=False, str_strip_whitespace=False)


class SessionMode(StrEnum):
    PRACTICE = "practice"
    AUTHORIZED_LIVE = "authorized_live"
    RESTRICTED = "restricted"


# "coaching": transcript + suggested answers. "mock_interview": simulated interviewer drill
# (practice mode only) whose answers are the candidate's own and are reviewed by rules.
SessionFlow = Literal["coaching", "mock_interview"]


class SessionStatus(StrEnum):
    CREATED = "created"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"
    RECONNECTING = "reconnecting"
    ENDED = "ended"
    FAILED = "failed"


class AudioSource(StrEnum):
    MIC = "mic"
    SYSTEM = "system"
    # Server-side scripted interviewer voice from synthetic fixtures (mock mode only).
    SIMULATED = "simulated"


class AnswerStyle(StrEnum):
    QUICK = "quick"
    DETAILED = "detailed"
    STAR = "star"
    TECHNICAL = "technical"
    CODE = "code"
    SYSTEM_DESIGN = "system_design"


class QuestionKind(StrEnum):
    BEHAVIORAL = "behavioral"
    TECHNICAL = "technical"
    CODING = "coding"
    SYSTEM_DESIGN = "system_design"
    PERSONAL = "personal"
    OTHER = "other"


class AnswerLength(StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


class ProviderMode(StrEnum):
    MOCK = "mock"
    REAL = "real"


CONSENT_VERSION = "2026-12-08.1"
PROTOCOL_VERSION = 1
