from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.conftest import ALICE, DEMO, make_settings


def test_mock_auth_refused_outside_local() -> None:
    with pytest.raises(ValidationError, match="Mock auth"):
        make_settings(environment="staging")


def test_production_refuses_mock_providers() -> None:
    with pytest.raises(ValidationError):
        make_settings(environment="production", auth_mode="oidc")


def test_real_mode_requires_keys_models_and_budget() -> None:
    with pytest.raises(ValidationError, match="JUGAAD_DEEPGRAM_API_KEY"):
        make_settings(provider_mode="real")
    with pytest.raises(ValidationError, match="BUDGET"):
        make_settings(
            provider_mode="real",
            deepgram_api_key="x" * 20,
            deepgram_model="configured-model",
            openai_api_key="y" * 20,
            openai_fast_model="configured-fast",
        )


def test_error_message_never_contains_secret_values() -> None:
    with pytest.raises(ValidationError) as info:
        make_settings(provider_mode="real", deepgram_api_key="sk-very-secret-value")
    assert "sk-very-secret-value" not in str(info.value)


def test_health(client: TestClient) -> None:
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json()["provider_mode"] == "mock"
    r = client.get("/health/ready")
    assert r.json()["checks"]["storage"] == "ok"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-request-id"]


def test_missing_and_bad_tokens(client: TestClient) -> None:
    assert client.get("/v1/me").status_code == 401
    r = client.get("/v1/me", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401
    body = r.json()
    assert set(body) == {"code", "message", "request_id", "retryable"}
    r = client.get("/v1/me", headers={"Authorization": "Bearer mock-local-dev:BAD LABEL"})
    assert r.status_code == 401


def test_mock_auth_rejects_non_loopback_host_header(client: TestClient) -> None:
    r = client.get("/v1/me", headers={**DEMO, "Host": "evil.example"})
    assert r.status_code == 401
    assert r.json()["code"] == "mock_auth_unavailable"


def test_mock_auth_refused_when_bound_publicly(client_factory: Callable[..., TestClient]) -> None:
    c = client_factory(host="0.0.0.0")  # noqa: S104 — verifying the refusal
    assert c.get("/v1/me", headers=DEMO).status_code == 401


def test_me_seeds_synthetic_demo_documents(client: TestClient) -> None:
    r = client.get("/v1/me", headers=DEMO)
    assert r.status_code == 200
    me = r.json()
    assert me["auth"] == "mock" and me["provider_mode"] == "mock"
    docs = client.get("/v1/documents", headers=DEMO).json()["items"]
    assert {d["doc_type"] for d in docs} == {"resume", "job_description"}
    assert all(d["synthetic"] and d["parse_status"] == "ready" for d in docs)
    # Other users get no demo data.
    client.get("/v1/me", headers=ALICE)
    assert client.get("/v1/documents", headers=ALICE).json()["items"] == []


def test_postgres_storage_requires_asyncpg_url() -> None:
    import pytest

    from tests.conftest import make_settings

    with pytest.raises(ValueError, match="JUGAAD_DATABASE_URL"):
        make_settings(storage="postgres")
    with pytest.raises(ValueError, match=r"postgresql\+asyncpg"):
        make_settings(storage="postgres", database_url="postgresql://u@localhost/db")
    ok = make_settings(storage="postgres", database_url="postgresql+asyncpg://u@/db?host=/tmp")
    assert ok.storage == "postgres"


def test_real_mode_requires_price_for_embedding_model() -> None:
    import pytest

    from tests.conftest import real_settings

    with pytest.raises(ValueError, match="emb-model-test"):
        real_settings(openai_embedding_model="emb-model-test")


def test_factory_builds_embeddings_only_when_configured() -> None:
    from app.providers.factory import build_embeddings
    from app.providers.openai_embeddings import OpenAIEmbeddings
    from tests.conftest import REAL_OVERRIDES, make_settings, real_settings

    assert build_embeddings(make_settings()) is None  # mock: keyword-only, never fake vectors
    assert build_embeddings(real_settings()) is None  # real without a model: keyword-only
    prices = {
        **REAL_OVERRIDES["openai_prices"],
        "emb-model-test": {"input_per_mtok": "1", "output_per_mtok": "0"},
    }
    emb = build_embeddings(
        real_settings(openai_embedding_model="emb-model-test", openai_prices=prices)
    )
    assert isinstance(emb, OpenAIEmbeddings) and emb.model == "emb-model-test"
