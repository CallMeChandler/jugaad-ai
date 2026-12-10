"""Code runs via the runner client (M9) and the read-only GitHub integration (M9)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.deps import Deps
from app.integrations.github import (
    GitHubService,
    HttpGitHubClient,
    content_skip_reason,
    evidence_url,
    line_windows,
    skip_reason,
)
from app.runs import RunnerClient, RunService
from app.secretbox import SecretBox, SecretBoxError
from tests.conftest import ALICE, BOB, DEMO, create_session, make_settings

# ---------------------------------------------------------------- runs


class FakeRunner:
    def __init__(self, isolation: str = "passed") -> None:
        self.isolation = isolation
        self.jobs: list[dict[str, Any]] = []

    async def call(self, request: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        if request["op"] == "health":
            return {"v": 1, "isolation": self.isolation, "languages": ["python", "cpp"]}
        self.jobs.append(request["job"])
        return {
            "v": 1,
            "status": "passed",
            "language": "python",
            "compile": None,
            "tests": [
                {
                    "name": "Run",
                    "status": "passed",
                    "exit_code": 0,
                    "stdout": "3\n",
                    "stderr": "",
                    "truncated": False,
                    "wall_ms": 40,
                    "expected_stdout": "3",
                }
            ],
            "runner_ms": 1500,
        }


def _runner_client(
    client_factory: Callable[..., TestClient], isolation: str = "passed"
) -> tuple[TestClient, FakeRunner]:
    client = client_factory(code_runner="local")
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    fake = FakeRunner(isolation)
    deps.runs = RunService(deps.settings, deps.repo, deps.usage, client=fake)  # type: ignore[arg-type]
    return client, fake


def _wait_run(client: TestClient, run_id: str, headers: dict[str, str] = DEMO) -> dict[str, Any]:
    for _ in range(100):
        body = client.get(f"/v1/runs/{run_id}", headers=headers).json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.02)
    raise AssertionError("run did not finish")


CODE = "print(1 + 2)"


def test_runner_disabled_by_default(client: TestClient) -> None:
    caps = client.get("/v1/runs/capabilities", headers=DEMO).json()
    assert caps == {
        "enabled": False,
        "mode": "disabled",
        "isolation": "disabled",
        "languages": [],
        "reason": "Code execution is disabled on this server.",
    }
    r = client.post("/v1/runs", json={"language": "python", "code": CODE}, headers=DEMO)
    assert r.status_code == 503


def test_runs_refused_until_isolation_passes(client_factory: Callable[..., TestClient]) -> None:
    client, fake = _runner_client(client_factory, isolation="failed")
    r = client.post("/v1/runs", json={"language": "python", "code": CODE}, headers=DEMO)
    assert r.status_code == 503 and r.json()["code"] == "runner_unavailable"
    assert fake.jobs == []


def test_run_round_trip_stores_hash_not_code(client_factory: Callable[..., TestClient]) -> None:
    client, fake = _runner_client(client_factory)
    s = create_session(client)
    body = {
        "language": "python",
        "code": CODE,
        "session_id": s["id"],
        "tests": [{"stdin": "", "expected_stdout": "3"}],
    }
    r = client.post("/v1/runs", json=body, headers={**DEMO, "Idempotency-Key": "run-1"})
    assert r.status_code == 201, r.text
    done = _wait_run(client, r.json()["id"])
    assert done["status"] == "passed" and done["tests"][0]["stdout"] == "3\n"
    assert fake.jobs[0]["code"] == CODE
    # Idempotent retry returns the same run, no second job.
    again = client.post("/v1/runs", json=body, headers={**DEMO, "Idempotency-Key": "run-1"})
    assert again.json()["id"] == r.json()["id"] and len(fake.jobs) == 1
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    me = UUID(client.get("/v1/me", headers=DEMO).json()["id"])
    rec = client.portal.call(deps.repo.get_run, me, UUID(r.json()["id"]))  # type: ignore[union-attr]
    assert CODE not in json.dumps(rec.result) and len(rec.code_sha256) == 64
    # Tenant isolation.
    assert client.get(f"/v1/runs/{r.json()['id']}", headers=BOB).status_code == 404
    # Runner time is metered.
    quota = client.get("/v1/me", headers=DEMO).json()["quota"]
    assert quota["runner_seconds_used"] == 1


def test_restricted_session_and_foreign_session_refused(
    client_factory: Callable[..., TestClient],
) -> None:
    client, fake = _runner_client(client_factory)
    restricted = create_session(client, mode="restricted")
    r = client.post(
        "/v1/runs",
        json={"language": "python", "code": CODE, "session_id": restricted["id"]},
        headers=DEMO,
    )
    assert r.status_code == 409
    other = create_session(client, ALICE)
    r = client.post(
        "/v1/runs",
        json={"language": "python", "code": CODE, "session_id": other["id"]},
        headers=BOB,
    )
    assert r.status_code == 404
    r = client.post("/v1/runs", json={"language": "java", "code": "class Main {}"}, headers=DEMO)
    assert r.status_code == 422  # not installed on this runner
    assert fake.jobs == []


def test_run_rate_limit(client_factory: Callable[..., TestClient]) -> None:
    client, _ = _runner_client(client_factory)
    client.app.state.deps.settings.runs_per_minute = 2  # type: ignore[attr-defined]
    codes = []
    for _ in range(3):
        r = client.post("/v1/runs", json={"language": "python", "code": CODE}, headers=ALICE)
        codes.append(r.status_code)
        if r.status_code == 201:
            _wait_run(client, r.json()["id"], ALICE)
    assert codes == [201, 201, 429]


async def test_runner_client_speaks_ndjson_over_unix_socket(tmp_path: Path) -> None:
    sock = tmp_path / "r.sock"
    seen: list[dict[str, Any]] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append(json.loads(await reader.readline()))
        writer.write(b'{"v":1,"ok":true,"isolation":"passed"}\n')
        await writer.drain()
        writer.close()

    server = await asyncio.start_unix_server(handle, path=str(sock))
    async with server:
        client = RunnerClient(sock, 5)
        assert (await client.call({"op": "health"}))["isolation"] == "passed"
    assert seen == [{"v": 1, "op": "health"}]
    from app.runs import RunnerUnavailable

    with pytest.raises(RunnerUnavailable):
        await RunnerClient(tmp_path / "missing.sock", 1).call({"op": "health"})


def test_runner_local_refused_outside_dev() -> None:
    s = make_settings()
    s.environment, s.code_runner = "staging", "local"  # bypass unrelated staging checks
    with pytest.raises(ValueError, match="CODE_RUNNER"):
        s._enforce_m9_m10()


# ---------------------------------------------------------------- GitHub (mock)


def _connect(client: TestClient, headers: dict[str, str] = DEMO) -> dict[str, Any]:
    started = client.post("/v1/integrations/github/connect", headers=headers).json()
    assert started["status"] == "pending" and started["user_code"]
    done = client.post("/v1/integrations/github/poll", headers=headers).json()
    assert done["status"] == "active", done
    return done


def test_mock_github_connect_import_evidence_reindex_disconnect(client: TestClient) -> None:
    status = _connect(client)
    assert status["login"] == "demo-candidate"
    assert "token" not in json.dumps(status).lower().replace("user_code", "")
    repos = client.get("/v1/integrations/github/repos", headers=DEMO).json()["items"]
    assert repos[0]["full_name"] == "demo-candidate/ratelimit-service"
    r = client.post(
        "/v1/integrations/github/import",
        json={"repo": "demo-candidate/ratelimit-service"},
        headers=DEMO,
    )
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["doc_type"] == "repository" and doc["parse_status"] == "ready"
    src = doc["source"]
    assert src["files_indexed"] == 5 and src["files_skipped"] == 3
    chunks = client.get(f"/v1/documents/{doc['id']}/chunks", headers=DEMO).json()["items"]
    locations = {c["location"].split(":")[0] for c in chunks}
    assert "src/limiter/bucket.py" in locations
    assert not locations & {".env", "node_modules/leftpad/index.js", "docs/diagram.png"}
    assert all(":L" in c["location"] for c in chunks)
    # Other users cannot see it.
    assert client.get(f"/v1/documents/{doc['id']}", headers=BOB).status_code == 404
    # Re-index keeps the same document.
    again = client.post(f"/v1/documents/{doc['id']}/reindex", headers=DEMO).json()
    assert again["id"] == doc["id"]
    # Disconnect revokes and forgets the tokens.
    gone = client.delete("/v1/integrations/github", headers=DEMO).json()
    assert gone["status"] == "disconnected" and gone["message"] is None
    assert client.get("/v1/integrations/github/repos", headers=DEMO).status_code == 409


def test_external_revocation_marks_connection_revoked(client: TestClient) -> None:
    _connect(client, ALICE)
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    deps.github.client.revoked.add("mock-token")  # type: ignore[union-attr]
    r = client.get("/v1/integrations/github/repos", headers=ALICE)
    assert r.status_code == 401 and r.json()["code"] == "github_revoked"
    status = client.get("/v1/integrations/github", headers=ALICE).json()
    assert status["status"] == "revoked"
    me = UUID(client.get("/v1/me", headers=ALICE).json()["id"])
    rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
    assert rec.token_ct is None and rec.refresh_ct is None


def test_evidence_links_point_at_the_imported_commit(client: TestClient) -> None:
    _connect(client)
    doc = client.post(
        "/v1/integrations/github/import",
        json={"repo": "demo-candidate/ratelimit-service"},
        headers=DEMO,
    ).json()
    s = create_session(client, document_ids=[doc["id"]])
    from tests.conftest import open_realtime

    cm, rt = open_realtime(client, s["id"])
    with cm:
        rt.send("question.ask", {"text": "How did you build the token bucket rate limiter?"})
        done = rt.until_type("answer.completed")["payload"]
    urls = [e["url"] for e in done["evidence"] if e.get("url")]
    commit = doc["source"]["commit"]
    assert all(
        u.startswith(f"https://github.com/demo-candidate/ratelimit-service/blob/{commit}/")
        for u in urls
    )


def test_filters_and_windows() -> None:
    assert skip_reason(".env.production", 10) == "secret_file"
    assert skip_reason("deploy/server.pem", 10) == "secret_file"
    assert skip_reason("node_modules/x/index.js", 10) == "vendored_or_generated"
    assert skip_reason("package-lock.json", 10) == "vendored_or_generated"
    assert skip_reason("logo.png", 10) == "not_text"
    assert skip_reason("big.py", 10**7) == "too_large"
    assert skip_reason("src/app.py", 10) is None
    fake_aws = ("AKIA" + "Q" * 16).encode()
    assert content_skip_reason(b"x = '" + fake_aws + b"'") == "secret_like_content"
    pem = b"-----BEGIN RSA " + b"PRIVATE KEY-----"
    assert content_skip_reason(pem) == "secret_like_content"
    assert content_skip_reason(b"\x00\x01") == "binary"
    text = "\n".join(f"line {i}" for i in range(1, 131))
    windows = line_windows(text)
    assert [(a, b) for a, b, _ in windows] == [(1, 60), (51, 110), (101, 130)]
    source = {"kind": "github", "repo": "o/r", "commit": "a" * 40}
    assert evidence_url(source, "src/x.py:L1-L60") == (
        "https://github.com/o/r/blob/" + "a" * 40 + "/src/x.py#L1-L60"
    )
    assert evidence_url(source, "javascript:alert(1)") is None
    assert evidence_url({**source, "repo": "../evil"}, "a.py:L1-L2") is None


def test_import_rejects_dot_segments(client: TestClient) -> None:
    _connect(client)
    for repo, ref in (("../evil", None), ("o/..", None), ("o/r", "../../x")):
        r = client.post(
            "/v1/integrations/github/import", json={"repo": repo, "ref": ref}, headers=DEMO
        )
        assert r.status_code == 422, (repo, ref)


def test_secretbox_binds_owner_and_key() -> None:
    box = SecretBox(b"k" * 32)
    blob = box.seal("tok", "github:token:alice")
    assert box.open(blob, "github:token:alice") == "tok"
    with pytest.raises(SecretBoxError):
        box.open(blob, "github:token:bob")
    with pytest.raises(SecretBoxError):
        SecretBox(b"j" * 32).open(blob, "github:token:alice")
    assert b"tok" not in blob


# ---------------------------------------------------------------- GitHub (HTTP client)


class FakeGitHub:
    def __init__(self) -> None:
        self.poll_answers = ["authorization_pending", "slow_down"]
        self.refresh_answer: dict[str, Any] = {
            "access_token": "ghu_new",
            "expires_in": 28800,
            "refresh_token": "ghr_new",
            "refresh_token_expires_in": 15897600,
        }
        self.revoked: list[str] = []
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/login/device/code":
            return httpx.Response(
                200,
                json={
                    "device_code": "dc",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                },
            )
        if path == "/login/oauth/access_token":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form["grant_type"] == "refresh_token":
                return httpx.Response(200, json=self.refresh_answer)
            if self.poll_answers:
                return httpx.Response(200, json={"error": self.poll_answers.pop(0)})
            return httpx.Response(
                200,
                json={
                    "access_token": "ghu_old",
                    "expires_in": 28800,
                    "refresh_token": "ghr_old",
                    "refresh_token_expires_in": 15897600,
                },
            )
        if path.startswith("/applications/"):
            self.revoked.append(json.loads(request.content)["access_token"])
            return httpx.Response(204)
        auth = request.headers.get("authorization", "")
        if auth not in ("Bearer ghu_old", "Bearer ghu_new"):
            return httpx.Response(401, json={})
        if path == "/user":
            return httpx.Response(200, json={"login": "octo"})
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7}]})
        if path == "/user/installations/7/repositories":
            return httpx.Response(
                200,
                json={
                    "repositories": [
                        {
                            "full_name": "octo/app",
                            "private": True,
                            "default_branch": "main",
                            "html_url": "https://github.com/octo/app",
                        }
                    ]
                },
            )
        return httpx.Response(404, json={})


def _http_service(client: TestClient) -> tuple[Deps, FakeGitHub]:
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    fake = FakeGitHub()
    http = HttpGitHubClient(
        "Iv1.test", SecretStr("test-secret"), transport=httpx.MockTransport(fake.handler)
    )
    deps.github = GitHubService(deps.settings, deps.repo, client=http)
    deps.github.mode = "app"
    return deps, fake


def test_device_flow_pending_slow_down_then_active(client: TestClient) -> None:
    deps, fake = _http_service(client)
    me = UUID(client.get("/v1/me", headers=DEMO).json()["id"])
    started = client.post("/v1/integrations/github/connect", headers=DEMO).json()
    assert started["user_code"] == "ABCD-1234" and started["interval_s"] == 5

    def advance() -> None:
        rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
        rec.next_poll_at = None
        client.portal.call(deps.repo.put_github, rec)  # type: ignore[union-attr]

    # Polling early does not hit GitHub (server-side interval).
    n = len(fake.requests)
    assert client.post("/v1/integrations/github/poll", headers=DEMO).json()["status"] == "pending"
    assert len(fake.requests) == n
    advance()
    assert client.post("/v1/integrations/github/poll", headers=DEMO).json()["status"] == "pending"
    advance()
    slowed = client.post("/v1/integrations/github/poll", headers=DEMO).json()
    assert slowed["interval_s"] == 10
    advance()
    active = client.post("/v1/integrations/github/poll", headers=DEMO).json()
    assert active["status"] == "active" and active["login"] == "octo"
    rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
    assert b"ghu_old" not in rec.token_ct and b"ghr_old" not in rec.refresh_ct


def test_expired_access_token_is_refreshed_and_rotated(client: TestClient) -> None:
    from datetime import timedelta

    from app.storage.models import utcnow

    deps, fake = _http_service(client)
    me = UUID(client.get("/v1/me", headers=DEMO).json()["id"])
    fake.poll_answers = []
    client.post("/v1/integrations/github/connect", headers=DEMO)
    rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
    rec.next_poll_at = None
    client.portal.call(deps.repo.put_github, rec)  # type: ignore[union-attr]
    client.post("/v1/integrations/github/poll", headers=DEMO)
    rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
    rec.token_expires_at = utcnow() - timedelta(seconds=1)
    client.portal.call(deps.repo.put_github, rec)  # type: ignore[union-attr]
    repos = client.get("/v1/integrations/github/repos", headers=DEMO).json()["items"]
    assert repos[0]["full_name"] == "octo/app"
    rec = client.portal.call(deps.repo.get_github, me)  # type: ignore[union-attr]
    assert deps.github.box.open(rec.token_ct, f"github:token:{me}") == "ghu_new"
    # A rejected refresh (bad_refresh_token) revokes the connection.
    fake.refresh_answer = {"error": "bad_refresh_token"}
    rec.token_expires_at = utcnow() - timedelta(seconds=1)
    client.portal.call(deps.repo.put_github, rec)  # type: ignore[union-attr]
    r = client.get("/v1/integrations/github/repos", headers=DEMO)
    assert r.status_code == 401
    assert client.get("/v1/integrations/github", headers=DEMO).json()["status"] == "revoked"
    # Disconnect then calls GitHub's revoke endpoint only when a token is held.
    client.delete("/v1/integrations/github", headers=DEMO)
    assert fake.revoked == []
