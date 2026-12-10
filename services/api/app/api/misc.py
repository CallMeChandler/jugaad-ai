"""Health, account and usage routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response

from app import __version__
from app.account import AccountService
from app.auth import CurrentPrincipal
from app.contracts.api import (
    AccountDeleted,
    AccountDeleteRequest,
    Features,
    Health,
    Me,
    Preferences,
    UsageOut,
)
from app.contracts.common import ProviderMode
from app.deps import Deps

router = APIRouter()


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


@router.get("/health/live", tags=["health"])
async def live(request: Request) -> Health:
    return Health(
        status="ok",
        provider_mode=ProviderMode(_deps(request).settings.provider_mode),
        version=__version__,
    )


@router.get("/health/ready", tags=["health"])
async def ready(request: Request) -> Health:
    deps = _deps(request)
    storage_ok = await deps.repo.ready()
    checks = {
        "storage": "ok" if storage_ok else "unavailable",
        "llm": "ok",
        "stt": "ok",
        "embeddings": "ok" if deps.embeddings is not None else "disabled",
        "llm_fallback": (
            "disabled"
            if deps.router.fallback is None
            else "degraded"
            if deps.router.breaker.is_open(deps.router.fallback.name)
            else "ok"
        ),
        "code_runner": await _runner_check(deps),
        "github": "disabled" if deps.settings.github == "disabled" else "ok",
        "billing": "disabled" if deps.settings.billing == "disabled" else "ok",
    }
    if deps.router.breaker.is_open(deps.llm.name):
        checks["llm"] = "degraded"
    status = "ok" if storage_ok else "unavailable"
    return Health(
        status=status,
        checks=checks,
        provider_mode=ProviderMode(deps.settings.provider_mode),
        version=__version__,
    )


@router.get("/v1/me", tags=["account"])
async def me(principal: CurrentPrincipal, request: Request) -> Me:
    deps = _deps(request)
    user = principal.user
    if (
        principal.auth == "mock"
        and user.external_subject == "mock|demo"
        and deps.settings.provider_mode == "mock"
    ):
        await deps.documents.seed_demo(user.id)
    return Me(
        id=user.id,
        display_name=user.display_name,
        auth=principal.auth,
        provider_mode=ProviderMode(deps.settings.provider_mode),
        quota=await deps.usage.quota(user.id, user.plan),
        plan=user.plan,
        preferences=Preferences.model_validate(
            {k: v for k, v in user.preferences.items() if k in Preferences.model_fields}
        ),
        features=features(deps),
    )


def features(deps: Deps) -> Features:
    s = deps.settings
    return Features(
        code_runner=s.code_runner,
        github=s.github,
        billing=s.billing,
        provider_fallback=deps.router.fallback.name if deps.router.fallback else None,
        byok=deps.byok.providers,
    )


async def _runner_check(deps: Deps) -> str:
    if not deps.runs.enabled:
        return "disabled"
    caps = await deps.runs.capabilities()
    return "ok" if caps.enabled else "unavailable"


@router.get("/v1/usage", tags=["account"])
async def usage(principal: CurrentPrincipal, request: Request) -> UsageOut:
    deps = _deps(request)
    return UsageOut(
        quota=await deps.usage.quota(principal.user.id, principal.user.plan),
        provider_mode=ProviderMode(deps.settings.provider_mode),
    )


@router.get("/v1/me/export", tags=["account"])
async def export_account(principal: CurrentPrincipal, request: Request) -> Response:
    """Everything held about the caller, as one JSON download (no secrets)."""
    deps = _deps(request)
    deps.limiter.check("account_export", principal.user.id, 5, 3600)
    body = await AccountService(deps).export(principal.user)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    return Response(
        json.dumps(body, ensure_ascii=False, indent=2, default=str),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="jugaad-export-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.delete("/v1/me", tags=["account"])
async def delete_account(
    body: AccountDeleteRequest, principal: CurrentPrincipal, request: Request
) -> AccountDeleted:
    """Permanently delete the caller's account and content. Requires `{"confirm": "DELETE"}`."""
    return await AccountService(_deps(request)).delete(principal.user)
