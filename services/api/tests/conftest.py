from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from app.config import Settings
from app.contracts.common import CONSENT_VERSION
from app.main import build_deps, create_app
from app.sessions.runtime import RuntimeOptions

DEMO = {"Authorization": "Bearer mock-local-dev"}
ALICE = {"Authorization": "Bearer mock-local-dev:alice"}
BOB = {"Authorization": "Bearer mock-local-dev:bob"}


# ---------------------------------------------------------------- Postgres (opt-in)
#
# Set JUGAAD_TEST_DATABASE_URL to a *dedicated* test database (its name must end in
# "_test"; the schema is dropped and re-migrated). With the project-local cluster:
#   export JUGAAD_TEST_DATABASE_URL="$(scripts/local-postgres.sh url jugaad_test)"
# JUGAAD_TEST_STORAGE=postgres additionally runs every API test on Postgres.

PG_URL = os.environ.get("JUGAAD_TEST_DATABASE_URL", "")
TEST_STORAGE = os.environ.get("JUGAAD_TEST_STORAGE", "memory")
_TABLES = (
    "quota_holds, billing_events, subscriptions, billing_customers, github_connections, "
    "execution_jobs, budget_holds, budget_days, deletion_jobs, idempotency_keys, usage_events, "
    "practice_reviews, answers, questions, transcript_segments, session_documents, "
    "document_chunks, documents, sessions, users"
)


def _require_pg() -> str:
    if not PG_URL:
        pytest.skip("Postgres tests: set JUGAAD_TEST_DATABASE_URL (see tests/conftest.py)")
    if not urlsplit(PG_URL).path.rstrip("/").endswith("_test"):
        raise RuntimeError("JUGAAD_TEST_DATABASE_URL must name a database ending in _test")
    return PG_URL


async def _sql(url: str, *statements: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))
    finally:
        await engine.dispose()


def migrate(url: str, revision: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, revision)


_migrated = False


def pg_fresh() -> str:
    """Migrated, empty test database (schema rebuilt once per test run)."""
    global _migrated
    url = _require_pg()
    if not _migrated:
        asyncio.run(_sql(url, "DROP SCHEMA IF EXISTS public CASCADE", "CREATE SCHEMA public"))
        migrate(url)
        _migrated = True
    else:
        asyncio.run(_sql(url, f"TRUNCATE {_TABLES} CASCADE"))
    return url


@pytest.fixture
def pg_url() -> str:
    return pg_fresh()


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test",
        "provider_mode": "mock",
        "auth_mode": "mock",
        "storage": "memory",
        "mock_stream_delay_ms": 0,
        "_env_file": None,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture(params=["memory", "postgres"])
