"""Application dependency container (constructed once per app in `create_app`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.budget import BudgetGuard, Pricing
from app.byok import ByokStore
from app.config import Settings
from app.practice.store import PracticeStore
from app.providers.base import LLMProvider, SttProvider
from app.providers.router import LLMRouter
from app.snapshots import SnapshotStore
from app.storage.base import Repository
from app.usage import UsageService

if TYPE_CHECKING:
    from app.ai.embedding_service import EmbeddingService
    from app.auth import OidcVerifier
    from app.billing.service import BillingService
    from app.documents import DocumentService
    from app.integrations.github import GitHubService
    from app.ratelimit import RateLimiter
    from app.runs import RunService
    from app.sessions.manager import SessionManager


@dataclass(slots=True)
class Deps:
    settings: Settings
    repo: Repository
    llm: LLMProvider
    stt: SttProvider
    usage: UsageService
    embeddings: EmbeddingService | None = None
    oidc: OidcVerifier | None = None
    budget: BudgetGuard = field(default_factory=lambda: BudgetGuard(None))
    pricing: Pricing | None = None
    snapshots: SnapshotStore = field(default_factory=SnapshotStore)
    practice: PracticeStore = field(default_factory=PracticeStore)
    router: LLMRouter = field(default_factory=LLMRouter)
    byok: ByokStore = field(init=False)
    runs: RunService = field(init=False)
    github: GitHubService = field(init=False)
    billing: BillingService = field(init=False)
    limiter: RateLimiter = field(init=False)
    manager: SessionManager = field(init=False)
    documents: DocumentService = field(init=False)
