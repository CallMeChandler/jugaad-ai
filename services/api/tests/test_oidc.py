"""OIDC bearer-token auth with a locally generated key and JWKS (no network, no IdP).

Verifies the authorized flow end to end: a valid token maps to a stable,
issuer-namespaced user; every malformed/forged/expired token is rejected; and
tenancy holds between OIDC users.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

ISS = "https://idp.example.test/"
AUD = "jugaad-api-test"
JWKS_URL = "https://idp.example.test/.well-known/jwks.json"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    jwk: dict[str, Any] = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


def token(
    sub: str = "user-1",
    *,
    iss: str = ISS,
    aud: str = AUD,
    exp_in: int = 300,
    key: rsa.RSAPrivateKey = _KEY,
    kid: str = "k1",
    drop: tuple[str, ...] = (),
    **extra: Any,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": sub,
        "iss": iss,
        "aud": aud,
        "iat": now,
        "exp": now + exp_in,
        "name": "Test User",
        **extra,
    }
    for k in drop:
        claims.pop(k)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def oidc_client(
    client_factory: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    fetched: list[str] = []

    def fake_fetch(self: jwt.PyJWKClient) -> dict[str, Any]:
        fetched.append(self.uri)
        return {"keys": [_jwk(_KEY, "k1")]}

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fake_fetch)
    client = client_factory(
        auth_mode="oidc", oidc_issuer=ISS, oidc_audience=AUD, oidc_jwks_url=JWKS_URL
    )
    yield client
    assert set(fetched) <= {JWKS_URL}


def bearer(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_valid_token_maps_to_stable_issuer_scoped_user(oidc_client: TestClient) -> None:
    r1 = oidc_client.get("/v1/me", headers=bearer(token("abc")))
    assert r1.status_code == 200, r1.text
    me = r1.json()
    assert me["auth"] == "oidc"
    r2 = oidc_client.get("/v1/me", headers=bearer(token("abc")))
    assert r2.json()["id"] == me["id"], "same subject, same user"
    other = oidc_client.get("/v1/me", headers=bearer(token("xyz"))).json()
    assert other["id"] != me["id"]


def test_mock_tokens_are_rejected_in_oidc_mode(oidc_client: TestClient) -> None:
    r = oidc_client.get("/v1/me", headers=bearer("mock-local-dev"))
    assert r.status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(lambda: token(aud="someone-else"), id="wrong-audience"),
        pytest.param(lambda: token(iss="https://evil.example/"), id="wrong-issuer"),
        pytest.param(lambda: token(exp_in=-120), id="expired"),
        pytest.param(lambda: token(drop=("exp",)), id="missing-exp"),
        pytest.param(lambda: token(drop=("sub",)), id="missing-sub"),
        pytest.param(lambda: token(key=_OTHER_KEY), id="forged-signature"),
        pytest.param(lambda: token(kid="unknown"), id="unknown-kid"),
        pytest.param(
            lambda: jwt.encode(
                {"sub": "x", "iss": ISS, "aud": AUD, "iat": 0, "exp": 2**31},
                "attacker-guessed-shared-secret-0123456789",
                algorithm="HS256",
                headers={"kid": "k1"},
            ),
            id="hs256-confusion",
        ),
        pytest.param(
            lambda: jwt.encode(
                {"sub": "x", "iss": ISS, "aud": AUD, "iat": 0, "exp": 2**31},
                None,
                algorithm="none",
                headers={"kid": "k1"},
            ),
            id="alg-none",
        ),
        pytest.param(lambda: token()[:-4] + "AAAA", id="tampered"),
        pytest.param(lambda: "not-a-jwt", id="garbage"),
    ],
)
def test_bad_tokens_are_rejected(oidc_client: TestClient, bad: Callable[[], str]) -> None:
    r = oidc_client.get("/v1/me", headers=bearer(bad()))
    assert r.status_code == 401, r.text
    assert r.json()["code"] in ("invalid_token", "unauthenticated")


def test_oidc_users_are_isolated(oidc_client: TestClient) -> None:
    alice, bob = bearer(token("alice")), bearer(token("bob"))
    r = oidc_client.post(
        "/v1/sessions", json={"mode": "practice", "role": "Backend engineer"}, headers=alice
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert oidc_client.get(f"/v1/sessions/{sid}", headers=bob).status_code == 404
    assert oidc_client.delete(f"/v1/sessions/{sid}", headers=bob).status_code == 404
    assert oidc_client.get("/v1/sessions", headers=bob).json()["items"] == []
    assert oidc_client.get(f"/v1/sessions/{sid}", headers=alice).status_code == 200
