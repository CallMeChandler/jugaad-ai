from __future__ import annotations

from fastapi.testclient import TestClient

from app.contracts.common import CONSENT_VERSION
from tests.conftest import ALICE, BOB, DEMO, consent, create_session, open_realtime


def test_create_practice_session_ready_and_validated(client: TestClient) -> None:
    s = create_session(client)
    assert s["status"] == "ready"
    assert s["save_content"] is False  # off by default
    assert s["provider_mode"] == "mock"
    r = client.post("/v1/sessions", json={"mode": "practice", "role": "x"}, headers=DEMO)
    assert r.status_code == 422
    r = client.post(
        "/v1/sessions", json={"mode": "practice", "role": "Dev", "evil": 1}, headers=DEMO
    )
    assert r.status_code == 422
    assert "evil" in r.json()["message"]
    r = client.post("/v1/sessions", json={"mode": "stealth", "role": "Dev"}, headers=DEMO)
    assert r.status_code == 422


def test_authorized_live_requires_both_attestations(client: TestClient) -> None:
    s = create_session(client, mode="authorized_live")
    assert s["status"] == "created"
    r = client.post(f"/v1/sessions/{s['id']}/connect", headers=DEMO)
    assert r.status_code == 403 and r.json()["code"] == "consent_required"
    r = consent(
        client,
        s["id"],
        organizer_permits_ai=True,
        participants_consent=False,
        presenter_privacy=True,
    )
    assert r.status_code == 403
    r = consent(
        client,
        s["id"],
        organizer_permits_ai=False,
        participants_consent=True,
        presenter_privacy=True,
    )
    assert r.status_code == 403
    r = consent(
        client,
        s["id"],
        organizer_permits_ai=True,
        participants_consent=True,
        sources=["mic", "system"],
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ready"
    assert body["consent"]["sources"] == ["mic", "system"]
    assert body["consent"]["presenter_privacy"] is False
    assert client.post(f"/v1/sessions/{s['id']}/connect", headers=DEMO).status_code == 200


def test_presenter_privacy_requires_authorized_live_and_a_boolean(client: TestClient) -> None:
    practice = create_session(client)
    live = create_session(client, mode="authorized_live")
    attestations = {"organizer_permits_ai": True, "participants_consent": True}
    forbidden = consent(client, practice["id"], **attestations, presenter_privacy=True)
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "presenter_privacy_not_allowed"
    invalid = consent(client, live["id"], **attestations, presenter_privacy="true")
    assert invalid.status_code == 422
    assert client.get(f"/v1/sessions/{live['id']}", headers=DEMO).json()["consent"] is None


def test_presenter_privacy_consent_follows_session_lifecycle(client: TestClient) -> None:
    s = create_session(client, mode="authorized_live")
    path = f"/v1/sessions/{s['id']}"
    attestations = {"organizer_permits_ai": True, "participants_consent": True}
    approved = consent(client, s["id"], **attestations, presenter_privacy=True)
    assert approved.status_code == 200
    assert client.get(path, headers=DEMO).json()["consent"]["presenter_privacy"] is True

    replaced = consent(client, s["id"], **attestations)
    assert replaced.status_code == 200
    assert replaced.json()["consent"]["presenter_privacy"] is False
    assert consent(client, s["id"], **attestations, presenter_privacy=True).status_code == 200

    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("session.start", {"sources": []})
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "running")
        active = consent(client, s["id"], **attestations, presenter_privacy=False)
        assert active.status_code == 409 and active.json()["code"] == "invalid_state"
        rt.send("session.stop")
        rt.until(lambda m: m["type"] == "session.state" and m["payload"]["status"] == "ended")

    ended = client.get(path, headers=DEMO).json()
    assert ended["status"] == "ended"
    assert ended["consent"]["presenter_privacy"] is True
    finished = consent(client, s["id"], **attestations, presenter_privacy=False)
    assert finished.status_code == 409 and finished.json()["code"] == "session_ended"


