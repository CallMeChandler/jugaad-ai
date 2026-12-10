"""OpenAI Responses API streaming adapter (real mode only).

Wire protocol (checked 2026-12-08 against developers.openai.com API reference and
the official openai-python SDK types, which are generated from OpenAI's spec):
- `POST {base}/responses`, `Authorization: Bearer <key>`, body with `model`,
  `instructions` (developer-role text), `input` (message list), `stream: true`,
  `max_output_tokens`, `store`.
- Server-sent events (`event:` / `data:` lines); each JSON payload has `type` and
  `sequence_number`. Handled types: `response.output_text.delta` (`delta`),
  `response.refusal.delta` (`delta`), `response.completed` / `response.incomplete`
  / `response.failed` (full `response` object: `usage{input_tokens, output_tokens,
  input_tokens_details.cached_tokens}`, `incomplete_details.reason`,
  `error{code,message}`), and top-level `error` (`code`, `message`, `param`).
  A `[DONE]` data line is tolerated.
- HTTP errors before the stream starts: `{"error": {message, type, code, param}}`;
  429 may carry `Retry-After`; `x-request-id` identifies the request.

Privacy: `store: false` so the provider does not retain responses for later
retrieval by default; prompt content and provider error text are never logged.
No automatic retries: failures surface to the user as retryable or not.
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import SecretStr

from app.ai.context import AnswerContext, build_messages
from app.contracts.common import AnswerStyle, ProviderMode, QuestionKind
from app.observability import StructuredLogger
from app.providers.base import LLMEvent, ProviderError, TextDelta, UsageReport

log = StructuredLogger("app.providers.openai")

STRONG_STYLES = {AnswerStyle.CODE, AnswerStyle.SYSTEM_DESIGN}
STRONG_KINDS = {QuestionKind.CODING, QuestionKind.SYSTEM_DESIGN}
RETRYABLE_STREAM_CODES = {"rate_limit_exceeded", "server_error", "server_is_overloaded"}
PROVIDER_QUOTA_CODES = {
    "insufficient_quota",
    "credit_balance_exhausted",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
}


@dataclass(frozen=True, slots=True)
class SseEvent:
    event: str | None
    data: str


async def iter_sse(lines: AsyncIterator[str]) -> AsyncIterator[SseEvent]:
    """Minimal SSE decoder (WHATWG event-stream): fields `event` and `data`."""
    event: str | None = None
    data: list[str] = []
    async for raw in lines:
        line = raw.rstrip("\r")
        if line == "":
            if data:
                yield SseEvent(event, "\n".join(data))
            event, data = None, []
            continue
        if line.startswith(":"):
            continue  # comment / keep-alive
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data:
        yield SseEvent(event, "\n".join(data))


def _usage(response: dict[str, Any]) -> UsageReport | None:
    u = response.get("usage")
    if not isinstance(u, dict):
        return None
    details = u.get("input_tokens_details") or {}
    return UsageReport(
        input_tokens=int(u.get("input_tokens", 0)),
        output_tokens=int(u.get("output_tokens", 0)),
        estimated=False,
        cached_input_tokens=int(details.get("cached_tokens", 0) or 0),
    )


def _stream_error(code: str | None) -> ProviderError:
    code = code or "unknown"
    if code in PROVIDER_QUOTA_CODES:
        return ProviderError(
            "llm_provider_quota", "The OpenAI account is out of quota or credit.", retryable=False
        )
    return ProviderError(
        "llm_failed" if code not in RETRYABLE_STREAM_CODES else "llm_unavailable",
        f"The model failed to answer ({code}).",
        retryable=code in RETRYABLE_STREAM_CODES,
    )


class OpenAILLM:
    name = "openai"
    price_book = "openai"  # key into operator prices (app.budget.Pricing)
    mode = ProviderMode.REAL

    def __init__(
        self,
        api_key: SecretStr,
        fast_model: str,
        strong_model: str | None = None,
        *,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        vision_model: str | None = None,
        image_detail: str = "auto",
        reasoning_effort: Mapping[str, str] | None = None,
    ) -> None:
        if not fast_model:
            raise ValueError("OpenAI fast model must be configured explicitly")
        self.fast_model = fast_model
        self.strong_model = strong_model or fast_model
        # No default: image input is only sent to a model the operator named for it.
        self.vision_model = vision_model
        self.image_detail = image_detail
        self.reasoning_effort = dict(reasoning_effort or {})
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                "Content-Type": "application/json",
                "User-Agent": "jugaad-api",
            },
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=transport,
        )

    def model_id(self, ctx: AnswerContext) -> str:
        if ctx.image is not None:
            if not self.vision_model:
                raise ProviderError(
                    "vision_not_configured",
                    "Screenshots need JUGAAD_OPENAI_VISION_MODEL (and its price) to be set. "
                    "Nothing was sent; paste the problem text instead.",
                    retryable=False,
                )
            return self.vision_model
        if ctx.style in STRONG_STYLES or ctx.kind in STRONG_KINDS:
            return self.strong_model
        return self.fast_model

    def model_label(self, ctx: AnswerContext) -> str:
        return f"openai:{self.model_id(ctx)}"

    def request_body(self, ctx: AnswerContext) -> dict[str, Any]:
        messages = build_messages(ctx)
        system = next(m["content"] for m in messages if m["role"] == "system")
        rest: list[dict[str, Any]] = [
            {"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"
        ]
        if ctx.image is not None:
            # Responses API multimodal input: the last user message becomes a content list
            # with the text part and one base64 data-URL image part.
            data_url = f"data:{ctx.image.mime};base64," + base64.b64encode(ctx.image.data).decode(
                "ascii"
            )
            last = rest[-1]
            last["content"] = [
                {"type": "input_text", "text": last["content"]},
                {"type": "input_image", "image_url": data_url, "detail": self.image_detail},
            ]
        model = self.model_id(ctx)
        body: dict[str, Any] = {
            "model": model,
            "instructions": system,
            "input": rest,
            "stream": True,
            "max_output_tokens": ctx.max_output_tokens,
            "store": False,
        }
        effort = self.reasoning_effort.get(model)
        if effort is not None:
            body["reasoning"] = {"effort": effort}
        return body

    async def stream(self, ctx: AnswerContext) -> AsyncIterator[LLMEvent]:
        body = self.request_body(ctx)
        try:
            async with self._client.stream("POST", "responses", json=body) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                    raise self._http_error(resp, body["model"])
                refusal_started = False
                async for sse in iter_sse(resp.aiter_lines()):
                    if sse.data.strip() == "[DONE]":
                        break
                    try:
                        ev = json.loads(sse.data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    kind = ev.get("type") or sse.event
                    if kind == "response.output_text.delta":
                        delta = ev.get("delta")
                        if isinstance(delta, str) and delta:
                            yield TextDelta(delta)
                    elif kind == "response.refusal.delta":
                        delta = ev.get("delta")
                        if isinstance(delta, str) and delta:
                            if not refusal_started:
                                refusal_started = True
                                yield TextDelta("**The model declined to answer:** ")
                            yield TextDelta(delta)
                    elif kind == "response.completed":
                        usage = _usage(ev.get("response") or {})
                        if usage is not None:
                            yield usage
                        return
                    elif kind == "response.incomplete":
                        response = ev.get("response") or {}
                        reason = (response.get("incomplete_details") or {}).get("reason")
                        if reason == "max_output_tokens":
                            yield TextDelta("\n\n_[Answer cut off at the length limit.]_")
                        usage = _usage(response)
                        if usage is not None:
                            yield usage
                        if reason == "content_filter":
                            raise ProviderError(
                                "llm_content_filter",
                                "The provider's content filter stopped this answer.",
                                retryable=False,
                            )
                        return
                    elif kind == "response.failed":
                        response = ev.get("response") or {}
                        usage = _usage(response)
                        if usage is not None:
                            yield usage
                        err = response.get("error") or {}
                        log.warning("openai_response_failed", code=str(err.get("code")))
                        raise _stream_error(err.get("code"))
                    elif kind == "error":
                        code = ev.get("code")
                        if code is None and isinstance(ev.get("error"), dict):
                            code = ev["error"].get("code")
                        log.warning("openai_stream_error", code=str(code))
                        raise _stream_error(code)
                raise ProviderError(
                    "llm_stream_truncated",
                    "The model stream ended before completing.",
                    retryable=True,
                )
        except httpx.TimeoutException:
            raise ProviderError("llm_timeout", "OpenAI timed out.", retryable=True) from None
        except httpx.TransportError as exc:
            raise ProviderError(
                "llm_unavailable", f"Cannot reach OpenAI ({type(exc).__name__}).", retryable=True
            ) from None

    def _http_error(self, resp: httpx.Response, model: str) -> ProviderError:
        return map_http_error(resp, model, "llm")

    async def aclose(self) -> None:
        await self._client.aclose()


def map_http_error(resp: httpx.Response, model: str, prefix: str) -> ProviderError:
    """Map an OpenAI HTTP error to a stable code (`<prefix>_auth_failed`, ...).

    Provider error text is never surfaced or logged: it can echo key prefixes or
    user content. Only status, error code and request ID are logged.
    """
    try:
        err = resp.json().get("error") or {}
    except (json.JSONDecodeError, AttributeError):
        err = {}
    code = str(err.get("code") or "")
    status = resp.status_code
    log.warning(
        "openai_http_error",
        kind=prefix,
        status=status,
        code=code,
        request_id=resp.headers.get("x-request-id", ""),
    )
    if status == 401:
        return ProviderError(
            f"{prefix}_auth_failed", "OpenAI rejected the API key.", retryable=False
        )
    if status == 403:
        return ProviderError(
            f"{prefix}_forbidden",
            "OpenAI refused access for this account or region.",
            retryable=False,
        )
    if status == 404:
        return ProviderError(
            f"{prefix}_model_not_found",
            f"Model '{model}' was not found or is not available to this key.",
            retryable=False,
        )
    if status == 429:
        if code in PROVIDER_QUOTA_CODES:
            return ProviderError(
                f"{prefix}_provider_quota",
                "The OpenAI account is out of quota or credit.",
                retryable=False,
            )
        wait = resp.headers.get("retry-after")
        hint = f" Retry after {wait} s." if wait and wait.isdigit() else ""
        return ProviderError(
            f"{prefix}_rate_limited", "OpenAI rate limit reached." + hint, retryable=True
        )
    if status == 400:
        param = str(err.get("param") or "")
        detail = ", ".join(x for x in (code, param) if x) or "invalid request"
        return ProviderError(
            f"{prefix}_bad_request", f"OpenAI rejected the request ({detail}).", retryable=False
        )
    if status >= 500:
        return ProviderError(
            f"{prefix}_unavailable", f"OpenAI is unavailable (HTTP {status}).", retryable=True
        )
    return ProviderError(f"{prefix}_failed", f"OpenAI returned HTTP {status}.", retryable=False)
