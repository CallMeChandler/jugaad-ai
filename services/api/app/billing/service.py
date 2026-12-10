"""Billing: plans, checkout, customer portal, webhooks (M10, ADR 0028).

Principles (docs/QA_SECURITY.md):
- A plan changes **only** after a verified webhook is reconciled against the
  provider's current subscription object. Client-side "checkout success" is never
  trusted; the success page only says "processing".
- Webhooks: raw-body signature check -> dedupe by event id (`billing_events`) ->
  fetch the subscription from the provider (so duplicates and out-of-order events
  converge on the provider's current state) -> map price to plan -> update.
- `stripe` mode accepts **test keys only** (config refuses `sk_live_`); no real
  checkout until provider and merchant jurisdiction are verified (BUSINESS.md).
- `mock` mode moves no money: local pages simulate checkout/portal and deliver
  signed mock webhooks through the same verification path.
- No payment details ever touch this service; no name or email is sent to the
  provider (customers carry only an opaque `jugaad_user_id` metadata value).

Stripe API (checked 2026-12-09, docs.stripe.com/api): form-encoded POSTs with
Basic auth `sk_test_...:`, `Stripe-Version` header; `POST /v1/customers`,
`POST /v1/checkout/sessions` (mode=subscription, customer, line_items[0][price],
line_items[0][quantity], success_url, cancel_url, client_reference_id, metadata,
subscription_data[metadata]) -> `url`; `POST /v1/billing_portal/sessions`
(customer, return_url) -> `url`; `GET /v1/subscriptions/{id}` -> `status`,
`customer`, `cancel_at_period_end`, `items.data[].price.id`,
`items.data[].current_period_end`.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import time
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from app import metrics
from app.billing.webhooks import WebhookInvalid, sign, verify
from app.config import Settings
from app.contracts.platform import BillingOut, PlanInfo, SubscriptionOut
from app.errors import ApiError
from app.observability import get_logger
from app.storage.base import Repository
from app.storage.models import BillingEventStatus, SubscriptionRecord, UserRecord
from app.usage import PLANS, UsageService

log = get_logger("billing")

STRIPE_API = "https://api.stripe.com"
PAID_PLANS = ("pro", "power")
PLAN_RANK = {"free": 0, "pro": 1, "power": 2}
# Statuses that grant the paid plan. `past_due` keeps access while the provider
# retries payment (Smart Retries); `unpaid`, `canceled`, `incomplete*`, `paused` do not.
ENTITLED = {"active", "trialing", "past_due"}
SUBSCRIPTION_EVENTS = {
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "customer.subscription.paused",
    "customer.subscription.resumed",
}
MAX_WEBHOOK_BYTES = 256 * 1024


class ProviderUnavailable(Exception):
    pass


class BillingProvider(Protocol):
    name: str
    test_mode: bool

    async def create_customer(self, user_id: UUID) -> str: ...
    async def checkout_url(
        self, customer_id: str, user_id: UUID, plan: str, price: str, success: str, cancel: str
    ) -> str: ...
    async def portal_url(self, customer_id: str, return_url: str) -> str: ...
    async def subscription(self, subscription_id: str) -> dict[str, Any] | None:
        """Current subscription object from the provider (None if it does not exist)."""
        ...

    def webhook_secret(self) -> str: ...
    async def aclose(self) -> None: ...


class StripeProvider:
    name = "stripe"
    test_mode = True  # config refuses live keys

    def __init__(
        self,
        secret_key: SecretStr,
        webhook_secret: SecretStr,
        api_version: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str = STRIPE_API,
    ) -> None:
        self._webhook_secret = webhook_secret
        self._http = httpx.AsyncClient(
            base_url=base_url,
            auth=(secret_key.get_secret_value(), ""),
            headers={"Stripe-Version": api_version, "User-Agent": "jugaad-api"},
            timeout=httpx.Timeout(20.0, connect=10.0),
            transport=transport,
        )

    async def _call(
        self, method: str, path: str, data: dict[str, str] | None = None, idem: str | None = None
    ) -> dict[str, Any] | None:
        headers = {"Idempotency-Key": idem} if idem else None
        try:
            resp = await self._http.request(method, path, data=data, headers=headers)
        except httpx.HTTPError:
            raise ProviderUnavailable("unreachable") from None
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            # Stripe error bodies can echo request parameters: log type/code only.
            err: dict[str, Any] = {}
            with contextlib.suppress(json.JSONDecodeError, AttributeError):
                err = resp.json().get("error") or {}
            log.warning(
                "stripe_error",
                status=resp.status_code,
                type=str(err.get("type", "")),
                code=str(err.get("code", "")),
                request_id=resp.headers.get("request-id", ""),
            )
            raise ProviderUnavailable(f"http_{resp.status_code}")
        body = resp.json()
        return body if isinstance(body, dict) else None

    async def create_customer(self, user_id: UUID) -> str:
        body = await self._call(
            "POST",
            "/v1/customers",
            {"metadata[jugaad_user_id]": str(user_id)},
            idem=f"customer-{user_id}",
        )
        if body is None or not isinstance(body.get("id"), str):
            raise ProviderUnavailable("bad_response")
        return str(body["id"])

    async def checkout_url(
        self, customer_id: str, user_id: UUID, plan: str, price: str, success: str, cancel: str
    ) -> str:
        body = await self._call(
            "POST",
            "/v1/checkout/sessions",
            {
                "mode": "subscription",
                "customer": customer_id,
                "line_items[0][price]": price,
                "line_items[0][quantity]": "1",
                "success_url": success,
                "cancel_url": cancel,
                "client_reference_id": str(user_id),
                "metadata[jugaad_user_id]": str(user_id),
                "metadata[plan]": plan,
                "subscription_data[metadata][jugaad_user_id]": str(user_id),
            },
        )
        if body is None or not isinstance(body.get("url"), str):
            raise ProviderUnavailable("bad_response")
        return str(body["url"])

    async def portal_url(self, customer_id: str, return_url: str) -> str:
        body = await self._call(
            "POST",
            "/v1/billing_portal/sessions",
            {"customer": customer_id, "return_url": return_url},
        )
        if body is None or not isinstance(body.get("url"), str):
            raise ProviderUnavailable("bad_response")
        return str(body["url"])

    async def subscription(self, subscription_id: str) -> dict[str, Any] | None:
        return await self._call("GET", f"/v1/subscriptions/{subscription_id}")

    def webhook_secret(self) -> str:
        return self._webhook_secret.get_secret_value()

    async def aclose(self) -> None:
        await self._http.aclose()


class MockProvider:
    """Offline billing simulator. Holds subscriptions in memory; moves no money."""

    name = "mock"
    test_mode = True

    def __init__(self, public_base_url: str) -> None:
        self.base = public_base_url.rstrip("/")
        self._secret = base64.urlsafe_b64encode(os.urandom(32)).decode()
        self._subs: dict[str, dict[str, Any]] = {}

    # Signed, expiring page tokens authorise the simulated checkout/portal pages.
    def token(self, payload: dict[str, Any], ttl_s: int = 1800) -> str:
        body = base64.urlsafe_b64encode(
            json.dumps({**payload, "exp": int(time.time()) + ttl_s}).encode()
        ).decode()
        mac = hmac.new(self._secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        return f"{body}.{mac}"

    def read_token(self, token: str) -> dict[str, Any]:
        body, _, mac = token.rpartition(".")
        good = hmac.new(self._secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not body or not hmac.compare_digest(good, mac):
            raise ApiError(403, "invalid_token", "This link is invalid.")
        data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body))
        if int(data.get("exp", 0)) < time.time():
            raise ApiError(403, "expired_token", "This link has expired.")
        return data

    async def create_customer(self, user_id: UUID) -> str:
        return f"mock_cus_{uuid4().hex[:16]}"

    async def checkout_url(
        self, customer_id: str, user_id: UUID, plan: str, price: str, success: str, cancel: str
    ) -> str:
        t = self.token(
            {
                "a": "checkout",
                "c": customer_id,
                "p": plan,
                "price": price,
                "ok": success,
                "no": cancel,
            }
        )
        return f"{self.base}/v1/billing/mock/checkout?token={t}"

    async def portal_url(self, customer_id: str, return_url: str) -> str:
        t = self.token({"a": "portal", "c": customer_id, "r": return_url})
        return f"{self.base}/v1/billing/mock/portal?token={t}"

    async def subscription(self, subscription_id: str) -> dict[str, Any] | None:
        sub = self._subs.get(subscription_id)
        return json.loads(json.dumps(sub)) if sub is not None else None

    def webhook_secret(self) -> str:
        return self._secret

    def customer_subscriptions(self, customer_id: str) -> list[dict[str, Any]]:
        return [s for s in self._subs.values() if s["customer"] == customer_id]

    def simulate_checkout(self, customer_id: str, price: str) -> tuple[bytes, str]:
        """Create an active mock subscription; return a signed `checkout.session.completed`."""
        sub_id = f"mock_sub_{uuid4().hex[:16]}"
        period_end = int(time.time()) + 30 * 86400
        self._subs[sub_id] = {
            "id": sub_id,
            "object": "subscription",
            "customer": customer_id,
            "status": "active",
            "cancel_at_period_end": False,
            "items": {"data": [{"price": {"id": price}, "current_period_end": period_end}]},
        }
        return self._event(
            "checkout.session.completed",
            {"object": "checkout.session", "customer": customer_id, "subscription": sub_id},
        )

    def simulate_cancel(self, subscription_id: str) -> tuple[bytes, str]:
        sub = self._subs[subscription_id]
        sub["status"] = "canceled"
        return self._event("customer.subscription.deleted", dict(sub))

    def _event(self, kind: str, obj: dict[str, Any]) -> tuple[bytes, str]:
        payload = json.dumps(
            {
                "id": f"evt_mock_{uuid4().hex[:16]}",
                "object": "event",
                "type": kind,
                "livemode": False,
                "created": int(time.time()),
                "data": {"object": obj},
            }
        ).encode()
        return payload, sign(payload, self._secret)

    async def aclose(self) -> None:
        return None


def _period_end(sub: dict[str, Any]) -> datetime | None:
    items = ((sub.get("items") or {}).get("data")) or []
    ends: list[int] = [
        i["current_period_end"]
        for i in items
        if isinstance(i, dict) and isinstance(i.get("current_period_end"), int)
    ]
    if not ends and isinstance(sub.get("current_period_end"), int):
        ends = [int(sub["current_period_end"])]
    return datetime.fromtimestamp(max(ends), UTC) if ends else None


def _subscription_id(event: dict[str, Any]) -> str | None:
    obj = (event.get("data") or {}).get("object") or {}
    kind = str(event.get("type", ""))
    if kind in SUBSCRIPTION_EVENTS:
        sid = obj.get("id")
    elif kind == "checkout.session.completed":
        sid = obj.get("subscription")
    elif kind.startswith("invoice."):
        sid = obj.get("subscription") or (
            ((obj.get("parent") or {}).get("subscription_details") or {}).get("subscription")
        )
    else:
        return None
    return sid if isinstance(sid, str) and sid else None


class BillingService:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        usage: UsageService,
        provider: BillingProvider | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.usage = usage
        self.mode = settings.billing
        if provider is not None:
            self.provider: BillingProvider | None = provider
        elif self.mode == "mock":
            self.provider = MockProvider(settings.public_base_url)
        elif self.mode == "stripe":
            assert settings.stripe_secret_key is not None
            assert settings.stripe_webhook_secret is not None
            self.provider = StripeProvider(
                settings.stripe_secret_key,
                settings.stripe_webhook_secret,
                settings.stripe_api_version,
            )
        else:
            self.provider = None

    # -- plans -----------------------------------------------------------------

    def prices(self) -> dict[str, str]:
        """plan -> provider price id (only purchasable plans)."""
        if self.mode == "mock":
            return {"pro": "mock_price_pro", "power": "mock_price_power"}
        if self.mode == "stripe":
            out = {}
            if self.settings.stripe_price_pro:
                out["pro"] = self.settings.stripe_price_pro
            if self.settings.stripe_price_power:
                out["power"] = self.settings.stripe_price_power
            return out
        return {}

    def plan_for_price(self, price: str | None) -> str | None:
        for plan, pid in self.prices().items():
            if pid == price:
                return plan
        return None

    def _require(self) -> BillingProvider:
        if self.provider is None:
            raise ApiError(404, "billing_disabled", "Billing is not enabled on this server.")
        return self.provider

    async def overview(self, user: UserRecord) -> BillingOut:
        subs = await self.repo.list_subscriptions(user.id)
        prices = self.prices()
        return BillingOut(
            mode=self.mode,
            test_mode=self.provider.test_mode if self.provider else True,
            plan=user.plan,
            subscriptions=[
                SubscriptionOut(
                    plan=s.plan,
                    status=s.status,
                    cancel_at_period_end=s.cancel_at_period_end,
                    current_period_end=s.current_period_end,
                )
                for s in subs
            ],
            plans=[
                PlanInfo(
                    id=p.name,
                    ai_seconds=p.ai_seconds,
                    llm_tokens=p.llm_tokens,
                    runner_seconds=p.runner_seconds,
                    purchasable=p.name in prices,
                )
                for p in PLANS.values()
            ],
            quota=await self.usage.quota(user.id, user.plan),
        )

    async def _customer(self, user_id: UUID) -> str:
        provider = self._require()
        existing = await self.repo.get_billing_customer(user_id, provider.name)
        if existing:
            return existing
        try:
            customer = await provider.create_customer(user_id)
        except ProviderUnavailable:
            raise ApiError(
                502, "billing_unavailable", "Billing is unavailable.", retryable=True
            ) from None
        await self.repo.set_billing_customer(user_id, provider.name, customer)
        return customer

    async def checkout(self, user: UserRecord, plan: str) -> str:
        provider = self._require()
        price = self.prices().get(plan)
        if price is None:
            raise ApiError(422, "plan_unavailable", "That plan cannot be purchased here.")
        subs = await self.repo.list_subscriptions(user.id)
        if any(s.status in ENTITLED for s in subs):
            raise ApiError(
                409, "already_subscribed", "Manage your existing subscription in the portal."
            )
        customer = await self._customer(user.id)
        ret = self.settings.billing_return_url
        try:
            return await provider.checkout_url(
                customer,
                user.id,
                plan,
                price,
                f"{ret}?checkout=processing",
                f"{ret}?checkout=cancelled",
            )
        except ProviderUnavailable:
            raise ApiError(
                502, "billing_unavailable", "Billing is unavailable.", retryable=True
            ) from None

    async def portal(self, user: UserRecord) -> str:
        provider = self._require()
        customer = await self.repo.get_billing_customer(user.id, provider.name)
        if customer is None:
            raise ApiError(409, "no_billing_account", "There is no subscription to manage yet.")
        try:
            return await provider.portal_url(customer, self.settings.billing_return_url)
        except ProviderUnavailable:
            raise ApiError(
                502, "billing_unavailable", "Billing is unavailable.", retryable=True
            ) from None

    # -- webhooks --------------------------------------------------------------

    async def handle_webhook(
        self, provider_name: str, payload: bytes, signature: str | None
    ) -> str:
        """Verify, dedupe, reconcile. Returns the outcome (for tests/logs)."""
        provider = self._require()
        try:
            outcome = await self._handle(provider, provider_name, payload, signature)
        except ApiError as exc:
            metrics.WEBHOOKS.labels(provider.name, exc.code).inc()
            raise
        metrics.WEBHOOKS.labels(provider.name, outcome).inc()
        return outcome

    async def _handle(
        self,
        provider: BillingProvider,
        provider_name: str,
        payload: bytes,
        signature: str | None,
    ) -> str:
        if provider_name != provider.name:
            raise ApiError(404, "not_found", "Unknown webhook endpoint.")
        if len(payload) > MAX_WEBHOOK_BYTES:
            raise ApiError(413, "payload_too_large", "Webhook payload too large.")
        try:
            event = verify(
                payload,
                signature,
                provider.webhook_secret(),
                self.settings.stripe_webhook_tolerance_s,
            )
        except WebhookInvalid as exc:
            log.warning("billing_webhook_rejected", reason=exc.reason)
            raise ApiError(
                400, "invalid_signature", "Webhook signature verification failed."
            ) from None
        if event.get("livemode") is True:
            # Live events are refused until real checkout is authorised (ADR 0028).
            log.warning("billing_live_event_refused")
            raise ApiError(400, "live_mode_refused", "Live-mode events are not accepted.")
        event_id, kind = str(event["id"])[:255], str(event.get("type", ""))[:100]
        if not await self.repo.billing_event_begin(provider.name, event_id, kind):
            return "duplicate"
        user_id: UUID | None = None
        try:
            sub_id = _subscription_id(event)
            if sub_id is None:
                await self.repo.billing_event_finish(provider.name, event_id, "ignored", None, None)
                return "ignored"
            user_id = await self.reconcile(sub_id)
            status: BillingEventStatus = "processed" if user_id is not None else "ignored"
            await self.repo.billing_event_finish(provider.name, event_id, status, user_id, None)
            return status
        except ProviderUnavailable as exc:
            await self.repo.billing_event_finish(
                provider.name, event_id, "failed", user_id, f"provider:{exc}"
            )
            # Non-2xx makes the provider retry later.
            raise ApiError(503, "billing_unavailable", "Try again later.", retryable=True) from None

    async def reconcile(self, subscription_id: str) -> UUID | None:
        """Bring local state in line with the provider's current subscription."""
        provider = self._require()
        sub = await provider.subscription(subscription_id)
        if sub is None:
            log.warning("billing_subscription_missing")
            return None
        customer = str(sub.get("customer") or "")
        user_id = await self.repo.find_user_by_customer(provider.name, customer)
        if user_id is None:
            log.warning("billing_unknown_customer")
            return None
        items = ((sub.get("items") or {}).get("data")) or []
        price = None
        if items and isinstance(items[0], dict):
            price = (items[0].get("price") or {}).get("id")
        plan = self.plan_for_price(price if isinstance(price, str) else None) or "free"
        existing = await self.repo.find_subscription(provider.name, subscription_id)
        record = SubscriptionRecord(
            id=existing.id if existing else uuid4(),
            user_id=user_id,
            provider=provider.name,
            customer_id=customer,
            subscription_id=subscription_id,
            plan=plan,
            status=str(sub.get("status") or "incomplete")[:32],
            cancel_at_period_end=bool(sub.get("cancel_at_period_end")),
            current_period_end=_period_end(sub),
        )
        try:
            await self.repo.upsert_subscription(record)
        except ValueError:
            log.error("billing_subscription_owner_mismatch")
            return None
        await self._apply_plan(user_id)
        return user_id

    async def _apply_plan(self, user_id: UUID) -> None:
        subs = await self.repo.list_subscriptions(user_id)
        entitled = [s.plan for s in subs if s.status in ENTITLED and s.plan in PAID_PLANS]
        plan = max(entitled, key=lambda p: PLAN_RANK[p], default="free")
        user = await self.repo.get_user(user_id)
        if user is not None and user.plan != plan:
            await self.repo.set_plan(user_id, plan)
            log.info("plan_changed", user_id=str(user_id), plan=plan)

    async def aclose(self) -> None:
        if self.provider is not None:
            await self.provider.aclose()