async def storage(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[tuple[Any, Any, Any]]:
    """(repository, object store, budget store) for each backend."""
    from app.budget import MemoryBudgetStore
    from app.documents import FileObjectStore, MemoryObjectStore
    from app.storage.memory import MemoryRepository

    if request.param == "memory":
        yield MemoryRepository(), MemoryObjectStore(), MemoryBudgetStore()
        return
    url = await asyncio.to_thread(pg_fresh)
    from app.storage.postgres import PostgresBudgetStore, PostgresRepository

    repo = PostgresRepository.from_url(url)
    try:
        yield repo, FileObjectStore(tmp_path / "objects"), PostgresBudgetStore(repo.engine)
    finally:
        await repo.aclose()


@pytest.fixture
def settings() -> Settings:
    return make_settings()


# Real-mode overrides with obviously fake keys and test-only prices (never used for calls).
REAL_OVERRIDES: dict[str, Any] = {
    "provider_mode": "real",
    "budget_usd_per_day": "1",
    "deepgram_api_key": "dg-test-key-not-real",
    "deepgram_model": "dg-model-test",
    "deepgram_usd_per_minute": "0.01",
    "openai_api_key": "sk-test-not-real",
    "openai_fast_model": "fast-model-test",
    "openai_strong_model": "strong-model-test",
    "openai_prices": {
        "fast-model-test": {"input_per_mtok": "1", "output_per_mtok": "4"},
        "strong-model-test": {"input_per_mtok": "5", "output_per_mtok": "20"},
    },
}


def real_settings(**overrides: Any) -> Settings:
    return make_settings(**{**REAL_OVERRIDES, **overrides})


@pytest.fixture
def client_factory(tmp_path: Path) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def make(**overrides: Any) -> TestClient:
        if TEST_STORAGE == "postgres" and "storage" not in overrides:
            overrides = {
                "storage": "postgres",
                "database_url": pg_fresh(),
                "object_store_dir": tmp_path / "objects",
                **overrides,
            }
        s = make_settings(**overrides)
        deps = build_deps(
            s,
            RuntimeOptions(
                sim_line_gap_ms=0,
                sim_word_ms=0,
                first_token_timeout_s=5,
                stream_idle_timeout_s=5,
            ),
        )
        c = TestClient(create_app(s, deps))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(client_factory: Callable[..., TestClient]) -> TestClient:
    return client_factory()


def create_session(
    client: TestClient, headers: dict[str, str] = DEMO, **body: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {"mode": "practice", "role": "Backend engineer"}
    payload.update(body)
    r = client.post("/v1/sessions", json=payload, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def consent(
    client: TestClient,
    session_id: str,
    headers: dict[str, str] = DEMO,
    **body: Any,
) -> Any:
    payload: dict[str, Any] = {"consent_version": CONSENT_VERSION, "sources": ["mic"]}
    payload.update(body)
    return client.post(f"/v1/sessions/{session_id}/consent", json=payload, headers=headers)


class Realtime:
    """Thin protocol helper around a test websocket."""

    def __init__(self, ws: WebSocketTestSession, session_id: str) -> None:
        self.ws = ws
        self.session_id = session_id
        self.seq = 0
        self.received: list[dict[str, Any]] = []

    def send(self, type_: str, payload: dict[str, Any] | None = None) -> None:
        self.seq += 1
        self.ws.send_text(
            json.dumps(
                {
                    "v": 1,
                    "type": type_,
                    "event_id": str(uuid.uuid4()),
                    "session_id": self.session_id,
                    "seq": self.seq,
                    "payload": payload or {},
                }
            )
        )

    def recv(self) -> dict[str, Any]:
        msg = self.ws.receive_json()
        self.received.append(msg)
        return msg

    def until(self, pred: Callable[[dict[str, Any]], bool], limit: int = 2000) -> dict[str, Any]:
        for _ in range(limit):
            msg = self.recv()
            if pred(msg):
                return msg
        raise AssertionError("expected event not received")

    def until_type(self, type_: str, limit: int = 2000) -> dict[str, Any]:
        return self.until(lambda m: m["type"] == type_, limit)


class _Opened:
    """Already-entered websocket; `with` only closes it (never re-enters)."""

    def __init__(self, cm: Any) -> None:
        self.cm = cm

    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        self.cm.__exit__(*exc)


def open_realtime(
    client: TestClient,
    session_id: str,
    headers: dict[str, str] = DEMO,
    last_server_seq: int | None = None,
    role: str | None = None,
) -> tuple[_Opened, Realtime]:
    r = client.post(f"/v1/sessions/{session_id}/connect", headers=headers)
    assert r.status_code == 200, r.text
    ticket = r.json()["ticket"]
    cm = client.websocket_connect(f"/v1/realtime/{session_id}")
    ws = cm.__enter__()
    rt = Realtime(ws, session_id)
    payload: dict[str, Any] = {"ticket": ticket}
    if last_server_seq is not None:
        payload["last_server_seq"] = last_server_seq
    if role is not None:
        payload["role"] = role
    rt.send("session.auth", payload)
    return _Opened(cm), rt
