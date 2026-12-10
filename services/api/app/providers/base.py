"""Provider interfaces (LLM, STT, embeddings) and shared error types."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from app.contracts.common import AudioSource, ProviderMode

if TYPE_CHECKING:
    from app.ai.context import AnswerContext
    from app.contracts.audio_frame import AudioFrame


class ProviderError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


# ---------------------------------------------------------------- LLM


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class UsageReport:
    input_tokens: int
    output_tokens: int
    estimated: bool
    cached_input_tokens: int = 0


LLMEvent = TextDelta | UsageReport


class LLMProvider(Protocol):
    name: str
    mode: ProviderMode

    def model_label(self, ctx: AnswerContext) -> str: ...

    def model_id(self, ctx: AnswerContext) -> str:
        """Provider model id used for this context (pricing key)."""
        ...

    def stream(self, ctx: AnswerContext) -> AsyncIterator[LLMEvent]: ...

    async def aclose(self) -> None: ...


# ---------------------------------------------------------------- STT


@dataclass(frozen=True, slots=True)
class SttResult:
    is_final: bool
    text: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class SttGap:
    """Audio the provider never received (e.g. dropped while reconnecting)."""

    start_ms: int
    end_ms: int
    reason: Literal["provider_reconnect", "overflow"]


SttEvent = SttResult | SttGap


class SttStream(Protocol):
    async def send(self, frame: AudioFrame) -> None: ...

    def results(self) -> AsyncIterator[SttEvent]: ...

    async def close(self) -> None: ...


class SttProvider(Protocol):
    name: str
    mode: ProviderMode

    async def open(self, source: AudioSource, language: str) -> SttStream: ...


# ---------------------------------------------------------------- embeddings


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    vectors: list[list[float]]
    input_tokens: int  # as reported by the provider (0 for local/mock)


class EmbeddingProvider(Protocol):
    name: str
    mode: ProviderMode
    model: str

    async def embed(self, texts: list[str]) -> EmbeddingBatch: ...

    async def aclose(self) -> None: ...


HealthState = Literal["ok", "degraded", "unavailable", "disabled"]
