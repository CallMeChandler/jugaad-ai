"""Quotas, concurrency, capacity and metrics (M10 exit gate: quota/concurrency/tenant)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.ratelimit import RateLimiter
from app.storage.models import UsageEventRecord
from app.usage import QuotaExceeded, UsageService
from tests.conftest import ALICE, BOB, DEMO, create_session

Storage = tuple[Any, Any, Any]


async def _users(repo: Any) -> tuple[UUID, UUID]:
    a = await repo.get_or_create_user("test|alice", "Alice")
    b = await repo.get_or_create_user("test|bob", "Bob")
    return a.id, b.id


async def test_concurrent_reservations_never_exceed_plan(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await _users(repo)
    # Two services over one repository = two API processes sharing the database.
    services = [UsageService(repo), UsageService(repo)]

    async def attempt(i: int) -> bool:
        try:
            await services[i % 2].reserve_llm(alice, "free", 10_000)  # free = 400k tokens
            return True
        except QuotaExceeded:
            return False

    results = await asyncio.gather(*(attempt(i) for i in range(60)))
    assert sum(results) == 40
    assert await repo.quota_held(alice, "llm_tokens") == 400_000
    # Tenant isolation: Bob's allowance is untouched by Alice's holds.
    r = await services[0].reserve_llm(bob, "free", 10_000)
    await services[0].settle_llm(r, None, "mock", 100, 50)
    quota = await services[0].quota(bob, "free")
    assert quota.llm_tokens_used == 150


async def test_settle_records_usage_and_releases_hold(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await _users(repo)
    usage = UsageService(repo)
    r = await usage.reserve_llm(alice, "free", 390_000)
    with pytest.raises(QuotaExceeded):
        await usage.reserve_llm(alice, "free", 20_000)
    await usage.settle_llm(r, None, "mock", 1_000, 500)
    await usage.settle_llm(r, None, "mock", 1_000, 500)  # idempotent
    assert await repo.quota_held(alice, "llm_tokens") == 0
    q = await usage.quota(alice, "free")
    assert q.llm_tokens_used == 1_500
    assert q.warnings == []


async def test_runner_quota_and_warnings(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await _users(repo)
    usage = UsageService(repo)
    await repo.record_usage(UsageEventRecord(alice, None, "runner", "runner_seconds", 500.0, "k1"))
    q = await usage.quota(alice, "free")  # free = 600 s
    assert q.runner_seconds_used == 500 and "runner_seconds_80" in q.warnings
    with pytest.raises(QuotaExceeded):
        await usage.reserve_runner(alice, "free", 120)
    r = await usage.reserve_runner(alice, "free", 60)
    await usage.settle_runner(r, None, 100.0)
    assert "runner_seconds_exhausted" in (await usage.quota(alice, "free")).warnings


async def test_stale_holds_are_swept(storage: Storage) -> None:
    from datetime import UTC, datetime, timedelta

    repo = storage[0]
    alice, _ = await _users(repo)
    await UsageService(repo).reserve_llm(alice, "free", 1000)
    assert await repo.quota_sweep(datetime.now(UTC) - timedelta(hours=1)) == 0
    assert await repo.quota_sweep(datetime.now(UTC) + timedelta(seconds=1)) == 1
    assert await repo.quota_held(alice, "llm_tokens") == 0


def test_rate_limiter_windows() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    uid = UUID(int=1)
    for _ in range(3):
        assert limiter.retry_after("run", uid, 3, 60) == 0
    assert limiter.retry_after("run", uid, 3, 60) == pytest.approx(60)
    assert limiter.retry_after("run", UUID(int=2), 3, 60) == 0  # per user
    assert limiter.retry_after("snapshot", uid, 3, 60) == 0  # per action
    now[0] = 61
    assert limiter.retry_after("run", uid, 3, 60) == 0


def test_global_active_session_cap(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(max_active_sessions_global=1)
    deps = client.app.state.deps  # type: ignore[attr-defined]
    s1 = create_session(client, ALICE)
    s2 = create_session(client, BOB)
    assert client.post(f"/v1/sessions/{s1['id']}/connect", headers=ALICE).status_code == 200
    from app.contracts.common import SessionStatus

    rec = client.portal.call(
        deps.repo.get_session,
        UUID(client.get("/v1/me", headers=ALICE).json()["id"]),
        UUID(s1["id"]),
    )  # type: ignore[union-attr]
    rec.status = SessionStatus.RUNNING
    client.portal.call(deps.repo.update_session, rec)  # type: ignore[union-attr]
    r = client.post(f"/v1/sessions/{s2['id']}/connect", headers=BOB)
    assert r.status_code == 503 and r.json()["code"] == "at_capacity"


# ---------------------------------------------------------------- metrics


def test_metrics_hidden_without_token_on_test_client(client: TestClient) -> None:
    # TestClient's peer is not a loopback IP and no token is configured.
    assert client.get("/metrics").status_code == 404


def test_metrics_require_bearer_token_and_have_no_ids(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory(metrics_token="m" * 32)
    s = create_session(client)
    client.get(f"/v1/sessions/{s['id']}", headers=DEMO)
    assert client.get("/metrics").status_code == 404
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    r = client.get("/metrics", headers={"Authorization": "Bearer " + "m" * 32})
    assert r.status_code == 200
    text = r.text
    assert 'route="/v1/sessions/{session_id}"' in text
    assert s["id"] not in text
    assert "jugaad_llm_streams_in_flight" in text


def test_ready_reports_new_components(client: TestClient) -> None:
    checks = client.get("/health/ready").json()["checks"]
    assert checks["code_runner"] == "disabled"
    assert checks["github"] == "ok" and checks["billing"] == "ok"  # mock in test env
    assert checks["llm_fallback"] == "disabled"


def test_uvicorn_factory_entry_point_exists() -> None:
    """Regression: `uvicorn app.main:app_factory --factory` must keep working."""
    from app import main

    assert callable(main.app_factory)
