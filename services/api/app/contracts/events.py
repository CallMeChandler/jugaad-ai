"""Realtime WebSocket event contracts, protocol version 1.

Client → server: `{v, type, event_id, session_id, seq, payload}`
Server → client: same plus `server_ts` (ms since epoch); `seq` is the server's
monotonic per-session sequence used for ack/replay.

Payload models are strict (unknown fields rejected). Binary audio frames are
*not* JSON; see `app.contracts.audio_frame`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Union
from uuid import UUID

from pydantic import Field, TypeAdapter, create_model

from app.contracts.common import (
    AnswerStyle,
    AudioSource,
    ProviderMode,
    QuestionKind,
    SessionMode,
    SessionStatus,
    Strict,
)

# ----------------------------------------------------------------------------
# Client payloads
# ----------------------------------------------------------------------------


class SessionAuth(Strict):
    """Must be the first message on a socket: one-use ticket from POST /connect."""

    ticket: str = Field(min_length=16, max_length=256)
    last_server_seq: int | None = Field(default=None, ge=0)
    # "audio": native uplink that only sends binary frames (+ ping); it gets no
    # event stream, may not issue control commands and does not affect presence.
    role: Literal["control", "audio"] = "control"


class SessionStart(Strict):
    sources: list[AudioSource] = Field(default_factory=list, max_length=3)


class Empty(Strict):
    pass


class QuestionAsk(Strict):
    text: str = Field(min_length=1, max_length=2000)
    style: AnswerStyle | None = None
    snapshot_id: UUID | None = None
    # Re-ask an existing question (new revision) instead of creating a new one.
    question_id: UUID | None = None


class QuestionCancel(Strict):
    question_id: UUID
    revision: int = Field(ge=1)


class TranscriptEdit(Strict):
    segment_id: UUID
    expected_revision: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=4000)


class SessionAck(Strict):
    last_server_seq: int = Field(ge=0)


CLIENT_PAYLOADS: dict[str, type[Strict]] = {
    "session.auth": SessionAuth,
    "session.start": SessionStart,
    "session.pause": Empty,
    "session.resume": Empty,
    "session.stop": Empty,
    "question.ask": QuestionAsk,
    "question.cancel": QuestionCancel,
    "transcript.edit": TranscriptEdit,
    "session.ack": SessionAck,
    "ping": Empty,
}

# ----------------------------------------------------------------------------
# Server payloads
# ----------------------------------------------------------------------------

HealthState = Literal["ok", "degraded", "unavailable", "disabled"]


class ProviderHealth(Strict):
    stt: HealthState
    llm: HealthState


class SessionState(Strict):
    status: SessionStatus
    mode: SessionMode
    active_sources: list[AudioSource]
    capture_active: bool
    provider_health: ProviderHealth
    provider_mode: ProviderMode
    persistence: bool
    auto_suggest: bool
    started_at: datetime | None = None
    reason: str | None = None


class TranscriptSegment(Strict):
    segment_id: UUID
    source: AudioSource
    speaker_label: Literal["interviewer", "candidate", "unknown"]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    revision: int = Field(ge=1)
    text: str
    edited: bool = False
    # Set on a microphone segment that repeats a system-audio segment (speaker echo
    # without headphones). Clients hide it; it is never a question source.
    echo_of: UUID | None = None


class QuestionDetected(Strict):
    question_id: UUID
    revision: int = Field(ge=1)
    text: str
    confidence: float = Field(ge=0, le=1)
    kind: QuestionKind
    origin: Literal["detected", "manual"]
    segment_ids: list[UUID]
    is_follow_up: bool = False
    # Ephemeral snapshot attached by the user when asking (never persisted).
    snapshot_id: UUID | None = None


class AnswerStarted(Strict):
    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    style: AnswerStyle
    model_label: str
    provider_mode: ProviderMode


class AnswerRerouted(Strict):
    """The answer is now coming from a different provider than announced (ADR 0025).

    Sent only when the user allowed provider fallback; precedes the new
    `answer.started` for the same answer. No text from the first provider was shown.
    """

    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    from_label: str
    to_label: str
    reason_code: str


class AnswerDelta(Strict):
    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    delta_seq: int = Field(ge=0)
    text: str


class AnswerSection(Strict):
    kind: Literal[
        "summary",
        "talking_points",
        "star",
        "approach",
        "code",
        "complexity",
        "edge_cases",
        "tests",
        "design",
        "tradeoffs",
        "clarify",
        "detail",
    ]
    title: str
    markdown: str


class EvidenceRef(Strict):
    evidence_id: str
    label: str
    document_id: UUID | None = None
    location: str | None = None
    # https://github.com/... link to the cited lines at the imported commit (M9).
    url: str | None = Field(default=None, max_length=2048, pattern=r"^https://github\.com/")


class AnswerCompleted(Strict):
    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    markdown: str
    sections: list[AnswerSection]
    evidence: list[EvidenceRef]
    missing_evidence: list[str]
    first_token_ms: int | None
    latency_ms: int
    usage: dict[str, int]


class AnswerCancelled(Strict):
    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    reason: Literal["user", "superseded", "session_stopped", "session_paused"]


class AnswerFailed(Strict):
    answer_id: UUID
    question_id: UUID
    revision: int = Field(ge=1)
    code: str
    message: str
    retryable: bool


class AudioGap(Strict):
    source: AudioSource
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    reason: Literal[
        "overflow", "sequence_gap", "decode_error", "provider_reconnect", "client_discontinuity"
    ]


class UsageUpdated(Strict):
    stt_seconds: float
    llm_input_tokens: int
    llm_output_tokens: int
    remaining_seconds: int


class ErrorEvent(Strict):
    code: str
    message: str
    retryable: bool


class ReplayGap(Strict):
    """The requested replay range is no longer buffered; a snapshot follows."""

    first_missing_seq: int
    last_missing_seq: int


class SessionSnapshot(Strict):
    segments: list[TranscriptSegment]
    questions: list[QuestionDetected]
    answers: list[AnswerCompleted]


SERVER_PAYLOADS: dict[str, type[Strict]] = {
    "session.state": SessionState,
    "session.snapshot": SessionSnapshot,
    "transcript.partial": TranscriptSegment,
    "transcript.final": TranscriptSegment,
    "question.detected": QuestionDetected,
    "answer.started": AnswerStarted,
    "answer.rerouted": AnswerRerouted,
    "answer.delta": AnswerDelta,
    "answer.completed": AnswerCompleted,
    "answer.cancelled": AnswerCancelled,
    "answer.failed": AnswerFailed,
    "audio.gap": AudioGap,
    "usage.updated": UsageUpdated,
    "replay.gap": ReplayGap,
    "error": ErrorEvent,
    "pong": Empty,
}

# ----------------------------------------------------------------------------
# Envelopes (discriminated unions on `type`)
# ----------------------------------------------------------------------------


def _class_name(prefix: str, type_name: str) -> str:
    return prefix + "".join(p.capitalize() for p in type_name.replace(".", "_").split("_"))


def _client_envelope(type_name: str, payload: type[Strict]) -> type[Strict]:
    model: type[Strict] = create_model(
        _class_name("Client", type_name),
        __base__=Strict,
        v=(Literal[1], ...),
        type=(Literal[type_name], ...),  # type: ignore[arg-type]
        event_id=(UUID, ...),
        session_id=(UUID, ...),
        seq=(int, Field(ge=0)),
        payload=(payload, ...),
    )
    return model


def _server_envelope(type_name: str, payload: type[Strict]) -> type[Strict]:
    model: type[Strict] = create_model(
        _class_name("Server", type_name),
        __base__=Strict,
        v=(Literal[1], ...),
        type=(Literal[type_name], ...),  # type: ignore[arg-type]
        event_id=(UUID, ...),
        session_id=(UUID, ...),
        seq=(int, Field(ge=0)),
        server_ts=(int, Field(ge=0)),
        payload=(payload, ...),
    )
    return model


CLIENT_ENVELOPES = {t: _client_envelope(t, p) for t, p in CLIENT_PAYLOADS.items()}
SERVER_ENVELOPES = {t: _server_envelope(t, p) for t, p in SERVER_PAYLOADS.items()}

ClientEventAdapter: TypeAdapter[Any] = TypeAdapter(
    Annotated[Union[tuple(CLIENT_ENVELOPES.values())], Field(discriminator="type")]  # type: ignore[arg-type]  # noqa: UP007
)
ServerEventAdapter: TypeAdapter[Any] = TypeAdapter(
    Annotated[Union[tuple(SERVER_ENVELOPES.values())], Field(discriminator="type")]  # type: ignore[arg-type]  # noqa: UP007
)


def parse_client_event(raw: str | bytes) -> Strict:
    """Validate a client JSON envelope. Raises pydantic.ValidationError."""
    result: Strict = ClientEventAdapter.validate_json(raw)
    return result


def json_schemas() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Jugaad realtime protocol v1",
        "client": ClientEventAdapter.json_schema(),
        "server": ServerEventAdapter.json_schema(),
    }
