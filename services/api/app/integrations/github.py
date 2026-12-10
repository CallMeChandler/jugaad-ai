"""Read-only GitHub integration (M9, ADR 0027).

Connection uses the GitHub App **device flow** (checked 2026-12-09 against
docs.github.com "Generating a user access token for a GitHub App"):
- `POST https://github.com/login/device/code` (`client_id`) -> `device_code`,
  `user_code`, `verification_uri`, `expires_in`, `interval`.
- poll `POST https://github.com/login/oauth/access_token` (`client_id`,
  `device_code`, `grant_type=urn:ietf:params:oauth:grant-type:device_code`);
  errors `authorization_pending`, `slow_down` (+5 s), `expired_token`,
  `access_denied`, `device_flow_disabled`, `incorrect_device_code`, ...
- tokens expire (8 h access, ~6 months refresh); refresh with
  `grant_type=refresh_token` + client secret; refresh rotates both tokens.
- revoke: `DELETE /applications/{client_id}/grant` (Basic client_id:secret).
The device flow is used instead of a web redirect so a victim can never be tricked
into linking *their* GitHub account to an attacker's Jugaad account via a forged
callback (login CSRF); the user types the code on github.com themselves.

Repository access is whatever the user granted the App on GitHub (read-only
"contents"/"metadata" permissions are configured on the App by the operator; we
only ever issue GET requests to the REST API). Imported content is untrusted data:
it is fenced in prompts like any other profile evidence and never executed.

Tokens are stored encrypted (AES-256-GCM, app.secretbox) and never returned to
clients or logged. Mock mode serves synthetic repositories from
`fixtures/github/` and makes no network calls.
"""

from __future__ import annotations

import base64
import fnmatch
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import parse_qsl, quote
from uuid import UUID

import httpx
from pydantic import SecretStr

from app.config import Settings
from app.contracts.platform import GitHubRepo, GitHubStatus
from app.errors import ApiError
from app.fixtures import FIXTURES_DIR
from app.observability import get_logger
from app.secretbox import SecretBox, SecretBoxError
from app.storage.base import Repository
from app.storage.models import GitHubConnectionRecord, utcnow

log = get_logger("github")

API_BASE = "https://api.github.com"
WEB_BASE = "https://github.com"
API_VERSION = "2022-11-28"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

# ---------------------------------------------------------------- import filters

MAX_FILE_BYTES = 100 * 1024
MAX_FILES = 300
MAX_TOTAL_BYTES = 3 * 1024 * 1024
TEXT_EXTENSIONS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".kts", ".go",
    ".rs", ".rb", ".php", ".cs", ".c", ".h", ".cc", ".cpp", ".hpp", ".cxx", ".swift",
    ".scala", ".sql", ".sh", ".bash", ".lua", ".r", ".m", ".dart", ".ex", ".exs",
    ".erl", ".hs", ".clj", ".vue", ".svelte", ".html", ".css", ".scss", ".md", ".mdx",
    ".rst", ".txt", ".adoc", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".graphql",
    ".proto", ".tf", ".gradle", ".xml",
}  # fmt: skip
TEXT_FILENAMES = {"README", "Dockerfile", "Makefile", "Procfile", "LICENSE", "CHANGELOG"}
SKIP_DIRS = {
    ".git", "node_modules", "vendor", "dist", "build", "target", "out", "__pycache__",
    ".venv", "venv", ".next", ".idea", ".vscode", "coverage", ".gradle", "Pods",
}  # fmt: skip
SKIP_FILES = {
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock", "poetry.lock",
    "uv.lock", "Gemfile.lock", "composer.lock", "go.sum",
}  # fmt: skip
SECRET_FILE_PATTERNS = (
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "*.ppk", ".npmrc", ".pypirc", ".netrc",
    ".git-credentials", "credentials*", "*secret*", "*.tfstate", "*.tfvars", "*.kubeconfig",
)  # fmt: skip
SECRET_CONTENT = re.compile(
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{40,}\b"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}\b"
    r"|\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}\b"
    r"|\bwhsec_[A-Za-z0-9]{16,}\b"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}\b"
    r"|\bAIza[0-9A-Za-z_\-]{35}\b"
)
WINDOW_LINES = 60
WINDOW_OVERLAP = 10


