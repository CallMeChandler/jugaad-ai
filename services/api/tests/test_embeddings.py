"""Embeddings: OpenAI adapter contract (mock transport), metering, hybrid grounding."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.embedding_service import EmbeddingService
from app.budget import BudgetGuard, Pricing
from app.contracts.common import ProviderMode
from app.deps import Deps
from app.providers.base import EmbeddingBatch, ProviderError
from app.providers.openai_embeddings import MAX_INPUTS_PER_REQUEST, OpenAIEmbeddings
from app.storage.memory import MemoryRepository
from app.usage import UsageService
from tests.conftest import ALICE, create_session, open_realtime, real_settings

KEY = "sk-test-not-real"


def embeddings_api(dim: int = 3) -> tuple[Callable[[httpx.Request], httpx.Response], list[Any]]:
    seen: list[Any] = []

    def respond(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append((req, body))
        n = len(body["input"])
        # Deliberately out of order: the adapter must sort by `index`.
        data = [
            {"object": "embedding", "index": i, "embedding": [float(i)] * dim}
            for i in reversed(range(n))
        ]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": data,
                "model": body["model"],
                "usage": {"prompt_tokens": 7 * n, "total_tokens": 7 * n},
            },
        )

    return respond, seen


def adapter(
    respond: Callable[[httpx.Request], httpx.Response], dimensions: int | None = None
) -> OpenAIEmbeddings:
    return OpenAIEmbeddings(
        SecretStr(KEY), "emb-model-test", dimensions, transport=httpx.MockTransport(respond)
    )


async def test_request_shape_order_and_usage() -> None:
    respond, seen = embeddings_api()
    batch = await adapter(respond).embed(["a", "b", "c"])
    req, body = seen[0]
    assert req.url == httpx.URL("https://api.openai.com/v1/embeddings")
    assert req.headers["authorization"] == f"Bearer {KEY}"
    assert body == {"model": "emb-model-test", "input": ["a", "b", "c"], "encoding_format": "float"}
    assert KEY not in req.content.decode()
    assert batch.vectors == [[0.0] * 3, [1.0] * 3, [2.0] * 3]
    assert batch.input_tokens == 21


async def test_dimensions_only_when_configured_and_batches_large_inputs() -> None:
    respond, seen = embeddings_api()
    n = MAX_INPUTS_PER_REQUEST + 5
    batch = await adapter(respond, dimensions=256).embed([f"t{i}" for i in range(n)])
    assert [len(b["input"]) for _, b in seen] == [MAX_INPUTS_PER_REQUEST, 5]
    assert all(b["dimensions"] == 256 for _, b in seen)
    assert len(batch.vectors) == n
    assert batch.input_tokens == 7 * n


@pytest.mark.parametrize(
    ("response", "code", "retryable"),
    [
        (
            httpx.Response(401, json={"error": {"code": "invalid_api_key"}}),
            "embedding_auth_failed",
            False,
        ),
        (
            httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
            "embedding_provider_quota",
            False,
        ),
        (
            httpx.Response(503, json={"error": {"code": "server_is_overloaded"}}),
            "embedding_unavailable",
            True,
        ),
        (httpx.Response(200, json={"data": [{"index": 0}]}), "embedding_bad_response", True),
        (httpx.Response(200, json={"data": []}), "embedding_bad_response", True),
    ],
)
async def test_errors_map_to_stable_codes(
    response: httpx.Response, code: str, retryable: bool
) -> None:
    with pytest.raises(ProviderError) as exc:
        await adapter(lambda _r: response).embed(["x"])
    assert (exc.value.code, exc.value.retryable) == (code, retryable)


class FakeEmbedder:
    """Deterministic two-concept embedder for tests (never used outside tests)."""

    name = "fake-embedder"
    mode = ProviderMode.REAL
    model = "emb-model-test"

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail

    async def embed(self, texts: list[str]) -> EmbeddingBatch:
        self.calls.append(texts)
        if self.fail:
            raise ProviderError("embedding_unavailable", "down", retryable=True)
        speed = ("latency", "faster", "slow", "performance", "cache")
        vecs = [[1.0, 0.0] if any(w in t.lower() for w in speed) else [0.0, 1.0] for t in texts]
        return EmbeddingBatch(vecs, input_tokens=10 * len(texts))

    async def aclose(self) -> None:
        return None


def metered(provider: FakeEmbedder, limit: str = "1") -> tuple[EmbeddingService, MemoryRepository]:
    repo = MemoryRepository()
    prices = {
        "fast-model-test": {"input_per_mtok": "1", "output_per_mtok": "4"},
        "strong-model-test": {"input_per_mtok": "5", "output_per_mtok": "20"},
        "emb-model-test": {"input_per_mtok": "1000", "output_per_mtok": "0"},
    }
    pricing = Pricing(real_settings(openai_embedding_model="emb-model-test", openai_prices=prices))
    service = EmbeddingService(provider, BudgetGuard(Decimal(limit)), pricing, UsageService(repo))
    return service, repo


async def test_service_meters_budget_and_usage() -> None:
    provider = FakeEmbedder()
    service, repo = metered(provider)
    user = uuid4()
    vectors = await service.embed(["a b", "c"], user_id=user, session_id=None, purpose="t")
    assert vectors == [[0.0, 1.0], [0.0, 1.0]]
    # 20 reported tokens × $1000 per M = $0.02, booked against the daily budget.
    assert await service.budget.remaining() == Decimal("0.98")
    totals = await repo.usage_totals(user, "2000-01-01T00:00:00+00:00")
    assert totals == {"embedding_tokens": 20.0}


async def test_service_degrades_on_failure_and_budget() -> None:
    failing = FakeEmbedder(fail=True)
    service, _ = metered(failing)
    assert await service.embed(["x"], user_id=uuid4(), session_id=None, purpose="t") is None
    assert await service.budget.remaining() < Decimal(1), "a possibly-sent call is charged"

    broke = FakeEmbedder()
    service, _ = metered(broke, limit="0")
    assert await service.embed(["x"], user_id=uuid4(), session_id=None, purpose="t") is None
    assert broke.calls == [], "nothing is sent once the budget is spent"


def test_semantic_retrieval_grounds_answers_without_keyword_overlap(
    client_factory: Callable[..., TestClient],
) -> None:
    """Upload → embed → hybrid retrieval → answer cites the semantically matching chunk."""
    client = client_factory()
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    provider = FakeEmbedder()
    service, _ = metered(provider)
    service.usage = deps.usage
    deps.embeddings = service
    deps.documents.embeddings = service

    md = (
        b"# Experience\n\n## Checkout\n\nCut p99 latency from 900 ms to 120 ms with a cache.\n\n"
        b"## Offsite\n\nOrganised the team offsite for forty people.\n"
    )
    r = client.post(
        "/v1/documents",
        files={"file": ("resume.md", md, "application/octet-stream")},
        data={"doc_type": "resume"},
        headers=ALICE,
    )
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    chunks = client.get(f"/v1/documents/{doc_id}/chunks", headers=ALICE).json()["items"]
    assert len(chunks) == 2
    assert len(provider.calls) == 1 and len(provider.calls[0]) == 2  # one batched call

    # Capture the evidence the runtime hands to the model.
    seen: list[Any] = []
    original_stream = deps.llm.stream

    def spy(ctx: Any) -> Any:
        seen.append(ctx)
        return original_stream(ctx)

    deps.llm.stream = spy  # type: ignore[method-assign]

    s = create_session(client, headers=ALICE, document_ids=[doc_id])
    cm, rt = open_realtime(client, s["id"], headers=ALICE)
    with cm:
        # No word overlap with the Checkout chunk; only the embedding links them.
        rt.send("question.ask", {"text": "Tell me how you made a system faster."})
        rt.until_type("answer.completed")
    assert provider.calls[-1] == ["Tell me how you made a system faster."]
    evidence = seen[0].evidence
    assert [e.chunk.location for e in evidence] == ["section 1"], "semantic match retrieved"
    assert "120 ms" in evidence[0].chunk.text
