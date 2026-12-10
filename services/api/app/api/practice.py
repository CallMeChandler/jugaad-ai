"""Mock interview routes (`/v1/practice/{session_id}/...`).

Only `practice`-mode sessions host mock interviews. State is kept in bounded memory;
sessions that opted into saving also persist interview + review (tenant-scoped,
retention-limited) so the report can be exported later.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from app.auth import CurrentPrincipal
from app.contracts.common import ProviderMode, SessionMode, SessionStatus
from app.contracts.practice import (
    PracticeAnswerIn,
    PracticeConfig,
    PracticeInterviewOut,
    PracticeReviewOut,
    PracticeStepIn,
)
from app.deps import Deps
from app.errors import ApiError, not_found
from app.observability import get_logger
from app.practice import interview as engine
from app.practice.review import build_review, render_markdown
from app.practice.store import PracticeEntry
from app.storage.models import SessionRecord, utcnow

router = APIRouter(prefix="/v1/practice", tags=["practice"])
log = get_logger("practice")


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


async def _session(deps: Deps, user_id: UUID, session_id: UUID) -> SessionRecord:
    record = await deps.repo.get_session(user_id, session_id)
    if record is None:
        raise not_found("session")
    runtime = deps.manager.get(session_id)
    if runtime is not None and not runtime.disposed and runtime.record.user_id == user_id:
        return runtime.record
    return record


async def _load(deps: Deps, user_id: UUID, session_id: UUID) -> PracticeEntry | None:
    entry = deps.practice.get(user_id, session_id)
    if entry is not None:
        return entry
    retained = await deps.repo.get_content(user_id, session_id)
    payload = retained.review if retained is not None else None
    if not payload or "interview" not in payload:
        return None
    try:
        interview = PracticeInterviewOut.model_validate(payload["interview"])
        review_raw = payload.get("review")
        review = PracticeReviewOut.model_validate(review_raw) if review_raw else None
    except ValidationError:
        log.warning("practice_payload_unreadable", session_id=str(session_id))
        return None
    if interview.session_id != session_id:
        return None
    return deps.practice.put(user_id, interview, review)


async def _require(deps: Deps, user_id: UUID, session_id: UUID) -> PracticeEntry:
    entry = await _load(deps, user_id, session_id)
    if entry is None:
        raise ApiError(404, "interview_not_found", "No practice interview exists for this session.")
    return entry


async def _save(deps: Deps, record: SessionRecord, entry: PracticeEntry) -> None:
    deps.practice.touch(entry)
    entry.interview.review_available = entry.review is not None
    if not record.save_content:
        return
    await deps.repo.append_content(
        record.user_id,
        record.id,
        "review",
        {
            "rubric_version": entry.interview.rubric_version,
            "model_id": entry.review.model_id if entry.review else None,
            "interview": entry.interview.model_dump(mode="json"),
            "review": entry.review.model_dump(mode="json") if entry.review else None,
        },
    )


def _require_open(record: SessionRecord) -> None:
    if record.status in (SessionStatus.ENDED, SessionStatus.FAILED):
        raise ApiError(
            409, "session_ended", "This session has ended. Open the review to see your results."
        )


async def _after_change(deps: Deps, record: SessionRecord, entry: PracticeEntry) -> None:
    record.question_count = engine.questions_asked(entry.interview)
    if entry.interview.status == "finished":
        await deps.manager.end(record)  # idempotent; stops any dictation capture
    else:
        await deps.repo.update_session(record)
    await _save(deps, record, entry)


@router.post("/{session_id}/interview", status_code=201)
async def start_interview(
    session_id: UUID, body: PracticeConfig, principal: CurrentPrincipal, request: Request
) -> PracticeInterviewOut:
    deps = _deps(request)
    user_id = principal.user.id
    record = await _session(deps, user_id, session_id)
    if record.mode != SessionMode.PRACTICE:
        raise ApiError(409, "mode_not_practice", "Mock interviews run only in practice sessions.")
    if record.flow != "mock_interview":
        raise ApiError(
            409,
            "not_mock_interview",
            "This is a coaching session. Start a new mock interview from the Practice page.",
        )
    async with deps.practice.session_lock(session_id):
        existing = await _load(deps, user_id, session_id)
        if existing is not None:
            if existing.interview.config == body:
                return existing.interview  # idempotent retry
            raise ApiError(409, "interview_exists", "This session already has a mock interview.")
        if record.status in (SessionStatus.ENDED, SessionStatus.FAILED):
            raise ApiError(409, "session_ended", "This session has ended.")
        now = utcnow()
        interview = engine.new_interview(session_id, body, now)
        entry = deps.practice.put(user_id, interview)
        # Status stays READY so the optional mic dictation connection can still start.
        record.started_at = record.started_at or now
        await _after_change(deps, record, entry)
        return entry.interview


@router.get("/{session_id}/interview")
async def get_interview(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> PracticeInterviewOut:
    deps = _deps(request)
    await _session(deps, principal.user.id, session_id)
    return (await _require(deps, principal.user.id, session_id)).interview


@router.post("/{session_id}/interview/answer")
async def answer(
    session_id: UUID, body: PracticeAnswerIn, principal: CurrentPrincipal, request: Request
) -> PracticeInterviewOut:
    deps = _deps(request)
    record = await _session(deps, principal.user.id, session_id)
    async with deps.practice.session_lock(session_id):
        entry = await _require(deps, principal.user.id, session_id)
        _require_open(record)
        engine.submit_answer(entry.interview, body, utcnow())
        await _after_change(deps, record, entry)
        return entry.interview


@router.post("/{session_id}/interview/hint")
async def hint(
    session_id: UUID, body: PracticeStepIn, principal: CurrentPrincipal, request: Request
) -> PracticeInterviewOut:
    deps = _deps(request)
    record = await _session(deps, principal.user.id, session_id)
    async with deps.practice.session_lock(session_id):
        entry = await _require(deps, principal.user.id, session_id)
        _require_open(record)
        engine.reveal_hint(entry.interview, body.question_index)
        await _save(deps, record, entry)
        return entry.interview


@router.post("/{session_id}/interview/skip")
async def skip(
    session_id: UUID, body: PracticeStepIn, principal: CurrentPrincipal, request: Request
) -> PracticeInterviewOut:
    deps = _deps(request)
    record = await _session(deps, principal.user.id, session_id)
    async with deps.practice.session_lock(session_id):
        entry = await _require(deps, principal.user.id, session_id)
        _require_open(record)
        engine.skip(entry.interview, body.question_index, utcnow())
        await _after_change(deps, record, entry)
        return entry.interview


@router.post("/{session_id}/review")
async def create_review(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> PracticeReviewOut:
    """Finish the interview if needed and return its rule-based review (idempotent)."""
    deps = _deps(request)
    record = await _session(deps, principal.user.id, session_id)
    async with deps.practice.session_lock(session_id):
        entry = await _require(deps, principal.user.id, session_id)
        if entry.review is not None:
            return entry.review
        now = utcnow()
        engine.finish(entry.interview, now)
        entry.review = build_review(entry.interview, ProviderMode(deps.settings.provider_mode), now)
        await _after_change(deps, record, entry)
        return entry.review


@router.get("/{session_id}/review")
async def get_review(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> PracticeReviewOut:
    deps = _deps(request)
    await _session(deps, principal.user.id, session_id)
    entry = await _require(deps, principal.user.id, session_id)
    if entry.review is None:
        raise ApiError(404, "review_not_found", "This interview has not been reviewed yet.")
    return entry.review


@router.get("/{session_id}/export")
async def export(
    session_id: UUID,
    principal: CurrentPrincipal,
    request: Request,
    format: Annotated[Literal["json", "md"], Query()] = "json",
) -> Response:
    deps = _deps(request)
    await _session(deps, principal.user.id, session_id)
    entry = await _require(deps, principal.user.id, session_id)
    if format == "md":
        return PlainTextResponse(
            render_markdown(entry.interview, entry.review),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="practice-{session_id}.md"'},
        )
    body = {
        "interview": entry.interview.model_dump(mode="json"),
        "review": entry.review.model_dump(mode="json") if entry.review else None,
    }
    return Response(
        json.dumps(body, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="practice-{session_id}.json"'},
    )
