"""M9/M10 REST contracts: code runs, GitHub, provider preferences, BYOK, billing.

Mirrored by hand in packages/contracts/src/platform.ts (checked by
tests/test_contracts.py against the exported OpenAPI schema).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, field_validator

from app.contracts.api import CodeLanguage, Quota
from app.contracts.common import Strict

# ---------------------------------------------------------------- code runs (M9)

RunStatusOut = Literal[
    "queued", "running", "passed", "failed", "completed", "compile_error", "error"
]
RunTestStatus = Literal[
    "passed",
    "failed",
    "completed",
    "runtime_error",
    "timeout",
    "memory_limit",
    "output_limit",
    "killed",
    "sandbox_error",
]


class RunTestIn(Strict):
    name: str | None = Field(default=None, max_length=60, pattern=r"^[\w .,:()#/-]{1,60}$")
    stdin: str = Field(default="", max_length=16_384)
    expected_stdout: str | None = Field(default=None, max_length=16_384)


class RunCreate(Strict):
    language: CodeLanguage
    code: str = Field(min_length=1, max_length=65_536)
    tests: list[RunTestIn] = Field(default_factory=list, max_length=10)
    session_id: UUID | None = None


class RunTestOut(Strict):
    name: str
    status: RunTestStatus
    exit_code: int | None
    stdout: str
    stderr: str
    truncated: bool
    wall_ms: int
    expected_stdout: str | None


class RunCompileOut(Strict):
    status: str
    stderr: str
    wall_ms: int


class RunOut(Strict):
    id: UUID
    status: RunStatusOut
    language: CodeLanguage
    session_id: UUID | None
    compile: RunCompileOut | None = None
    tests: list[RunTestOut] = Field(default_factory=list)
    runner_ms: int = 0
    error_code: str | None = None
    message: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    expires_at: datetime


class RunCapabilities(Strict):
    enabled: bool
    mode: Literal["disabled", "local"]
    isolation: Literal["disabled", "pending", "passed", "failed", "unavailable", "unreachable"]
    languages: list[CodeLanguage]
    reason: str | None = None


# ---------------------------------------------------------------- GitHub (M9)


class GitHubStatus(Strict):
    mode: Literal["disabled", "mock", "app"]
    status: Literal["disconnected", "pending", "active", "revoked", "error"]
    login: str | None = None
    user_code: str | None = None
    verification_uri: str | None = None
    expires_at: datetime | None = None
    interval_s: int | None = None
    install_url: str | None = None
    message: str | None = None


class GitHubRepo(Strict):
    full_name: str
    private: bool
    default_branch: str
    html_url: str


class GitHubRepoList(Strict):
    items: list[GitHubRepo]


class GitHubImport(Strict):
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
    ref: str | None = Field(default=None, max_length=255, pattern=r"^[A-Za-z0-9_./-]+$")

    @field_validator("repo")
    @classmethod
    def _no_dot_segments(cls, value: str) -> str:
        if any(part in (".", "..") for part in value.split("/")):
            raise ValueError("invalid repository name")
        return value

    @field_validator("ref")
    @classmethod
    def _safe_ref(cls, value: str | None) -> str | None:
        if value is not None and (".." in value or value.startswith("/") or value.endswith("/")):
            raise ValueError("invalid ref")
        return value


# ---------------------------------------------------------------- BYOK (M9)


class ByokIn(Strict):
    provider: Literal["openai", "anthropic"]
    api_key: SecretStr = Field(min_length=20, max_length=300)


class ByokStatus(Strict):
    provider: Literal["openai", "anthropic"] | None
    available: list[Literal["openai", "anthropic"]]


# ---------------------------------------------------------------- billing (M10)


class PlanInfo(Strict):
    id: Literal["free", "pro", "power"]
    ai_seconds: int
    llm_tokens: int
    runner_seconds: int
    purchasable: bool


class SubscriptionOut(Strict):
    plan: str
    status: str
    cancel_at_period_end: bool
    current_period_end: datetime | None


class BillingOut(Strict):
    mode: Literal["disabled", "mock", "stripe"]
    test_mode: bool
    plan: str
    subscriptions: list[SubscriptionOut]
    plans: list[PlanInfo]
    quota: Quota


class CheckoutCreate(Strict):
    plan: Literal["pro", "power"]


class RedirectOut(Strict):
    url: str
