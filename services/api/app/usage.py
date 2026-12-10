"""Server-side metering, plan quotas and budget reservations.

Budget is reserved before a provider call and settled with measured usage
afterwards (or released on failure). Plan allowances mirror docs/BUSINESS.md
hypotheses and are configuration, not final prices.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from app.contracts.api import Quota
from app.storage.base import Repository
from app.storage.models import UsageEventRecord


@dataclass(frozen=True, slots=True)
class Plan:
    name: str
    ai_seconds: int  # metered STT audio seconds per month
    llm_tokens: int  # input+output tokens per month
    runner_seconds: int  # sandboxed code-run wall seconds per month


PLANS: dict[str, Plan] = {
    "free": Plan("free", ai_seconds=30 * 60, llm_tokens=400_000, runner_seconds=10 * 60),
    "pro": Plan("pro", ai_seconds=300 * 60, llm_tokens=4_000_000, runner_seconds=120 * 60),
    "power": Plan("power", ai_seconds=900 * 60, llm_tokens=12_000_000, runner_seconds=360 * 60),
}
LLM_COUNTED = ("llm_input_tokens", "llm_output_tokens")
WARN_AT = 0.8  # quota warnings at 80 % and 100 %


def plan_for(name: str) -> Plan:
    return PLANS.get(name, PLANS["free"])


class QuotaExceeded(Exception):
    def __init__(self, metric: str) -> None:
        super().__init__(metric)
        self.metric = metric


@dataclass(slots=True)
class Reservation:
    id: UUID  # shared quota-hold id (repository), released on settle
    user_id: UUID
    tokens: int
    settled: bool = False


def period_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _warnings(pairs: list[tuple[str, float, float]]) -> list[str]:
    out: list[str] = []
    for name, used, limit in pairs:
        if limit <= 0:
            continue
        if used >= limit:
            out.append(f"{name}_exhausted")
        elif used >= limit * WARN_AT:
            out.append(f"{name}_80")
    return out


class UsageService:
    """Plan quotas. Holds live in the repository so every API process shares them
    (Postgres locks the user's row per reservation; ADR 0029)."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self._reserved_stt: dict[UUID, float] = {}

    async def _totals(self, user_id: UUID) -> dict[str, float]:
        return await self.repo.usage_totals(user_id, period_start().isoformat())

    async def quota(self, user_id: UUID, plan_name: str) -> Quota:
        plan = plan_for(plan_name)
        totals = await self._totals(user_id)
        stt = int(totals.get("stt_seconds", 0))
        tokens = int(sum(totals.get(m, 0) for m in LLM_COUNTED))
        runner = int(totals.get("runner_seconds", 0))
        return Quota(
            plan=plan.name,
            period=period_start().strftime("%Y-%m"),
            practice_seconds_limit=plan.ai_seconds,
            practice_seconds_used=stt,
            llm_tokens_used=tokens,
            remaining_seconds=max(0, plan.ai_seconds - stt),
            llm_tokens_limit=plan.llm_tokens,
            runner_seconds_used=runner,
            runner_seconds_limit=plan.runner_seconds,
            warnings=_warnings(
                [
                    ("ai_seconds", stt, plan.ai_seconds),
                    ("llm_tokens", tokens, plan.llm_tokens),
                    ("runner_seconds", runner, plan.runner_seconds),
                ]
            ),
        )

    async def _reserve(
        self, user_id: UUID, metric: str, counted: tuple[str, ...], units: int, limit: int
    ) -> Reservation:
        hold = await self.repo.quota_reserve(
            user_id, metric, counted, period_start(), float(units), float(limit)
        )
        if hold is None:
            raise QuotaExceeded(metric)
        return Reservation(hold, user_id, units)

    async def reserve_llm(self, user_id: UUID, plan_name: str, tokens: int) -> Reservation:
        return await self._reserve(
            user_id, "llm_tokens", LLM_COUNTED, tokens, plan_for(plan_name).llm_tokens
        )

    async def reserve_runner(self, user_id: UUID, plan_name: str, seconds: int) -> Reservation:
        return await self._reserve(
            user_id,
            "runner_seconds",
            ("runner_seconds",),
            seconds,
            plan_for(plan_name).runner_seconds,
        )

    async def _record(
        self,
        user_id: UUID,
        session_id: UUID | None,
        provider: str,
        metric: str,
        units: float,
        key: str,
    ) -> None:
        if units > 0:
            await self.repo.record_usage(
                UsageEventRecord(
                    user_id=user_id,
                    session_id=session_id,
                    provider=provider,
                    metric=metric,  # type: ignore[arg-type]
                    units=float(units),
                    idempotency_key=key,
                )
            )

    async def settle_llm(
        self,
        reservation: Reservation,
        session_id: UUID | None,
        provider: str,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        if reservation.settled:
            return
        reservation.settled = True
        try:
            # Record first, then drop the hold: briefly double-counted, never under-counted.
            for metric, units in (
                ("llm_input_tokens", input_tokens),
                ("llm_output_tokens", output_tokens),
            ):
                await self._record(
                    reservation.user_id,
                    session_id,
                    provider,
                    metric,
                    units,
                    f"{reservation.id}:{metric}",
                )
        finally:
            await self.repo.quota_release(reservation.id)

    async def settle_runner(
        self, reservation: Reservation, session_id: UUID | None, seconds: float
    ) -> None:
        if reservation.settled:
            return
        reservation.settled = True
        try:
            await self._record(
                reservation.user_id,
                session_id,
                "runner",
                "runner_seconds",
                round(seconds, 3),
                f"{reservation.id}:runner_seconds",
            )
        finally:
            await self.repo.quota_release(reservation.id)

    async def record_byok(
        self,
        user_id: UUID,
        session_id: UUID | None,
        provider: str,
        input_tokens: int,
        output_tokens: int,
        key: str,
    ) -> None:
        """BYOK usage is metered for transparency but not charged against plan tokens."""
        await self._record(
            user_id, session_id, provider, "byok_input_tokens", input_tokens, f"{key}:in"
        )
        await self._record(
            user_id, session_id, provider, "byok_output_tokens", output_tokens, f"{key}:out"
        )

    async def release(self, reservation: Reservation) -> None:
        await self.settle_llm(reservation, None, "none", 0, 0)

    async def check_stt_allowance(self, user_id: UUID, plan_name: str) -> bool:
        plan = plan_for(plan_name)
        totals = await self._totals(user_id)
        return totals.get("stt_seconds", 0) + self._reserved_stt.get(user_id, 0) < plan.ai_seconds

    async def record_stt(
        self, user_id: UUID, session_id: UUID, provider: str, seconds: float, key: str
    ) -> None:
        if seconds <= 0:
            return
        await self.repo.record_usage(
            UsageEventRecord(
                user_id=user_id,
                session_id=session_id,
                provider=provider,
                metric="stt_seconds",
                units=round(seconds, 3),
                idempotency_key=key,
            )
        )

    async def record_embedding(
        self, user_id: UUID, session_id: UUID | None, provider: str, tokens: int, key: str
    ) -> None:
        if tokens <= 0:
            return
        await self.repo.record_usage(
            UsageEventRecord(
                user_id=user_id,
                session_id=session_id,
                provider=provider,
                metric="embedding_tokens",
                units=float(tokens),
                idempotency_key=key,
            )
        )
