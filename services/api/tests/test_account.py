"""Account export/deletion and the cross-tenant release matrix (M11, release blocker 3)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.deps import Deps
from app.maintenance import run_once
from app.storage.models import document_object_key, utcnow
from tests.conftest import ALICE, BOB, create_session
from tests.test_runs_github import CODE, _runner_client, _wait_run

NOTES = b"# Notes\n\n## Queue worker\n\nBuilt a retrying queue worker in Go.\n"


def _deps(client: TestClient) -> Deps:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    return deps


def _uid(client: TestClient, headers: dict[str, str]) -> UUID:
    return UUID(client.get("/v1/me", headers=headers).json()["id"])


def _upload(client: TestClient, headers: dict[str, str], data: bytes = NOTES) -> dict[str, Any]:
    r = client.post(
        "/v1/documents",
        files={"file": ("notes.md", data, "application/octet-stream")},
        data={"doc_type": "notes"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _connect_github(client: TestClient, headers: dict[str, str]) -> None:
    client.post("/v1/integrations/github/connect", headers=headers)
    status = client.post("/v1/integrations/github/poll", headers=headers).json()
    assert status["status"] == "active", status


def _populate(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    """Give a user one of everything: saved session with content, document, GitHub."""
    deps, uid = _deps(client), _uid(client, headers)
    s = create_session(client, headers, save_content=True)
    client.portal.call(  # type: ignore[union-attr]
        deps.repo.append_content,
        uid,
        UUID(s["id"]),
        "segment",
        {
            "segment_id": "00000000-0000-4000-8000-000000000001",
            "source": "mic",
            "speaker_label": "You",
            "start_ms": 0,
            "end_ms": 900,
            "revision": 0,
            "text": "secret-project-phrase",
        },
    )
    doc = _upload(client, headers)
    _connect_github(client, headers)
    return {"uid": uid, "session": s, "doc": doc}


def test_export_contains_own_data_and_no_secrets(client: TestClient) -> None:
    alice = _populate(client, ALICE)
    _upload(client, BOB, b"# Bob\n\nbob-only-phrase\n")
    r = client.get("/v1/me/export", headers=ALICE)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-disposition"].startswith('attachment; filename="jugaad-export-')
    body = r.json()
    assert body["format"] == "jugaad-account-export" and body["version"] == 1
    assert body["account"]["id"] == str(alice["uid"])
    [session] = body["sessions"]
    assert session["session"]["id"] == alice["session"]["id"]
    assert session["content"]["segments"][0]["text"] == "secret-project-phrase"
    [doc] = body["documents"]
    assert "retrying queue worker" in doc["extracted_text"][0]["text"]
    assert body["github"]["status"] == "active"
    text = r.text
    assert "bob-only-phrase" not in text
    # No token, refresh token or ciphertext ever leaves the server.
    assert "mock-token" not in text and "mock-refresh" not in text
    assert "token" not in json.dumps(body["github"]).lower()


def test_delete_requires_typed_confirmation(client: TestClient) -> None:
    assert client.request("DELETE", "/v1/me", headers=ALICE).status_code == 422
    r = client.request("DELETE", "/v1/me", json={"confirm": "yes"}, headers=ALICE)
    assert r.status_code == 422


def test_delete_removes_everything_and_spares_other_tenants(
    client_factory: Callable[..., TestClient],
) -> None:
    client, _fake = _runner_client(client_factory)
    deps = _deps(client)
    alice = _populate(client, ALICE)
    run = client.post("/v1/runs", json={"language": "python", "code": CODE}, headers=ALICE)
    assert run.status_code == 201, run.text
    _wait_run(client, run.json()["id"], ALICE)
    bob_doc = _upload(client, BOB)
    key = document_object_key(alice["uid"], UUID(alice["doc"]["id"]))
    assert client.portal.call(deps.documents.store.get, key) is not None  # type: ignore[union-attr]

    r = client.request("DELETE", "/v1/me", json={"confirm": "DELETE"}, headers=ALICE)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["sessions_deleted"] == 1 and out["documents_deleted"] == 1
    assert out["originals_queued"] == 1 and out["github"] == "revoked"
    assert out["retained"]
    assert "mock-token" in deps.github.client.revoked  # type: ignore[union-attr]

    # Old ids are gone; the next request starts a fresh, empty account.
    sid, did, rid = alice["session"]["id"], alice["doc"]["id"], run.json()["id"]
    assert client.get(f"/v1/sessions/{sid}", headers=ALICE).status_code == 404
    assert client.get(f"/v1/documents/{did}", headers=ALICE).status_code == 404
    assert client.get(f"/v1/runs/{rid}", headers=ALICE).status_code == 404
    assert client.get("/v1/sessions", headers=ALICE).json()["items"] == []
    assert client.get("/v1/documents", headers=ALICE).json()["items"] == []
    assert client.get("/v1/integrations/github", headers=ALICE).json()["status"] == "disconnected"
    me = client.get("/v1/me", headers=ALICE).json()
    assert me["quota"]["runner_seconds_used"] == 0 and me["preferences"] == {
        "allow_provider_fallback": False
    }
    content = client.portal.call(deps.repo.get_content, alice["uid"], UUID(sid))  # type: ignore[union-attr]
    assert content is None
    assert client.portal.call(deps.repo.list_runs, alice["uid"]) == []  # type: ignore[union-attr]

    # The stored original is removed by the deletion worker.
    report = client.portal.call(run_once, deps, utcnow())  # type: ignore[union-attr]
    assert report.objects_deleted == 1
    assert client.portal.call(deps.documents.store.get, key) is None  # type: ignore[union-attr]

    # Bob is untouched.
    assert client.get(f"/v1/documents/{bob_doc['id']}", headers=BOB).status_code == 200


def _form_token(html: str) -> str:
    m = re.search(r'name="token" value="([^"]+)"', html)
    assert m
    return m[1]


def test_delete_refused_while_subscription_active(client: TestClient) -> None:
    url = client.post("/v1/billing/checkout", json={"plan": "pro"}, headers=ALICE).json()["url"]
    page = client.get(url.replace("http://127.0.0.1:8000", ""))
    client.post(
        "/v1/billing/mock/checkout",
        data={"token": _form_token(page.text), "action": "pay"},
        follow_redirects=False,
    )
    assert client.get("/v1/me", headers=ALICE).json()["plan"] == "pro"
    r = client.request("DELETE", "/v1/me", json={"confirm": "DELETE"}, headers=ALICE)
    assert r.status_code == 409 and r.json()["code"] == "subscription_active"
    portal = client.post("/v1/billing/portal", headers=ALICE).json()["url"]
    page = client.get(portal.replace("http://127.0.0.1:8000", ""))
    sub = re.search(r'name="sub" value="([^"]+)"', page.text)
    assert sub
    client.post(
        "/v1/billing/mock/portal",
        data={"token": _form_token(page.text), "sub": sub[1]},
        follow_redirects=False,
    )
    r = client.request("DELETE", "/v1/me", json={"confirm": "DELETE"}, headers=ALICE)
    assert r.status_code == 200, r.text


def test_delete_stops_live_runtimes(client: TestClient) -> None:
    deps = _deps(client)
    s = create_session(client, ALICE)
    uid = _uid(client, ALICE)
    record = client.portal.call(deps.repo.get_session, uid, UUID(s["id"]))  # type: ignore[union-attr]
    user = client.portal.call(deps.repo.get_user, uid)  # type: ignore[union-attr]
    deps.manager.ensure(record, user)
    assert deps.manager.runtimes_for(uid)
    r = client.request("DELETE", "/v1/me", json={"confirm": "DELETE"}, headers=ALICE)
    assert r.status_code == 200
    assert deps.manager.runtimes_for(uid) == [] and deps.manager.get(UUID(s["id"])) is None


def test_cross_tenant_matrix(client_factory: Callable[..., TestClient]) -> None:
    """Bob gets 404 for every route that names one of Alice's resources."""
    client, _fake = _runner_client(client_factory)
    s = create_session(client, ALICE, flow="mock_interview")
    sid = s["id"]
    started = client.post(
        f"/v1/practice/{sid}/interview",
        json={"track": "backend", "question_count": 2},
        headers=ALICE,
    )
    assert started.status_code == 201, started.text
    doc = _upload(client, ALICE)["id"]
    run = client.post("/v1/runs", json={"language": "python", "code": CODE}, headers=ALICE)
    rid = run.json()["id"]
    _wait_run(client, rid, ALICE)

    probes: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", f"/v1/sessions/{sid}", None),
        ("GET", f"/v1/sessions/{sid}/export", None),
        ("POST", f"/v1/sessions/{sid}/end", None),
        ("POST", f"/v1/sessions/{sid}/connect", None),
        ("POST", f"/v1/sessions/{sid}/consent", {"consent_version": "v1"}),
        ("DELETE", f"/v1/sessions/{sid}/snapshots/{doc}", None),
        ("GET", f"/v1/sessions/{sid}/byok", None),
        ("PUT", f"/v1/sessions/{sid}/byok", {"provider": "openai", "api_key": "x" * 40}),
        ("DELETE", f"/v1/sessions/{sid}/byok", None),
        ("GET", f"/v1/practice/{sid}/interview", None),
        ("POST", f"/v1/practice/{sid}/interview/hint", {"question_index": 0}),
        ("POST", f"/v1/practice/{sid}/interview/skip", {"question_index": 0}),
        ("POST", f"/v1/practice/{sid}/review", None),
        ("GET", f"/v1/practice/{sid}/review", None),
        ("GET", f"/v1/practice/{sid}/export", None),
        ("GET", f"/v1/documents/{doc}", None),
        ("GET", f"/v1/documents/{doc}/chunks", None),
        ("POST", f"/v1/documents/{doc}/reindex", None),
        ("DELETE", f"/v1/documents/{doc}", None),
        ("GET", f"/v1/runs/{rid}", None),
        ("DELETE", f"/v1/sessions/{sid}", None),
    ]
    seen = {
        (method, path): client.request(method, path, json=body, headers=BOB).status_code
        for method, path, body in probes
    }
    assert {k: v for k, v in seen.items() if v != 404} == {}
    # Alice still has everything.
    assert client.get(f"/v1/sessions/{sid}", headers=ALICE).status_code == 200
    assert client.get(f"/v1/documents/{doc}", headers=ALICE).status_code == 200
    assert client.get(f"/v1/runs/{rid}", headers=ALICE).status_code == 200
    # Bob's lists never include Alice's items.
    assert client.get("/v1/sessions", headers=BOB).json()["items"] == []
    assert client.get("/v1/documents", headers=BOB).json()["items"] == []


