"""Session REST routes (`/v1/sessions`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import PlainTextResponse

from app.auth import CurrentPrincipal
from app.contracts.api import (
    ConnectTicket,
    ConsentRequest,
    ConsentState,
    SessionCreate,
    SessionList,
    SessionOut,
    SnapshotOut,
)
from app.contracts.common import PROTOCOL_VERSION, ProviderMode, SessionMode, SessionStatus
from app.deps import Deps
from app.errors import ApiError, not_found
from app.sessions import policy
from app.snapshots import sanitize_isolated, sniff_image
from app.storage.models import ConsentRecord, SessionRecord, utcnow

router = APIRouter(prefix="/v1/sessions", tags=["sessions"])

IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", max_length=128, pattern=r"^[A-Za-z0-9_\-:.]+$")
]


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


def to_out(record: SessionRecord, provider_mode: str) -> SessionOut:
    consent = (
        ConsentState(
            consent_version=record.consent.consent_version,
            consented_at=record.consent.consented_at,
            sources=record.consent.sources,
            screen_snapshots=record.consent.screen_snapshots,
            presenter_privacy=record.consent.presenter_privacy,
        )
        if record.consent
        else None
    )
    return SessionOut(
        id=record.id,
        mode=record.mode,
        status=record.status,
        role=record.role,
        company=record.company,
        language=record.language,
        answer_length=record.answer_length,
        default_style=record.default_style,
        code_language=record.code_language,
        document_ids=record.document_ids,
        save_content=record.save_content,
        auto_suggest=record.auto_suggest,
        retention_days=record.retention_days,
        flow=record.flow,
        consent=consent,
        created_at=record.created_at,
        started_at=record.started_at,
        ended_at=record.ended_at,
        question_count=record.question_count,
        provider_mode=ProviderMode(provider_mode),
    )


async def _owned(deps: Deps, user_id: UUID, session_id: UUID) -> SessionRecord:
    record = await deps.repo.get_session(user_id, session_id)
    if record is None:
        raise not_found("session")
    # A live session's runtime holds the authoritative record; REST changes (consent,
    # end) must apply to it, not to a separate copy loaded from storage.
    runtime = deps.manager.get(session_id)
    if runtime is not None and not runtime.disposed and runtime.record.user_id == user_id:
        return runtime.record
    return record


@router.post("", status_code=201)
async def create_session(
    body: SessionCreate,
    principal: CurrentPrincipal,
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> SessionOut:
    deps = _deps(request)
    user = principal.user
    if idempotency_key:
        prior = await deps.repo.idempotent_get(user.id, "sessions.create", idempotency_key)
        if prior is not None:
            existing = await deps.repo.get_session(user.id, UUID(str(prior)))
            if existing is not None:
                return to_out(existing, deps.settings.provider_mode)
    for doc_id in body.document_ids:
        doc = await deps.repo.get_document(user.id, doc_id)
        if doc is None:
            raise ApiError(422, "invalid_document", "A selected document was not found.")
    status = (
        SessionStatus.CREATED if body.mode == SessionMode.AUTHORIZED_LIVE else SessionStatus.READY
    )
    record = SessionRecord(
        id=uuid4(),
        user_id=user.id,
        mode=body.mode,
        status=status,
        role=body.role,
        company=body.company,
        job_description=body.job_description,
        language=body.language,
        answer_length=body.answer_length,
        default_style=body.default_style,
        code_language=body.code_language,
        document_ids=list(dict.fromkeys(body.document_ids)),
        save_content=body.save_content,
        # A mock interview never suggests answers: the answers are the candidate's own.
        auto_suggest=body.auto_suggest
        and body.mode != SessionMode.RESTRICTED
        and body.flow == "coaching",
        retention_days=body.retention_days,
        flow=body.flow,
    )
    await deps.repo.create_session(record)
    if idempotency_key:
        await deps.repo.idempotent_put(user.id, "sessions.create", idempotency_key, str(record.id))
    return to_out(record, deps.settings.provider_mode)


@router.get("")
async def list_sessions(
    principal: CurrentPrincipal,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> SessionList:
    deps = _deps(request)
    if cursor:
        try:
            datetime.fromisoformat(cursor)
        except ValueError as exc:
            raise ApiError(422, "validation_error", "Invalid cursor.") from exc
    items = await deps.repo.list_sessions(principal.user.id, limit + 1, cursor)
    next_cursor = items[limit - 1].created_at.isoformat() if len(items) > limit else None
    return SessionList(
        items=[to_out(r, deps.settings.provider_mode) for r in items[:limit]],
        next_cursor=next_cursor,
    )


@router.get("/{session_id}")
async def get_session(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> SessionOut:
    deps = _deps(request)
    return to_out(await _owned(deps, principal.user.id, session_id), deps.settings.provider_mode)


@router.post("/{session_id}/consent")
async def record_consent(
    session_id: UUID, body: ConsentRequest, principal: CurrentPrincipal, request: Request
) -> SessionOut:
    deps = _deps(request)
    record = await _owned(deps, principal.user.id, session_id)
    policy.validate_consent(record, body)
    if record.status in policy.ACTIVE_STATUSES:
        raise ApiError(409, "invalid_state", "Stop the session before changing capture consent.")
    record.consent = ConsentRecord(
        consent_version=body.consent_version,
        consented_at=utcnow(),
        sources=list(body.sources),
        screen_snapshots=body.screen_snapshots,
        organizer_permits_ai=body.organizer_permits_ai,
        participants_consent=body.participants_consent,
        presenter_privacy=body.presenter_privacy,
    )
    if record.status == SessionStatus.CREATED:
        record.status = SessionStatus.READY
    await deps.repo.update_session(record)
    return to_out(record, deps.settings.provider_mode)


@router.post("/{session_id}/connect")
async def connect(session_id: UUID, principal: CurrentPrincipal, request: Request) -> ConnectTicket:
    deps = _deps(request)
    record = await _owned(deps, principal.user.id, session_id)
    if record.mode == SessionMode.RESTRICTED:
        raise ApiError(409, "mode_restricted", "Restricted sessions are preparation-only.")
    if record.status in (SessionStatus.ENDED, SessionStatus.FAILED):
        raise ApiError(409, "session_ended", "This session has ended.")
    if record.status == SessionStatus.CREATED:
        raise ApiError(403, "consent_required", "Record consent before connecting.")
    active = await deps.repo.count_active_sessions(principal.user.id)
    if (
        record.status not in policy.ACTIVE_STATUSES
        and active >= deps.settings.max_active_sessions_per_user
    ):
        raise ApiError(
            429, "too_many_sessions", "End another active session first.", retryable=True
        )
    if (
        record.status not in policy.ACTIVE_STATUSES
        and await deps.repo.count_active_sessions_global()
        >= deps.settings.max_active_sessions_global
    ):
        # Capacity protection shared by every API process (counted in the database).
        raise ApiError(
            503, "at_capacity", "The service is at capacity. Try again shortly.", retryable=True
        )
    ticket, expires = deps.manager.issue_ticket(principal.user.id, record.id)
    return ConnectTicket(
        ticket=ticket,
        expires_at=expires,
        ws_path=f"/v1/realtime/{record.id}",
        protocol_version=PROTOCOL_VERSION,
    )


@router.post("/{session_id}/end")
async def end_session(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> SessionOut:
    deps = _deps(request)
    record = await _owned(deps, principal.user.id, session_id)
    await deps.manager.end(record)  # idempotent
    deps.snapshots.drop_session(session_id)
    record = await _owned(deps, principal.user.id, session_id)
    return to_out(record, deps.settings.provider_mode)


@router.delete("/{session_id}", status_code=204)
async def delete_session(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> Response:
    deps = _deps(request)
    await _owned(deps, principal.user.id, session_id)
    await deps.manager.discard(session_id)
    deps.snapshots.drop_session(session_id)
    deps.practice.drop(session_id)
    await deps.repo.delete_session(principal.user.id, session_id)
    return Response(status_code=204)


SNAPSHOT_CONTENT_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "application/octet-stream"}
)


@router.post("/{session_id}/snapshots", status_code=201)
async def submit_snapshot(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> SnapshotOut:
    """Accept one explicitly chosen image as the raw request body.

    A raw body (not multipart) is read straight into memory with a hard cap, so the
    image is never spooled to a temporary file on disk.
    """
    deps = _deps(request)
    deps.limiter.check("snapshot", principal.user.id, deps.settings.snapshots_per_minute, 60)
    record = await _owned(deps, principal.user.id, session_id)
    policy.check_snapshot(record)
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype not in SNAPSHOT_CONTENT_TYPES:
        raise ApiError(415, "unsupported_type", "Send the image bytes as image/png, jpeg or webp.")
    limit = deps.settings.max_snapshot_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise ApiError(413, "file_too_large", f"Snapshots are limited to {limit // 2**20} MB.")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise ApiError(413, "file_too_large", f"Snapshots are limited to {limit // 2**20} MB.")
    if not buf:
        raise ApiError(422, "validation_error", "The snapshot is empty.")
    sniff_image(bytes(buf))
    async with deps.snapshots.sanitize_slots:
        image = await sanitize_isolated(bytes(buf))
    del buf
    # Re-check: the session may have ended while the image was being processed.
    record = await _owned(deps, principal.user.id, session_id)
    policy.check_snapshot(record)
    snap = deps.snapshots.add(principal.user.id, session_id, image)
    return SnapshotOut(
        id=snap.id,
        mime=snap.image.mime,
        width=image.width,
        height=image.height,
        bytes=snap.size,
        expires_at=snap.expires_at,
    )


@router.delete("/{session_id}/snapshots/{snapshot_id}", status_code=204)
async def delete_snapshot(
    session_id: UUID, snapshot_id: UUID, principal: CurrentPrincipal, request: Request
) -> Response:
    deps = _deps(request)
    await _owned(deps, principal.user.id, session_id)
    if not deps.snapshots.delete(principal.user.id, session_id, snapshot_id):
        raise not_found("snapshot")
    return Response(status_code=204)


def _render_markdown(record: SessionRecord, content: dict[str, list[dict[str, object]]]) -> str:
    lines = [
        f"# Jugaad session — {record.role}" + (f" at {record.company}" if record.company else ""),
        "",
        f"- Mode: {record.mode.value}",
        f"- Created: {record.created_at.isoformat()}",
        f"- Exported: {datetime.now(UTC).isoformat()}",
        "",
        "## Transcript",
        "",
    ]
    for seg in content["segments"]:
        mark = " (edited)" if seg.get("edited") else ""
        lines.append(f"- **{seg['speaker_label']}** [{seg['source']}]{mark}: {seg['text']}")
    lines += ["", "## Questions and answers", ""]
    answers_by_q: dict[object, list[dict[str, object]]] = {}
    for a in content["answers"]:
        answers_by_q.setdefault(a["question_id"], []).append(a)
    for q in content["questions"]:
        lines.append(f"### {q['text']}")
        lines.append("")
        for a in answers_by_q.get(q["question_id"], []):
            lines.append(str(a["markdown"]))
            lines.append("")
    return "\n".join(lines) + "\n"


@router.get("/{session_id}/export")
async def export_session(
    session_id: UUID,
    principal: CurrentPrincipal,
    request: Request,
    format: Annotated[Literal["json", "md"], Query()] = "json",
) -> Response:
    deps = _deps(request)
    record = await _owned(deps, principal.user.id, session_id)
    content: dict[str, list[dict[str, object]]]
    retained = await deps.repo.get_content(principal.user.id, session_id)
    if record.save_content and retained is not None:
        content = {
            "segments": retained.segments,
            "questions": retained.questions,
            "answers": retained.answers,
        }
    else:
        runtime = deps.manager.get(session_id)
        if runtime is None or runtime.disposed:
            raise ApiError(
                409,
                "content_not_retained",
                "This session's content was not saved and is no longer in memory.",
            )
        content = {
            "segments": [s.model_dump(mode="json") for s in runtime.segments.values()],
            "questions": [q.model_dump(mode="json") for q in runtime.questions.values()],
            "answers": [a.model_dump(mode="json") for a in runtime.answers.values()],
        }
    if format == "md":
        return PlainTextResponse(
            _render_markdown(record, content),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="session-{session_id}.md"'},
        )
    body = {
        "session": to_out(record, deps.settings.provider_mode).model_dump(mode="json"),
        **content,
    }
    return Response(
        json.dumps(body, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="session-{session_id}.json"'},
    )
