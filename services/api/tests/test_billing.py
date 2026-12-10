"""Billing (M10): webhook signatures, dedupe, out-of-order replay, mock checkout/portal.

Stripe mode is exercised with test-shaped keys and a local fake Stripe transport;
nothing here touches the network or moves money.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.billing.service import BillingService, StripeProvider
from app.billing.webhooks import WebhookInvalid, sign, verify
from app.deps import Deps
from tests.conftest import ALICE, BOB, DEMO

EVENTS = Path(__file__).resolve().parents[3] / "fixtures" / "billing" / "stripe-events"
WHSEC = "whsec_" + "t" * 32
STRIPE = {
    "billing": "stripe",
    "stripe_secret_key": "sk_test_" + "x" * 24,
    "stripe_webhook_secret": WHSEC,
    "stripe_price_pro": "price_test_pro",
    "stripe_price_power": "price_test_power",
}


def _events() -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted(EVENTS.glob("*.json"))]


# ---------------------------------------------------------------- signatures


def test_signature_verification() -> None:
    body = json.dumps({"id": "evt_1", "type": "x"}).encode()
    now = 1_800_000_000
    header = sign(body, WHSEC, now)
    assert verify(body, header, WHSEC, now=now)["id"] == "evt_1"
    # Several v1 values (secret rotation): any match is accepted.
    rotated = header.replace("v1=", "v1=deadbeef,v1=")
    assert verify(body, rotated, WHSEC, now=now)["id"] == "evt_1"
    cases = {
        "missing_signature": (body, None, now),
        "signature_mismatch": (body + b" ", header, now),
        "timestamp_out_of_tolerance": (body, header, now + 301),
        "malformed_signature": (body, "v0=abc", now),
    }
    for reason, (payload, hdr, at) in cases.items():
        with pytest.raises(WebhookInvalid) as exc:
            verify(payload, hdr, WHSEC, now=at)
        assert exc.value.reason == reason
    with pytest.raises(WebhookInvalid):
        verify(body, sign(body, "whsec_other", now), WHSEC, now=now)


# ---------------------------------------------------------------- Stripe replay


class FakeStripe:
    """Serves the provider's *current* subscription state (the reconciliation source)."""

    def __init__(self) -> None:
        self.subs: dict[str, dict[str, Any]] = {}
        self.fail = False
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            return httpx.Response(500, json={"error": {"type": "api_error"}})
        m = re.fullmatch(r"/v1/subscriptions/(\w+)", request.url.path)
        if request.method == "GET" and m:
            sub = self.subs.get(m[1])
            return httpx.Response(200, json=sub) if sub else httpx.Response(404, json={})
        if request.url.path == "/v1/customers":
            return httpx.Response(200, json={"id": "cus_test_new"})
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"id": "cs_test", "url": "https://checkout.invalid/cs"})
        return httpx.Response(404, json={})


def _stripe_client(
    client_factory: Callable[..., TestClient],
) -> tuple[TestClient, Deps, FakeStripe]:
    client = client_factory(**STRIPE)
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    fake = FakeStripe()
    provider = StripeProvider(
        SecretStr(STRIPE["stripe_secret_key"]),
        SecretStr(WHSEC),
        "2026-11-18.endive",
        transport=httpx.MockTransport(fake.handler),
    )
    deps.billing = BillingService(deps.settings, deps.repo, deps.usage, provider=provider)
    return client, deps, fake


def _post(client: TestClient, event: dict[str, Any], secret: str = WHSEC) -> Any:
    body = json.dumps(event).encode()
    return client.post(
        "/v1/billing/webhook/stripe",
        content=body,
        headers={"Stripe-Signature": sign(body, secret), "Content-Type": "application/json"},
    )


def _link_customer(client: TestClient, deps: Deps) -> str:
    me = client.get("/v1/me", headers=ALICE).json()
    from uuid import UUID

    client.portal.call(  # type: ignore[union-attr]
        deps.repo.set_billing_customer, UUID(me["id"]), "stripe", "cus_test_replay"
    )
    return str(me["id"])


def _plan(client: TestClient, headers: dict[str, str] = ALICE) -> str:
    return str(client.get("/v1/billing", headers=headers).json()["plan"])


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_replay_in_any_order_with_duplicates_converges(
    client_factory: Callable[..., TestClient], seed: int
) -> None:
    client, deps, fake = _stripe_client(client_factory)
    _link_customer(client, deps)
    events = _events()
    sub = events[1]["data"]["object"]
    # Provider's current state: active (cancellation not happened yet).
    fake.subs[sub["id"]] = json.loads(json.dumps(sub))
    replay = events[:3] + events[4:] + random.Random(seed).sample(events[:3], 2)
    random.Random(seed).shuffle(replay)
    outcomes = [_post(client, e).json()["received"] for e in replay]
    assert outcomes.count("duplicate") == 2
    assert _plan(client) == "pro"
    # Provider now says canceled; a late "updated" (stale active payload) must not
    # resurrect the plan because the handler refetches current state.
    fake.subs[sub["id"]]["status"] = "canceled"
    late = {**events[1], "id": "evt_test_late", "type": "customer.subscription.updated"}
    for e in random.Random(seed).sample([events[3], late], 2):
        _post(client, e)
    assert _plan(client) == "free"
    billing = client.get("/v1/billing", headers=ALICE).json()
    assert billing["subscriptions"][0]["status"] == "canceled"
    assert billing["test_mode"] is True


