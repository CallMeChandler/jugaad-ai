"""Per-session realtime runtime.

Owns: state machine, event log, transcript assembly, question detection, answer
tasks (one active answer per question; revisions supersede), STT streams,
simulated interviewer script, audio gap detection and usage metering.

Unsaved content lives only in this object's bounded memory and is dropped when
the runtime is disposed (session end + recovery TTL).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from app import metrics
from app.ai.answer_format import (
    cited_evidence,
    invalid_citations,
    missing_evidence_notes,
    split_sections,
)
from app.ai.context import QUERY_EXPANSION, AnswerContext, build_messages, resolve_style
from app.ai.echo import is_echo
from app.ai.question_detector import QuestionDetector, classify_kind
from app.ai.retrieval import approx_token_count, background_evidence, retrieve
from app.budget import BudgetExceeded, BudgetHold
from app.contracts.audio_frame import AudioFrame
from app.contracts.common import (
    AnswerStyle,
    AudioSource,
    ProviderMode,
    QuestionKind,
    SessionStatus,
)
from app.contracts.events import (
    AnswerCancelled,
    AnswerCompleted,
    AnswerDelta,
    AnswerFailed,
    AnswerRerouted,
    AnswerStarted,
    AudioGap,
    ErrorEvent,
    ProviderHealth,
    QuestionAsk,
    QuestionDetected,
    SessionSnapshot,
    SessionState,
    TranscriptEdit,
    TranscriptSegment,
    UsageUpdated,
)
from app.deps import Deps
from app.errors import ApiError
from app.fixtures import dialogue
from app.integrations.github import evidence_url
from app.observability import get_logger
from app.providers.base import (
    LLMEvent,
    LLMProvider,
    ProviderError,
    SttGap,
    SttStream,
    TextDelta,
    UsageReport,
)
from app.providers.router import FALLBACK_PREFERENCE, Route
from app.sessions import policy
from app.sessions.eventlog import EventLog
from app.snapshots import SanitizedImage
from app.storage.models import SessionRecord, UserRecord, utcnow
from app.usage import QuotaExceeded, Reservation

log = get_logger("runtime")

MAX_SEGMENTS = 2000
MAX_QUESTIONS = 500
MAX_ANSWERS = 200
RECENT_TURNS = 8
CancelReason = str


@dataclass(slots=True)
class _ActiveAnswer:
    answer_id: UUID
    question_id: UUID
    revision: int
    task: asyncio.Task[None]
    cancel_reason: str | None = None


@dataclass(slots=True)
class _SourceState:
    stream: SttStream | None = None
    reader: asyncio.Task[None] | None = None
    offset_ms: int = 0  # session-clock offset of this stream's t=0
    last_seq: int | None = None
    last_end_us: int | None = None
    metered_ms: float = 0.0
    flushed_ms: float = 0.0
    partial_id: UUID | None = None
    stream_epoch: int = 0


@dataclass(slots=True)
class _Simulation:
    index: int = 0
    task: asyncio.Task[None] | None = None


@dataclass(slots=True)
class RuntimeOptions:
    sim_line_gap_ms: int = 2200
    sim_word_ms: int = 70
    question_debounce_ms: int = 0
    first_token_timeout_s: float = 30.0
    stream_idle_timeout_s: float = 30.0
    stt_flush_every_s: float = 10.0
    extra: dict[str, int] = field(default_factory=dict)


class _AttemptFailed(Exception):
    """A provider attempt failed; `after_first_token` forbids failover (no splicing)."""

    def __init__(self, cause: ProviderError | TimeoutError, *, after_first_token: bool) -> None:
        super().__init__(type(cause).__name__)
        self.cause = cause
        self.after_first_token = after_first_token


class SessionRuntime:
    def __init__(
        self,
        record: SessionRecord,
        user: UserRecord,
        deps: Deps,
        options: RuntimeOptions | None = None,
    ) -> None:
        self.record = record
        self.user = user
        self.deps = deps
        self.options = options or RuntimeOptions(
            first_token_timeout_s=deps.settings.provider_timeout_s,
            stream_idle_timeout_s=deps.settings.provider_timeout_s,
        )
        self.log = EventLog(record.id, deps.settings.replay_window)
        self.detector = QuestionDetector()
        self.segments: OrderedDict[UUID, TranscriptSegment] = OrderedDict()
        self.questions: OrderedDict[UUID, QuestionDetected] = OrderedDict()
        self.answers: OrderedDict[UUID, AnswerCompleted] = OrderedDict()
        self._active: dict[UUID, _ActiveAnswer] = {}
        self._sources: dict[AudioSource, _SourceState] = {}
        self._sim = _Simulation()
        self._lock = asyncio.Lock()
        self._t0 = time.monotonic()
        self.connected = 0
        self.last_seen = time.monotonic()
        self.disposed = False
        self._stt_health: str = "ok"
        self._llm_health: str = "ok"
        self._usage = {"stt_ms": 0.0, "in": 0, "out": 0}
        # Set when the operator's daily budget runs out: paid capture stops, frames drop.
        self._budget_blocked = False
        self._background: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ helpers

    @property
    def provider_mode(self) -> ProviderMode:
        return ProviderMode(self.deps.settings.provider_mode)

    @property
    def status(self) -> SessionStatus:
        return self.record.status

    def clock_ms(self) -> int:
        return int((time.monotonic() - self._t0) * 1000)

    def _spawn(self, coro: object, name: str) -> asyncio.Task[None]:
        task: asyncio.Task[None] = asyncio.create_task(coro, name=name)  # type: ignore[arg-type]
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    def state_payload(self, reason: str | None = None) -> SessionState:
        capture = self.status == SessionStatus.RUNNING and any(
            s in policy.CAPTURE_SOURCES for s in self._sources
        )
        return SessionState(
            status=self.status,
            mode=self.record.mode,
            active_sources=sorted(self._sources, key=lambda s: s.value),
            capture_active=capture,
            provider_health=ProviderHealth(stt=self._stt_health, llm=self._llm_health),
            provider_mode=self.provider_mode,
            persistence=self.record.save_content,
            auto_suggest=self.record.auto_suggest,
            started_at=self.record.started_at,
            reason=reason,
        )

    def emit_state(self, reason: str | None = None) -> None:
        self.log.emit("session.state", self.state_payload(reason))

    def snapshot(self) -> SessionSnapshot:
        return SessionSnapshot(
            segments=list(self.segments.values())[-300:],
            questions=list(self.questions.values())[-100:],
            answers=list(self.answers.values())[-50:],
        )

    def error(self, code: str, message: str, retryable: bool = False) -> None:
        self.log.emit("error", ErrorEvent(code=code, message=message, retryable=retryable))

    async def _persist_record(self) -> None:
        await self.deps.repo.update_session(self.record)

    async def _retain(self, kind: str, item: dict[str, object]) -> None:
        if self.record.save_content:
            await self.deps.repo.append_content(self.user.id, self.record.id, kind, item)

    # ------------------------------------------------------------------ lifecycle

    async def start(self, sources: list[AudioSource]) -> None:
        async with self._lock:
            policy.check_start(self.record, sources, self.provider_mode)
            if any(s in policy.CAPTURE_SOURCES for s in sources) and not (
                await self.deps.usage.check_stt_allowance(self.user.id, self.user.plan)
            ):
                raise ApiError(402, "quota_exhausted", "Monthly AI minutes are used up.")
            await self._check_paid_capture_budget(sources)
            self.record.status = SessionStatus.RUNNING
            self.record.started_at = self.record.started_at or utcnow()
            for s in sources:
                await self._open_source(s)
            await self._persist_record()
            self.emit_state("started")
            log.info("session_started", session_id=str(self.record.id), source_count=len(sources))

    async def pause(self) -> None:
        async with self._lock:
            if self.status != SessionStatus.RUNNING:
                raise ApiError(409, "invalid_state", "Only a running session can be paused.")
            self.record.status = SessionStatus.PAUSED
            await self._suspend_sources()
            self._cancel_all_answers("session_paused")
            await self._persist_record()
            self.emit_state("paused")

    async def resume(self) -> None:
        async with self._lock:
            if self.status not in (SessionStatus.PAUSED, SessionStatus.RECONNECTING):
                raise ApiError(409, "invalid_state", "Only a paused session can be resumed.")
            await self._check_paid_capture_budget(list(self._sources))
            self.record.status = SessionStatus.RUNNING
            for s in list(self._sources):
                await self._open_source(s)
            await self._persist_record()
            self.emit_state("resumed")

    async def _check_paid_capture_budget(self, sources: list[AudioSource]) -> None:
        """Refuse to (re)start paid transcription once the operator budget is spent.

        Refusing here, before the session is RUNNING, keeps the client's microphone
        closed instead of capturing audio the server would only discard.
        """
        paid = self.deps.stt.mode == ProviderMode.REAL and any(
            s in policy.CAPTURE_SOURCES for s in sources
        )
        if paid and await self.deps.budget.exhausted():
            raise ApiError(
                402,
                "budget_exhausted",
                "Today's AI budget set by the operator is used up, so transcription can't run.",
            )
        self._budget_blocked = False

    async def stop(self, reason: str = "stopped") -> None:
        async with self._lock:
            if self.status in (SessionStatus.ENDED, SessionStatus.FAILED):
                return
            self._cancel_all_answers("session_stopped")
            await self._suspend_sources()
            self._sources.clear()
            self.record.status = SessionStatus.ENDED
            self.record.ended_at = utcnow()
            self.deps.snapshots.drop_session(self.record.id)
            await self.deps.byok.clear(self.record.id)
            await self._persist_record()
            self.emit_state(reason)
            self._emit_usage()
            log.info("session_ended", session_id=str(self.record.id), reason=reason)

    async def dispose(self) -> None:
        """Release everything; unsaved content is dropped with this object."""
        if self.disposed:
            return
        self.disposed = True
        await self.stop("disposed")
        for task in list(self._background):
            task.cancel()
        for task in list(self._background):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.segments.clear()
        self.questions.clear()
        self.answers.clear()
        self.log.close()
        await self.deps.byok.clear(self.record.id)

    def on_disconnect(self) -> None:
        self.connected = max(0, self.connected - 1)
        # The reconnect grace period runs from the moment the last client left.
        self.last_seen = time.monotonic()
        if self.connected == 0 and self.status == SessionStatus.RUNNING:
            self.record.status = SessionStatus.RECONNECTING
            self.emit_state("client_disconnected")

    def on_connect(self) -> None:
        self.connected += 1
        self.last_seen = time.monotonic()
        if self.status == SessionStatus.RECONNECTING:
            self.record.status = SessionStatus.RUNNING
            self.emit_state("client_reconnected")

    # ------------------------------------------------------------------ sources

    async def _open_source(self, source: AudioSource) -> None:
        state = self._sources.setdefault(source, _SourceState())
        state.offset_ms = self.clock_ms()
        state.last_seq = None
        state.last_end_us = None
        state.stream_epoch += 1
        if source == AudioSource.SIMULATED:
            if self._sim.task is None or self._sim.task.done():
                self._sim.task = self._spawn(self._run_simulation(), "simulated-interviewer")
            return
        if self.deps.stt.mode == ProviderMode.REAL and await self.deps.budget.exhausted():
            self._budget_blocked = True
            self.error(
                "budget_exhausted",
                "Today's AI budget is used up, so audio is not being transcribed. "
                "Typed questions still need budget for answers.",
                False,
            )
            return
        try:
            stream = await self.deps.stt.open(source, self.record.language)
        except ProviderError as exc:
            self._stt_health = "unavailable"
            self.error(exc.code, f"Speech-to-text unavailable: {exc.message}", exc.retryable)
            return
        state.stream = stream
        state.reader = self._spawn(
            self._read_stt(source, stream, state.stream_epoch), f"stt-{source.value}"
        )
        self._stt_health = "ok"

    async def _suspend_sources(self) -> None:
        if self._sim.task is not None:
            self._sim.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sim.task
            self._sim.task = None
        for source, state in self._sources.items():
            if state.stream is not None:
                await state.stream.close()
                state.stream = None
            if state.reader is not None:
                with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(state.reader, timeout=2)
                state.reader = None
            await self._flush_stt_usage(source, state)

    async def _flush_stt_usage(self, source: AudioSource, state: _SourceState) -> None:
        pending = state.metered_ms - state.flushed_ms
        if pending <= 0:
            return
        key = f"{self.record.id}:{source.value}:{int(state.metered_ms)}"
        state.flushed_ms = state.metered_ms
        await self.deps.usage.record_stt(
            self.user.id, self.record.id, self.deps.stt.name, pending / 1000, key
        )
        if self.deps.pricing is not None and self.deps.stt.mode == ProviderMode.REAL:
            await self.deps.budget.charge(self.deps.pricing.stt(pending / 1000))
            if await self.deps.budget.exhausted() and not self._budget_blocked:
                self._budget_blocked = True
                self._spawn(self._stop_paid_capture(), "budget-stop-capture")

    async def _stop_paid_capture(self) -> None:
        """Budget ran out mid-session: pause, which closes paid STT and tells the client
        to release the microphone (it only captures while the session is running)."""
        async with self._lock:
            if self.status != SessionStatus.RUNNING:
                return
            self.record.status = SessionStatus.PAUSED
            await self._suspend_sources()
            await self._persist_record()
            self.error(
                "budget_exhausted",
                "Today's AI budget is used up, so the session was paused and the microphone "
                "released. Nothing more is transcribed.",
                False,
            )
            self.emit_state("budget_exhausted")

    async def ingest_audio(self, frame: AudioFrame) -> None:
        if self.status != SessionStatus.RUNNING or self._budget_blocked:
            return  # paused/stopped/over budget: frames are discarded, never buffered
        state = self._sources.get(frame.source)
        if state is None or state.stream is None:
            raise ApiError(403, "source_not_active", "Audio source is not active or not consented.")
        if state.last_seq is not None:
            expected = (state.last_seq + 1) & 0xFFFFFFFF
            if (
                frame.sequence == state.last_seq
                or ((frame.sequence - state.last_seq) & 0xFFFFFFFF) > 0x7FFFFFFF
            ):
                return  # duplicate or reordered-old frame: drop (dedup)
            if frame.sequence != expected or frame.discontinuity:
                start_ms = state.offset_ms + (state.last_end_us or 0) // 1000
                end_ms = state.offset_ms + frame.timestamp_us // 1000
                self.log.emit(
                    "audio.gap",
                    AudioGap(
                        source=frame.source,
                        start_ms=max(0, start_ms),
                        end_ms=max(start_ms, end_ms),
                        reason="client_discontinuity" if frame.discontinuity else "sequence_gap",
                    ),
                )
        state.last_seq = frame.sequence
        state.last_end_us = frame.timestamp_us + int(frame.duration_ms * 1000)
        state.metered_ms += frame.duration_ms
        self._usage["stt_ms"] += frame.duration_ms
        await state.stream.send(frame)
        if state.metered_ms - state.flushed_ms >= self.options.stt_flush_every_s * 1000:
            await self._flush_stt_usage(frame.source, state)
            self._emit_usage()

    async def _read_stt(self, source: AudioSource, stream: SttStream, epoch: int) -> None:
        state = self._sources[source]
        try:
            async for result in stream.results():
                if state.stream_epoch != epoch:
                    return
                if isinstance(result, SttGap):
                    self.log.emit(
                        "audio.gap",
                        AudioGap(
                            source=source,
                            start_ms=state.offset_ms + result.start_ms,
                            end_ms=state.offset_ms + max(result.end_ms, result.start_ms),
                            reason=result.reason,
                        ),
                    )
                    continue
                seg_id = state.partial_id or uuid4()
                state.partial_id = None if result.is_final else seg_id
                segment = TranscriptSegment(
                    segment_id=seg_id,
                    source=source,
                    speaker_label="candidate" if source == AudioSource.MIC else "unknown",
                    start_ms=state.offset_ms + result.start_ms,
                    end_ms=state.offset_ms + max(result.end_ms, result.start_ms),
                    revision=1,
                    text=result.text,
                )
                if result.is_final:
                    await self._on_final(segment)
                else:
                    self.log.emit("transcript.partial", segment)
        except ProviderError as exc:
            self._stt_health = "degraded"
            self.error(exc.code, f"Speech-to-text interrupted: {exc.message}", exc.retryable)
            self.emit_state("stt_degraded")

    async def _run_simulation(self) -> None:
        """Scripted synthetic interviewer (mock mode only). Clearly labelled `simulated`."""
        lines = dialogue()
        words_delay = self.options.sim_word_ms / 1000
        while self._sim.index < len(lines):
            line = lines[self._sim.index]
            seg_id = uuid4()
            start = self.clock_ms()
            words = line.text.split()
            for i in range(3, len(words), 3):
                await asyncio.sleep(words_delay * 3)
                self.log.emit(
                    "transcript.partial",
                    TranscriptSegment(
                        segment_id=seg_id,
                        source=AudioSource.SIMULATED,
                        speaker_label=line.speaker,
                        start_ms=start,
                        end_ms=self.clock_ms(),
                        revision=1,
                        text=" ".join(words[:i]),
                    ),
                )
            await asyncio.sleep(0)
            self._sim.index += 1
            await self._on_final(
                TranscriptSegment(
                    segment_id=seg_id,
                    source=AudioSource.SIMULATED,
                    speaker_label=line.speaker,
                    start_ms=start,
                    end_ms=max(start, self.clock_ms()),
                    revision=1,
                    text=line.text,
                )
            )
            await asyncio.sleep(self.options.sim_line_gap_ms / 1000)

    # ------------------------------------------------------------------ transcript

    def _store_segment(self, segment: TranscriptSegment) -> None:
        self.segments[segment.segment_id] = segment
        self.segments.move_to_end(segment.segment_id)
        while len(self.segments) > MAX_SEGMENTS:
            self.segments.popitem(last=False)

    def _recent_finals(self, source: AudioSource, limit: int = 24) -> list[TranscriptSegment]:
        out: list[TranscriptSegment] = []
        for seg in reversed(self.segments.values()):
            if seg.source == source:
                out.append(seg)
                if len(out) >= limit:
                    break
        return out

    async def _mark_mic_echoes(self, system: TranscriptSegment) -> None:
        """A system segment finalised after its mic echo: flag the earlier mic segment."""
        for mic in self._recent_finals(AudioSource.MIC):
            if mic.echo_of is not None or mic.edited or not is_echo(mic, system):
                continue
            updated = mic.model_copy(
                update={"echo_of": system.segment_id, "revision": mic.revision + 1}
            )
            self.segments[mic.segment_id] = updated
            self.log.emit("transcript.final", updated)
            await self._retain("segment", updated.model_dump(mode="json"))

    async def _on_final(self, segment: TranscriptSegment) -> None:
        if segment.source == AudioSource.MIC:
            for system in self._recent_finals(AudioSource.SYSTEM):
                if is_echo(segment, system):
                    segment = segment.model_copy(update={"echo_of": system.segment_id})
                    break
        self._store_segment(segment)
        self.log.emit("transcript.final", segment)
        await self._retain("segment", segment.model_dump(mode="json"))
        if segment.source == AudioSource.SYSTEM:
            await self._mark_mic_echoes(segment)
        if segment.speaker_label == "candidate":
            return  # never treat the candidate's own speech as an interviewer question
        detection = self.detector.detect(segment.text, segment.end_ms)
        if not detection.is_question:
            return
        question = QuestionDetected(
            question_id=uuid4(),
            revision=1,
            text=segment.text,
            confidence=round(detection.confidence, 2),
            kind=detection.kind,
            origin="detected",
            segment_ids=[segment.segment_id],
            is_follow_up=detection.is_follow_up,
        )
        await self._register_question(question)
        if self.record.auto_suggest and self.status == SessionStatus.RUNNING:
            self._start_answer(question, None)

    async def edit_transcript(self, edit: TranscriptEdit) -> None:
        current = self.segments.get(edit.segment_id)
        if current is None:
            raise ApiError(404, "not_found", "Transcript segment not found.")
        if current.revision != edit.expected_revision:
            raise ApiError(409, "revision_conflict", "Segment changed; reload and retry the edit.")
        updated = current.model_copy(
            update={"text": edit.text, "revision": current.revision + 1, "edited": True}
        )
        self.segments[edit.segment_id] = updated
        self.log.emit("transcript.final", updated)
        await self._retain("segment", updated.model_dump(mode="json"))

    # ------------------------------------------------------------------ questions & answers

    async def _register_question(self, question: QuestionDetected) -> None:
        self.questions[question.question_id] = question
        while len(self.questions) > MAX_QUESTIONS:
            self.questions.popitem(last=False)
        self.record.question_count = len(self.questions)
        self.log.emit("question.detected", question)
        await self._retain("question", question.model_dump(mode="json"))

    async def ask(self, payload: QuestionAsk) -> QuestionDetected:
        policy.check_ask(self.record)
        text = payload.text.strip()
        if not text:
            raise ApiError(422, "validation_error", "Question text is empty.")
        if payload.snapshot_id is not None:
            policy.check_snapshot(self.record)
            self._require_snapshot(payload.snapshot_id)
        if payload.question_id is not None:
            existing = self.questions.get(payload.question_id)
            if existing is None:
                raise ApiError(404, "not_found", "Question not found.")
            question = existing.model_copy(
                update={
                    "revision": existing.revision + 1,
                    "text": text,
                    "snapshot_id": payload.snapshot_id or existing.snapshot_id,
                }
            )
            self.questions[question.question_id] = question
            self.log.emit("question.detected", question)
            await self._retain("question", question.model_dump(mode="json"))
        else:
            kind = classify_kind(text)
            previous = next(reversed(self.questions.values()), None)
            detection = self.detector.detect(text, self.clock_ms())
            if kind == QuestionKind.OTHER and detection.is_follow_up and previous is not None:
                kind = previous.kind
            question = QuestionDetected(
                question_id=uuid4(),
                revision=1,
                text=text,
                confidence=1.0,
                kind=kind,
                origin="manual",
                segment_ids=[],
                is_follow_up=detection.is_follow_up,
                snapshot_id=payload.snapshot_id,
            )
            if not detection.is_question:
                self.detector.remember_manual(text, self.clock_ms(), kind)
            await self._register_question(question)
        self._start_answer(question, payload.style)
        return question

    def _require_snapshot(self, snapshot_id: UUID) -> SanitizedImage:
        snap = self.deps.snapshots.get(self.user.id, self.record.id, snapshot_id)
        if snap is None:
            raise ApiError(
                410,
                "snapshot_expired",
                "The attached screenshot has expired or was removed. Attach it again.",
            )
        return snap.image

    def cancel(self, question_id: UUID, revision: int) -> bool:
        active = self._active.get(question_id)
        if active is None or active.revision != revision:
            return False
        active.cancel_reason = "user"
        active.task.cancel()
        return True

    def _cancel_all_answers(self, reason: str) -> None:
        for active in list(self._active.values()):
            active.cancel_reason = reason
            active.task.cancel()

    def _start_answer(self, question: QuestionDetected, style: AnswerStyle | None) -> None:
        previous = self._active.get(question.question_id)
        if previous is not None:
            previous.cancel_reason = "superseded"
            previous.task.cancel()
        answer_id = uuid4()
        task = self._spawn(self._run_answer(question, answer_id, style), f"answer-{answer_id}")
        self._active[question.question_id] = _ActiveAnswer(
            answer_id=answer_id,
            question_id=question.question_id,
            revision=question.revision,
            task=task,
        )

    async def _build_context(self, question: QuestionDetected, style: AnswerStyle) -> AnswerContext:
        chunks = await self.deps.repo.list_chunks(self.user.id, self.record.document_ids)
        labels: dict[UUID, str] = {}
        sources: dict[UUID, dict[str, object]] = {}
        for doc_id in self.record.document_ids:
            doc = await self.deps.repo.get_document(self.user.id, doc_id)
            if doc is not None and doc.source:
                sources[doc.id] = doc.source
            if doc is not None:
                labels[doc.id] = {
                    "resume": "Resume",
                    "job_description": "Job description",
                }.get(doc.doc_type, doc.filename)
        # Job descriptions inform answers but are not candidate *evidence*.
        jd_ids = {d for d in self.record.document_ids if labels.get(d) == "Job description"}
        evidence_chunks = [c for c in chunks if c.document_id not in jd_ids]
        query = question.text + " " + QUERY_EXPANSION.get(question.kind, "")
        query_embedding: list[float] | None = None
        embeddings = self.deps.embeddings
        if embeddings is not None and any(
            c.embedding is not None and c.embedding_model == embeddings.model
            for c in evidence_chunks
        ):
            vectors = await embeddings.embed(
                [question.text], user_id=self.user.id, session_id=self.record.id, purpose="query"
            )
            query_embedding = vectors[0] if vectors else None
        evidence = retrieve(
            query,
            evidence_chunks,
            labels,
            query_embedding=query_embedding,
            embedding_model=embeddings.model if embeddings else None,
        )
        background = False
        if not evidence and (
            question.kind in (QuestionKind.BEHAVIORAL, QuestionKind.PERSONAL)
            or style == AnswerStyle.STAR
        ):
            evidence = background_evidence(evidence_chunks, labels)
            background = bool(evidence)
        if sources:
            evidence = [
                dataclasses.replace(
                    e, url=evidence_url(sources.get(e.chunk.document_id), e.chunk.location)
                )
                for e in evidence
            ]
        jd_text = self.record.job_description
        if jd_text is None and jd_ids:
            jd_text = "\n".join(c.text for c in chunks if c.document_id in jd_ids)[:6000]
        recent: list[tuple[str, str]] = [
            (str(s.speaker_label), s.text)
            for s in [x for x in self.segments.values() if x.echo_of is None][-RECENT_TURNS:]
        ]
        return AnswerContext(
            question=question.text,
            kind=question.kind,
            style=style,
            mode=self.record.mode,
            role=self.record.role,
            company=self.record.company,
            code_language=self.record.code_language,
            answer_length=self.record.answer_length,
            evidence=evidence,
            recent_turns=recent,
            job_description=jd_text,
            is_follow_up=question.is_follow_up,
            evidence_is_background=background,
            image=(
                self._require_snapshot(question.snapshot_id)
                if question.snapshot_id is not None
                else None
            ),
        )

    def _routes(self) -> list[Route]:
        byok = self.deps.byok.provider_for(self.record.id, self.user.id)
        allow = bool(self.user.preferences.get(FALLBACK_PREFERENCE, False))
        return self.deps.router.routes(self.deps.llm, allow, byok)

    async def _run_answer(
        self, question: QuestionDetected, answer_id: UUID, requested: AnswerStyle | None
    ) -> None:
        qid, rev = question.question_id, question.revision
        style = resolve_style(requested, question.kind, self.record.default_style)
        started = time.monotonic()
        first_token_ms: int | None = None
        reservation: Reservation | None = None
        parts: list[str] = []
        input_estimate = 0
        totals = {"in": 0, "out": 0}
        route: Route | None = None
        byok_key = f"byok:{answer_id}"
        try:
            ctx = await self._build_context(question, style)
            routes = self._routes()
            input_estimate = sum(approx_token_count(m["content"]) for m in build_messages(ctx))
            if ctx.image is not None:
                input_estimate += self.deps.settings.openai_image_reserve_tokens
            if not routes[0].byok:
                # BYOK answers are paid by the user's own key: no plan-token reservation.
                reservation = await self.deps.usage.reserve_llm(
                    self.user.id, self.user.plan, ctx.max_output_tokens + max(6000, input_estimate)
                )
            if routes[0].reason is not None:
                self._reroute(answer_id, qid, rev, self.deps.llm, routes[0], ctx, routes[0].reason)
            attempt = 0
            while True:
                route = routes[attempt]
                try:
                    result = await self._attempt(
                        route, ctx, answer_id, qid, rev, style, started, input_estimate, totals
                    )
                    self.deps.router.record(route.provider, ok=True)
                    break
                except _AttemptFailed as failed:
                    exc = failed.cause
                    if not isinstance(exc, ProviderError) or exc.retryable:
                        self.deps.router.record(route.provider, ok=False)
                    if failed.after_first_token or not self.deps.router.may_fail_over(
                        exc, attempt, routes
                    ):
                        raise exc from None
                    code = exc.code if isinstance(exc, ProviderError) else "provider_timeout"
                    attempt += 1
                    self._reroute(answer_id, qid, rev, route.provider, routes[attempt], ctx, code)
            parts, usage, first_token_ms = result
            markdown = "".join(parts)
            refs = cited_evidence(markdown, ctx.evidence)
            notes = missing_evidence_notes(
                question.kind, style, ctx.evidence, refs, background=ctx.evidence_is_background
            )
            bad = invalid_citations(markdown, ctx.evidence)
            if bad:
                notes.append(
                    "The answer cited evidence that does not exist ("
                    + ", ".join(bad)
                    + ") — treat those claims as unsupported."
                )
            completed = AnswerCompleted(
                answer_id=answer_id,
                question_id=qid,
                revision=rev,
                markdown=markdown,
                sections=split_sections(markdown),
                evidence=refs,
                missing_evidence=notes,
                first_token_ms=first_token_ms,
                latency_ms=int((time.monotonic() - started) * 1000),
                usage={
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "estimated": int(usage.estimated),
                },
            )
            self.answers[answer_id] = completed
            while len(self.answers) > MAX_ANSWERS:
                self.answers.popitem(last=False)
            self.log.emit("answer.completed", completed)
            metrics.ANSWERS.labels(route.provider.name if route else "none", "completed").inc()
            if first_token_ms is not None and route is not None:
                metrics.FIRST_TOKEN.labels(route.provider.name).observe(first_token_ms / 1000)
            self._llm_health = "ok"
            await self._retain("answer", completed.model_dump(mode="json"))
        except asyncio.CancelledError:
            active = self._active.get(qid)
            reason = (
                active.cancel_reason
                if active is not None and active.answer_id == answer_id and active.cancel_reason
                else "superseded"
            )
            self.log.emit(
                "answer.cancelled",
                AnswerCancelled(
                    answer_id=answer_id,
                    question_id=qid,
                    revision=rev,
                    reason=reason,
                ),
            )
            raise
        except QuotaExceeded:
            self._fail(answer_id, qid, rev, "quota_exhausted", "AI usage quota is used up.", False)
        except BudgetExceeded:
            self._fail(
                answer_id,
                qid,
                rev,
                "budget_exhausted",
                "Today's AI budget set by the operator is used up. Nothing was sent to the model.",
                False,
            )
        except TimeoutError:
            self._llm_health = "degraded"
            self._fail(answer_id, qid, rev, "provider_timeout", "The model took too long.", True)
        except ProviderError as exc:
            self._llm_health = "degraded"
            self._fail(answer_id, qid, rev, exc.code, exc.message, exc.retryable)
        except ApiError as exc:
            self._fail(answer_id, qid, rev, exc.code, exc.message, exc.retryable)
        finally:
            provider_name = route.provider.name if route is not None else self.deps.llm.name
            if route is not None and route.byok:
                await self.deps.usage.record_byok(
                    self.user.id,
                    self.record.id,
                    provider_name,
                    totals["in"],
                    totals["out"],
                    byok_key,
                )
            if reservation is not None:
                await self.deps.usage.settle_llm(
                    reservation, self.record.id, provider_name, totals["in"], totals["out"]
                )
            self._usage["in"] += totals["in"]
            self._usage["out"] += totals["out"]
            active = self._active.get(qid)
            if active is not None and active.answer_id == answer_id:
                del self._active[qid]
            if not self.disposed:
                self._emit_usage()

    def _reroute(
        self,
        answer_id: UUID,
        qid: UUID,
        rev: int,
        previous: LLMProvider,
        route: Route,
        ctx: AnswerContext,
        reason: str,
    ) -> None:
        metrics.FAILOVERS.labels(previous.name, route.provider.name, reason[:40]).inc()
        try:
            from_label = previous.model_label(ctx)
        except ProviderError:
            from_label = previous.name
        self.log.emit(
            "answer.rerouted",
            AnswerRerouted(
                answer_id=answer_id,
                question_id=qid,
                revision=rev,
                from_label=from_label,
                to_label=route.provider.model_label(ctx),
                reason_code=reason,
            ),
        )

    async def _attempt(
        self,
        route: Route,
        ctx: AnswerContext,
        answer_id: UUID,
        qid: UUID,
        rev: int,
        style: AnswerStyle,
        started: float,
        input_estimate: int,
        totals: dict[str, int],
    ) -> tuple[list[str], UsageReport, int | None]:
        """One provider attempt: budget hold, stream, settle. Adds usage to `totals`.

        A failure before the first token is marked so the caller may fail over; after
        the first token the error is final (text from two models is never spliced).
        """
        llm = route.provider
        model = llm.model_id(ctx)
        book = getattr(llm, "price_book", "openai")
        priced = self.deps.pricing is not None and not route.byok
        hold: BudgetHold | None = None
        parts: list[str] = []
        usage: UsageReport | None = None
        first_token_ms: int | None = None
        stream: AsyncIterator[LLMEvent] | None = None
        acquired = False
        try:
            if priced:
                assert self.deps.pricing is not None
                hold = await self.deps.budget.reserve(
                    self.deps.pricing.llm_estimate(
                        model, input_estimate, ctx.max_output_tokens, book
                    )
                )
            await self.deps.router.acquire()
            acquired = True
            self.log.emit(
                "answer.started",
                AnswerStarted(
                    answer_id=answer_id,
                    question_id=qid,
                    revision=rev,
                    style=style,
                    model_label=llm.model_label(ctx),
                    provider_mode=llm.mode,
                ),
            )
            stream = aiter(llm.stream(ctx))
            delta_seq = 0
            while True:
                timeout = (
                    self.options.first_token_timeout_s
                    if first_token_ms is None
                    else self.options.stream_idle_timeout_s
                )
                try:
                    event = await asyncio.wait_for(anext(stream), timeout=timeout)
                except StopAsyncIteration:
                    break
                if isinstance(event, TextDelta):
                    if first_token_ms is None:
                        first_token_ms = int((time.monotonic() - started) * 1000)
                    parts.append(event.text)
                    self.log.emit(
                        "answer.delta",
                        AnswerDelta(
                            answer_id=answer_id,
                            question_id=qid,
                            revision=rev,
                            delta_seq=delta_seq,
                            text=event.text,
                        ),
                    )
                    delta_seq += 1
                else:
                    usage = event
            usage = usage or UsageReport(
                input_estimate, approx_token_count("".join(parts)), estimated=True
            )
            return parts, usage, first_token_ms
        except (ProviderError, TimeoutError) as exc:
            raise _AttemptFailed(exc, after_first_token=first_token_ms is not None) from exc
        finally:
            if stream is not None:
                # Abort the provider request on any exit: close the HTTP stream.
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    with contextlib.suppress(Exception):
                        await aclose()
            if acquired:
                self.deps.router.release()
            if usage is None:
                # Cancelled/failed before the provider reported usage: a request that was
                # sent is still billed, so account for an estimate rather than zero.
                sent = stream is not None
                usage = UsageReport(
                    input_estimate if sent else 0,
                    approx_token_count("".join(parts)) if parts else 0,
                    estimated=True,
                )
            totals["in"] += usage.input_tokens
            totals["out"] += usage.output_tokens
            if hold is not None and self.deps.pricing is not None:
                await self.deps.budget.settle(
                    hold, self.deps.pricing.llm_actual(model, usage, book)
                )

    def _fail(
        self, answer_id: UUID, qid: UUID, rev: int, code: str, message: str, retryable: bool
    ) -> None:
        metrics.ANSWERS.labels("any", "failed").inc()
        if code == "quota_exhausted":
            metrics.QUOTA_REJECTIONS.labels("llm_tokens").inc()
        self.log.emit(
            "answer.failed",
            AnswerFailed(
                answer_id=answer_id,
                question_id=qid,
                revision=rev,
                code=code,
                message=message,
                retryable=retryable,
            ),
        )

    def _emit_usage(self) -> None:
        if not self.log.closed:
            self._spawn(self._emit_usage_async(), "usage-update")

    async def _emit_usage_async(self) -> None:
        quota = await self.deps.usage.quota(self.user.id, self.user.plan)
        if self.log.closed:
            return
        self.log.emit(
            "usage.updated",
            UsageUpdated(
                stt_seconds=round(self._usage["stt_ms"] / 1000, 2),
                llm_input_tokens=int(self._usage["in"]),
                llm_output_tokens=int(self._usage["out"]),
                remaining_seconds=quota.remaining_seconds,
            ),
        )
