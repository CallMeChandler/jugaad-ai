"""Document library routes (`/v1/documents`)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, Request, Response, UploadFile

from app.auth import CurrentPrincipal
from app.contracts.common import Strict
from app.deps import Deps
from app.errors import ApiError, not_found
from app.storage.models import DocumentRecord

router = APIRouter(prefix="/v1/documents", tags=["documents"])


class DocumentSource(Strict):
    """Provenance of an imported document (M9: read-only GitHub import)."""

    kind: Literal["github"]
    repo: str
    ref: str
    commit: str
    html_url: str
    files_indexed: int = 0
    files_skipped: int = 0
    truncated: bool = False


class DocumentOut(Strict):
    id: UUID
    filename: str
    doc_type: Literal["resume", "job_description", "notes", "other", "repository"]
    mime: str
    size: int
    sha256: str
    parse_status: Literal["pending", "parsing", "ready", "failed"]
    error: str | None
    page_count: int | None
    chunk_count: int
    created_at: datetime
    synthetic: bool
    source: DocumentSource | None = None


class DocumentList(Strict):
    items: list[DocumentOut]


class ChunkOut(Strict):
    ordinal: int
    section: str
    location: str
    text: str
    embedded: bool


class ChunkList(Strict):
    items: list[ChunkOut]


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


def to_out(d: DocumentRecord) -> DocumentOut:
    return DocumentOut(
        id=d.id,
        filename=d.filename,
        doc_type=d.doc_type,
        mime=d.mime,
        size=d.size,
        sha256=d.sha256,
        parse_status=d.parse_status,
        error=d.error,
        page_count=d.page_count,
        chunk_count=d.chunk_count,
        created_at=d.created_at,
        synthetic=d.synthetic,
        source=DocumentSource.model_validate(d.source) if d.source else None,
    )


@router.get("")
async def list_documents(principal: CurrentPrincipal, request: Request) -> DocumentList:
    docs = await _deps(request).repo.list_documents(principal.user.id)
    return DocumentList(items=[to_out(d) for d in docs])


@router.post("", status_code=201)
async def upload_document(
    principal: CurrentPrincipal,
    request: Request,
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[Literal["resume", "job_description", "notes", "other"], Form()] = "other",
) -> DocumentOut:
    deps = _deps(request)
    limit = deps.settings.max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "file_too_large", "Files are limited to 20 MB.")
    doc = await deps.documents.ingest(
        principal.user.id, file.filename or "document", doc_type, data
    )
    return to_out(doc)


@router.get("/{document_id}")
async def get_document(
    document_id: UUID, principal: CurrentPrincipal, request: Request
) -> DocumentOut:
    doc = await _deps(request).repo.get_document(principal.user.id, document_id)
    if doc is None:
        raise not_found("document")
    return to_out(doc)


@router.get("/{document_id}/chunks")
async def get_chunks(document_id: UUID, principal: CurrentPrincipal, request: Request) -> ChunkList:
    deps = _deps(request)
    if await deps.repo.get_document(principal.user.id, document_id) is None:
        raise not_found("document")
    chunks = await deps.repo.list_chunks(principal.user.id, [document_id])
    return ChunkList(
        items=[
            ChunkOut(
                ordinal=c.ordinal,
                section=c.section,
                location=c.location,
                text=c.text,
                embedded=c.embedding is not None,
            )
            for c in sorted(chunks, key=lambda c: c.ordinal)
        ]
    )


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: UUID, principal: CurrentPrincipal, request: Request
) -> Response:
    if not await _deps(request).documents.delete(principal.user.id, document_id):
        raise not_found("document")
    return Response(status_code=204)
