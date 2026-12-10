"""Anthropic Messages API streaming adapter (real mode, operator-approved fallback or BYOK).

Uses the official `anthropic` Python SDK (2.18.x, checked 2026-12-09 against the
installed package): `AsyncAnthropic(api_key=..., base_url=..., max_retries=0)`,
`client.messages.stream(model, max_tokens, system, messages, output_config)` as an
async context manager; iterating it yields events where `type == "text"` carries
`event.text`; `await stream.get_final_message()` returns `stop_reason` and `usage`
(`input_tokens`, `output_tokens`, `cache_read_input_tokens`,
`cache_creation_input_tokens`). Errors are SDK exception classes
(`AuthenticationError`, `RateLimitError`, `OverloadedError`, `APITimeoutError`, ...);
errors that arrive mid-stream surface as `APIStatusError`.

- Model IDs come only from operator configuration; nothing is guessed.
- `max_retries=0`: retries and failover are the router's job (bounded, visible).
- No server-side model fallback is requested: the model that answers is the model
  shown to the user.
- Provider error text is never logged or surfaced (it can echo request content).
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from typing import Any

import anthropic
import httpx2
from pydantic import SecretStr

from app.ai.context import AnswerContext, build_messages
from app.contracts.common import ProviderMode
from app.observability import StructuredLogger
from app.providers.base import LLMEvent, ProviderError, TextDelta, UsageReport
from app.providers.openai_llm import STRONG_KINDS, STRONG_STYLES

log = StructuredLogger("app.providers.anthropic")


def _map_error(exc: Exception, model: str) -> ProviderError:
    """Stable codes for SDK exceptions (same vocabulary as the OpenAI adapter)."""
    status = getattr(exc, "status_code", None)
    log.warning(
        "anthropic_error",
        kind=type(exc).__name__,
        status=status if isinstance(status, int) else 0,
        request_id=str(getattr(exc, "request_id", "") or ""),
    )
    if isinstance(exc, anthropic.APITimeoutError):
        return ProviderError("llm_timeout", "Anthropic timed out.", retryable=True)
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderError("llm_unavailable", "Cannot reach Anthropic.", retryable=True)
    if isinstance(exc, anthropic.AuthenticationError):
        return ProviderError("llm_auth_failed", "Anthropic rejected the API key.", retryable=False)
    if isinstance(exc, anthropic.PermissionDeniedError):
        return ProviderError(
            "llm_forbidden", "Anthropic refused access for this key.", retryable=False
        )
    if isinstance(exc, anthropic.NotFoundError):
        return ProviderError(
            "llm_model_not_found",
            f"Model '{model}' was not found or is not available to this key.",
            retryable=False,
        )
    if isinstance(exc, anthropic.PaymentRequiredError):
        return ProviderError(
            "llm_provider_quota", "The Anthropic account is out of credit.", retryable=False
        )
    if isinstance(exc, anthropic.RateLimitError):
        return ProviderError("llm_rate_limited", "Anthropic rate limit reached.", retryable=True)
    if isinstance(exc, anthropic.BadRequestError):
        return ProviderError("llm_bad_request", "Anthropic rejected the request.", retryable=False)
    if isinstance(exc, anthropic.APIStatusError):
        code = exc.status_code
        if code >= 500 or code == 529:
            return ProviderError(
                "llm_unavailable", f"Anthropic is unavailable (HTTP {code}).", retryable=True
            )
        return ProviderError("llm_failed", f"Anthropic returned HTTP {code}.", retryable=False)
    return ProviderError("llm_failed", "The Anthropic request failed.", retryable=False)


class AnthropicLLM:
    name = "anthropic"
    price_book = "anthropic"  # key into operator prices (app.budget.Pricing)
    mode = ProviderMode.REAL

    def __init__(
        self,
        api_key: SecretStr,
        fast_model: str,
        strong_model: str | None = None,
        *,
        vision_model: str | None = None,
        effort: str | None = None,
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 30.0,
        http_client: httpx2.AsyncClient | None = None,
        name: str = "anthropic",
    ) -> None:
        if not fast_model:
            raise ValueError("Anthropic fast model must be configured explicitly")
        self.name = name
        self.fast_model = fast_model
        self.strong_model = strong_model or fast_model
        self.vision_model = vision_model
        self.effort = effort
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            base_url=base_url,
            timeout=timeout_s,
            max_retries=0,
            http_client=http_client,
            default_headers={"User-Agent": "jugaad-api"},
        )

    def model_id(self, ctx: AnswerContext) -> str:
        if ctx.image is not None:
            if not self.vision_model:
                raise ProviderError(
                    "vision_not_configured",
                    "Screenshots need JUGAAD_ANTHROPIC_VISION_MODEL (and its price) to be set. "
                    "Nothing was sent; paste the problem text instead.",
                    retryable=False,
                )
            return self.vision_model
        if ctx.style in STRONG_STYLES or ctx.kind in STRONG_KINDS:
            return self.strong_model
        return self.fast_model

    def model_label(self, ctx: AnswerContext) -> str:
        return f"{self.name}:{self.model_id(ctx)}"

    def request_kwargs(self, ctx: AnswerContext) -> dict[str, Any]:
        messages = build_messages(ctx)
        system = next(m["content"] for m in messages if m["role"] == "system")
        rest: list[dict[str, Any]] = [
            {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
        ]
        if ctx.image is not None:
            last = rest[-1]
            last["content"] = [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": ctx.image.mime,
                        "data": base64.b64encode(ctx.image.data).decode("ascii"),
                    },
                },
                {"type": "text", "text": last["content"]},
            ]
        kwargs: dict[str, Any] = {
            "model": self.model_id(ctx),
            "max_tokens": ctx.max_output_tokens,
            "system": system,
            "messages": rest,
        }
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        return kwargs

    async def stream(self, ctx: AnswerContext) -> AsyncIterator[LLMEvent]:
        kwargs = self.request_kwargs(ctx)
        model = str(kwargs["model"])
        try:
            async with self._client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "text" and event.text:
                        yield TextDelta(event.text)
                final = await stream.get_final_message()
        except anthropic.AnthropicError as exc:
            raise _map_error(exc, model) from None
        if final.stop_reason == "refusal":
            yield TextDelta("\n\n**The model declined to answer.**")
        elif final.stop_reason in ("max_tokens", "model_context_window_exceeded"):
            yield TextDelta("\n\n_[Answer cut off at the length limit.]_")
        u = final.usage
        cache_read = int(u.cache_read_input_tokens or 0)
        cache_write = int(u.cache_creation_input_tokens or 0)
        yield UsageReport(
            # Anthropic's input_tokens excludes cache reads/writes; report the total.
            input_tokens=int(u.input_tokens) + cache_read + cache_write,
            output_tokens=int(u.output_tokens),
            estimated=False,
            cached_input_tokens=cache_read,
        )

    async def aclose(self) -> None:
        await self._client.close()