def skip_reason(path: str, size: int | None) -> str | None:
    """Why a tree entry is not imported (None = candidate for import)."""
    p = PurePosixPath(path)
    if any(part in SKIP_DIRS for part in p.parts[:-1]):
        return "vendored_or_generated"
    name = p.name
    if any(fnmatch.fnmatch(name.lower(), pat) for pat in SECRET_FILE_PATTERNS):
        return "secret_file"
    if name in SKIP_FILES or name.endswith((".min.js", ".min.css", ".map")):
        return "vendored_or_generated"
    if p.suffix.lower() not in TEXT_EXTENSIONS and p.stem not in TEXT_FILENAMES:
        return "not_text"
    if size is not None and size > MAX_FILE_BYTES:
        return "too_large"
    return None


def content_skip_reason(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return "binary"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    if SECRET_CONTENT.search(text):
        return "secret_like_content"
    return None


def line_windows(text: str) -> list[tuple[int, int, str]]:
    """(first_line, last_line, text) windows of ~60 lines with 10 lines overlap."""
    lines = text.splitlines()
    out: list[tuple[int, int, str]] = []
    start = 0
    while start < len(lines):
        end = min(len(lines), start + WINDOW_LINES)
        body = "\n".join(lines[start:end]).strip()
        if body:
            out.append((start + 1, end, body))
        if end == len(lines):
            break
        start = end - WINDOW_OVERLAP
    return out


_LOCATION = re.compile(r"^(?P<path>[^:]+):L(?P<a>\d+)-L(?P<b>\d+)$")
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_./ -]+$")


def valid_repo_name(repo: str) -> bool:
    """owner/name with GitHub's allowed characters; never `.` or `..` segments."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repo):
        return False
    return all(part not in (".", "..") for part in repo.split("/"))


def evidence_url(source: dict[str, Any] | None, location: str) -> str | None:
    """https://github.com/{repo}/blob/{commit}/{path}#L{a}-L{b} for an imported chunk."""
    if not source or source.get("kind") != "github":
        return None
    m = _LOCATION.match(location)
    repo, commit = str(source.get("repo", "")), str(source.get("commit", ""))
    if m is None or not valid_repo_name(repo):
        return None
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit) or not _SAFE_PATH.match(m["path"]):
        return None
    path = quote(m["path"], safe="/")
    return f"{WEB_BASE}/{repo}/blob/{commit}/{path}#L{m['a']}-L{m['b']}"


# ---------------------------------------------------------------- client protocol


class GitHubAuthError(Exception):
    """The token was rejected (expired, revoked on github.com, or App uninstalled)."""


class GitHubApiError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str
    expires_in: int | None
    refresh_token: str | None
    refresh_expires_in: int | None


@dataclass(frozen=True, slots=True)
class TreeEntry:
    path: str
    sha: str
    size: int | None


class GitHubClient(Protocol):
    async def request_device_code(self) -> DeviceCode: ...
    async def poll(self, device_code: str) -> Tokens | str:
        """Tokens, or an OAuth error code such as `authorization_pending`."""
        ...

    async def refresh(self, refresh_token: str) -> Tokens | str: ...
    async def revoke(self, access_token: str) -> None: ...
    async def login(self, token: str) -> str: ...
    async def repos(self, token: str) -> list[GitHubRepo]: ...
    async def resolve(self, token: str, repo: str, ref: str | None) -> tuple[str, str]:
        """(ref, commit_sha) for a branch name, or the default branch."""
        ...

    async def tree(self, token: str, repo: str, sha: str) -> tuple[list[TreeEntry], bool]: ...
    async def blob(self, token: str, repo: str, sha: str) -> bytes: ...
    async def aclose(self) -> None: ...


