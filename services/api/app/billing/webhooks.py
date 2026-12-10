"""Stripe-style webhook signatures (used for Stripe and for the offline mock).

Checked 2026-12-09 against docs.stripe.com/webhooks (signature verification):
header `Stripe-Signature: t=<unix>,v1=<hex>[,v1=<hex>...]` (v0 ignored); the
signed payload is `"{t}.{raw_body}"`, HMAC-SHA256 keyed with the endpoint secret;
compare in constant time against every v1 value; reject timestamps outside the
tolerance (default 300 s) to limit replay. The raw request bytes are verified
before any JSON parsing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any


class WebhookInvalid(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def verify(
    payload: bytes,
    header: str | None,
    secret: str,
    tolerance_s: int = 300,
    now: float | None = None,
) -> dict[str, Any]:
    if not header:
        raise WebhookInvalid("missing_signature")
    timestamp: int | None = None
    candidates: list[str] = []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                raise WebhookInvalid("bad_timestamp") from None
        elif key == "v1" and value:
            candidates.append(value)
    if timestamp is None or not candidates:
        raise WebhookInvalid("malformed_signature")
    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance_s:
        raise WebhookInvalid("timestamp_out_of_tolerance")
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    if not any(hmac.compare_digest(expected, c) for c in candidates):
        raise WebhookInvalid("signature_mismatch")
    try:
        event = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise WebhookInvalid("bad_json") from None
    if not isinstance(event, dict) or not isinstance(event.get("id"), str):
        raise WebhookInvalid("bad_event")
    return event