def test_invalid_signature_and_live_events_are_rejected(
    client_factory: Callable[..., TestClient],
) -> None:
    client, deps, fake = _stripe_client(client_factory)
    _link_customer(client, deps)
    fake.subs["sub_test_replay1"] = _events()[1]["data"]["object"]
    assert _post(client, _events()[0], secret="whsec_wrong").status_code == 400
    live = {**_events()[0], "id": "evt_live", "livemode": True}
    assert _post(client, live).json()["code"] == "live_mode_refused"
    assert _plan(client) == "free"
    assert fake.requests == []  # nothing was fetched for unverified/live events


def test_provider_outage_fails_event_then_retry_succeeds(
    client_factory: Callable[..., TestClient],
) -> None:
    client, deps, fake = _stripe_client(client_factory)
    _link_customer(client, deps)
    fake.subs["sub_test_replay1"] = _events()[1]["data"]["object"]
    fake.fail = True
    assert _post(client, _events()[0]).status_code == 503  # provider retries later
    fake.fail = False
    assert _post(client, _events()[0]).json()["received"] == "processed"
    assert _plan(client) == "pro"


def test_unknown_customer_is_ignored_and_other_users_unaffected(
    client_factory: Callable[..., TestClient],
) -> None:
    client, _, fake = _stripe_client(client_factory)
    fake.subs["sub_test_replay1"] = _events()[1]["data"]["object"]
    assert _post(client, _events()[1]).json()["received"] == "ignored"
    assert _plan(client, ALICE) == "free" and _plan(client, BOB) == "free"


def test_checkout_never_trusts_client_and_sends_no_personal_data(
    client_factory: Callable[..., TestClient],
) -> None:
    client, _, fake = _stripe_client(client_factory)
    r = client.post("/v1/billing/checkout", json={"plan": "pro"}, headers=ALICE)
    assert r.json() == {"url": "https://checkout.invalid/cs"}
    assert _plan(client) == "free"  # only a reconciled webhook changes the plan
    bodies = b" ".join(req.content for req in fake.requests)
    assert b"email" not in bodies and b"name" not in bodies.replace(b"subscription", b"")
    assert all("sk_test_" not in req.url.query.decode() for req in fake.requests)
    # Unknown plans are rejected by the contract.
    assert (
        client.post("/v1/billing/checkout", json={"plan": "free"}, headers=ALICE).status_code == 422
    )


# ---------------------------------------------------------------- mock provider


def _form_token(html: str) -> str:
    m = re.search(r'name="token" value="([^"]+)"', html)
    assert m
    return m[1].replace("&amp;", "&")


def test_mock_checkout_and_portal_round_trip(client: TestClient) -> None:
    assert client.get("/v1/billing", headers=DEMO).json()["mode"] == "mock"
    url = client.post("/v1/billing/checkout", json={"plan": "power"}, headers=DEMO).json()["url"]
    page = client.get(url.replace("http://127.0.0.1:8000", ""))
    assert page.status_code == 200 and "No payment is taken" in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    token = _form_token(page.text)
    r = client.post(
        "/v1/billing/mock/checkout",
        data={"token": token, "action": "pay"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "checkout=processing" in r.headers["location"]
    assert _plan(client, DEMO) == "power"
    assert client.get("/v1/me", headers=DEMO).json()["quota"]["llm_tokens_limit"] == 12_000_000
    # A second checkout is refused while subscribed.
    assert (
        client.post("/v1/billing/checkout", json={"plan": "pro"}, headers=DEMO).status_code == 409
    )
    portal = client.post("/v1/billing/portal", headers=DEMO).json()["url"]
    page = client.get(portal.replace("http://127.0.0.1:8000", ""))
    sub = re.search(r'name="sub" value="([^"]+)"', page.text)
    assert sub
    client.post(
        "/v1/billing/mock/portal",
        data={"token": _form_token(page.text), "sub": sub[1]},
        follow_redirects=False,
    )
    assert _plan(client, DEMO) == "free"


def test_mock_tokens_are_signed_and_scoped(client: TestClient) -> None:
    url = client.post("/v1/billing/checkout", json={"plan": "pro"}, headers=DEMO).json()["url"]
    token = _form_token(client.get(url.replace("http://127.0.0.1:8000", "")).text)
    body, _, mac = token.rpartition(".")
    forged = body + "." + ("0" * len(mac))
    r = client.post("/v1/billing/mock/checkout", data={"token": forged, "action": "pay"})
    assert r.status_code == 403
    # A checkout token cannot drive the portal.
    r = client.post("/v1/billing/mock/portal", data={"token": token, "sub": "mock_sub_x"})
    assert r.status_code == 403
    assert _plan(client, DEMO) == "free"


def test_billing_disabled_outside_dev_by_default(client_factory: Callable[..., TestClient]) -> None:
    client = client_factory(billing="disabled")
    assert client.get("/v1/billing", headers=DEMO).json()["mode"] == "disabled"
    assert (
        client.post("/v1/billing/checkout", json={"plan": "pro"}, headers=DEMO).status_code == 404
    )


def test_live_stripe_keys_are_refused_by_config() -> None:
    from tests.conftest import make_settings

    with pytest.raises(ValueError, match="test"):
        make_settings(**{**STRIPE, "stripe_secret_key": "sk_live_" + "x" * 24})


def test_webhook_timestamps_use_current_time() -> None:
    body = b'{"id":"evt"}'
    assert verify(body, sign(body, WHSEC), WHSEC)["id"] == "evt"
    old = sign(body, WHSEC, int(time.time()) - 3600)
    with pytest.raises(WebhookInvalid):
        verify(body, old, WHSEC)
