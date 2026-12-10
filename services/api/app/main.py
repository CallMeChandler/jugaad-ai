"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app import __version__, maintenance, metrics
from app.ai.embedding_service import EmbeddingService
from app.api import documents, misc, platform, practice, realtime, sessions
from app.billing.service import BillingService
from app.budget import Pricing, build_budget
from app.byok import ByokStore
from app.config import Settings, get_settings
from app.deps import Deps
from app.documents import DocumentService
from app.errors import install_error_handlers
from app.integrations.github import GitHubService
from app.observability import configure_logging, get_logger, request_id_var
from app.practice.store import PracticeStore
from app.providers.factory import build_fallback_llm, build_providers
from app.providers.router import LLMRouter
from app.ratelimit import RateLimiter
from app.runs import RunService
from app.sessions.manager import SessionManager
from app.sessions.runtime import RuntimeOptions
from app.snapshots import SnapshotStore
from app.storage.factory import build_storage
from app.usage import UsageService

log = get_logger("app")


def build_deps(settings: Settings, runtime_options: RuntimeOptions | None = None) -> Deps:
    repo, objects, budget_store = build_storage(settings)
    llm, stt, embedding_provider = build_providers(settings)
    oidc = None
    if settings.auth_mode == "oidc":
        from app.auth import OidcVerifier

        oidc = OidcVerifier(settings)
    usage = UsageService(repo)
    budget = build_budget(settings, budget_store)
    pricing = Pricing(settings)
    embeddings = (
        EmbeddingService(embedding_provider, budget, pricing, usage)
        if embedding_provider is not None
        else None
    )
    deps = Deps(
        settings=settings,
        repo=repo,
        llm=llm,
        stt=stt,
        usage=usage,
        embeddings=embeddings,
        oidc=oidc,
        budget=budget,
        pricing=pricing,
        snapshots=SnapshotStore(
            ttl=timedelta(seconds=settings.snapshot_ttl_s),
            per_session=settings.snapshot_max_per_session,
        ),
        practice=PracticeStore(ttl=timedelta(seconds=settings.practice_ttl_s)),
        router=LLMRouter(
            build_fallback_llm(settings),
            circuit_failures=settings.llm_circuit_failures,
            circuit_cooldown_s=settings.llm_circuit_cooldown_s,
            concurrency=settings.provider_concurrency,
        ),
    )
    deps.byok = ByokStore(settings)
    deps.limiter = RateLimiter()
    deps.runs = RunService(settings, repo, usage)
    deps.github = GitHubService(settings, repo)
    deps.billing = BillingService(settings, repo, usage)
    deps.manager = SessionManager(deps, runtime_options)
    deps.documents = DocumentService(repo, objects, embeddings, settings.max_upload_bytes)
    return deps


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging()
    deps = deps or build_deps(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        deps.manager.start()
        housekeeping = asyncio.create_task(
            maintenance.run_forever(deps, settings.maintenance_interval_s), name="maintenance"
        )
        log.info(
            "startup",
            environment=settings.environment,
            provider_mode=settings.provider_mode,
            storage=settings.storage,
            auth_mode=settings.auth_mode,
        )
        try:
            yield
        finally:
            housekeeping.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await housekeeping
            await deps.manager.shutdown()
            await deps.runs.aclose()
            await deps.byok.aclose()
            await deps.github.aclose()
            await deps.billing.aclose()
            await deps.router.aclose()
            await deps.llm.aclose()
            if deps.embeddings is not None:
                await deps.embeddings.aclose()
            await deps.repo.aclose()

    app = FastAPI(
        title="Jugaad AI API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.environment in ("local", "test") else None,
        redoc_url=None,
    )
    app.state.deps = deps
    install_error_handlers(app)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            request_id_var.reset(token)
            route = _route_template(request)
            metrics.HTTP_REQUESTS.labels(request.method, route, metrics.status_class(status)).inc()
            metrics.HTTP_LATENCY.labels(request.method, route).observe(
                time.perf_counter() - started
            )
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-Request-ID", "Content-Disposition"],
        max_age=600,
    )
    app.include_router(misc.router)
    app.include_router(sessions.router)
    app.include_router(documents.router)
    app.include_router(practice.router)
    app.include_router(realtime.router)
    app.include_router(platform.router)

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint(request: Request) -> Response:
        if not metrics.authorized(
            settings,
            request.client.host if request.client else None,
            request.headers.get("authorization"),
        ):
            # Same answer as an unknown route: no oracle for whether metrics exist.
            return Response(status_code=404)
        metrics.ACTIVE_RUNTIMES.set(
            sum(1 for r in deps.manager.runtimes.values() if not r.disposed)
        )
        metrics.LLM_IN_FLIGHT.set(deps.router.in_flight)
        body, content_type = metrics.render()
        return Response(body, media_type=content_type)

    return app


def _route_template(request: Request) -> str:
    """Matched route path template (e.g. /v1/sessions/{session_id}); never raw paths."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


def app_factory() -> FastAPI:
    """Entry point for `uvicorn app.main:app_factory --factory`."""
    return create_app()