async def test_operator_deletion_script(
    pg_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    from app.storage.postgres import PostgresRepository
    from scripts.admin_delete_account import run as admin_run
    from tests.conftest import pg_fresh

    url = await asyncio.to_thread(pg_fresh)
    repo = PostgresRepository.from_url(url)
    try:
        user = await repo.get_or_create_user("oidc|https://idp.example/|u-42", "Someone")
        other = await repo.get_or_create_user("oidc|https://idp.example/|u-43", "Other")
    finally:
        await repo.aclose()
    for k, v in {
        "JUGAAD_ENVIRONMENT": "test",
        "JUGAAD_STORAGE": "postgres",
        "JUGAAD_DATABASE_URL": url,
        "JUGAAD_PROVIDER_MODE": "mock",
        "JUGAAD_AUTH_MODE": "mock",
    }.items():
        monkeypatch.setenv(k, v)
    assert await admin_run("oidc|https://idp.example/|nobody") == 1
    assert await admin_run("oidc|https://idp.example/|u-42") == 0
    assert '"sessions_deleted": 0' in capsys.readouterr().out
    repo = PostgresRepository.from_url(url)
    try:
        assert await repo.get_user(user.id) is None
        assert await repo.get_user(other.id) is not None
    finally:
        await repo.aclose()
