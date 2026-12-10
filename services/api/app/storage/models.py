"""Storage-layer records (backend-internal, not public contracts)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from app.contracts.common import (
    AnswerLength,
    AnswerStyle,
    AudioSource,
    SessionFlow,
    SessionMode,
    SessionStatus,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def document_object_key(user_id: UUID, document_id: UUID) -> str:
    """Private object-store key of a document's original upload."""
    return f"users/{user_id}/documents/{document_id}"


def content_expires_at(session: SessionRecord) -> datetime:
    """Retained content of a saved session expires `retention_days` after it ended."""
    return (session.ended_at or session.created_at) + timedelta(days=session.retention_days)


@dataclass(slots=True)
class UserRecord:
    id: UUID
    external_subject: str
    display_name: str
    plan: str = "free"
    created_at: datetime = field(default_factory=utcnow)
    deleted_at: datetime | None = None
    preferences: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ConsentRecord:
    consent_version: str
    consented_at: datetime
    sources: list[AudioSource]
    screen_snapshots: bool
    organizer_permits_ai: bool
    participants_consent: bool
    presenter_privacy: bool = False


@dataclass(slots=True)
class SessionRecord:
    id: UUID
    user_id: UUID
    mode: SessionMode
    status: SessionStatus
    role: str
    company: str | None
    job_description: str | None
    language: str
    answer_length: AnswerLength
    default_style: AnswerStyle
    code_language: str
    document_ids: list[UUID]
    save_content: bool
    auto_suggest: bool
    retention_days: int
    consent: ConsentRecord | None = None
    flow: SessionFlow = "coaching"
    created_at: datetime = field(default_factory=utcnow)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    question_count: int = 0


@dataclass(slots=True)
class DocumentRecord:
    id: UUID
    user_id: UUID
    filename: str
    doc_type: Literal["resume", "job_description", "notes", "other", "repository"]
    mime: str
    size: int
    sha256: str
    parse_status: Literal["pending", "parsing", "ready", "failed"]
    error: str | None = None
    page_count: int | None = None
    chunk_count: int = 0
    created_at: datetime = field(default_factory=utcnow)
    synthetic: bool = False
    # Provenance for imported sources, e.g. {"kind": "github", "repo": "o/r",
    # "ref": "main", "commit": "<sha>", "html_url": "https://github.com/o/r"}.
    source: dict[str, Any] | None = None


@dataclass(slots=True)
class ChunkRecord:
    id: UUID
    document_id: UUID
    user_id: UUID
    ordinal: int
    section: str
    location: str
    text: str
    embedding: list[float] | None = None
    embedding_model: str | None = None


@dataclass(slots=True)
class UsageEventRecord:
    user_id: UUID
    session_id: UUID | None
    provider: str
    metric: Literal[
        "stt_seconds",
        "llm_input_tokens",
        "llm_output_tokens",
        "embedding_tokens",
        "runner_seconds",
        # Tokens billed to the user's own provider key (not to plan quota or budget).
        "byok_input_tokens",
        "byok_output_tokens",
    ]
    units: float
    idempotency_key: str
    created_at: datetime = field(default_factory=utcnow)
    id: UUID = field(default_factory=uuid4)


@dataclass(slots=True)
class RetainedContent:
    """Transcript/questions/answers kept only for sessions with save_content=True."""

    segments: list[dict[str, Any]] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    answers: list[dict[str, Any]] = field(default_factory=list)
    review: dict[str, Any] | None = None


@dataclass(slots=True)
class DeletionJob:
    """Deferred destructive cleanup outside the database (e.g. a document's object)."""

    id: UUID
    user_id: UUID
    target_type: Literal["object"]
    target_id: str
    attempts: int = 0


@dataclass(frozen=True, slots=True)
class PurgeReport:
    expired_sessions: int = 0
    idempotency_keys: int = 0
    expired_runs: int = 0


RunStatus = Literal["queued", "running", "passed", "failed", "completed", "compile_error", "error"]


@dataclass(slots=True)
class ExecutionJobRecord:
    """A user-triggered code run. The source code itself is never stored (hash only)."""

    id: UUID
    user_id: UUID
    session_id: UUID | None
    language: str
    status: RunStatus
    code_sha256: str
    test_count: int
    expires_at: datetime
    result: dict[str, Any] | None = None
    runner_ms: int = 0
    created_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None


@dataclass(slots=True)
class GitHubConnectionRecord:
    """Per-user GitHub link. Token fields hold AES-GCM ciphertext, never plaintext."""

    user_id: UUID
    status: Literal["pending", "active", "revoked", "error"]
    login: str | None = None
    device_code_ct: bytes | None = None
    user_code: str | None = None
    verification_uri: str | None = None
    device_expires_at: datetime | None = None
    poll_interval_s: int = 5
    next_poll_at: datetime | None = None
    token_ct: bytes | None = None
    refresh_ct: bytes | None = None
    token_expires_at: datetime | None = None
    refresh_expires_at: datetime | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass(slots=True)
class SubscriptionRecord:
    id: UUID
    user_id: UUID
    provider: str
    customer_id: str
    subscription_id: str
    plan: str
    status: str
    cancel_at_period_end: bool = False
    current_period_end: datetime | None = None
    updated_at: datetime = field(default_factory=utcnow)


BillingEventStatus = Literal["received", "processed", "ignored", "failed"]