class HttpGitHubClient:
    def __init__(
        self,
        client_id: str,
        client_secret: SecretStr | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self.client_id = client_id
        self._secret = client_secret
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=transport,
            headers={"User-Agent": "jugaad-api"},
            follow_redirects=False,
        )

    async def _oauth(self, path: str, data: dict[str, str]) -> dict[str, Any]:
        try:
            resp = await self._http.post(
                f"{WEB_BASE}{path}", data=data, headers={"Accept": "application/json"}
            )
        except httpx.HTTPError:
            raise GitHubApiError("github_unreachable") from None
        if resp.status_code >= 500:
            raise GitHubApiError("github_unavailable")
        try:
            body = resp.json()
        except json.JSONDecodeError:
            body = dict(parse_qsl(resp.text))
        if not isinstance(body, dict):
            raise GitHubApiError("github_bad_response")
        return body

    @staticmethod
    def _tokens(body: dict[str, Any]) -> Tokens | str:
        if "access_token" in body:
            return Tokens(
                access_token=str(body["access_token"]),
                expires_in=int(body["expires_in"]) if body.get("expires_in") else None,
                refresh_token=str(body["refresh_token"]) if body.get("refresh_token") else None,
                refresh_expires_in=int(body["refresh_token_expires_in"])
                if body.get("refresh_token_expires_in")
                else None,
            )
        return str(body.get("error") or "github_bad_response")

    async def request_device_code(self) -> DeviceCode:
        body = await self._oauth("/login/device/code", {"client_id": self.client_id})
        try:
            return DeviceCode(
                device_code=str(body["device_code"]),
                user_code=str(body["user_code"]),
                verification_uri=str(body["verification_uri"]),
                expires_in=int(body.get("expires_in", 900)),
                interval=int(body.get("interval", 5)),
            )
        except (KeyError, ValueError):
            raise GitHubApiError(str(body.get("error") or "github_bad_response")) from None

    async def poll(self, device_code: str) -> Tokens | str:
        body = await self._oauth(
            "/login/oauth/access_token",
            {"client_id": self.client_id, "device_code": device_code, "grant_type": DEVICE_GRANT},
        )
        return self._tokens(body)

    async def refresh(self, refresh_token: str) -> Tokens | str:
        if self._secret is None:
            return "refresh_unavailable"
        body = await self._oauth(
            "/login/oauth/access_token",
            {
                "client_id": self.client_id,
                "client_secret": self._secret.get_secret_value(),
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        return self._tokens(body)

    async def revoke(self, access_token: str) -> None:
        if self._secret is None:
            return
        try:
            resp = await self._http.request(
                "DELETE",
                f"{API_BASE}/applications/{quote(self.client_id, safe='')}/grant",
                auth=(self.client_id, self._secret.get_secret_value()),
                json={"access_token": access_token},
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": API_VERSION,
                },
            )
        except httpx.HTTPError:
            raise GitHubApiError("github_unreachable") from None
        # 204 revoked; 404/422 = token already invalid. Either way the grant is gone.
        if resp.status_code >= 500:
            raise GitHubApiError("github_unavailable")

    async def _get(self, token: str, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self._http.get(
                f"{API_BASE}{path}",
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": API_VERSION,
                },
            )
        except httpx.HTTPError:
            raise GitHubApiError("github_unreachable") from None
        if resp.status_code == 401:
            raise GitHubAuthError
        if resp.status_code in (403, 404):
            raise GitHubApiError("github_not_accessible")
        if resp.status_code == 409:
            raise GitHubApiError("github_empty_repository")
        if resp.status_code == 429:
            raise GitHubApiError("github_rate_limited")
        if resp.status_code != 200:
            raise GitHubApiError("github_unavailable")
        return resp.json()

    async def login(self, token: str) -> str:
        return str((await self._get(token, "/user"))["login"])

    async def repos(self, token: str) -> list[GitHubRepo]:
        out: list[GitHubRepo] = []
        inst = await self._get(token, "/user/installations", {"per_page": 100})
        for installation in (inst.get("installations") or [])[:10]:
            for page in range(1, 4):
                body = await self._get(
                    token,
                    f"/user/installations/{int(installation['id'])}/repositories",
                    {"per_page": 100, "page": page},
                )
                batch = body.get("repositories") or []
                for r in batch:
                    out.append(
                        GitHubRepo(
                            full_name=str(r["full_name"]),
                            private=bool(r.get("private")),
                            default_branch=str(r.get("default_branch") or "main"),
                            html_url=str(r["html_url"]),
                        )
                    )
                if len(batch) < 100:
                    break
        return out

    async def resolve(self, token: str, repo: str, ref: str | None) -> tuple[str, str]:
        if ref is None:
            ref = str((await self._get(token, f"/repos/{repo}"))["default_branch"])
        branch = await self._get(token, f"/repos/{repo}/branches/{quote(ref, safe='')}")
        return ref, str(branch["commit"]["sha"])

    async def tree(self, token: str, repo: str, sha: str) -> tuple[list[TreeEntry], bool]:
        body = await self._get(token, f"/repos/{repo}/git/trees/{sha}", {"recursive": "1"})
        entries = [
            TreeEntry(str(e["path"]), str(e["sha"]), int(e["size"]) if "size" in e else None)
            for e in body.get("tree", [])
            if e.get("type") == "blob"
        ]
        return entries, bool(body.get("truncated"))

    async def blob(self, token: str, repo: str, sha: str) -> bytes:
        body = await self._get(token, f"/repos/{repo}/git/blobs/{sha}")
        if body.get("encoding") != "base64":
            raise GitHubApiError("github_bad_response")
        return base64.b64decode(str(body.get("content", "")))

    async def aclose(self) -> None:
        await self._http.aclose()


class MockGitHubClient:
    """Synthetic GitHub (no network). Approves a device code on the first poll."""

    TOKEN = "mock-token"  # noqa: S105 - synthetic, never a credential

    # Virtual entries showing the import filters at work (not files on disk, so the
    # repository's own ignore rules cannot drop them).
    VIRTUAL: dict[str, bytes] = {
        ".env": b"DEMO_SETTING=not-a-secret\n",
        "node_modules/leftpad/index.js": b"module.exports = (s, n) => s.padStart(n);\n",
        "docs/diagram.png": b"\x89PNG\r\n\x1a\n\x00\x00binary",
    }

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or FIXTURES_DIR / "github" / "jugaad-demo"
        meta = json.loads((self.root / "repos.json").read_text(encoding="utf-8"))
        self.login_name = str(meta["login"])
        self._repos = {r["full_name"]: r for r in meta["repos"]}
        self.revoked: set[str] = set()
        self.polls = 0

    async def request_device_code(self) -> DeviceCode:
        return DeviceCode("mock-device-code", "MOCK-0000", f"{WEB_BASE}/login/device", 900, 5)

    async def poll(self, device_code: str) -> Tokens | str:
        self.polls += 1
        return Tokens(self.TOKEN, 28_800, "mock-refresh", 15_897_600)

    async def refresh(self, refresh_token: str) -> Tokens | str:
        return Tokens(self.TOKEN, 28_800, "mock-refresh", 15_897_600)

    async def revoke(self, access_token: str) -> None:
        self.revoked.add(access_token)

    def _check(self, token: str) -> None:
        if token != self.TOKEN or token in self.revoked:
            raise GitHubAuthError

    async def login(self, token: str) -> str:
        self._check(token)
        return self.login_name

    async def repos(self, token: str) -> list[GitHubRepo]:
        self._check(token)
        return [
            GitHubRepo(
                full_name=name,
                private=bool(r["private"]),
                default_branch=str(r["default_branch"]),
                html_url=f"{WEB_BASE}/{name}",
            )
            for name, r in self._repos.items()
        ]

    def _files(self, repo: str) -> dict[str, bytes]:
        r = self._repos.get(repo)
        if r is None:
            raise GitHubApiError("github_not_accessible")
        base = self.root / str(r["dir"])
        files = {
            p.relative_to(base).as_posix(): p.read_bytes()
            for p in sorted(base.rglob("*"))
            if p.is_file()
        }
        return files | self.VIRTUAL

    async def resolve(self, token: str, repo: str, ref: str | None) -> tuple[str, str]:
        self._check(token)
        import hashlib

        digest = hashlib.sha1(usedforsecurity=False)
        for path, data in sorted(self._files(repo).items()):
            digest.update(path.encode() + b"\0" + data)
        return ref or str(self._repos[repo]["default_branch"]), digest.hexdigest()

    async def tree(self, token: str, repo: str, sha: str) -> tuple[list[TreeEntry], bool]:
        self._check(token)
        return [TreeEntry(p, p, len(d)) for p, d in self._files(repo).items()], False

    async def blob(self, token: str, repo: str, sha: str) -> bytes:
        self._check(token)
        return self._files(repo)[sha]

    async def aclose(self) -> None:
        return None


# ---------------------------------------------------------------- service


@dataclass(frozen=True, slots=True)
class ImportedFile:
    path: str
    text: str


@dataclass(slots=True)
class Snapshot:
    repo: str
    ref: str
    commit: str
    html_url: str
    files: list[ImportedFile]
    skipped: dict[str, int]
    truncated: bool


class GitHubService:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        client: GitHubClient | None = None,
        box: SecretBox | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.mode = settings.github
        self.box = box or SecretBox.from_setting(settings.secrets_key)
        if client is not None:
            self.client: GitHubClient | None = client
        elif self.mode == "mock":
            self.client = MockGitHubClient()
        elif self.mode == "app":
            assert settings.github_client_id is not None
            self.client = HttpGitHubClient(settings.github_client_id, settings.github_client_secret)
        else:
            self.client = None

    # -- helpers ---------------------------------------------------------------

    def _require(self) -> GitHubClient:
        if self.client is None:
            raise ApiError(404, "github_disabled", "GitHub integration is not enabled.")
        return self.client

    def _aad(self, user_id: UUID, field: str) -> str:
        return f"github:{field}:{user_id}"

    def _install_url(self) -> str | None:
        slug = self.settings.github_app_slug
        return f"{WEB_BASE}/apps/{slug}/installations/new" if slug else None

    def to_status(self, rec: GitHubConnectionRecord | None) -> GitHubStatus:
        if self.mode == "disabled":
            return GitHubStatus(mode="disabled", status="disconnected")
        if rec is None:
            return GitHubStatus(
                mode=self.mode, status="disconnected", install_url=self._install_url()
            )
        pending = rec.status == "pending"
        return GitHubStatus(
            mode=self.mode,
            status=rec.status,
            login=rec.login,
            user_code=rec.user_code if pending else None,
            verification_uri=rec.verification_uri if pending else None,
            expires_at=rec.device_expires_at if pending else None,
            interval_s=rec.poll_interval_s if pending else None,
            install_url=self._install_url(),
            message=rec.error,
        )

    async def _store_tokens(
        self, rec: GitHubConnectionRecord, tokens: Tokens, now: datetime
    ) -> None:
        rec.token_ct = self.box.seal(tokens.access_token, self._aad(rec.user_id, "token"))
        rec.refresh_ct = (
            self.box.seal(tokens.refresh_token, self._aad(rec.user_id, "refresh"))
            if tokens.refresh_token
            else None
        )
        rec.token_expires_at = (
            now + timedelta(seconds=tokens.expires_in) if tokens.expires_in else None
        )
        rec.refresh_expires_at = (
            now + timedelta(seconds=tokens.refresh_expires_in)
            if tokens.refresh_expires_in
            else None
        )

    async def _mark_revoked(self, rec: GitHubConnectionRecord, message: str) -> None:
        rec.status = "revoked"
        rec.token_ct = rec.refresh_ct = None
        rec.token_expires_at = rec.refresh_expires_at = None
        rec.error = message
        rec.updated_at = utcnow()
        await self.repo.put_github(rec)
        log.info("github_revoked", user_id=str(rec.user_id))

    async def _token(self, user_id: UUID) -> tuple[GitHubConnectionRecord, str]:
        client = self._require()
        rec = await self.repo.get_github(user_id)
        if rec is None or rec.status != "active" or rec.token_ct is None:
            raise ApiError(409, "github_not_connected", "Connect GitHub first.")
        now = utcnow()
        try:
            if rec.token_expires_at is not None and rec.token_expires_at <= now + timedelta(
                seconds=60
            ):
                if rec.refresh_ct is None or (
                    rec.refresh_expires_at is not None and rec.refresh_expires_at <= now
                ):
                    await self._mark_revoked(rec, "GitHub access expired. Connect again.")
                    raise ApiError(401, "github_revoked", "GitHub access expired. Connect again.")
                refresh = self.box.open(rec.refresh_ct, self._aad(user_id, "refresh"))
                result = await client.refresh(refresh)
                if isinstance(result, str):
                    await self._mark_revoked(rec, "GitHub access was revoked. Connect again.")
                    raise ApiError(401, "github_revoked", "GitHub access was revoked.")
                await self._store_tokens(rec, result, now)
                rec.updated_at = now
                await self.repo.put_github(rec)
                return rec, result.access_token
            return rec, self.box.open(rec.token_ct, self._aad(user_id, "token"))
        except SecretBoxError:
            await self._mark_revoked(
                rec, "Stored GitHub credentials are unreadable. Connect again."
            )
            raise ApiError(401, "github_revoked", "Connect GitHub again.") from None

    async def _call(self, rec: GitHubConnectionRecord, coro: Any) -> Any:
        try:
            return await coro
        except GitHubAuthError:
            # Revoked on github.com, App uninstalled, or token expired early.
            await self._mark_revoked(rec, "GitHub access was revoked. Connect again.")
            raise ApiError(401, "github_revoked", "GitHub access was revoked.") from None
        except GitHubApiError as exc:
            status = 404 if exc.code == "github_not_accessible" else 502
            raise ApiError(
                status,
                exc.code,
                _API_MESSAGES.get(exc.code, "GitHub request failed."),
                retryable=status == 502,
            ) from None

    # -- operations ------------------------------------------------------------

    async def status(self, user_id: UUID) -> GitHubStatus:
        return self.to_status(await self.repo.get_github(user_id))

    async def start(self, user_id: UUID) -> GitHubStatus:
        client = self._require()
        try:
            code = await client.request_device_code()
        except GitHubApiError as exc:
            raise ApiError(
                502, exc.code, "GitHub could not start sign-in.", retryable=True
            ) from None
        now = utcnow()
        existing = await self.repo.get_github(user_id)
        rec = GitHubConnectionRecord(
            user_id=user_id,
            status="pending",
            login=existing.login if existing else None,
            device_code_ct=self.box.seal(code.device_code, self._aad(user_id, "device")),
            user_code=code.user_code,
            verification_uri=code.verification_uri,
            device_expires_at=now + timedelta(seconds=code.expires_in),
            poll_interval_s=max(5, code.interval),
            next_poll_at=now + timedelta(seconds=max(5, code.interval)),
            created_at=existing.created_at if existing else now,
        )
        if self.mode == "mock":
            rec.next_poll_at = now  # mock: no need to wait between polls
        if existing is not None and existing.token_ct is not None:
            # Starting a new link replaces the old grant: revoke it first (best effort).
            await self._revoke_quietly(existing)
        await self.repo.put_github(rec)
        return self.to_status(rec)

    async def poll(self, user_id: UUID) -> GitHubStatus:
        client = self._require()
        rec = await self.repo.get_github(user_id)
        if rec is None or rec.status != "pending" or rec.device_code_ct is None:
            return self.to_status(rec)
        now = utcnow()
        if rec.device_expires_at is not None and rec.device_expires_at <= now:
            rec.status, rec.error, rec.device_code_ct = (
                "error",
                "The code expired. Start again.",
                None,
            )
            await self.repo.put_github(rec)
            return self.to_status(rec)
        if rec.next_poll_at is not None and rec.next_poll_at > now:
            return self.to_status(rec)  # respect GitHub's polling interval server-side
        try:
            device = self.box.open(rec.device_code_ct, self._aad(user_id, "device"))
            result = await client.poll(device)
        except SecretBoxError:
            result = "incorrect_device_code"
        except GitHubApiError:
            rec.next_poll_at = now + timedelta(seconds=rec.poll_interval_s)
            await self.repo.put_github(rec)
            return self.to_status(rec)
        if isinstance(result, str):
            if result == "authorization_pending":
                rec.next_poll_at = now + timedelta(seconds=rec.poll_interval_s)
            elif result == "slow_down":
                rec.poll_interval_s = min(60, rec.poll_interval_s + 5)
                rec.next_poll_at = now + timedelta(seconds=rec.poll_interval_s)
            else:
                rec.status = "error"
                rec.device_code_ct = None
                rec.error = _POLL_MESSAGES.get(result, "GitHub sign-in failed. Start again.")
            rec.updated_at = now
            await self.repo.put_github(rec)
            return self.to_status(rec)
        try:
            login = await client.login(result.access_token)
        except (GitHubAuthError, GitHubApiError):
            login = None
        await self._store_tokens(rec, result, now)
        rec.status, rec.login, rec.error = "active", login, None
        rec.device_code_ct = rec.user_code = rec.verification_uri = None
        rec.device_expires_at = rec.next_poll_at = None
        rec.updated_at = now
        await self.repo.put_github(rec)
        log.info("github_connected", user_id=str(user_id))
        return self.to_status(rec)

    async def _revoke_quietly(self, rec: GitHubConnectionRecord) -> bool:
        client = self._require()
        if rec.token_ct is None:
            return True
        try:
            token = self.box.open(rec.token_ct, self._aad(rec.user_id, "token"))
            await client.revoke(token)
            return True
        except (SecretBoxError, GitHubApiError):
            return False

    async def disconnect(self, user_id: UUID) -> bool:
        """Revoke the grant on GitHub (best effort) and delete stored tokens.

        Returns whether GitHub confirmed the revocation; local tokens are deleted
        either way, and the user is told to check github.com if it was not confirmed.
        """
        self._require()
        rec = await self.repo.get_github(user_id)
        if rec is None:
            return True
        confirmed = await self._revoke_quietly(rec)
        await self.repo.delete_github(user_id)
        log.info("github_disconnected", user_id=str(user_id), confirmed=confirmed)
        return confirmed

    async def repos(self, user_id: UUID) -> list[GitHubRepo]:
        rec, token = await self._token(user_id)
        result: list[GitHubRepo] = await self._call(rec, self._require().repos(token))
        return result

    async def snapshot(self, user_id: UUID, repo: str, ref: str | None) -> Snapshot:
        client = self._require()
        rec, token = await self._token(user_id)
        ref, commit = await self._call(rec, client.resolve(token, repo, ref))
        entries, truncated = await self._call(rec, client.tree(token, repo, commit))
        skipped: dict[str, int] = {}
        files: list[ImportedFile] = []
        total = 0

        def skip(reason: str) -> None:
            skipped[reason] = skipped.get(reason, 0) + 1

        for entry in sorted(entries, key=lambda e: e.path):
            reason = skip_reason(entry.path, entry.size)
            if reason is not None:
                skip(reason)
                continue
            if len(files) >= MAX_FILES or total >= MAX_TOTAL_BYTES:
                skip("limit_reached")
                truncated = True
                continue
            data: bytes = await self._call(rec, client.blob(token, repo, entry.sha))
            if len(data) > MAX_FILE_BYTES:
                skip("too_large")
                continue
            reason = content_skip_reason(data)
            if reason is not None:
                skip(reason)
                continue
            files.append(ImportedFile(entry.path, data.decode("utf-8")))
            total += len(data)
        return Snapshot(
            repo=repo,
            ref=ref,
            commit=commit,
            html_url=f"{WEB_BASE}/{repo}",
            files=files,
            skipped=skipped,
            truncated=truncated,
        )

    async def aclose(self) -> None:
        if self.client is not None:
            await self.client.aclose()


_POLL_MESSAGES = {
    "expired_token": "The code expired. Start again.",
    "access_denied": "Sign-in was cancelled on GitHub.",
    "device_flow_disabled": "Device sign-in is not enabled for this GitHub App.",
    "incorrect_client_credentials": "The GitHub App is misconfigured on this server.",
    "incorrect_device_code": "The sign-in code was not recognised. Start again.",
    "unsupported_grant_type": "The GitHub App is misconfigured on this server.",
}
_API_MESSAGES = {
    "github_not_accessible": "That repository is not accessible with this GitHub connection.",
    "github_empty_repository": "That repository is empty.",
    "github_rate_limited": "GitHub rate limit reached. Try again later.",
    "github_unreachable": "Cannot reach GitHub.",
    "github_unavailable": "GitHub is unavailable.",
    "github_bad_response": "GitHub returned an unexpected response.",
}
