"""User-triggered code runs through the isolated runner service (M9, ADR 0024).

- Disabled by default (`JUGAAD_CODE_RUNNER=disabled`). `local` talks to the
  `services/runner` daemon over a Unix socket and is refused by config outside
  local/test environments until an independent isolation review passes.
- Only code the user typed and explicitly ran is executed. Model-generated code is
  never executed automatically (CLAUDE.md non-negotiable).
- The runner itself refuses jobs until its isolation self-test passes; the API also
  checks the runner's reported isolation before submitting.
- Source code is never stored: only its SHA-256. Results expire after
  `JUGAAD_RUN_RESULT_TTL_S` (default 1 h).
- Restricted-mode sessions cannot run code (preparation-only policy covers
  practice; restricted live assessments get no assistance).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app import metrics
from app.config import Settings
from app.contracts.common import SessionMode
from app.contracts.platform import (
    RunCapabilities,
    RunCompileOut,
    RunCreate,
    RunOut,
    RunTestOut,
)
from app.errors import ApiError, not_found
from app.observability import get_logger
from app.storage.base import Repository
from app.storage.models import ExecutionJobRecord, utcnow
from app.usage import QuotaExceeded, UsageService

log = get_logger("runs")

PROTOCOL_VERSION = 1
MAX_RESPONSE_BYTES = 1024 * 1024
HEALTH_TTL_S = 30.0
MAX_ACTIVE_RUNS_PER_USER = 2
# Worst case reserved against the runner-seconds quota before a run (wall limits:
# 20 s compile + 10 tests x ~5 s); settled with the measured runner time.
RESERVE_SECONDS = 60


class RunnerUnavailable(Exception):
    pass


class RunnerClient:
    """NDJSON-over-Unix-socket client for services/runner (one request per connection)."""

    def __init__(self, socket_path: Path, timeout_s: float) -> None:
        self.socket_path = socket_path
        self.timeout_s = timeout_s

    async def call(self, request: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        timeout = timeout_s or self.timeout_s
        try:
            async with asyncio.timeout(timeout):
                reader, writer = await asyncio.open_unix_connection(
                    str(self.socket_path), limit=MAX_RESPONSE_BYTES
                )
                try:
                    writer.write(json.dumps({"v": PROTOCOL_VERSION, **request}).encode() + b"\n")
                    await writer.drain()
                    line = await reader.readline()
                finally:
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()
        except (OSError, TimeoutError, ValueError) as exc:
            raise RunnerUnavailable(type(exc).__name__) from None
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            raise RunnerUnavailable("bad_response") from None
        if not isinstance(response, dict) or response.get("v") != PROTOCOL_VERSION:
            raise RunnerUnavailable("bad_response")
        return response


class RunService:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        usage: UsageService,
        client: RunnerClient | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.usage = usage
        self.enabled = settings.code_runner == "local"
        self.client = client or (
            RunnerClient(settings.runner_socket, settings.runner_timeout_s)
            if self.enabled
            else None
        )
        self._health: dict[str, Any] | None = None
        self._health_at = 0.0
        self._tasks: set[asyncio.Task[None]] = set()

    async def health(self, force: bool = False) -> dict[str, Any] | None:
        if self.client is None:
            return None
        now = time.monotonic()
        if not force and self._health is not None and now - self._health_at < HEALTH_TTL_S:
            return self._health
        try:
            self._health = await self.client.call({"op": "health"}, timeout_s=5.0)
        except RunnerUnavailable:
            self._health = None
        self._health_at = now
        return self._health

    async def capabilities(self) -> RunCapabilities:
        if not self.enabled:
            return RunCapabilities(
                enabled=False,
                mode="disabled",
                isolation="disabled",
                languages=[],
                reason="Code execution is disabled on this server.",
            )
        h = await self.health()
        if h is None:
            return RunCapabilities(
                enabled=False,
                mode="local",
                isolation="unreachable",
                languages=[],
                reason="The code runner is not running.",
            )
        isolation = str(h.get("isolation", "pending"))
        if isolation not in ("pending", "passed", "failed", "unavailable"):
            isolation = "unavailable"
        langs = [x for x in h.get("languages", []) if x in ("python", "cpp", "java", "javascript")]
        ok = isolation == "passed"
        return RunCapabilities(
            enabled=ok and bool(langs),
            mode="local",
            isolation=isolation,
            languages=langs,
            reason=None if ok else "The sandbox isolation self-test has not passed.",
        )

    async def create(
        self, user_id: UUID, plan: str, body: RunCreate, session_mode: SessionMode | None
    ) -> ExecutionJobRecord:
        if session_mode == SessionMode.RESTRICTED:
            raise ApiError(409, "mode_restricted", "Restricted sessions cannot run code.")
        caps = await self.capabilities()
        if not caps.enabled:
            raise ApiError(
                503, "runner_unavailable", caps.reason or "Code runner unavailable.", retryable=True
            )
        if body.language not in caps.languages:
            raise ApiError(
                422, "language_unavailable", f"{body.language} is not installed on the runner."
            )
        if await self.repo.count_active_runs(user_id) >= MAX_ACTIVE_RUNS_PER_USER:
            raise ApiError(
                429, "too_many_runs", "Wait for your other runs to finish.", retryable=True
            )
        try:
            reservation = await self.usage.reserve_runner(user_id, plan, RESERVE_SECONDS)
        except QuotaExceeded:
            raise ApiError(
                402, "quota_exhausted", "Code-run time for this month is used up."
            ) from None
        now = utcnow()
        record = ExecutionJobRecord(
            id=uuid4(),
            user_id=user_id,
            session_id=body.session_id,
            language=body.language,
            status="queued",
            code_sha256=hashlib.sha256(body.code.encode()).hexdigest(),
            test_count=max(1, len(body.tests)),
            expires_at=now + timedelta(seconds=self.settings.run_result_ttl_s),
            created_at=now,
        )
        try:
            await self.repo.create_run(record)
        except Exception:
            await self.usage.settle_runner(reservation, body.session_id, 0)
            raise
        job = {
            "language": body.language,
            "code": body.code,
            "tests": [t.model_dump(exclude_none=True) for t in body.tests],
        }
        task = asyncio.create_task(self._execute(record, job, reservation), name="code-run")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return record

    async def _execute(
        self, record: ExecutionJobRecord, job: dict[str, Any], reservation: Any
    ) -> None:
        seconds = 0.0
        try:
            record.status = "running"
            await self.repo.update_run(record)
            assert self.client is not None
            try:
                response = await self.client.call({"op": "run", "job": job})
            except RunnerUnavailable as exc:
                response = {"error": "runner_unavailable", "message": str(exc)}
            if "error" in response:
                record.status = "error"
                record.result = {
                    "error_code": str(response.get("error"))[:64],
                    "message": "The code runner could not run this job."
                    if response.get("error") != "invalid_job"
                    else str(response.get("message", ""))[:300],
                }
            else:
                status = response.get("status")
                record.status = (
                    status
                    if status in ("passed", "failed", "completed", "compile_error", "error")
                    else "error"
                )
                record.runner_ms = int(response.get("runner_ms", 0))
                seconds = record.runner_ms / 1000
                record.result = {
                    "compile": response.get("compile"),
                    "tests": response.get("tests", []),
                }
            metrics.RUNS.labels(record.status).inc()
            log.info(
                "run_finished",
                run_id=str(record.id),
                language=record.language,
                status=record.status,
                runner_ms=record.runner_ms,
            )
        except Exception as exc:
            record.status = "error"
            record.result = {"error_code": "internal_error", "message": type(exc).__name__}
        finally:
            record.finished_at = utcnow()
            with contextlib.suppress(Exception):
                await self.repo.update_run(record)
            await self.usage.settle_runner(reservation, record.session_id, seconds)

    async def get(self, user_id: UUID, run_id: UUID) -> ExecutionJobRecord:
        record = await self.repo.get_run(user_id, run_id)
        if record is None or record.expires_at <= utcnow():
            raise not_found("run")
        return record

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(BaseException):
                await task


def to_out(record: ExecutionJobRecord) -> RunOut:
    result = record.result or {}
    compile_raw = result.get("compile")
    return RunOut(
        id=record.id,
        status=record.status,
        language=record.language,
        session_id=record.session_id,
        compile=RunCompileOut.model_validate(compile_raw) if compile_raw else None,
        tests=[RunTestOut.model_validate(t) for t in result.get("tests", [])],
        runner_ms=record.runner_ms,
        error_code=result.get("error_code"),
        message=result.get("message"),
        created_at=record.created_at,
        finished_at=record.finished_at,
        expires_at=record.expires_at,
    )
