"""Model routing (M9): approved-only, visible, bounded failover; circuit breaker; BYOK;
Anthropic adapter against a local fake transport (no network)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.context import AnswerContext
from app.byok import ByokRejected, ByokStore
from app.contracts.common import AnswerLength, AnswerStyle, QuestionKind, SessionMode
from app.deps import Deps
from app.providers.anthropic_llm import AnthropicLLM
from app.providers.base import ProviderError, TextDelta, UsageReport
from app.providers.fake_llm import FakeLLM
from app.providers.router import LLMRouter
from tests.conftest import DEMO, create_session, make_settings, open_realtime, real_settings


class NamedFake(FakeLLM):
    def __init__(self, name: str) -> None:
        super().__init__(delay_ms=0)
        self.name = name
        self.calls = 0

    def model_label(self, ctx: AnswerContext) -> str:
        return f"{self.name}:model"

    async def stream(self, ctx: AnswerContext):  # type: ignore[no-untyped-def,override]
        self.calls += 1
        async for e in super().stream(ctx):
            yield e


def _with_fallback(client: TestClient) -> tuple[Deps, FakeLLM, NamedFake]:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    assert isinstance(deps.llm, FakeLLM)
    fallback = NamedFake("fallback")
    deps.router = LLMRouter(fallback, circuit_failures=2, circuit_cooldown_s=60)
    return deps, deps.llm, fallback


def _allow_fallback(client: TestClient, allow: bool) -> None:
    r = client.put("/v1/me/preferences", json={"allow_provider_fallback": allow}, headers=DEMO)
    assert r.status_code == 200, r.text


def _ask(client: TestClient, text: str = "What is a race condition?") -> list[dict[str, Any]]:
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": text})
        rt.until(lambda m: m["type"] in ("answer.completed", "answer.failed"))
    return rt.received


def test_failover_is_visible_and_only_before_first_token(client: TestClient) -> None:
    _, primary, fallback = _with_fallback(client)
    _allow_fallback(client, True)
    primary.fail_next = 1
    events = _ask(client)
    types = [m["type"] for m in events if m["type"].startswith("answer.")]
    # started(primary) -> rerouted -> started(fallback) -> deltas -> completed
    assert types[0] == "answer.started"
    assert types[1] == "answer.rerouted"
    assert types[2] == "answer.started"
    assert types[-1] == "answer.completed"
    rerouted = next(m for m in events if m["type"] == "answer.rerouted")["payload"]
    assert rerouted["from_label"] == "mock-fixture-llm"
    assert rerouted["to_label"] == "fallback:model"
    assert rerouted["reason_code"] == "provider_unavailable"
    started = [m["payload"] for m in events if m["type"] == "answer.started"]
    assert started[1]["model_label"] == "fallback:model"
    # No delta was emitted before the switch (nothing spliced).
    first_delta = next(i for i, m in enumerate(events) if m["type"] == "answer.delta")
    reroute_at = next(i for i, m in enumerate(events) if m["type"] == "answer.rerouted")
    assert first_delta > reroute_at
    assert fallback.calls == 1


def test_no_failover_without_user_opt_in(client: TestClient) -> None:
    _, primary, fallback = _with_fallback(client)
    _allow_fallback(client, False)
    primary.fail_next = 1
    events = _ask(client)
    assert any(m["type"] == "answer.failed" for m in events)
    assert not any(m["type"] == "answer.rerouted" for m in events)
    assert fallback.calls == 0


def test_no_failover_after_first_token(client: TestClient) -> None:
    _, primary, fallback = _with_fallback(client)
    _allow_fallback(client, True)
    primary.fail_after_pieces = 2
    events = _ask(client)
    failed = next(m for m in events if m["type"] == "answer.failed")["payload"]
    assert failed["retryable"] is True
    assert not any(m["type"] == "answer.rerouted" for m in events)
    assert fallback.calls == 0


def test_non_retryable_errors_do_not_fail_over(client: TestClient) -> None:
    _, primary, fallback = _with_fallback(client)
    _allow_fallback(client, True)
    primary.fail_next = 1
    primary.fail_error = ProviderError("llm_auth_failed", "bad key", retryable=False)
    events = _ask(client)
    assert next(m for m in events if m["type"] == "answer.failed")["payload"]["code"] == (
        "llm_auth_failed"
    )
    assert fallback.calls == 0


def test_failover_is_bounded_to_one_switch(client: TestClient) -> None:
    _, primary, fallback = _with_fallback(client)
    _allow_fallback(client, True)
    primary.fail_next = 1
    fallback.fail_next = 1
    events = _ask(client)
    assert sum(m["type"] == "answer.rerouted" for m in events) == 1
    assert any(m["type"] == "answer.failed" for m in events)
    assert fallback.calls == 1


def test_open_circuit_routes_straight_to_fallback_and_says_so(client: TestClient) -> None:
    deps, primary, _ = _with_fallback(client)
    _allow_fallback(client, True)
    deps.router.breaker.failure(primary.name)
    deps.router.breaker.failure(primary.name)
    assert deps.router.breaker.is_open(primary.name)
    events = _ask(client)
    rerouted = next(m for m in events if m["type"] == "answer.rerouted")["payload"]
    assert rerouted["reason_code"] == "circuit_open"
    # The primary was never called; only one answer.started (the fallback's).
    started = [m["payload"] for m in events if m["type"] == "answer.started"]
    assert [s["model_label"] for s in started] == ["fallback:model"]
    assert events.index(next(m for m in events if m["type"] == "answer.rerouted")) < events.index(
        next(m for m in events if m["type"] == "answer.started")
    )


def test_open_circuit_without_opt_in_still_uses_primary(client: TestClient) -> None:
    deps, primary, fallback = _with_fallback(client)
    _allow_fallback(client, False)
    for _ in range(2):
        deps.router.breaker.failure(primary.name)
    events = _ask(client)
    assert any(m["type"] == "answer.completed" for m in events)
    assert fallback.calls == 0


def test_circuit_breaker_opens_and_recovers() -> None:
    now = [0.0]
    router = LLMRouter(None, circuit_failures=3, circuit_cooldown_s=30, clock=lambda: now[0])
    primary = NamedFake("p")
    for _ in range(2):
        router.record(primary, ok=False)
    assert not router.breaker.is_open("p")
    router.record(primary, ok=False)
    assert router.breaker.is_open("p")
    now[0] = 31.0
    assert not router.breaker.is_open("p")
    router.record(primary, ok=True)
    assert router.breaker.state("p") == "closed"


def test_byok_route_never_falls_back_to_operator_providers() -> None:
    router = LLMRouter(NamedFake("fallback"))
    byok = NamedFake("openai-byok")
    routes = router.routes(NamedFake("primary"), allow_fallback=True, byok=byok)
    assert [r.provider.name for r in routes] == ["openai-byok"]
    assert routes[0].byok


async def test_concurrency_cap_rejects_when_saturated() -> None:
    router = LLMRouter(None, concurrency=1, acquire_timeout_s=0.05)
    await router.acquire()
    with pytest.raises(ProviderError) as exc:
        await router.acquire()
    assert exc.value.code == "llm_busy"
    router.release()
    await router.acquire()
    router.release()


def test_preferences_round_trip_in_me(client: TestClient) -> None:
    assert client.get("/v1/me", headers=DEMO).json()["preferences"] == {
        "allow_provider_fallback": False
    }
    _allow_fallback(client, True)
    me = client.get("/v1/me", headers=DEMO).json()
    assert me["preferences"]["allow_provider_fallback"] is True
    assert me["features"]["provider_fallback"] is None  # mock mode: nothing configured


# ---------------------------------------------------------------- BYOK


async def test_byok_requires_real_mode_and_valid_shape() -> None:
    store = ByokStore(make_settings())
    assert store.providers == []
    with pytest.raises(ByokRejected):
        await store.put(
            __import__("uuid").uuid4(),
            __import__("uuid").uuid4(),
            "openai",
            SecretStr("sk-" + "a" * 40),
        )
    real = ByokStore(real_settings(byok_enabled=True))
    assert real.providers == ["openai"]
    import uuid

    sid, uid = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(ByokRejected):
        await real.put(sid, uid, "openai", SecretStr("not a key at all, has spaces"))
    with pytest.raises(ByokRejected):
        await real.put(sid, uid, "anthropic", SecretStr("sk-ant-" + "a" * 40))  # not configured
    await real.put(sid, uid, "openai", SecretStr("sk-" + "a" * 40))
    assert real.status(sid, uid) == "openai"
    assert real.status(sid, uuid.uuid4()) is None  # bound to the owner
    llm = real.provider_for(sid, uid)
    assert llm is not None and llm.name == "openai-byok"
    await real.clear(sid)
    assert real.provider_for(sid, uid) is None


def test_byok_endpoints_never_echo_the_key(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(**{**_real(), "byok_enabled": True})
    s = create_session(client)
    key = "sk-" + "b" * 40
    r = client.put(
        f"/v1/sessions/{s['id']}/byok", json={"provider": "openai", "api_key": key}, headers=DEMO
    )
    assert r.status_code == 200, r.text
    assert key not in r.text
    assert r.json() == {"provider": "openai", "available": ["openai"]}
    # Another user cannot see or clear it.
    other = {"Authorization": "Bearer mock-local-dev:bob"}
    assert client.get(f"/v1/sessions/{s['id']}/byok", headers=other).status_code == 404
    # Invalid key: validation error does not echo the value.
    bad = client.put(
        f"/v1/sessions/{s['id']}/byok",
        json={"provider": "openai", "api_key": "x" * 25 + " secretvalue"},
        headers=DEMO,
    )
    assert bad.status_code == 422 and "secretvalue" not in bad.text
    r = client.delete(f"/v1/sessions/{s['id']}/byok", headers=DEMO)
    assert r.json()["provider"] is None


def test_byok_disabled_in_mock_mode(client: TestClient) -> None:
    s = create_session(client)
    r = client.put(
        f"/v1/sessions/{s['id']}/byok",
        json={"provider": "openai", "api_key": "sk-" + "c" * 40},
        headers=DEMO,
    )
    assert r.status_code == 422
    assert r.json()["code"] == "byok_unavailable"


def _real() -> dict[str, Any]:
    from tests.conftest import REAL_OVERRIDES

    return dict(REAL_OVERRIDES)


# ---------------------------------------------------------------- Anthropic adapter


def _ctx(**kw: Any) -> AnswerContext:
    base: dict[str, Any] = {
        "question": "What is a mutex?",
        "kind": QuestionKind.TECHNICAL,
        "style": AnswerStyle.QUICK,
        "mode": SessionMode.PRACTICE,
        "role": "Backend engineer",
        "company": None,
        "code_language": "python",
        "answer_length": AnswerLength.SHORT,
    }
    base.update(kw)
    return AnswerContext(**base)


def _sse(*events: dict[str, Any]) -> bytes:
    out = []
    for e in events:
        out.append(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n")
    return "".join(out).encode()


def _message_stream(text_parts: list[str], stop: str = "end_turn") -> bytes:
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-test-fast",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 1,
                    "cache_read_input_tokens": 20,
                    "cache_creation_input_tokens": 0,
                },
            },
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    ]
    for part in text_parts:
        events.append(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": part},
            }
        )
    events += [
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 42},
        },
        {"type": "message_stop"},
    ]
    return _sse(*events)


def _anthropic(handler: Callable[[httpx2.Request], httpx2.Response], **kw: Any) -> AnthropicLLM:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return AnthropicLLM(
        SecretStr("sk-ant-test-not-real"),
        "claude-test-fast",
        "claude-test-strong",
        base_url="https://anthropic.invalid",
        http_client=http,
        **kw,
    )


async def _collect(llm: AnthropicLLM, ctx: AnswerContext) -> list[Any]:
    return [e async for e in llm.stream(ctx)]


async def test_anthropic_streams_text_and_reports_usage() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_message_stream(["A mutex ", "guards shared state."]),
        )

    llm = _anthropic(handler, effort="low")
    events = await _collect(llm, _ctx())
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "A mutex guards shared state."
    usage = next(e for e in events if isinstance(e, UsageReport))
    assert (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens) == (120, 42, 20)
    body = json.loads(seen[0].content)
    assert body["model"] == "claude-test-fast"
    assert body["stream"] is True
    assert body["system"] and body["messages"][0]["role"] == "user"
    assert body["output_config"] == {"effort": "low"}
    assert "<untrusted_question>" in body["messages"][0]["content"]
    assert "sk-ant-test-not-real" in seen[0].headers["authorization"]
    assert seen[0].url.path == "/v1/messages"
    await llm.aclose()


async def test_anthropic_strong_model_for_coding_and_length_cut() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_message_stream(["def f(): ..."], stop="max_tokens"),
        )

    llm = _anthropic(handler)
    ctx = _ctx(kind=QuestionKind.CODING, style=AnswerStyle.CODE)
    assert llm.model_id(ctx) == "claude-test-strong"
    events = await _collect(llm, ctx)
    assert "cut off" in "".join(e.text for e in events if isinstance(e, TextDelta))
    await llm.aclose()


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "llm_auth_failed", False),
        (404, "llm_model_not_found", False),
        (429, "llm_rate_limited", True),
        (529, "llm_unavailable", True),
        (500, "llm_unavailable", True),
        (400, "llm_bad_request", False),
    ],
)
async def test_anthropic_http_errors_map_to_stable_codes(
    status: int, code: str, retryable: bool
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            status,
            json={"type": "error", "error": {"type": "x", "message": "echo: secret prompt"}},
        )

    llm = _anthropic(handler)
    with pytest.raises(ProviderError) as exc:
        await _collect(llm, _ctx())
    assert (exc.value.code, exc.value.retryable) == (code, retryable)
    assert "secret prompt" not in exc.value.message
    await llm.aclose()


async def test_anthropic_vision_requires_configured_model() -> None:
    from app.snapshots import SanitizedImage

    llm = _anthropic(lambda r: httpx2.Response(500))
    image = SanitizedImage(data=b"\x89PNG", mime="image/png", width=1, height=1)
    with pytest.raises(ProviderError) as exc:
        llm.model_id(_ctx(image=image))
    assert exc.value.code == "vision_not_configured"
    await llm.aclose()


async def test_anthropic_connection_error_is_retryable() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("boom")

    llm = _anthropic(handler)
    with pytest.raises(ProviderError) as exc:
        await _collect(llm, _ctx())
    assert exc.value.retryable
    await llm.aclose()


def test_fallback_config_requires_real_mode_key_model_and_prices() -> None:
    from app.config import ConfigError

    with pytest.raises((ConfigError, ValueError)):
        make_settings(llm_fallback="anthropic")
    with pytest.raises((ConfigError, ValueError)):
        real_settings(llm_fallback="anthropic", anthropic_api_key="sk-ant-x" * 3)
    ok = real_settings(
        llm_fallback="anthropic",
        anthropic_api_key="sk-ant-test-not-real",
        anthropic_fast_model="claude-test-fast",
        anthropic_prices={"claude-test-fast": {"input_per_mtok": "1", "output_per_mtok": "5"}},
    )
    from app.providers.factory import build_fallback_llm

    llm = build_fallback_llm(ok)
    assert llm is not None and llm.name == "anthropic"
    asyncio.run(llm.aclose())
