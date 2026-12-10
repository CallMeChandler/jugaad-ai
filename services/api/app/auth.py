"""Authentication: OIDC bearer JWTs (JWKS) or loopback-only mock auth.

Tenant identity is derived only from the verified token — never from request
fields. Mock auth requires all of: environment local/test, server bound to
loopback, request from a loopback peer and a loopback Host header (mitigates
DNS rebinding). Configuration validation refuses mock auth elsewhere.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

import jwt
from fastapi import Depends, Request

from app.config import Settings
from app.errors import ApiError
from app.storage.models import UserRecord

if TYPE_CHECKING:
    from app.deps import Deps

MOCK_TOKEN_PREFIX = "mock-local-dev"  # noqa: S105 — public local-dev marker, not a secret
_MOCK_LABEL = re.compile(r"^[a-z0-9-]{1,32}$")
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


@dataclass(frozen=True, slots=True)
class Principal:
    user: UserRecord
    auth: Literal["mock", "oidc"]


def _is_loopback_ip(host: str | None, allow_test_client: bool = False) -> bool:
    if not host:
        return False
    if allow_test_client and host == "testclient":  # in-process Starlette TestClient
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _host_header_is_loopback(host_header: str | None, allow_test_client: bool = False) -> bool:
    if not host_header:
        return False
    host = host_header.rsplit(":", 1)[0] if not host_header.startswith("[") else host_header
    if host.startswith("[") and "]" in host:
        host = host[: host.index("]") + 1]
    return host in _LOOPBACK_HOSTS or (allow_test_client and host == "testserver")


def mock_subject(token: str) -> tuple[str, str] | None:
    """`mock-local-dev` → demo user; `mock-local-dev:alice` → separate local test user."""
    if token == MOCK_TOKEN_PREFIX:
        return "mock|demo", "Demo candidate (local mock)"
    if token.startswith(MOCK_TOKEN_PREFIX + ":"):
        label = token[len(MOCK_TOKEN_PREFIX) + 1 :]
        if _MOCK_LABEL.match(label):
            return f"mock|{label}", f"Local test user {label}"
    return None


class OidcVerifier:
    def __init__(self, settings: Settings) -> None:
        if not (settings.oidc_jwks_url and settings.oidc_issuer and settings.oidc_audience):
            raise ValueError("OIDC verifier requires issuer, audience and JWKS URL")
        self._jwks = jwt.PyJWKClient(settings.oidc_jwks_url, cache_keys=True, timeout=5)
        self._issuer = settings.oidc_issuer
        self._audience = settings.oidc_audience

    def verify(self, token: str) -> tuple[str, str]:
        try:
            key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256", "ES256", "EdDSA"],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
                leeway=30,
            )
        except jwt.PyJWTError as exc:
            raise ApiError(401, "invalid_token", "Authentication token is invalid.") from exc
        sub = str(claims["sub"])
        name = str(claims.get("name") or claims.get("preferred_username") or "Account")
        return f"oidc|{self._issuer}|{sub}", name[:80]


async def authenticate_token(
    request_host: str | None, host_header: str | None, token: str, deps: Deps
) -> Principal:
    settings = deps.settings
    if settings.auth_mode == "mock":
        if not (
            settings.mock_auth_enabled
            and settings.is_loopback_bind
            and _is_loopback_ip(request_host, settings.environment == "test")
            and _host_header_is_loopback(host_header, settings.environment == "test")
        ):
            raise ApiError(401, "mock_auth_unavailable", "Mock auth is loopback-only.")
        subject = mock_subject(token)
        if subject is None:
            raise ApiError(401, "invalid_token", "Authentication token is invalid.")
        user = await deps.repo.get_or_create_user(*subject)
        return Principal(user=user, auth="mock")
    if deps.oidc is None:
        raise ApiError(503, "auth_unavailable", "Authentication is not configured.", retryable=True)
    oidc_subject, name = deps.oidc.verify(token)
    user = await deps.repo.get_or_create_user(oidc_subject, name)
    return Principal(user=user, auth="oidc")


async def current_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "unauthenticated", "Missing bearer token.")
    host = request.client.host if request.client else None
    principal = await authenticate_token(
        host, request.headers.get("host"), token.strip(), request.app.state.deps
    )
    if principal.user.deleted_at is not None:
        raise ApiError(401, "account_deleted", "This account has been deleted.")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
