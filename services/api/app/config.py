"""Validated runtime configuration.

All configuration comes from `JUGAAD_*` environment variables (optionally from a
gitignored `.env`). Validation enforces product guardrails at startup:

* mock auth is refused outside `local`/`test` environments;
* real providers require explicit keys, explicit model IDs, a positive daily
  budget and operator-supplied prices for every model used (prices are never
  guessed; without them the budget cannot be enforced);
* production refuses mock providers (no fake functionality in production).
"""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]

Environment = Literal["local", "test", "staging", "production"]
ProviderMode = Literal["mock", "real"]


class ConfigError(ValueError):
    """Raised when configuration violates a safety rule."""


ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh"]


class ModelPrice(BaseModel):
    """Operator-supplied USD prices per 1M tokens (copy from the provider's price page)."""

    model_config = ConfigDict(extra="forbid")

    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(ge=0)
    cached_input_per_mtok: Decimal | None = Field(default=None, ge=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JUGAAD_",
        env_file=(str(_REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = "local"
    provider_mode: ProviderMode = "mock"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "tauri://localhost",
            "http://tauri.localhost",
        ]
    )

    storage: Literal["memory", "postgres"] = "memory"
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_timeout_s: float = Field(default=10.0, gt=0, le=60)
    # Private document originals when storage=postgres (directory is created 0700).
    object_store_dir: Path = _REPO_ROOT / ".data" / "objects"
    # Background maintenance: retention purge, deletion-job retries, stale budget holds.
    maintenance_interval_s: float = Field(default=60.0, ge=1, le=3600)

    auth_mode: Literal["mock", "oidc"] = "mock"
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None

    budget_usd_per_day: Decimal = Decimal("0")
    deepgram_api_key: SecretStr | None = None
    deepgram_model: str | None = None
    openai_api_key: SecretStr | None = None
    openai_fast_model: str | None = None
    openai_strong_model: str | None = None
    openai_embedding_model: str | None = None
    openai_embedding_dimensions: int | None = None
    # Model used only for questions with an attached screenshot. Must be set explicitly
    # (and priced) to a model the operator has confirmed accepts image input.
    openai_vision_model: str | None = None
    openai_image_detail: Literal["auto", "low", "high"] = "auto"
    # Budget reservation allowance per attached image (input tokens); the hold settles to
    # the provider-reported usage, so this only bounds the worst case up front.
    openai_image_reserve_tokens: int = Field(default=3000, ge=0, le=100_000)
    openai_base_url: str = "https://api.openai.com/v1"
    # JSON: {"<model id>": {"input_per_mtok": 1.25, "output_per_mtok": 10}}
    # NoDecode: the validator parses JSON itself so a blank `.env` line means "no prices".
    openai_prices: Annotated[dict[str, ModelPrice], NoDecode] = Field(default_factory=dict)
    # Optional JSON {"<model id>": "none"|"minimal"|"low"|"medium"|"high"|"xhigh"}. Sent as
    # Responses API `reasoning.effort` for that model only; unlisted models get the
    # provider default (nothing sent). Lower effort = faster first text, shallower answers.
    openai_reasoning_effort: Annotated[dict[str, ReasoningEffort], NoDecode] = Field(
        default_factory=dict
    )
    deepgram_usd_per_minute: Decimal | None = Field(default=None, ge=0)
    provider_timeout_s: float = Field(default=30.0, gt=0, le=120)

    # Mock provider pacing (ms between streamed tokens). 0 = as fast as possible (tests).
    mock_stream_delay_ms: int = Field(default=18, ge=0, le=1000)

    # Realtime limits
    ws_max_text_bytes: int = 64 * 1024
    ws_max_binary_bytes: int = 16 * 1024
    ws_auth_timeout_s: float = 5.0
    heartbeat_timeout_s: float = 45.0
    reconnect_grace_s: float = 120.0
    replay_window: int = Field(default=1024, ge=16, le=10_000)
    ticket_ttl_s: int = Field(default=60, ge=5, le=600)
    max_messages_per_second: int = 120
    max_active_sessions_per_user: int = 2
    max_session_duration_s: int = 3 * 60 * 60
    unsaved_session_ttl_s: int = 15 * 60

    # Content limits
    max_question_chars: int = 2000
    max_upload_bytes: int = 20 * 1024 * 1024
    max_snapshot_bytes: int = 8 * 1024 * 1024
    # Snapshots are memory-only and expire; never persisted.
    snapshot_ttl_s: int = Field(default=15 * 60, ge=30, le=3600)
    snapshot_max_per_session: int = Field(default=3, ge=1, le=10)
    # Unsaved mock interview answers stay in memory this long after the last activity.
    practice_ttl_s: int = Field(default=2 * 60 * 60, ge=300, le=24 * 60 * 60)
    retention_days_default: int = 30

    # ---- M9: isolated code runner (docs/adr/0024). Disabled unless explicitly set;
    # "local" is refused outside local/test because a namespace sandbox on a shared
    # kernel is not a reviewed multi-tenant boundary (docs/security/RUNNER_REVIEW.md).
    code_runner: Literal["disabled", "local"] = "disabled"
    runner_socket: Path = _REPO_ROOT / ".data" / "runner" / "runner.sock"
    runner_timeout_s: float = Field(default=120.0, ge=5, le=600)
    run_result_ttl_s: int = Field(default=3600, ge=60, le=24 * 3600)
    runs_per_minute: int = Field(default=6, ge=1, le=120)

    # ---- M9: model routing and failover (docs/adr/0025). Failover goes only to a
    # provider the operator configured AND the user allowed in their preferences.
    llm_fallback: Literal["none", "anthropic"] = "none"
    anthropic_api_key: SecretStr | None = None
    anthropic_fast_model: str | None = None
    anthropic_strong_model: str | None = None
    anthropic_vision_model: str | None = None
    anthropic_effort: Literal["low", "medium", "high"] | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_prices: Annotated[dict[str, ModelPrice], NoDecode] = Field(default_factory=dict)
    llm_circuit_failures: int = Field(default=3, ge=1, le=50)
    llm_circuit_cooldown_s: float = Field(default=60.0, ge=5, le=3600)
    provider_concurrency: int = Field(default=32, ge=1, le=1000)

    # ---- M9: bring-your-own-key (docs/adr/0026). Keys live in the desktop OS keyring
    # and are attached to one live session in memory only.
    byok_enabled: bool = False

    # ---- M9: read-only GitHub (docs/adr/0027). "mock" = offline fixture repository.
    # Default: "mock" in local/test, "disabled" elsewhere (see _environment_defaults).
    github: Literal["disabled", "mock", "app"] = "disabled"
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_app_slug: str | None = None
    # 32 random bytes, urlsafe base64: encrypts stored GitHub tokens (AES-256-GCM).
    secrets_key: SecretStr | None = None
    public_base_url: str = "http://127.0.0.1:8000"

    # ---- M10: billing (docs/adr/0028). "mock" moves no money; "stripe" accepts test
    # keys only until a live launch is reviewed.
    billing: Literal["disabled", "mock", "stripe"] = "disabled"
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_pro: str | None = None
    stripe_price_power: str | None = None
    stripe_api_version: str = "2026-11-18.endive"
    stripe_webhook_tolerance_s: int = Field(default=300, ge=30, le=3600)
    billing_return_url: str = "http://127.0.0.1:3000/app/billing"

    # ---- M10: abuse and capacity controls
    max_active_sessions_global: int = Field(default=500, ge=1, le=100_000)
    snapshots_per_minute: int = Field(default=10, ge=1, le=600)
    github_imports_per_hour: int = Field(default=20, ge=1, le=1000)

    # ---- M10: observability. /metrics is Prometheus text; no content in labels.
    metrics_enabled: bool = True
    metrics_token: SecretStr | None = None

    @model_validator(mode="before")
    @classmethod
    def _environment_defaults(cls, data: object) -> object:
        """Offline mock integrations by default for local/test only."""
        if isinstance(data, dict):
            env = str(data.get("environment") or "local")
            if env in ("local", "test"):
                for key in ("github", "billing"):
                    if not data.get(key):
                        data[key] = "mock"
        return data

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    @field_validator(
        "deepgram_model",
        "openai_fast_model",
        "openai_strong_model",
        "openai_embedding_model",
        "openai_vision_model",
        "anthropic_fast_model",
        "anthropic_strong_model",
        "anthropic_vision_model",
        "anthropic_effort",
        "github_client_id",
        "github_app_slug",
        "stripe_price_pro",
        "stripe_price_power",
        "oidc_issuer",
        "oidc_audience",
        "oidc_jwks_url",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("openai_prices", "anthropic_prices", mode="before")
    @classmethod
    def _blank_prices(cls, value: object) -> object:
        if isinstance(value, str):
            if not value.strip():
                return {}
            try:
                return json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("model prices must be single-line JSON") from exc
        return value

    @field_validator("openai_reasoning_effort", mode="before")
    @classmethod
    def _blank_efforts(cls, value: object) -> object:
        if isinstance(value, str):
            if not value.strip():
                return {}
            try:
                return json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("JUGAAD_OPENAI_REASONING_EFFORT must be single-line JSON") from exc
        return value

    @field_validator("deepgram_usd_per_minute", mode="before")
    @classmethod
    def _blank_decimal_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("openai_embedding_dimensions", mode="before")
    @classmethod
    def _blank_int_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "deepgram_api_key",
        "openai_api_key",
        "database_url",
        "anthropic_api_key",
        "github_client_secret",
        "secrets_key",
        "stripe_secret_key",
        "stripe_webhook_secret",
        "metrics_token",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _enforce_guardrails(self) -> Settings:
        if self.auth_mode == "mock" and self.environment not in ("local", "test"):
            raise ConfigError("Mock auth is only allowed in local/test environments.")
        if self.environment == "production" and self.provider_mode == "mock":
            raise ConfigError("Production must not run mock providers.")
        if self.auth_mode == "oidc" and not (
            self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url
        ):
            raise ConfigError("OIDC auth requires issuer, audience and JWKS URL.")
        if self.storage == "postgres" and self.database_url is None:
            raise ConfigError("Postgres storage requires JUGAAD_DATABASE_URL.")
        if self.storage == "postgres" and not self.database_url_value.startswith(
            "postgresql+asyncpg://"
        ):
            raise ConfigError("JUGAAD_DATABASE_URL must start with postgresql+asyncpg://")
        if self.provider_mode == "real":
            missing = [
                name
                for name, value in (
                    ("JUGAAD_DEEPGRAM_API_KEY", self.deepgram_api_key),
                    ("JUGAAD_DEEPGRAM_MODEL", self.deepgram_model),
                    ("JUGAAD_OPENAI_API_KEY", self.openai_api_key),
                    ("JUGAAD_OPENAI_FAST_MODEL", self.openai_fast_model),
                )
                if value is None
            ]
            if missing:
                raise ConfigError(
                    "Real provider mode requires: " + ", ".join(missing) + " (names only)."
                )
            if self.budget_usd_per_day <= 0:
                raise ConfigError("Real provider mode requires JUGAAD_BUDGET_USD_PER_DAY > 0.")
            unpriced = [
                m
                for m in (
                    self.openai_fast_model,
                    self.openai_strong_model,
                    self.openai_embedding_model,
                    self.openai_vision_model,
                )
                if m is not None and m not in self.openai_prices
            ]
            if unpriced:
                raise ConfigError(
                    "JUGAAD_OPENAI_PRICES must include every configured model: "
                    + ", ".join(sorted(set(unpriced)))
                )
            if self.deepgram_usd_per_minute is None:
                raise ConfigError("Real provider mode requires JUGAAD_DEEPGRAM_USD_PER_MINUTE.")
            base = urlsplit(self.openai_base_url)
            loopback = base.scheme == "http" and base.hostname in {"127.0.0.1", "localhost", "::1"}
            if not ((base.scheme == "https" and base.hostname) or loopback):
                raise ConfigError("JUGAAD_OPENAI_BASE_URL must use https (or loopback for tests).")
        self._enforce_m9_m10()
        return self

    def _enforce_m9_m10(self) -> None:
        dev = self.environment in ("local", "test")
        if self.code_runner == "local" and not dev:
            raise ConfigError(
                "JUGAAD_CODE_RUNNER=local is a development sandbox and is refused outside "
                "local/test (see docs/security/RUNNER_REVIEW.md)."
            )
        if self.llm_fallback == "anthropic":
            if self.provider_mode != "real":
                raise ConfigError("JUGAAD_LLM_FALLBACK needs JUGAAD_PROVIDER_MODE=real.")
            missing = [
                n
                for n, v in (
                    ("JUGAAD_ANTHROPIC_API_KEY", self.anthropic_api_key),
                    ("JUGAAD_ANTHROPIC_FAST_MODEL", self.anthropic_fast_model),
                )
                if v is None
            ]
            if missing:
                raise ConfigError("Anthropic fallback requires: " + ", ".join(missing))
            unpriced = [
                m
                for m in (
                    self.anthropic_fast_model,
                    self.anthropic_strong_model,
                    self.anthropic_vision_model,
                )
                if m is not None and m not in self.anthropic_prices
            ]
            if unpriced:
                raise ConfigError(
                    "JUGAAD_ANTHROPIC_PRICES must include every configured model: "
                    + ", ".join(sorted(set(unpriced)))
                )
            _require_https(self.anthropic_base_url, "JUGAAD_ANTHROPIC_BASE_URL")
        if self.byok_enabled and self.provider_mode != "real":
            raise ConfigError("JUGAAD_BYOK_ENABLED needs JUGAAD_PROVIDER_MODE=real.")
        if self.github == "mock" and not dev:
            raise ConfigError("JUGAAD_GITHUB=mock is only allowed in local/test.")
        if self.github == "app":
            missing = [
                n
                for n, v in (
                    ("JUGAAD_GITHUB_CLIENT_ID", self.github_client_id),
                    ("JUGAAD_GITHUB_CLIENT_SECRET", self.github_client_secret),
                    ("JUGAAD_SECRETS_KEY", self.secrets_key),
                )
                if v is None
            ]
            if missing:
                raise ConfigError("GitHub App mode requires: " + ", ".join(missing))
        if self.secrets_key is not None:
            import base64

            try:
                raw = base64.urlsafe_b64decode(self.secrets_key.get_secret_value() + "==")
            except ValueError as exc:
                raise ConfigError("JUGAAD_SECRETS_KEY must be urlsafe base64.") from exc
            if len(raw) != 32:
                raise ConfigError("JUGAAD_SECRETS_KEY must decode to exactly 32 bytes.")
        if self.billing == "mock" and not dev:
            raise ConfigError("JUGAAD_BILLING=mock is only allowed in local/test.")
        if self.billing == "stripe":
            key = self.stripe_secret_key.get_secret_value() if self.stripe_secret_key else ""
            if not key:
                raise ConfigError("Stripe billing requires JUGAAD_STRIPE_SECRET_KEY.")
            if not key.startswith(("sk_test_", "rk_test_")):
                raise ConfigError(
                    "Only Stripe test-mode keys (sk_test_/rk_test_) are accepted until a live "
                    "launch has been reviewed (docs/adr/0028)."
                )
            secret = self.stripe_webhook_secret
            if secret is None or not secret.get_secret_value().startswith("whsec_"):
                raise ConfigError("Stripe billing requires JUGAAD_STRIPE_WEBHOOK_SECRET (whsec_).")
            if not (self.stripe_price_pro or self.stripe_price_power):
                raise ConfigError("Stripe billing requires at least one JUGAAD_STRIPE_PRICE_*.")

    @property
    def database_url_value(self) -> str:
        return self.database_url.get_secret_value() if self.database_url is not None else ""

    @property
    def is_loopback_bind(self) -> bool:
        return self.host in ("127.0.0.1", "::1", "localhost")

    @property
    def metrics_exposed(self) -> bool:
        """/metrics is served on a loopback bind, or anywhere with a bearer token."""
        return self.metrics_enabled and (self.is_loopback_bind or self.metrics_token is not None)

    @property
    def mock_auth_enabled(self) -> bool:
        return self.auth_mode == "mock" and self.environment in ("local", "test")


def _require_https(url: str, name: str) -> None:
    parts = urlsplit(url)
    loopback = parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}
    if not ((parts.scheme == "https" and parts.hostname) or loopback):
        raise ConfigError(f"{name} must use https (or loopback for tests).")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
