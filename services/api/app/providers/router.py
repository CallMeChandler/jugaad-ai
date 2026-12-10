"""Model routing: which LLM provider(s) may answer, in which order.

Rules (docs/PRD.md, docs/QA_SECURITY.md, ADR 0025):
- The primary provider is the operator's configured provider (`deps.llm`; mock in
  mock mode); it is passed per call so tests and BYOK can substitute it.
- A fallback is used only if the operator configured one AND the user opted in
  (`preferences.allow_provider_fallback`). Nothing is ever routed to a provider the
  user did not approve, and every switch is shown (`answer.rerouted`).
- Failover happens only before the first token, for retryable errors, at most once
  per answer (bounded), so text from two models is never spliced together.
- A per-provider circuit breaker skips a provider that keeps failing for a cooldown;
  if every candidate is open, the first is still tried (fail visibly, not silently).
- BYOK answers use only the user's own key: no fallback onto operator-paid providers.
- A process-wide semaphore caps concurrent provider streams (capacity protection).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.providers.base import LLMProvider, ProviderError

FALLBACK_PREFERENCE = "allow_provider_fallback"


@dataclass(frozen=True, slots=True)
class Route:
    provider: LLMProvider
    byok: bool = False
    reason: str | None = None  # why this route is not the primary (shown to the user)


@dataclass(slots=True)
class _Circuit:
    failures: int = 0
    open_until: float = 0.0


@dataclass(slots=True)
class CircuitBreaker:
    threshold: int
    cooldown_s: float
    clock: Callable[[], float] = time.monotonic
    _state: dict[str, _Circuit] = field(default_factory=dict)

    def is_open(self, name: str) -> bool:
        c = self._state.get(name)
        return c is not None and c.open_until > self.clock()

    def success(self, name: str) -> None:
        self._state.pop(name, None)

    def failure(self, name: str) -> None:
        c = self._state.setdefault(name, _Circuit())
        c.failures += 1
        if c.failures >= self.threshold:
            c.open_until = self.clock() + self.cooldown_s
            c.failures = 0

    def state(self, name: str) -> str:
        return "open" if self.is_open(name) else "closed"


class LLMRouter:
    def __init__(
        self,
        fallback: LLMProvider | None = None,
        *,
        circuit_failures: int = 3,
        circuit_cooldown_s: float = 60.0,
        concurrency: int = 32,
        acquire_timeout_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.fallback = fallback
        self.breaker = CircuitBreaker(circuit_failures, circuit_cooldown_s, clock)
        self._slots = asyncio.Semaphore(concurrency)
        self._acquire_timeout_s = acquire_timeout_s
        self.concurrency = concurrency
        self.in_flight = 0

    @property
    def fallback_available(self) -> bool:
        return self.fallback is not None

    def routes(
        self, primary: LLMProvider, allow_fallback: bool, byok: LLMProvider | None = None
    ) -> list[Route]:
        if byok is not None:
            return [Route(byok, byok=True)]
        candidates: list[LLMProvider] = [primary]
        if self.fallback is not None and allow_fallback:
            candidates.append(self.fallback)
        healthy = [p for p in candidates if not self.breaker.is_open(p.name)]
        if not healthy:
            return [Route(candidates[0])]
        if healthy[0] is not primary:
            return [Route(p, reason="circuit_open") for p in healthy]
        return [Route(p) for p in healthy]

    def may_fail_over(self, exc: BaseException, attempt: int, routes: list[Route]) -> bool:
        if attempt + 1 >= len(routes):
            return False
        if isinstance(exc, TimeoutError):
            return True
        return isinstance(exc, ProviderError) and exc.retryable

    def record(self, provider: LLMProvider, ok: bool) -> None:
        if ok:
            self.breaker.success(provider.name)
        else:
            self.breaker.failure(provider.name)

    async def acquire(self) -> None:
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=self._acquire_timeout_s)
        except TimeoutError:
            raise ProviderError(
                "llm_busy", "The service is at capacity. Try again shortly.", retryable=True
            ) from None
        self.in_flight += 1

    def release(self) -> None:
        self.in_flight -= 1
        self._slots.release()

    async def aclose(self) -> None:
        if self.fallback is not None:
            await self.fallback.aclose()