def test_consent_version_must_match(client: TestClient) -> None:
    s = create_session(client)
    r = consent(client, s["id"], consent_version="old")
    assert r.status_code == 409 and r.json()["code"] == "consent_outdated"


def test_practice_cannot_consent_system_audio(client: TestClient) -> None:
    s = create_session(client)
    r = consent(client, s["id"], sources=["system"])
    assert r.status_code == 403 and r.json()["code"] == "source_not_allowed"
    r = consent(client, s["id"], sources=["simulated"])
    assert r.status_code == 422


def test_restricted_is_preparation_only(client: TestClient) -> None:
    s = create_session(client, mode="restricted", auto_suggest=True)
    assert s["auto_suggest"] is False
    r = consent(client, s["id"])
    assert r.status_code == 409 and r.json()["code"] == "mode_restricted"
    r = client.post(f"/v1/sessions/{s['id']}/connect", headers=DEMO)
    assert r.status_code == 409 and r.json()["code"] == "mode_restricted"


def test_tenant_isolation_on_every_session_route(client: TestClient) -> None:
    s = create_session(client, headers=ALICE)
    sid = s["id"]
    for method, path, kwargs in [
        ("get", f"/v1/sessions/{sid}", {}),
        ("post", f"/v1/sessions/{sid}/consent", {"json": {"consent_version": CONSENT_VERSION}}),
        ("post", f"/v1/sessions/{sid}/connect", {}),
        ("post", f"/v1/sessions/{sid}/end", {}),
        ("get", f"/v1/sessions/{sid}/export", {}),
        ("delete", f"/v1/sessions/{sid}", {}),
    ]:
        r = getattr(client, method)(path, headers=BOB, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code)
    assert client.get("/v1/sessions", headers=BOB).json()["items"] == []
    assert client.get(f"/v1/sessions/{sid}", headers=ALICE).status_code == 200


def test_documents_from_other_users_cannot_be_attached(client: TestClient) -> None:
    client.get("/v1/me", headers=DEMO)
    demo_doc = client.get("/v1/documents", headers=DEMO).json()["items"][0]["id"]
    r = client.post(
        "/v1/sessions",
        json={"mode": "practice", "role": "Dev", "document_ids": [demo_doc]},
        headers=ALICE,
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_document"


def test_idempotent_create_and_end(client: TestClient) -> None:
    h = {**DEMO, "Idempotency-Key": "create-1"}
    a = client.post("/v1/sessions", json={"mode": "practice", "role": "Dev"}, headers=h).json()
    b = client.post("/v1/sessions", json={"mode": "practice", "role": "Dev"}, headers=h).json()
    assert a["id"] == b["id"]
    # Same key from another user creates that user's own session.
    c = client.post(
        "/v1/sessions",
        json={"mode": "practice", "role": "Dev"},
        headers={**ALICE, "Idempotency-Key": "create-1"},
    ).json()
    assert c["id"] != a["id"]
    e1 = client.post(f"/v1/sessions/{a['id']}/end", headers=DEMO)
    e2 = client.post(f"/v1/sessions/{a['id']}/end", headers=DEMO)
    assert e1.status_code == e2.status_code == 200
    assert e2.json()["status"] == "ended"
    assert client.post(f"/v1/sessions/{a['id']}/connect", headers=DEMO).status_code == 409


def test_list_pagination(client: TestClient) -> None:
    ids = [create_session(client, headers=ALICE)["id"] for _ in range(5)]
    page1 = client.get("/v1/sessions?limit=3", headers=ALICE).json()
    assert len(page1["items"]) == 3 and page1["next_cursor"]
    page2 = client.get(
        "/v1/sessions", params={"limit": 3, "cursor": page1["next_cursor"]}, headers=ALICE
    ).json()
    got = [s["id"] for s in page1["items"] + page2["items"]]
    assert sorted(got) == sorted(ids)


def test_delete_session(client: TestClient) -> None:
    s = create_session(client)
    assert client.delete(f"/v1/sessions/{s['id']}", headers=DEMO).status_code == 204
    assert client.get(f"/v1/sessions/{s['id']}", headers=DEMO).status_code == 404
