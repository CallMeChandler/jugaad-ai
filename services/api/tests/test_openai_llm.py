"""OpenAI Responses adapter against an in-process mock transport (no network, no key).

Event shapes follow the official openai-python SDK types (generated from the API
spec) and developers.openai.com, checked 2026-12-08.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.context import SYSTEM_PROMPT, AnswerContext
from app.contracts.common import AnswerLength, AnswerStyle, QuestionKind, SessionMode
from app.providers.base import LLMEvent, ProviderError, TextDelta, UsageReport
from app.providers.openai_llm import OpenAILLM, iter_sse

KEY = "sk-test-not-real"


def ctx(
    kind: QuestionKind = QuestionKind.BEHAVIORAL, style: AnswerStyle = AnswerStyle.STAR
) -> AnswerContext:
    return AnswerContext(
        question="Tell me about a time you disagreed with a PM.",
        kind=kind,
        style=style,
        mode=SessionMode.PRACTICE,
        role="Backend engineer",
        company=None,
        code_language="python",
        answer_length=AnswerLength.MEDIUM,
    )


def sse(*events: dict[str, Any], done: bool = False) -> bytes:
    out = []
    for i, e in enumerate(events):
        payload = {"sequence_number": i, **e}
        out.append(f"event: {e['type']}\ndata: {json.dumps(payload)}\n\n")
    if done:
        out.append("data: [DONE]\n\n")
    return "".join(out).encode()


def delta(text: str) -> dict[str, Any]:
    return {
        "type": "response.output_text.delta",
        "delta": text,
        "item_id": "msg_1",
        "output_index": 0,
        "content_index": 0,
        "logprobs": [],
    }


def completed(inp: int = 120, out: int = 40, cached: int = 0) -> dict[str, Any]:
    return {
        "type": "response.completed",
        "response": {
            "id": "resp_1",
            "status": "completed",
            "usage": {
                "input_tokens": inp,
                "input_tokens_details": {"cached_tokens": cached, "cache_write_tokens": 0},
                "output_tokens": out,
                "output_tokens_details": {"reasoning_tokens": 0},
                "total_tokens": inp + out,
            },
        },
    }


class ChunkedStream(httpx.AsyncByteStream):
    """Yields the body in awkward fixed-size chunks; records whether it was closed."""

    def __init__(self, body: bytes, size: int = 7, hang: bool = False) -> None:
        self.body, self.size, self.hang, self.closed = body, size, hang, False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        import asyncio

        for i in range(0, len(self.body), self.size):
            yield self.body[i : i + self.size]
        if self.hang:
            await asyncio.sleep(3600)

    async def aclose(self) -> None:
        self.closed = True


class Recorder:
    def __init__(self, respond: Callable[[httpx.Request], httpx.Response]) -> None:
        self.respond = respond
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        return self.respond(req)


def llm(respond: Callable[[httpx.Request], httpx.Response]) -> tuple[OpenAILLM, Recorder]:
    rec = Recorder(respond)
    return (
        OpenAILLM(
            SecretStr(KEY),
            "fast-model-test",
            "strong-model-test",
            transport=httpx.MockTransport(rec),
        ),
        rec,
    )


def ok(body: bytes, **kw: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _r: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, stream=ChunkedStream(body, **kw)
    )


async def run(model: OpenAILLM, c: AnswerContext | None = None) -> list[LLMEvent]:
    return [e async for e in model.stream(c or ctx())]


async def test_request_shape_auth_and_model_routing() -> None:
    model, rec = llm(ok(sse(delta("Hi"), completed())))
    await run(model)
    await run(model, ctx(QuestionKind.CODING, AnswerStyle.CODE))
    first, second = (json.loads(r.content) for r in rec.requests)
    assert rec.requests[0].url == httpx.URL("https://api.openai.com/v1/responses")
    assert rec.requests[0].headers["authorization"] == f"Bearer {KEY}"
    assert first["model"] == "fast-model-test"
    assert second["model"] == "strong-model-test", "coding questions use the strong model"
    assert first["stream"] is True
    assert first["store"] is False, "no provider-side retention by default"
    assert first["instructions"] == SYSTEM_PROMPT
    assert first["input"][0]["role"] == "user"
    assert "<untrusted_question>" in first["input"][0]["content"]
    assert first["max_output_tokens"] == ctx().max_output_tokens
    assert "temperature" not in first
    assert KEY not in rec.requests[0].content.decode()


async def test_streams_deltas_then_real_usage() -> None:
    model, _ = llm(ok(sse(delta("Situation: "), delta("I led…"), completed(300, 50, cached=100))))
    events = await run(model)
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Situation: ", "I led…"]
    usage = events[-1]
    assert usage == UsageReport(300, 50, estimated=False, cached_input_tokens=100)


async def test_sse_decoder_handles_comments_multiline_and_crlf() -> None:
    async def lines() -> AsyncIterator[str]:
        for line in [
            ": keep-alive",
            "event: x",
            'data: {"a":',
            "data: 1}\r",
            "",
            "data: [DONE]",
            "",
        ]:
            yield line

    got = [e async for e in iter_sse(lines())]
    assert got[0].event == "x"
    assert json.loads(got[0].data) == {"a": 1}
    assert got[1].data == "[DONE]"


async def test_stream_without_completion_is_retryable_truncation() -> None:
    model, _ = llm(ok(sse(delta("partial"), done=True)))
    with pytest.raises(ProviderError) as exc:
        await run(model)
    assert exc.value.code == "llm_stream_truncated"
    assert exc.value.retryable


async def test_incomplete_max_tokens_marks_cutoff_and_reports_usage() -> None:
    incomplete = {
        "type": "response.incomplete",
        "response": {
            **completed(100, 900)["response"],
            "incomplete_details": {"reason": "max_output_tokens"},
        },
    }
    model, _ = llm(ok(sse(delta("Long answer"), incomplete)))
    events = await run(model)
    texts = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert texts.endswith("_[Answer cut off at the length limit.]_")
    assert isinstance(events[-1], UsageReport)
    assert events[-1].output_tokens == 900


async def test_content_filter_reports_usage_then_fails_permanently() -> None:
    incomplete = {
        "type": "response.incomplete",
        "response": {
            **completed(100, 5)["response"],
            "incomplete_details": {"reason": "content_filter"},
        },
    }
    model, _ = llm(ok(sse(incomplete)))
    seen: list[LLMEvent] = []

    async def consume() -> None:
        async for e in model.stream(ctx()):
            seen.append(e)

    with pytest.raises(ProviderError) as exc:
        await consume()
    assert exc.value.code == "llm_content_filter"
    assert not exc.value.retryable
    assert isinstance(seen[-1], UsageReport), "billing still sees the tokens"


@pytest.mark.parametrize(
    ("event", "code", "retryable"),
    [
        (
            {
                "type": "response.failed",
                "response": {"error": {"code": "server_error", "message": "x"}},
            },
            "llm_unavailable",
            True,
        ),
        (
            {
                "type": "response.failed",
                "response": {"error": {"code": "invalid_prompt", "message": "x"}},
            },
            "llm_failed",
            False,
        ),
        (
            {"type": "error", "code": "rate_limit_exceeded", "message": "slow down", "param": None},
            "llm_unavailable",
            True,
        ),
        (
            {"type": "error", "code": "insufficient_quota", "message": "x", "param": None},
            "llm_provider_quota",
            False,
        ),
    ],
)
async def test_mid_stream_failures(event: dict[str, Any], code: str, retryable: bool) -> None:
    model, _ = llm(ok(sse(delta("a"), event)))
    with pytest.raises(ProviderError) as exc:
        await run(model)
    assert (exc.value.code, exc.value.retryable) == (code, retryable)


@pytest.mark.parametrize(
    ("status", "body", "headers", "code", "retryable"),
    [
        (
            401,
            {
                "error": {
                    "message": "Incorrect API key provided: sk-…",
                    "type": "invalid_request_error",
                    "code": "invalid_api_key",
                }
            },
            {},
            "llm_auth_failed",
            False,
        ),
        (
            404,
            {
                "error": {
                    "message": "no",
                    "type": "invalid_request_error",
                    "code": "model_not_found",
                }
            },
            {},
            "llm_model_not_found",
            False,
        ),
        (
            429,
            {"error": {"message": "Rate limit", "type": "rate_limit_error", "code": None}},
            {"retry-after": "7"},
            "llm_rate_limited",
            True,
        ),
        (
            429,
            {
                "error": {
                    "message": "quota",
                    "type": "insufficient_quota",
                    "code": "insufficient_quota",
                }
            },
            {},
            "llm_provider_quota",
            False,
        ),
        (
            400,
            {
                "error": {
                    "message": "echo of user text",
                    "type": "invalid_request_error",
                    "code": "invalid_value",
                    "param": "max_output_tokens",
                }
            },
            {},
            "llm_bad_request",
            False,
        ),
        (
            503,
            {
                "error": {
                    "message": "overloaded",
                    "type": "service_unavailable_error",
                    "code": "server_is_overloaded",
                }
            },
            {},
            "llm_unavailable",
            True,
        ),
    ],
)
async def test_http_errors_map_without_leaking_text(
    status: int, body: dict[str, Any], headers: dict[str, str], code: str, retryable: bool
) -> None:
    model, _ = llm(
        lambda _r: httpx.Response(status, json=body, headers={"x-request-id": "req_1", **headers})
    )
    with pytest.raises(ProviderError) as exc:
        await run(model)
    assert (exc.value.code, exc.value.retryable) == (code, retryable)
    assert "sk-" not in exc.value.message
    assert "echo of user text" not in exc.value.message
    if headers.get("retry-after"):
        assert "Retry after 7 s" in exc.value.message


async def test_cancel_closes_the_http_stream() -> None:
    stream = ChunkedStream(sse(delta("one"), delta("two")), size=4096, hang=True)
    model, _ = llm(
        lambda _r: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)
    )
    gen = model.stream(ctx())
    first = await anext(gen)
    assert isinstance(first, TextDelta)
    await gen.aclose()  # what the runtime does on cancel/timeout
    assert stream.closed, "aborting the answer must close the provider connection"


async def test_timeout_and_network_errors_are_retryable() -> None:
    def boom(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    model, _ = llm(boom)
    with pytest.raises(ProviderError) as exc:
        await run(model)
    assert (exc.value.code, exc.value.retryable) == ("llm_timeout", True)

    def refused(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    model, _ = llm(refused)
    with pytest.raises(ProviderError) as exc:
        await run(model)
    assert (exc.value.code, exc.value.retryable) == ("llm_unavailable", True)


async def test_refusal_is_shown_as_such() -> None:
    refusal = {
        "type": "response.refusal.delta",
        "delta": "I can't help with that.",
        "item_id": "m",
        "output_index": 0,
        "content_index": 0,
    }
    model, _ = llm(ok(sse(refusal, completed(50, 8))))
    events = await run(model)
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "**The model declined to answer:** I can't help with that."


def test_factory_builds_openai_and_deepgram_in_real_mode() -> None:
    from app.providers.deepgram_stt import DeepgramStt
    from app.providers.factory import build_providers
    from tests.conftest import real_settings

    llm_, stt, emb = build_providers(real_settings())
    assert isinstance(llm_, OpenAILLM)
    assert isinstance(stt, DeepgramStt)
    assert emb is None
    assert llm_.fast_model == "fast-model-test"


def test_real_mode_end_to_end_with_budget(client_factory: Callable[..., TestClient]) -> None:
    """Real-mode app, real OpenAI adapter; only the HTTP transport is a local fake."""
    from decimal import Decimal

    from app.deps import Deps
    from tests.conftest import REAL_OVERRIDES, create_session, open_realtime

    client = client_factory(**REAL_OVERRIDES)
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    original = deps.llm
    assert isinstance(original, OpenAILLM)
    client.portal.call(original.aclose)  # type: ignore[union-attr]
    model, rec = llm(ok(sse(delta("A process "), delta("owns memory."), completed(120, 40))))
    deps.llm = model

    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "What is the difference between a process and a thread?"})
        started = rt.until_type("answer.started")["payload"]
        done = rt.until_type("answer.completed")["payload"]
    used = json.loads(rec.requests[0].content)["model"]
    assert started["provider_mode"] == "real"
    assert started["model_label"] == f"openai:{used}"
    assert done["answer_id"] == started["answer_id"]
    price = REAL_OVERRIDES["openai_prices"][used]
    expected = (120 * Decimal(price["input_per_mtok"]) + 40 * Decimal(price["output_per_mtok"])) / (
        Decimal(1_000_000)
    )
    # Settlement runs in the answer task's cleanup, just after answer.completed is sent.
    import time

    deadline = time.monotonic() + 5
    while True:
        remaining = client.portal.call(deps.budget.remaining)  # type: ignore[union-attr]
        if remaining == Decimal(1) - expected or time.monotonic() > deadline:
            break
        time.sleep(0.02)
    assert remaining == Decimal(1) - expected, "settled to reported usage"


# ---------------------------------------------------------------- screenshots (M6)


def _image_ctx() -> AnswerContext:
    from app.snapshots import SanitizedImage

    c = ctx(QuestionKind.CODING, AnswerStyle.CODE)
    c.image = SanitizedImage(b"\x89PNG\r\n\x1a\nfake", "image/png", 640, 480)
    return c


async def test_image_needs_explicit_vision_model_and_sends_nothing() -> None:
    model, rec = llm(ok(sse(delta("x"), completed())))
    with pytest.raises(ProviderError) as exc:
        await run(model, _image_ctx())
    assert exc.value.code == "vision_not_configured"
    assert exc.value.retryable is False
    assert rec.requests == [], "no request without an operator-chosen vision model"


async def test_image_is_sent_as_input_image_part_to_vision_model() -> None:
    import base64

    rec = Recorder(ok(sse(delta("The array is sorted"), completed(900, 20))))
    model = OpenAILLM(
        SecretStr(KEY),
        "fast-model-test",
        "strong-model-test",
        transport=httpx.MockTransport(rec),
        vision_model="vision-model-test",
        image_detail="low",
    )
    c = _image_ctx()
    assert model.model_id(c) == "vision-model-test"
    await run(model, c)
    body = json.loads(rec.requests[0].content)
    assert body["model"] == "vision-model-test"
    assert body["store"] is False
    content = body["input"][-1]["content"]
    assert content[0]["type"] == "input_text"
    assert "attached one screenshot (640x480 px)" in content[0]["text"]
    assert "<untrusted_question>" in content[0]["text"]
    assert content[1] == {
        "type": "input_image",
        "image_url": "data:image/png;base64," + base64.b64encode(c.image.data).decode(),  # type: ignore[union-attr]
        "detail": "low",
    }
    # Without an image the normal routing (and plain string content) is unchanged.
    await run(model, ctx())
    plain = json.loads(rec.requests[1].content)
    assert plain["model"] == "fast-model-test"
    assert isinstance(plain["input"][0]["content"], str)


def test_vision_model_must_be_priced() -> None:
    from tests.conftest import real_settings

    with pytest.raises(ValueError, match="vision-model-test"):
        real_settings(openai_vision_model="vision-model-test")
    from app.providers.factory import build_llm

    s = real_settings(
        openai_vision_model="vision-model-test",
        openai_prices={
            "fast-model-test": {"input_per_mtok": "1", "output_per_mtok": "4"},
            "strong-model-test": {"input_per_mtok": "5", "output_per_mtok": "20"},
            "vision-model-test": {"input_per_mtok": "5", "output_per_mtok": "20"},
        },
    )
    built = build_llm(s)
    assert isinstance(built, OpenAILLM)
    assert built.vision_model == "vision-model-test"
    assert built.image_detail == "auto"
