"""Bring-your-own-key (ADR 0026).

The desktop app keeps the user's provider key in the OS keyring and sends it once
per session over TLS to `PUT /v1/sessions/{id}/byok`. The API holds it **only in
process memory**, bound to that session and user, and forgets it when the session
ends, is deleted, or the user clears it. It is never written to the database, logs,
event log, idempotency cache or error messages.

BYOK answers use only the user's key (no fallback onto operator-paid providers) and
only model IDs the operator configured; usage is metered as `byok_*` for
transparency and does not count against plan tokens or the operator budget.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import SecretStr

from app.config import Settings
from app.providers.base import LLMProvider

ByokProvider = Literal["openai", "anthropic"]
# Format checks only (no network call): printable, no whitespace, plausible length.
_KEY_SHAPE = re.compile(r"^[A-Za-z0-9_\-]{20,300}$")
_PREFIX: dict[str, str] = {"openai": "sk-", "anthropic": "sk-ant-"}


class ByokRejected(ValueError):
    pass


def byok_providers(settings: Settings) -> list[ByokProvider]:
    if not settings.byok_enabled or settings.provider_mode != "real":
        return []
    out: list[ByokProvider] = []
    if settings.openai_fast_model:
        out.append("openai")
    if settings.anthropic_fast_model:
        out.append("anthropic")
    return out


@dataclass(slots=True)
class _Entry:
    user_id: UUID
    provider: ByokProvider
    llm: LLMProvider


class ByokStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._entries: dict[UUID, _Entry] = {}
        self._lock = asyncio.Lock()

    @property
    def providers(self) -> list[ByokProvider]:
        return byok_providers(self.settings)

    def _build(self, provider: ByokProvider, key: SecretStr) -> LLMProvider:
        s = self.settings
        if provider == "openai":
            from app.providers.openai_llm import OpenAILLM

            assert s.openai_fast_model is not None
            llm: LLMProvider = OpenAILLM(
                key,
                s.openai_fast_model,
                s.openai_strong_model,
                base_url=s.openai_base_url,
                timeout_s=s.provider_timeout_s,
                vision_model=s.openai_vision_model,
                image_detail=s.openai_image_detail,
                reasoning_effort=s.openai_reasoning_effort,
            )
            llm.name = "openai-byok"
            return llm
        from app.providers.anthropic_llm import AnthropicLLM

        assert s.anthropic_fast_model is not None
        return AnthropicLLM(
            key,
            s.anthropic_fast_model,
            s.anthropic_strong_model,
            vision_model=s.anthropic_vision_model,
            effort=s.anthropic_effort,
            base_url=s.anthropic_base_url,
            timeout_s=s.provider_timeout_s,
            name="anthropic-byok",
        )

    async def put(
        self, session_id: UUID, user_id: UUID, provider: ByokProvider, key: SecretStr
    ) -> None:
        if provider not in self.providers:
            raise ByokRejected("byok_unavailable")
        raw = key.get_secret_value()
        if not _KEY_SHAPE.match(raw) or not raw.startswith(_PREFIX[provider]):
            raise ByokRejected("byok_key_format")
        llm = self._build(provider, key)
        async with self._lock:
            old = self._entries.pop(session_id, None)
            self._entries[session_id] = _Entry(user_id, provider, llm)
        if old is not None:
            await old.llm.aclose()

    def status(self, session_id: UUID, user_id: UUID) -> ByokProvider | None:
        e = self._entries.get(session_id)
        return e.provider if e is not None and e.user_id == user_id else None

    def provider_for(self, session_id: UUID, user_id: UUID) -> LLMProvider | None:
        e = self._entries.get(session_id)
        return e.llm if e is not None and e.user_id == user_id else None

    async def clear(self, session_id: UUID) -> None:
        async with self._lock:
            old = self._entries.pop(session_id, None)
        if old is not None:
            await old.llm.aclose()

    async def aclose(self) -> None:
        for sid in list(self._entries):
            await self.clear(sid)

    def __len__(self) -> int:
        return len(self._entries)
