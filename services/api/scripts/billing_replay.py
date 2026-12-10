"""Offline Stripe test-mode webhook replay (M10 exit gate).

  uv run python scripts/billing_replay.py [--seeds 20]

Builds the API in-process with `billing=stripe` test-mode settings (fake keys) and a
local fake Stripe transport, then replays fixtures/billing/stripe-events/*.json
through the real signed webhook endpoint in many shuffled orders with duplicates.
Checks that the user's plan converges on the provider's *current* subscription
state every time. No network, no real Stripe account, no money.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.billing.service import BillingService, StripeProvider
from app.billing.webhooks import sign
from app.config import Settings
from app.main import build_deps, create_app

EVENTS = Path(__file__).resolve().parents[3] / "fixtures" / "billing" / "stripe-events"
WHSEC = "whsec_" + "r" * 32
AUTH = {"Authorization": "Bearer mock-local-dev:replay"}


def settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        environment="test",
        provider_mode="mock",
        auth_mode="mock",
        storage="memory",
        billing="stripe",
        stripe_secret_key="sk_test_" + "r" * 24,
        stripe_webhook_secret=WHSEC,
        stripe_price_pro="price_test_pro",
        stripe_price_power="price_test_power",
        _env_file=None,
    )


def run(seed: int, final_status: str) -> tuple[str, list[str]]:
    events = [json.loads(p.read_text()) for p in sorted(EVENTS.glob("*.json"))]
    sub = json.loads(json.dumps(events[1]["data"]["object"]))
    sub["status"] = final_status
    s = settings()
    deps = build_deps(s)

    def handler(request: httpx.Request) -> httpx.Response:
        m = re.fullmatch(r"/v1/subscriptions/(\w+)", request.url.path)
        if m and m[1] == sub["id"]:
            return httpx.Response(200, json=sub)
        return httpx.Response(404, json={})

    provider = StripeProvider(
        SecretStr(s.stripe_secret_key.get_secret_value()),  # type: ignore[union-attr]
        SecretStr(WHSEC),
        s.stripe_api_version,
        transport=httpx.MockTransport(handler),
    )
    deps.billing = BillingService(s, deps.repo, deps.usage, provider=provider)
    outcomes: list[str] = []
    with TestClient(create_app(s, deps)) as client:
        uid = UUID(client.get("/v1/me", headers=AUTH).json()["id"])
        client.portal.call(deps.repo.set_billing_customer, uid, "stripe", "cus_test_replay")  # type: ignore[union-attr]
        rng = random.Random(seed)
        replay = events + rng.sample(events, 3)
        rng.shuffle(replay)
        for e in replay:
            body = json.dumps(e).encode()
            r = client.post(
                "/v1/billing/webhook/stripe",
                content=body,
                headers={"Stripe-Signature": sign(body, WHSEC)},
            )
            outcomes.append(r.json().get("received", f"http_{r.status_code}"))
        plan = client.get("/v1/billing", headers=AUTH).json()["plan"]
    return plan, outcomes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    args = ap.parse_args()
    summary: dict[str, Any] = {"runs": 0, "mismatches": [], "duplicates_detected": 0}
    for seed in range(args.seeds):
        for status, expected in (("active", "pro"), ("canceled", "free"), ("past_due", "pro")):
            plan, outcomes = run(seed, status)
            summary["runs"] += 1
            summary["duplicates_detected"] += outcomes.count("duplicate")
            if plan != expected:
                summary["mismatches"].append({"seed": seed, "status": status, "plan": plan})
    summary["pass"] = not summary["mismatches"]
    summary["note"] = "offline replay with fake Stripe transport; test-mode fixtures only"
    print(json.dumps(summary, indent=2))
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
