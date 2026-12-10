"""Prometheus metrics (M10, docs/OBSERVABILITY.md).

Labels carry only bounded, content-free values: HTTP method, route *template*
(never a concrete path with IDs), status class, provider name, outcome codes.
No user IDs, session IDs, prompts, transcripts or error text ever become labels.
A private registry is used so nothing from other libraries leaks in by default.
"""

from __future__ import annotations

import hmac
import ipaddress

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from app.config import Settings

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "jugaad_http_requests_total",
    "HTTP requests by route template and status class.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "jugaad_http_request_duration_seconds",
    "HTTP request latency by route template.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
ANSWERS = Counter(
    "jugaad_answers_total",
    "Answer outcomes by provider.",
    ["provider", "outcome"],
    registry=REGISTRY,
)
FIRST_TOKEN = Histogram(
    "jugaad_answer_first_token_seconds",
    "Time from answer start to first streamed token.",
    ["provider"],
    buckets=(0.25, 0.5, 0.75, 1, 1.5, 2, 3, 5, 8, 13, 30),
    registry=REGISTRY,
)
FAILOVERS = Counter(
    "jugaad_llm_failovers_total",
    "Visible provider switches (user-approved fallback only).",
    ["from_provider", "to_provider", "reason"],
    registry=REGISTRY,
)
LLM_IN_FLIGHT = Gauge(
    "jugaad_llm_streams_in_flight", "Provider streams currently open.", registry=REGISTRY
)
ACTIVE_RUNTIMES = Gauge(
    "jugaad_session_runtimes", "Session runtimes held by this process.", registry=REGISTRY
)
RUNS = Counter(
    "jugaad_code_runs_total", "Code runs by final status.", ["status"], registry=REGISTRY
)
WEBHOOKS = Counter(
    "jugaad_billing_webhooks_total",
    "Billing webhooks by outcome.",
    ["provider", "outcome"],
    registry=REGISTRY,
)
QUOTA_REJECTIONS = Counter(
    "jugaad_quota_rejections_total",
    "Requests refused by plan quota.",
    ["metric"],
    registry=REGISTRY,
)
RATE_LIMITED = Counter(
    "jugaad_rate_limited_total", "Requests refused by rate limits.", ["action"], registry=REGISTRY
)


def status_class(code: int) -> str:
    return f"{code // 100}xx"


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def authorized(settings: Settings, client_host: str | None, authorization: str | None) -> bool:
    """Bearer token if configured; otherwise loopback clients on a loopback bind only."""
    if not settings.metrics_exposed:
        return False
    if settings.metrics_token is not None:
        expected = f"Bearer {settings.metrics_token.get_secret_value()}"
        return authorization is not None and hmac.compare_digest(
            authorization.encode(), expected.encode()
        )
    # Without a token: only direct loopback peers. Deployments behind a proxy must set
    # JUGAAD_METRICS_TOKEN (forwarded client addresses are not a security boundary).
    try:
        return client_host is not None and ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        return False
