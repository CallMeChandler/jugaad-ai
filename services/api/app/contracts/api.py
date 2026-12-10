"""REST request/response contracts (`/v1`)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, field_validator, model_validator

from app.contracts.common import (
    AnswerLength,
    AnswerStyle,
    AudioSource,
    ProviderMode,
    SessionFlow,
    SessionMode,
    SessionStatus,
    Strict,
)

CodeLanguage = Literal["python", "cpp", "java", "javascript"]


class ErrorBody(Strict):
    code: str
    message: str
    request_id: str | None
    retryable: bool


class Health(Strict):
    status: Literal["ok", "degraded", "unavailable"]
    checks: dict[str, Literal["ok", "degraded", "unavailable", "disabled"]] = Field(
        default_factory=dict
    )
    provider_mode: ProviderMode
    version: str


class Quota(Strict):
    plan: str
    period: str
    practice_seconds_limit: int
    practice_seconds_used: int
    llm_tokens_used: int
    remaining_seconds: int
    llm_tokens_limit: int = 0
    runner_seconds_used: int = 0
    runner_seconds_limit: int = 0
    # e.g. "llm_tokens_80", "ai_seconds_exhausted" (80 % and 100 % thresholds).
    warnings: list[str] = Field(default_factory=list)


class Preferences(Strict):
    allow_provider_fallback: bool = False


class AccountDeleteRequest(Strict):
    """Typed confirmation; the client must send the literal word."""

    confirm: Literal["DELETE"]


class AccountDeleted(Strict):
    sessions_deleted: int
    documents_deleted: int
    originals_queued: int  # stored uploads removed by the deletion worker (retried)
    github: Literal["revoked", "not_confirmed", "not_connected"]
    retained: list[str]  # what is intentionally kept, in plain language


class Features(Strict):
    code_runner: Literal["disabled", "local"] = "disabled"
    github: Literal["disabled", "mock", "app"] = "disabled"
    billing: Literal["disabled", "mock", "stripe"] = "disabled"
    provider_fallback: str | None = None  # configured fallback provider, if any
    byok: list[Literal["openai", "anthropic"]] = Field(default_factory=list)


class Me(Strict):
    id: UUID
    display_name: str
    auth: Literal["mock", "oidc"]
    provider_mode: ProviderMode
    quota: Quota
    plan: str = "free"
    preferences: Preferences = Field(default_factory=lambda: Preferences())
    features: Features = Field(default_factory=lambda: Features())


class SessionCreate(Strict):
    mode: SessionMode
    role: str = Field(min_length=2, max_length=120)
    company: str | None = Field(default=None, max_length=120)
    job_description: str | None = Field(default=None, max_length=20_000)
    language: str = Field(default="en", pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    answer_length: AnswerLength = AnswerLength.MEDIUM
    default_style: AnswerStyle = AnswerStyle.QUICK
    code_language: CodeLanguage = "python"
    document_ids: list[UUID] = Field(default_factory=list, max_length=10)
    save_content: bool = False
    auto_suggest: bool = False
    retention_days: int = Field(default=30, ge=1, le=365)
    flow: SessionFlow = "coaching"

    @field_validator("role", "company")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _flow_mode(self) -> SessionCreate:
        if self.flow == "mock_interview" and self.mode != SessionMode.PRACTICE:
            raise ValueError("mock interviews are practice-only")
        return self


class ConsentRequest(Strict):
    consent_version: str
    # Authorized live: user attests the interviewer/organizer permits AI assistance.
    organizer_permits_ai: bool = False
    # Authorized live: all participants consent to audio capture.
    participants_consent: bool = False
    sources: list[AudioSource] = Field(default_factory=list, max_length=3)
    screen_snapshots: bool = False
    # Separate attestation that the organizer and sharing rules permit the Presenter omission.
    presenter_privacy: StrictBool = False

    @model_validator(mode="after")
    def _unique_sources(self) -> ConsentRequest:
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("duplicate sources")
        return self


class ConsentState(Strict):
    consent_version: str
    consented_at: datetime
    sources: list[AudioSource]
    screen_snapshots: bool
    presenter_privacy: bool = False


class SessionOut(Strict):
    id: UUID
    mode: SessionMode
    status: SessionStatus
    role: str
    company: str | None
    language: str
    answer_length: AnswerLength
    default_style: AnswerStyle
    code_language: CodeLanguage
    document_ids: list[UUID]
    save_content: bool
    auto_suggest: bool
    retention_days: int
    flow: SessionFlow
    consent: ConsentState | None
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    question_count: int
    provider_mode: ProviderMode


class SessionList(Strict):
    items: list[SessionOut]
    next_cursor: str | None


class ConnectTicket(Strict):
    ticket: str
    expires_at: datetime
    ws_path: str
    protocol_version: int


class SnapshotOut(Strict):
    """An explicitly submitted, sanitized, in-memory-only screen snapshot."""

    id: UUID
    mime: Literal["image/png", "image/jpeg"]
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    bytes: int = Field(ge=1)
    expires_at: datetime


class UsageOut(Strict):
    quota: Quota
    provider_mode: ProviderMode
