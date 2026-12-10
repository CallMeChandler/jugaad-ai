"""Operator-level daily spend guard for real providers.

Every paid call is costed from operator-supplied prices (`JUGAAD_OPENAI_PRICES`,
`JUGAAD_DEEPGRAM_USD_PER_MINUTE`); nothing is guessed. LLM calls reserve their
worst-case cost up front and settle to the actual reported usage; STT is charged
as audio is metered. In mock mode the guard is disabled and all costs are zero.

The ledger lives in a `BudgetStore`: process memory in memory-storage mode, or the
shared `budget_days`/`budget_holds` tables with Postgres storage (atomic across API
processes). Days roll over at 00:00 UTC; spend is booked to the day it was reserved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.config import ModelPrice, Settings
from app.observability import StructuredLogger
from app.providers.base import UsageReport

log = StructuredLogger("app.budget")
MTOK = Decimal(1_000_000)
ZERO = Decimal(0)


class BudgetExceeded(Exception):
    pass


@dataclass(frozen=True, slots=True)
class BudgetHold:
    id: UUID
    usd: Decimal
    day: date


def _today() -> date:
    return datetime.now(UTC).date()


class BudgetStore(Protocol):
    """Per-UTC-day ledger: settled spend plus outstanding holds."""

    async def committed(self, day: date) -> Decimal: ...
    async def reserve(self, day: date, usd: Decimal, limit: Decimal) -> UUID | None: ...
    async def settle(self, hold_id: UUID, day: date, actual: Decimal) -> None: ...
    async def charge(self, day: date, usd: Decimal) -> None: ...
    async def sweep_stale(self, older_than: datetime) -> int: ...


class MemoryBudgetStore:
    """Single-process ledger (memory storage mode)."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._spent: dict[date, Decimal] = {}
        self._holds: dict[UUID, tuple[date, Decimal, datetime]] = {}

    def _committed(self, day: date) -> Decimal:
        held = sum((usd for d, usd, _ in self._holds.values() if d == day), ZERO)
        return self._spent.get(day, ZERO) + held

    async def committed(self, day: date) -> Decimal:
        return self._committed(day)

    async def reserve(self, day: date, usd: Decimal, limit: Decimal) -> UUID | None:
        async with self._lock:
            if self._committed(day) + usd > limit:
                return None
            hold_id = uuid4()
            self._holds[hold_id] = (day, usd, datetime.now(UTC))
            # Old days are never consulted again; keep the ledger bounded.
            for old in [d for d in self._spent if d < day]:
                del self._spent[old]
            return hold_id

    async def settle(self, hold_id: UUID, day: date, actual: Decimal) -> None:
        async with self._lock:
            if self._holds.pop(hold_id, None) is not None:
                self._spent[day] = self._spent.get(day, ZERO) + actual

    async def charge(self, day: date, usd: Decimal) -> None:
        async with self._lock:
            self._spent[day] = self._spent.get(day, ZERO) + usd

    async def sweep_stale(self, older_than: datetime) -> int:
        async with self._lock:
            stale = [h for h, (_, _, at) in self._holds.items() if at < older_than]
            for h in stale:
                day, usd, _ = self._holds.pop(h)
                self._spent[day] = self._spent.get(day, ZERO) + usd
            return len(stale)


class BudgetGuard:
    """Operator daily USD limit over a `BudgetStore` (disabled when limit is None)."""

    def __init__(
        self,
        limit_usd: Decimal | None,
        clock: Callable[[], date] = _today,
        store: BudgetStore | None = None,
    ) -> None:
        self.limit = limit_usd
        self._clock = clock
        self.store: BudgetStore = store or MemoryBudgetStore()

    @property
    def enabled(self) -> bool:
        return self.limit is not None

    async def remaining(self) -> Decimal | None:
        if self.limit is None:
            return None
        return self.limit - await self.store.committed(self._clock())

    async def exhausted(self) -> bool:
        rem = await self.remaining()
        return rem is not None and rem <= 0

    async def reserve(self, usd: Decimal) -> BudgetHold:
        day = self._clock()
        if self.limit is None:
            return BudgetHold(uuid4(), usd, day)
        hold_id = await self.store.reserve(day, usd, self.limit)
        if hold_id is None:
            log.warning("budget_reservation_refused", needed_usd=str(usd))
            raise BudgetExceeded
        return BudgetHold(hold_id, usd, day)

    async def settle(self, hold: BudgetHold, actual_usd: Decimal) -> None:
        """Record actual spend against the day the call was reserved on."""
        if self.limit is None:
            return
        await self.store.settle(hold.id, hold.day, actual_usd)

    async def charge(self, usd: Decimal) -> None:
        """Record spend that cannot be reserved in advance (streamed audio)."""
        if self.limit is None:
            return
        await self.store.charge(self._clock(), usd)


class Pricing:
    def __init__(self, settings: Settings) -> None:
        self.real = settings.provider_mode == "real"
        # Keyed by (provider, model): the same model id at two providers can differ in price.
        self._llm: dict[tuple[str, str], ModelPrice] = {
            ("openai", m): p for m, p in settings.openai_prices.items()
        } | {("anthropic", m): p for m, p in settings.anthropic_prices.items()}
        self._stt_per_min = settings.deepgram_usd_per_minute or ZERO

    def _price(self, model: str, provider: str) -> ModelPrice | None:
        if not self.real:
            return None
        price = self._llm.get((provider, model))
        if price is None:
            # Config validation guarantees prices for configured models; refuse otherwise.
            raise BudgetExceeded
        return price

    def llm_estimate(
        self, model: str, input_tokens: int, max_output_tokens: int, provider: str = "openai"
    ) -> Decimal:
        price = self._price(model, provider)
        if price is None:
            return ZERO
        return (
            Decimal(input_tokens) * price.input_per_mtok
            + Decimal(max_output_tokens) * price.output_per_mtok
        ) / MTOK

    def llm_actual(self, model: str, usage: UsageReport, provider: str = "openai") -> Decimal:
        price = self._price(model, provider)
        if price is None:
            return ZERO
        cached = min(usage.cached_input_tokens, usage.input_tokens)
        cached_rate = (
            price.cached_input_per_mtok
            if price.cached_input_per_mtok is not None
            else price.input_per_mtok
        )
        return (
            Decimal(usage.input_tokens - cached) * price.input_per_mtok
            + Decimal(cached) * cached_rate
            + Decimal(usage.output_tokens) * price.output_per_mtok
        ) / MTOK

    def llm_actual_tokens(self, model: str, input_tokens: int, output_tokens: int = 0) -> Decimal:
        return self.llm_actual(model, UsageReport(input_tokens, output_tokens, estimated=False))

    def stt(self, seconds: float) -> Decimal:
        if not self.real:
            return ZERO
        return Decimal(str(seconds)) / Decimal(60) * self._stt_per_min


def build_budget(settings: Settings, store: BudgetStore | None = None) -> BudgetGuard:
    limit = settings.budget_usd_per_day if settings.provider_mode == "real" else None
    return BudgetGuard(limit, store=store)
