"""Operator daily budget guard, pricing, and runtime enforcement."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.ai.context import AnswerContext
from app.budget import BudgetExceeded, BudgetGuard, MemoryBudgetStore, Pricing, build_budget
from app.contracts.audio_frame import AudioFrame, encode_frame
from app.contracts.common import AudioSource, ProviderMode
from app.deps import Deps
from app.providers.base import LLMEvent, SttEvent, UsageReport
from app.providers.fake_llm import FakeLLM
from tests.conftest import consent, create_session, make_settings, open_realtime, real_settings


async def test_reserve_settle_and_refuse(storage: tuple[Any, Any, Any]) -> None:
    g = BudgetGuard(Decimal("1.00"), store=storage[2])
    h = await g.reserve(Decimal("0.60"))
    assert await g.remaining() == Decimal("0.40")
    with pytest.raises(BudgetExceeded):
        await g.reserve(Decimal("0.50"))  # worst case does not fit while the first is in flight
    await g.settle(h, Decimal("0.10"))  # actual usage was far below the worst case
    assert await g.remaining() == Decimal("0.90")
    await g.settle(h, Decimal("0.10"))  # settling twice is a no-op
    assert await g.remaining() == Decimal("0.90")
    await g.charge(Decimal("0.90"))
    assert await g.exhausted()


async def test_day_rollover_books_spend_to_the_reserved_day(storage: tuple[Any, Any, Any]) -> None:
    today = [date(2026, 12, 8)]
    g = BudgetGuard(Decimal("1"), clock=lambda: today[0], store=storage[2])
    late = await g.reserve(Decimal("0.5"))
    await g.charge(Decimal("0.5"))
    assert await g.exhausted()
    today[0] = date(2026, 12, 9)
    assert await g.remaining() == Decimal("1")
    await g.settle(late, Decimal("0.4"))  # yesterday's call is booked to yesterday
    assert await g.remaining() == Decimal("1")


async def test_concurrent_reservations_never_exceed_limit(storage: tuple[Any, Any, Any]) -> None:
    import asyncio

    g = BudgetGuard(Decimal("1.00"), store=storage[2])

    async def try_reserve() -> bool:
        try:
            await g.reserve(Decimal("0.30"))
        except BudgetExceeded:
            return False
        return True

    results = await asyncio.gather(*(try_reserve() for _ in range(10)))
    assert sum(results) == 3
    assert await g.remaining() == Decimal("0.10")


async def test_stale_holds_are_charged_at_worst_case(storage: tuple[Any, Any, Any]) -> None:
    from datetime import timedelta

    g = BudgetGuard(Decimal("1"), store=storage[2])
    hold = await g.reserve(Decimal("0.4"))
    assert await g.store.sweep_stale(datetime.now(UTC) + timedelta(seconds=1)) == 1
    assert await g.remaining() == Decimal("0.6")
    await g.settle(hold, Decimal("0.1"))  # late settle after sweep does not double-charge
    assert await g.remaining() == Decimal("0.6")


async def test_disabled_guard_never_refuses() -> None:
    g = build_budget(make_settings())
    assert not g.enabled
    await g.reserve(Decimal("1000"))
    assert not await g.exhausted()


def test_pricing_uses_configured_rates_only() -> None:
    p = Pricing(
        real_settings(
            openai_prices={
                "fast-model-test": {
                    "input_per_mtok": "2",
                    "output_per_mtok": "8",
                    "cached_input_per_mtok": "0.5",
                },
                "strong-model-test": {"input_per_mtok": "5", "output_per_mtok": "20"},
            }
        )
    )
    assert p.llm_estimate("fast-model-test", 1_000_000, 500_000) == Decimal("6")
    usage = UsageReport(1_000_000, 100_000, estimated=False, cached_input_tokens=400_000)
    # 600k uncached * 2 + 400k cached * 0.5 + 100k out * 8 = 1.2 + 0.2 + 0.8
    assert p.llm_actual("fast-model-test", usage) == Decimal("2.2")
    # No cached rate configured: cached tokens bill at the input rate.
    assert p.llm_actual("strong-model-test", usage) == Decimal("7")
    assert p.stt(90) == Decimal("0.015")  # 1.5 min * 0.01
    with pytest.raises(BudgetExceeded):
        p.llm_estimate("unpriced-model", 10, 10)  # never guess a price


def test_mock_pricing_is_zero() -> None:
    p = Pricing(make_settings())
    assert p.llm_estimate("mock", 10**9, 10**9) == 0
    assert p.stt(3600) == 0


def test_real_mode_requires_prices_for_configured_models() -> None:
    with pytest.raises(ValueError, match="JUGAAD_OPENAI_PRICES"):
        real_settings(openai_prices={})
    with pytest.raises(ValueError, match="JUGAAD_DEEPGRAM_USD_PER_MINUTE"):
        real_settings(deepgram_usd_per_minute=None)


class CountingLLM(FakeLLM):
    """FakeLLM that pretends to be a priced real model and counts provider calls."""

    def __init__(self) -> None:
        super().__init__(delay_ms=0)
        self.calls = 0

    def model_id(self, ctx: AnswerContext) -> str:
        return "fast-model-test"

    async def stream(self, ctx: AnswerContext) -> AsyncIterator[LLMEvent]:
        self.calls += 1
        async for e in super().stream(ctx):
            yield e


def _priced(client: TestClient, limit: str) -> tuple[Deps, CountingLLM]:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    llm = CountingLLM()
    deps.llm = llm
    deps.pricing = Pricing(real_settings())
    deps.budget = BudgetGuard(Decimal(limit))
    return deps, llm


def test_exhausted_budget_blocks_answer_before_any_provider_call(client: TestClient) -> None:
    _, llm = _priced(client, "0")
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        failed = rt.until_type("answer.failed")["payload"]
    assert failed["code"] == "budget_exhausted"
    assert failed["retryable"] is False
    assert llm.calls == 0, "nothing may be sent to the model once the budget is gone"


def test_answer_settles_actual_cost(client: TestClient) -> None:
    deps, llm = _priced(client, "1")
    s = create_session(client)
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "Design a URL shortener."})
        rt.until_type("answer.completed")
    assert llm.calls == 1
    import time

    store = deps.budget.store
    assert isinstance(store, MemoryBudgetStore)
    deadline = time.monotonic() + 5
    while store._holds and time.monotonic() < deadline:  # settles in the task's cleanup
        time.sleep(0.01)
    assert not store._holds, "hold released"
    remaining = client.portal.call(deps.budget.remaining)  # type: ignore[union-attr]
    assert remaining is not None
    assert Decimal(0) < Decimal(1) - remaining < Decimal("0.01")  # actual cost was booked


def test_real_stt_stops_when_budget_runs_out(client: TestClient) -> None:
    import asyncio

    class PaidStream:
        def __init__(self) -> None:
            self.closed = asyncio.Event()
            self.sent = 0

        async def send(self, frame: AudioFrame) -> None:
            self.sent += 1

        async def results(self) -> AsyncIterator[SttEvent]:
            await self.closed.wait()
            return
            yield  # pragma: no cover

        async def close(self) -> None:
            self.closed.set()

    class PaidStt:
        name = "paid-test"
        mode = ProviderMode.REAL

        def __init__(self) -> None:
            self.stream = PaidStream()

        async def open(self, source: AudioSource, language: str) -> PaidStream:
            return self.stream

    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    stt = PaidStt()
    deps.stt = stt
    deps.pricing = Pricing(real_settings(deepgram_usd_per_minute="600"))  # $1 per 100 ms
    deps.budget = BudgetGuard(Decimal("1"))
    assert deps.manager is not None and deps.manager.options is not None
    deps.manager.options.stt_flush_every_s = 1.0  # stay under the uplink byte-rate limit
    s = create_session(client)
    assert consent(client, s["id"]).status_code == 200
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["mic"]})
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")
        pcm = b"\x00\x00" * 1600
        for seq in range(20):  # 2 s of audio crosses the 1 s metering flush
            rt.ws.send_bytes(encode_frame(AudioFrame(AudioSource.MIC, seq, seq * 100_000, pcm)))
        err = rt.until(
            lambda m: m["type"] == "error" and m["payload"]["code"] == "budget_exhausted"
        )
        assert err["payload"]["retryable"] is False
        state = rt.until_type("session.state")["payload"]
        # Paused, so the client releases the microphone instead of capturing for nothing.
        assert (state["status"], state["reason"]) == ("paused", "budget_exhausted")
        assert state["capture_active"] is False
        rt.send("session.resume")
        refused = rt.until_type("error")["payload"]
        assert refused["code"] == "budget_exhausted"
    assert stt.stream.closed.is_set(), "paid transcription must stop"
    assert stt.stream.sent <= 20
    assert client.portal.call(deps.budget.exhausted)  # type: ignore[union-attr]


def test_real_capture_refused_to_start_when_budget_is_spent(client: TestClient) -> None:
    deps, _ = _priced(client, "0")

    class NeverOpen:
        name = "paid-test"
        mode = ProviderMode.REAL

        async def open(self, source: AudioSource, language: str) -> None:
            raise AssertionError("must not open a paid stream")

    deps.stt = NeverOpen()  # type: ignore[assignment]
    s = create_session(client)
    assert consent(client, s["id"]).status_code == 200
    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": ["mic"]})
        assert rt.until_type("error")["payload"]["code"] == "budget_exhausted"
    runtime = deps.manager.get(UUID(s["id"]))
    assert runtime is not None
    assert runtime.status != "running"


def test_prices_load_from_environment_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "JUGAAD_OPENAI_PRICES",
        '{"m-1": {"input_per_mtok": "1.5", "output_per_mtok": "6",'
        ' "cached_input_per_mtok": "0.3"}}',
    )
    monkeypatch.setenv("JUGAAD_DEEPGRAM_USD_PER_MINUTE", "0.005")
    s = make_settings()
    assert s.openai_prices["m-1"].cached_input_per_mtok == Decimal("0.3")
    assert s.deepgram_usd_per_minute == Decimal("0.005")
    monkeypatch.setenv("JUGAAD_OPENAI_PRICES", "")
    monkeypatch.setenv("JUGAAD_DEEPGRAM_USD_PER_MINUTE", "")
    blank = make_settings()  # blank lines copied from .env.example must not break startup
    assert blank.openai_prices == {}
    assert blank.deepgram_usd_per_minute is None
    monkeypatch.setenv("JUGAAD_OPENAI_PRICES", "{not json")
    with pytest.raises(ValueError, match="single-line JSON"):
        make_settings()


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://api.openai.com/v1", True),
        ("http://127.0.0.1:9999/v1", True),
        ("http://localhost:9999/v1", True),
        ("http://api.openai.com/v1", False),
        ("http://localhost.evil.example/v1", False),
        ("http://127.0.0.1.evil.example/v1", False),
        ("https:///v1", False),
    ],
)
def test_openai_base_url_must_be_https_or_loopback(url: str, ok: bool) -> None:
    if ok:
        assert real_settings(openai_base_url=url).openai_base_url == url
    else:
        with pytest.raises(ValueError, match="JUGAAD_OPENAI_BASE_URL"):
            real_settings(openai_base_url=url)
