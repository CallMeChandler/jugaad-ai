"""Metered access to the embedding provider.

Every call reserves budget for its estimated cost first, then settles to the
provider-reported token count and records an `embedding_tokens` usage event.
Any failure (budget, provider) returns None so callers degrade to keyword-only
retrieval instead of failing the upload or the answer.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from app.ai.retrieval import approx_token_count
from app.budget import BudgetExceeded, BudgetGuard, Pricing
from app.observability import get_logger
from app.providers.base import EmbeddingProvider, ProviderError
from app.usage import UsageService

log = get_logger("embeddings")


class EmbeddingService:
    def __init__(
        self,
        provider: EmbeddingProvider,
        budget: BudgetGuard,
        pricing: Pricing,
        usage: UsageService,
    ) -> None:
        self.provider = provider
        self.budget = budget
        self.pricing = pricing
        self.usage = usage

    @property
    def model(self) -> str:
        return self.provider.model

    async def embed(
        self, texts: list[str], *, user_id: UUID, session_id: UUID | None, purpose: str
    ) -> list[list[float]] | None:
        if not texts:
            return []
        estimate = max(1, sum(approx_token_count(t) for t in texts))
        try:
            hold = await self.budget.reserve(self.pricing.llm_estimate(self.model, estimate, 0))
        except BudgetExceeded:
            log.warning("embedding_skipped_budget", purpose=purpose, inputs=len(texts))
            return None
        tokens = estimate  # charged if the call fails after it may have been sent
        try:
            batch = await self.provider.embed(texts)
            tokens = batch.input_tokens or estimate
            return batch.vectors
        except ProviderError as exc:
            log.warning("embedding_failed", purpose=purpose, code=exc.code)
            return None
        finally:
            await self.budget.settle(
                hold, self.pricing.llm_actual_tokens(self.model, input_tokens=tokens)
            )
            await self.usage.record_embedding(
                user_id, session_id, self.provider.name, tokens, f"emb:{uuid4()}"
            )

    async def aclose(self) -> None:
        await self.provider.aclose()
