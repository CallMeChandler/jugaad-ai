"""PostgreSQL repository (SQLAlchemy Core over asyncpg).

Every query that touches user-owned rows filters by `user_id`; the schema's
composite foreign keys additionally make cross-tenant links impossible (see
`app.storage.schema`). Methods return None/empty/False for rows owned by someone
else, exactly like the memory repository, so routes answer 404 either way.

Privacy: a pasted job description is written to the database only for sessions
with `save_content`; otherwise it lives in this process's memory for the life of
the session (bounded), matching "unsaved content is memory only".
"""

from __future__ import annotations

import json
from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Row, delete, exists, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.contracts.common import (
    AnswerLength,
    AnswerStyle,
    AudioSource,
    SessionMode,
    SessionStatus,
)
from app.observability import get_logger
from app.storage import schema as t
from app.storage.memory import _MAX_RETAINED_ITEMS, _USER_NS, IDEMPOTENCY_TTL
from app.storage.models import (
    BillingEventStatus,
    ChunkRecord,
    ConsentRecord,
    DeletionJob,
    DocumentRecord,
    ExecutionJobRecord,
    GitHubConnectionRecord,
    PurgeReport,
    RetainedContent,
    SessionRecord,
    SubscriptionRecord,
    UsageEventRecord,
    UserRecord,
    document_object_key,
)

log = get_logger("storage.postgres")

_ACTIVE = (SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.RECONNECTING)
_MAX_EPHEMERAL_JDS = 10_000


def build_engine(url: str, pool_size: int = 5, timeout_s: float = 10.0) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_size=pool_size,
        max_overflow=pool_size,
        pool_pre_ping=True,
        pool_timeout=timeout_s,
        connect_args={
            "timeout": timeout_s,
            "command_timeout": timeout_s * 3,
            "server_settings": {"application_name": "jugaad-api"},
        },
    )


def _consent_json(c: ConsentRecord | None) -> dict[str, Any] | None:
    if c is None:
        return None
    return {
        "consent_version": c.consent_version,
        "consented_at": c.consented_at.isoformat(),
        "sources": [s.value for s in c.sources],
        "screen_snapshots": c.screen_snapshots,
        "organizer_permits_ai": c.organizer_permits_ai,
        "participants_consent": c.participants_consent,
        "presenter_privacy": c.presenter_privacy,
    }


def _consent_record(raw: dict[str, Any] | None) -> ConsentRecord | None:
    if raw is None:
        return None
    return ConsentRecord(
        consent_version=raw["consent_version"],
        consented_at=datetime.fromisoformat(raw["consented_at"]),
        sources=[AudioSource(s) for s in raw["sources"]],
        screen_snapshots=bool(raw["screen_snapshots"]),
        organizer_permits_ai=bool(raw["organizer_permits_ai"]),
        participants_consent=bool(raw["participants_consent"]),
        presenter_privacy=raw.get("presenter_privacy") is True,
    )


def _user(row: Row[Any]) -> UserRecord:
    return UserRecord(
        id=row.id,
        external_subject=row.external_subject,
        display_name=row.display_name,
        plan=row.plan,
        created_at=row.created_at,
        deleted_at=row.deleted_at,
        preferences=dict(row.preferences or {}),
    )


def _document(row: Row[Any]) -> DocumentRecord:
    return DocumentRecord(
        id=row.id,
        user_id=row.user_id,
        filename=row.filename,
        doc_type=row.doc_type,
        mime=row.mime,
        size=row.size,
        sha256=row.sha256,
        parse_status=row.parse_status,
        error=row.error,
        page_count=row.page_count,
        chunk_count=row.chunk_count,
        created_at=row.created_at,
        synthetic=row.synthetic,
        source=row.source,
    )


def _session_values(r: SessionRecord) -> dict[str, Any]:
    return {
        "mode": r.mode.value,
        "status": r.status.value,
        "role": r.role,
        "company": r.company,
        "job_description": r.job_description if r.save_content else None,
        "language": r.language,
        "answer_length": r.answer_length.value,
        "default_style": r.default_style.value,
        "code_language": r.code_language,
        "save_content": r.save_content,
        "auto_suggest": r.auto_suggest,
        "flow": r.flow,
        "retention_days": r.retention_days,
        "consent": _consent_json(r.consent),
        "consent_version": r.consent.consent_version if r.consent else None,
        "consent_at": r.consent.consented_at if r.consent else None,
        "started_at": r.started_at,
        "ended_at": r.ended_at,
        "question_count": r.question_count,
    }


class PostgresRepository:
    kind = "postgres"

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        # session_id -> pasted JD for sessions that do not save content (memory only).
        self._ephemeral_jd: OrderedDict[UUID, str] = OrderedDict()

    @classmethod
    def from_url(cls, url: str, pool_size: int = 5, timeout_s: float = 10.0) -> PostgresRepository:
        return cls(build_engine(url, pool_size, timeout_s))

    async def ready(self) -> bool:
        try:
            async with self.engine.connect() as conn:
                version = await conn.scalar(text("SELECT version_num FROM alembic_version"))
        except SQLAlchemyError as exc:
            log.warning("database_not_ready", error=type(exc).__name__)
            return False
        if version != t.SCHEMA_REVISION:
            log.warning("database_schema_mismatch", found=str(version), want=t.SCHEMA_REVISION)
            return False
        return True

    async def aclose(self) -> None:
        await self.engine.dispose()

    # ------------------------------------------------------------------ users

    async def get_or_create_user(self, external_subject: str, display_name: str) -> UserRecord:
        async with self.engine.begin() as conn:
            await conn.execute(
                pg_insert(t.users)
                .values(
                    id=uuid5(_USER_NS, external_subject),
                    external_subject=external_subject,
                    display_name=display_name,
                )
                .on_conflict_do_nothing(index_elements=["external_subject"])
            )
            row = (
                await conn.execute(
                    select(t.users).where(t.users.c.external_subject == external_subject)
                )
            ).one()
        return _user(row)

    async def get_user(self, user_id: UUID) -> UserRecord | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(select(t.users).where(t.users.c.id == user_id))).first()
        return _user(row) if row is not None else None

    async def update_preferences(self, user_id: UUID, preferences: dict[str, Any]) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(t.users).where(t.users.c.id == user_id).values(preferences=preferences)
            )

    async def set_plan(self, user_id: UUID, plan: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(update(t.users).where(t.users.c.id == user_id).values(plan=plan))

    # ------------------------------------------------------------------ sessions

    async def _document_ids(
        self, conn: AsyncConnection, session_ids: list[UUID]
    ) -> dict[UUID, list[UUID]]:
        out: dict[UUID, list[UUID]] = {sid: [] for sid in session_ids}
        if not session_ids:
            return out
        rows = await conn.execute(
            select(t.session_documents.c.session_id, t.session_documents.c.document_id)
            .where(t.session_documents.c.session_id.in_(session_ids))
            .order_by(t.session_documents.c.session_id, t.session_documents.c.position)
        )
        for sid, did in rows:
            out[sid].append(did)
        return out

    def _session(self, row: Row[Any], document_ids: list[UUID]) -> SessionRecord:
        jd = row.job_description if row.save_content else self._ephemeral_jd.get(row.id)
        return SessionRecord(
            id=row.id,
            user_id=row.user_id,
            mode=SessionMode(row.mode),
            status=SessionStatus(row.status),
            role=row.role,
            company=row.company,
            job_description=jd,
            language=row.language,
            answer_length=AnswerLength(row.answer_length),
            default_style=AnswerStyle(row.default_style),
            code_language=row.code_language,
            document_ids=document_ids,
            save_content=row.save_content,
            auto_suggest=row.auto_suggest,
            flow=row.flow,
            retention_days=row.retention_days,
            consent=_consent_record(row.consent),
            created_at=row.created_at,
            started_at=row.started_at,
            ended_at=row.ended_at,
            question_count=row.question_count,
        )

    def _remember_jd(self, record: SessionRecord) -> None:
        if record.save_content or not record.job_description:
            self._ephemeral_jd.pop(record.id, None)
            return
        self._ephemeral_jd[record.id] = record.job_description
        while len(self._ephemeral_jd) > _MAX_EPHEMERAL_JDS:
            self._ephemeral_jd.popitem(last=False)

    async def _link_documents(self, conn: AsyncConnection, record: SessionRecord) -> None:
        await conn.execute(
            delete(t.session_documents).where(t.session_documents.c.session_id == record.id)
        )
        wanted = list(dict.fromkeys(record.document_ids))
        if not wanted:
            return
        # Only documents that still exist and belong to this user are linked (a document
        # deleted mid-session simply drops out); composite FKs enforce ownership anyway.
        existing = set(
            (
                await conn.execute(
                    select(t.documents.c.id).where(
                        t.documents.c.id.in_(wanted), t.documents.c.user_id == record.user_id
                    )
                )
            )
            .scalars()
            .all()
        )
        rows = [
            {"session_id": record.id, "document_id": d, "user_id": record.user_id, "position": i}
            for i, d in enumerate(wanted)
            if d in existing
        ]
        if rows:
            await conn.execute(insert(t.session_documents), rows)

    async def create_session(self, record: SessionRecord) -> SessionRecord:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(t.sessions).values(
                    id=record.id,
                    user_id=record.user_id,
                    created_at=record.created_at,
                    **_session_values(record),
                )
            )
            await self._link_documents(conn, record)
        self._remember_jd(record)
        return record

    async def get_session(self, user_id: UUID, session_id: UUID) -> SessionRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(t.sessions).where(
                        t.sessions.c.id == session_id, t.sessions.c.user_id == user_id
                    )
                )
            ).first()
            if row is None:
                return None
            docs = await self._document_ids(conn, [session_id])
        return self._session(row, docs[session_id])

    async def list_sessions(
        self, user_id: UUID, limit: int, before: str | None
    ) -> list[SessionRecord]:
        q = select(t.sessions).where(t.sessions.c.user_id == user_id)
        if before:
            q = q.where(t.sessions.c.created_at < datetime.fromisoformat(before))
        q = q.order_by(t.sessions.c.created_at.desc()).limit(limit)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(q)).all()
            docs = await self._document_ids(conn, [r.id for r in rows])
        return [self._session(r, docs[r.id]) for r in rows]

    async def update_session(self, record: SessionRecord) -> None:
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(t.sessions)
                .where(t.sessions.c.id == record.id, t.sessions.c.user_id == record.user_id)
                .values(**_session_values(record))
            )
            if result.rowcount:
                await self._link_documents(conn, record)
        self._remember_jd(record)

    async def delete_session(self, user_id: UUID, session_id: UUID) -> bool:
        async with self.engine.begin() as conn:
            result = await conn.execute(
                delete(t.sessions).where(
                    t.sessions.c.id == session_id, t.sessions.c.user_id == user_id
                )
            )
        if result.rowcount:
            self._ephemeral_jd.pop(session_id, None)
        return bool(result.rowcount)

    async def count_active_sessions(self, user_id: UUID) -> int:
        async with self.engine.connect() as conn:
            n = await conn.scalar(
                select(func.count())
                .select_from(t.sessions)
                .where(
                    t.sessions.c.user_id == user_id,
                    t.sessions.c.status.in_([s.value for s in _ACTIVE]),
                )
            )
        return int(n or 0)

    async def count_active_sessions_global(self) -> int:
        async with self.engine.connect() as conn:
            n = await conn.scalar(
                select(func.count())
                .select_from(t.sessions)
                .where(t.sessions.c.status.in_([s.value for s in _ACTIVE]))
            )
        return int(n or 0)

    # ------------------------------------------------------------------ retained content

    async def append_content(
        self, user_id: UUID, session_id: UUID, kind: str, item: dict[str, Any]
    ) -> None:
        if kind == "segment":
            table, key = t.transcript_segments, "segment_id"
            cols = {
                "source": item["source"],
                "speaker_label": item["speaker_label"],
                "start_ms": item["start_ms"],
                "end_ms": item["end_ms"],
                "revision": item["revision"],
                "text": item["text"],
            }
        elif kind == "question":
            table, key = t.questions, "question_id"
            cols = {
                "revision": item["revision"],
                "text": item["text"],
                "confidence": item["confidence"],
                "kind": item["kind"],
                "source_segment_ids": [UUID(str(x)) for x in item.get("segment_ids", [])],
            }
        elif kind == "answer":
            table, key = t.answers, "answer_id"
            cols = {
                "question_id": UUID(str(item["question_id"])),
                "revision": item["revision"],
                "evidence_ids": [str(e["evidence_id"]) for e in item.get("evidence", [])],
                "latency_ms": item.get("latency_ms"),
            }
        elif kind == "review":
            table, key, cols = t.practice_reviews, "", {}
        else:
            raise ValueError("unknown content kind")
        payload = json.loads(json.dumps(item, default=str))
        async with self.engine.begin() as conn:
            # Ownership + opt-in checked in the same transaction as the write.
            allowed = await conn.scalar(
                select(t.sessions.c.save_content)
                .where(t.sessions.c.id == session_id, t.sessions.c.user_id == user_id)
                .with_for_update(read=True)
            )
            if not allowed:
                return
            if kind == "review":
                stmt = pg_insert(t.practice_reviews).values(
                    session_id=session_id,
                    user_id=user_id,
                    rubric_version=item.get("rubric_version"),
                    model_id=item.get("model_id"),
                    payload=payload,
                )
                await conn.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["session_id"],
                        set_={
                            "payload": stmt.excluded.payload,
                            "rubric_version": stmt.excluded.rubric_version,
                            "model_id": stmt.excluded.model_id,
                        },
                    )
                )
                return
            item_id = UUID(str(item[key]))
            exists = await conn.scalar(
                select(func.count())
                .select_from(table)
                .where(table.c.session_id == session_id, table.c[key] == item_id)
            )
            if not exists:
                count = await conn.scalar(
                    select(func.count()).select_from(table).where(table.c.session_id == session_id)
                )
                if int(count or 0) >= _MAX_RETAINED_ITEMS:
                    return
            stmt = pg_insert(table).values(
                session_id=session_id, user_id=user_id, payload=payload, **{key: item_id}, **cols
            )
            # Upsert keeps the original seq, so edits stay in their transcript position.
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["session_id", key],
                    set_={c: stmt.excluded[c] for c in [*cols, "payload"]},
                )
            )

    async def get_content(self, user_id: UUID, session_id: UUID) -> RetainedContent | None:
        async with self.engine.connect() as conn:
            owned = await conn.scalar(
                select(func.count())
                .select_from(t.sessions)
                .where(t.sessions.c.id == session_id, t.sessions.c.user_id == user_id)
            )
            if not owned:
                return None
            content = RetainedContent()
            for table, bucket in (
                (t.transcript_segments, content.segments),
                (t.questions, content.questions),
                (t.answers, content.answers),
            ):
                rows = await conn.execute(
                    select(table.c.payload)
                    .where(table.c.session_id == session_id, table.c.user_id == user_id)
                    .order_by(table.c.seq)
                )
                bucket.extend(cast(dict[str, Any], r[0]) for r in rows)
            content.review = await conn.scalar(
                select(t.practice_reviews.c.payload).where(
                    t.practice_reviews.c.session_id == session_id,
                    t.practice_reviews.c.user_id == user_id,
                )
            )
        if not (content.segments or content.questions or content.answers or content.review):
            return None
        return content

    # ------------------------------------------------------------------ documents

    async def create_document(self, record: DocumentRecord) -> DocumentRecord:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(t.documents).values(
                    id=record.id,
                    user_id=record.user_id,
                    filename=record.filename,
                    doc_type=record.doc_type,
                    mime=record.mime,
                    size=record.size,
                    sha256=record.sha256,
                    object_key=document_object_key(record.user_id, record.id),
                    parse_status=record.parse_status,
                    error=record.error,
                    page_count=record.page_count,
                    chunk_count=record.chunk_count,
                    synthetic=record.synthetic,
                    source=record.source,
                    created_at=record.created_at,
                )
            )
        return record

    async def get_document(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(t.documents).where(
                        t.documents.c.id == document_id, t.documents.c.user_id == user_id
                    )
                )
            ).first()
        return _document(row) if row is not None else None

    async def list_documents(self, user_id: UUID) -> list[DocumentRecord]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.documents)
                .where(t.documents.c.user_id == user_id)
                .order_by(t.documents.c.created_at.desc())
            )
            return [_document(r) for r in rows]

    async def update_document(self, record: DocumentRecord) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(t.documents)
                .where(t.documents.c.id == record.id, t.documents.c.user_id == record.user_id)
                .values(
                    filename=record.filename,
                    parse_status=record.parse_status,
                    error=record.error,
                    page_count=record.page_count,
                    chunk_count=record.chunk_count,
                    source=record.source,
                )
            )

    async def delete_document(self, user_id: UUID, document_id: UUID) -> bool:
        async with self.engine.begin() as conn:
            key = await conn.scalar(
                delete(t.documents)
                .where(t.documents.c.id == document_id, t.documents.c.user_id == user_id)
                .returning(t.documents.c.object_key)
            )
            if key is None:
                return False
            # Chunks and session links go via ON DELETE CASCADE in this transaction;
            # the stored original is removed by the deletion job (retried until done).
            await conn.execute(
                insert(t.deletion_jobs).values(
                    id=uuid4(), user_id=user_id, target_type="object", target_id=key
                )
            )
        return True

    async def replace_chunks(
        self, user_id: UUID, document_id: UUID, chunks: list[ChunkRecord]
    ) -> None:
        if any(c.user_id != user_id or c.document_id != document_id for c in chunks):
            raise ValueError("chunk ownership mismatch")
        async with self.engine.begin() as conn:
            owned = await conn.scalar(
                select(t.documents.c.id)
                .where(t.documents.c.id == document_id, t.documents.c.user_id == user_id)
                .with_for_update()
            )
            if owned is None:
                return
            await conn.execute(
                delete(t.document_chunks).where(
                    t.document_chunks.c.document_id == document_id,
                    t.document_chunks.c.user_id == user_id,
                )
            )
            if chunks:
                await conn.execute(
                    insert(t.document_chunks),
                    [
                        {
                            "id": c.id,
                            "document_id": c.document_id,
                            "user_id": c.user_id,
                            "ordinal": c.ordinal,
                            "section": c.section,
                            "location": c.location,
                            "text": c.text,
                            "embedding": c.embedding,
                            "embedding_model": c.embedding_model if c.embedding else None,
                        }
                        for c in chunks
                    ],
                )

    async def list_chunks(self, user_id: UUID, document_ids: list[UUID]) -> list[ChunkRecord]:
        if not document_ids:
            return []
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.document_chunks).where(
                    t.document_chunks.c.user_id == user_id,
                    t.document_chunks.c.document_id.in_(document_ids),
                )
            )
            chunks = [
                ChunkRecord(
                    id=r.id,
                    document_id=r.document_id,
                    user_id=r.user_id,
                    ordinal=r.ordinal,
                    section=r.section,
                    location=r.location,
                    text=r.text,
                    embedding=[float(x) for x in r.embedding] if r.embedding is not None else None,
                    embedding_model=r.embedding_model,
                )
                for r in rows
            ]
        order = {d: i for i, d in enumerate(document_ids)}
        chunks.sort(key=lambda c: (order[c.document_id], c.ordinal))
        return chunks

    # ------------------------------------------------------------------ usage ledger

    async def record_usage(self, event: UsageEventRecord) -> bool:
        async with self.engine.begin() as conn:
            inserted = await conn.scalar(
                pg_insert(t.usage_events)
                .values(
                    id=event.id,
                    user_id=event.user_id,
                    session_id=event.session_id,
                    provider=event.provider,
                    metric=event.metric,
                    units=Decimal(str(event.units)),
                    idempotency_key=event.idempotency_key,
                    created_at=event.created_at,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(t.usage_events.c.id)
            )
        return inserted is not None

    async def usage_totals(self, user_id: UUID, since_iso: str) -> dict[str, float]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.usage_events.c.metric, func.sum(t.usage_events.c.units))
                .where(
                    t.usage_events.c.user_id == user_id,
                    t.usage_events.c.created_at >= datetime.fromisoformat(since_iso),
                )
                .group_by(t.usage_events.c.metric)
            )
            return {metric: float(total) for metric, total in rows}

    # ------------------------------------------------------------------ idempotency

    async def idempotent_get(self, user_id: UUID, scope: str, key: str) -> Any | None:
        async with self.engine.connect() as conn:
            return await conn.scalar(
                select(t.idempotency_keys.c.value).where(
                    t.idempotency_keys.c.user_id == user_id,
                    t.idempotency_keys.c.scope == scope,
                    t.idempotency_keys.c.key == key,
                )
            )

    async def idempotent_put(self, user_id: UUID, scope: str, key: str, value: Any) -> None:
        stmt = pg_insert(t.idempotency_keys).values(
            user_id=user_id, scope=scope, key=key, value=value
        )
        async with self.engine.begin() as conn:
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["user_id", "scope", "key"],
                    set_={"value": stmt.excluded.value, "created_at": func.now()},
                )
            )

    # ------------------------------------------------------------------ retention & deletion

    async def purge_expired(self, now: datetime) -> PurgeReport:
        expires = func.coalesce(
            t.sessions.c.ended_at, t.sessions.c.created_at
        ) + func.make_interval(0, 0, 0, t.sessions.c.retention_days)
        content_tables = (t.transcript_segments, t.questions, t.answers, t.practice_reviews)
        has_content = or_(
            *(exists().where(tbl.c.session_id == t.sessions.c.id) for tbl in content_tables)
        )
        async with self.engine.begin() as conn:
            expired = (
                (
                    await conn.execute(
                        select(t.sessions.c.id).where(
                            t.sessions.c.save_content, expires <= now, has_content
                        )
                    )
                )
                .scalars()
                .all()
            )
            if expired:
                for tbl in content_tables:
                    await conn.execute(delete(tbl).where(tbl.c.session_id.in_(expired)))
                await conn.execute(
                    update(t.sessions)
                    .where(t.sessions.c.id.in_(expired))
                    .values(job_description=None)
                )
            keys = await conn.execute(
                delete(t.idempotency_keys).where(
                    t.idempotency_keys.c.created_at < now - IDEMPOTENCY_TTL
                )
            )
            runs = await conn.execute(
                delete(t.execution_jobs).where(t.execution_jobs.c.expires_at <= now)
            )
        return PurgeReport(
            expired_sessions=len(expired),
            idempotency_keys=keys.rowcount,
            expired_runs=runs.rowcount,
        )

    async def due_deletions(self, now: datetime, limit: int) -> list[DeletionJob]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.deletion_jobs)
                .where(t.deletion_jobs.c.status == "pending", t.deletion_jobs.c.retry_at <= now)
                .order_by(t.deletion_jobs.c.retry_at)
                .limit(limit)
            )
            return [
                DeletionJob(r.id, r.user_id, r.target_type, r.target_id, r.attempts) for r in rows
            ]

    async def finish_deletion(
        self, job_id: UUID, error: str | None, retry_at: datetime | None
    ) -> None:
        values: dict[str, Any]
        if error is None:
            values = {"status": "done", "completed_at": func.now(), "last_error": None}
        else:
            values = {
                "attempts": t.deletion_jobs.c.attempts + 1,
                "last_error": error[:200],
                "retry_at": retry_at or func.now(),
            }
        async with self.engine.begin() as conn:
            await conn.execute(
                update(t.deletion_jobs).where(t.deletion_jobs.c.id == job_id).values(**values)
            )

    # ------------------------------------------------------------------ code runs (M9)

    @staticmethod
    def _run(row: Row[Any]) -> ExecutionJobRecord:
        return ExecutionJobRecord(
            id=row.id,
            user_id=row.user_id,
            session_id=row.session_id,
            language=row.language,
            status=row.status,
            code_sha256=row.code_sha256,
            test_count=row.test_count,
            expires_at=row.expires_at,
            result=row.result,
            runner_ms=row.runner_ms,
            created_at=row.created_at,
            finished_at=row.finished_at,
        )

    async def create_run(self, record: ExecutionJobRecord) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(t.execution_jobs).values(
                    id=record.id,
                    user_id=record.user_id,
                    session_id=record.session_id,
                    language=record.language,
                    status=record.status,
                    code_sha256=record.code_sha256,
                    test_count=record.test_count,
                    result=record.result,
                    runner_ms=record.runner_ms,
                    created_at=record.created_at,
                    finished_at=record.finished_at,
                    expires_at=record.expires_at,
                )
            )

    async def list_runs(self, user_id: UUID) -> list[ExecutionJobRecord]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.execution_jobs)
                .where(t.execution_jobs.c.user_id == user_id)
                .order_by(t.execution_jobs.c.created_at.desc())
            )
            return [self._run(r) for r in rows]

    async def delete_user(self, user_id: UUID) -> int:
        async with self.engine.begin() as conn:
            locked = await conn.scalar(
                select(t.users.c.id).where(t.users.c.id == user_id).with_for_update()
            )
            if locked is None:
                return 0
            keys = list(
                await conn.scalars(
                    select(t.documents.c.object_key).where(t.documents.c.user_id == user_id)
                )
            )
            if keys:
                await conn.execute(
                    insert(t.deletion_jobs),
                    [
                        {"id": uuid4(), "user_id": user_id, "target_type": "object", "target_id": k}
                        for k in keys
                    ],
                )
            # Every user-owned table references users.id ON DELETE CASCADE (sessions and
            # their content, documents and chunks, usage, runs, GitHub, billing mapping,
            # quota holds, idempotency keys). billing_events and deletion_jobs have no FK.
            await conn.execute(delete(t.users).where(t.users.c.id == user_id))
        return len(keys)

    async def get_run(self, user_id: UUID, run_id: UUID) -> ExecutionJobRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(t.execution_jobs).where(
                        t.execution_jobs.c.id == run_id, t.execution_jobs.c.user_id == user_id
                    )
                )
            ).first()
        return self._run(row) if row is not None else None

    async def update_run(self, record: ExecutionJobRecord) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(t.execution_jobs)
                .where(
                    t.execution_jobs.c.id == record.id,
                    t.execution_jobs.c.user_id == record.user_id,
                )
                .values(
                    status=record.status,
                    result=record.result,
                    runner_ms=record.runner_ms,
                    finished_at=record.finished_at,
                )
            )

    async def count_active_runs(self, user_id: UUID) -> int:
        async with self.engine.connect() as conn:
            n = await conn.scalar(
                select(func.count())
                .select_from(t.execution_jobs)
                .where(
                    t.execution_jobs.c.user_id == user_id,
                    t.execution_jobs.c.status.in_(["queued", "running"]),
                )
            )
        return int(n or 0)

    # ------------------------------------------------------------------ github (M9)

    _GH_FIELDS = (
        "status",
        "login",
        "device_code_ct",
        "user_code",
        "verification_uri",
        "device_expires_at",
        "poll_interval_s",
        "next_poll_at",
        "token_ct",
        "refresh_ct",
        "token_expires_at",
        "refresh_expires_at",
        "error",
    )

    async def get_github(self, user_id: UUID) -> GitHubConnectionRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(t.github_connections).where(t.github_connections.c.user_id == user_id)
                )
            ).first()
        if row is None:
            return None
        return GitHubConnectionRecord(
            user_id=row.user_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            **{f: getattr(row, f) for f in self._GH_FIELDS},
        )

    async def put_github(self, record: GitHubConnectionRecord) -> None:
        values = {f: getattr(record, f) for f in self._GH_FIELDS}
        stmt = pg_insert(t.github_connections).values(user_id=record.user_id, **values)
        async with self.engine.begin() as conn:
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["user_id"], set_={**values, "updated_at": func.now()}
                )
            )

    async def delete_github(self, user_id: UUID) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(t.github_connections).where(t.github_connections.c.user_id == user_id)
            )

    # ------------------------------------------------------------------ billing (M10)

    async def billing_event_begin(self, provider: str, event_id: str, event_type: str) -> bool:
        stmt = pg_insert(t.billing_events).values(
            provider=provider, event_id=event_id, event_type=event_type, status="received"
        )
        async with self.engine.begin() as conn:
            inserted = await conn.scalar(
                stmt.on_conflict_do_nothing(index_elements=["provider", "event_id"]).returning(
                    t.billing_events.c.event_id
                )
            )
            if inserted is not None:
                return True
            status = await conn.scalar(
                select(t.billing_events.c.status)
                .where(
                    t.billing_events.c.provider == provider,
                    t.billing_events.c.event_id == event_id,
                )
                .with_for_update()
            )
            return status not in ("processed", "ignored")

    async def billing_event_finish(
        self,
        provider: str,
        event_id: str,
        status: BillingEventStatus,
        user_id: UUID | None,
        error: str | None,
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(t.billing_events)
                .where(
                    t.billing_events.c.provider == provider,
                    t.billing_events.c.event_id == event_id,
                )
                .values(
                    status=status,
                    user_id=user_id,
                    error=(error or None) and error[:200],
                    processed_at=func.now(),
                )
            )

    async def get_billing_customer(self, user_id: UUID, provider: str) -> str | None:
        async with self.engine.connect() as conn:
            value = await conn.scalar(
                select(t.billing_customers.c.customer_id).where(
                    t.billing_customers.c.user_id == user_id,
                    t.billing_customers.c.provider == provider,
                )
            )
        return cast(str | None, value)

    async def set_billing_customer(self, user_id: UUID, provider: str, customer_id: str) -> None:
        stmt = pg_insert(t.billing_customers).values(
            user_id=user_id, provider=provider, customer_id=customer_id
        )
        async with self.engine.begin() as conn:
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["user_id", "provider"],
                    set_={"customer_id": stmt.excluded.customer_id},
                )
            )

    async def find_user_by_customer(self, provider: str, customer_id: str) -> UUID | None:
        async with self.engine.connect() as conn:
            value = await conn.scalar(
                select(t.billing_customers.c.user_id).where(
                    t.billing_customers.c.provider == provider,
                    t.billing_customers.c.customer_id == customer_id,
                )
            )
        return cast(UUID | None, value)

    @staticmethod
    def _subscription(row: Row[Any]) -> SubscriptionRecord:
        return SubscriptionRecord(
            id=row.id,
            user_id=row.user_id,
            provider=row.provider,
            customer_id=row.customer_id,
            subscription_id=row.subscription_id,
            plan=row.plan,
            status=row.status,
            cancel_at_period_end=row.cancel_at_period_end,
            current_period_end=row.current_period_end,
            updated_at=row.updated_at,
        )

    async def upsert_subscription(self, record: SubscriptionRecord) -> None:
        values = {
            "customer_id": record.customer_id,
            "plan": record.plan,
            "status": record.status,
            "cancel_at_period_end": record.cancel_at_period_end,
            "current_period_end": record.current_period_end,
        }
        stmt = pg_insert(t.subscriptions).values(
            id=record.id,
            user_id=record.user_id,
            provider=record.provider,
            subscription_id=record.subscription_id,
            **values,
        )
        async with self.engine.begin() as conn:
            owner = await conn.scalar(
                stmt.on_conflict_do_update(
                    index_elements=["provider", "subscription_id"],
                    set_={**values, "updated_at": func.now()},
                    # Never move a subscription between users.
                    where=t.subscriptions.c.user_id == record.user_id,
                ).returning(t.subscriptions.c.user_id)
            )
        if owner is None:
            raise ValueError("subscription belongs to another user")

    async def find_subscription(
        self, provider: str, subscription_id: str
    ) -> SubscriptionRecord | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(t.subscriptions).where(
                        t.subscriptions.c.provider == provider,
                        t.subscriptions.c.subscription_id == subscription_id,
                    )
                )
            ).first()
        return self._subscription(row) if row is not None else None

    async def list_subscriptions(self, user_id: UUID) -> list[SubscriptionRecord]:
        async with self.engine.connect() as conn:
            rows = await conn.execute(
                select(t.subscriptions)
                .where(t.subscriptions.c.user_id == user_id)
                .order_by(t.subscriptions.c.updated_at.desc())
            )
            return [self._subscription(r) for r in rows]

    # ------------------------------------------------------------------ quota holds (M10)

    async def quota_reserve(
        self,
        user_id: UUID,
        metric: str,
        counted: tuple[str, ...],
        since: datetime,
        units: float,
        limit: float,
    ) -> UUID | None:
        async with self.engine.begin() as conn:
            # Serialise reservations per user across every API process.
            locked = await conn.scalar(
                select(t.users.c.id).where(t.users.c.id == user_id).with_for_update()
            )
            if locked is None:
                return None
            used = await conn.scalar(
                select(func.coalesce(func.sum(t.usage_events.c.units), 0)).where(
                    t.usage_events.c.user_id == user_id,
                    t.usage_events.c.metric.in_(counted),
                    t.usage_events.c.created_at >= since,
                )
            )
            held = await conn.scalar(
                select(func.coalesce(func.sum(t.quota_holds.c.units), 0)).where(
                    t.quota_holds.c.user_id == user_id, t.quota_holds.c.metric == metric
                )
            )
            if float(used or 0) + float(held or 0) + units > limit:
                return None
            hold_id = uuid4()
            await conn.execute(
                insert(t.quota_holds).values(
                    id=hold_id, user_id=user_id, metric=metric, units=Decimal(str(units))
                )
            )
            return hold_id

    async def quota_release(self, hold_id: UUID) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(t.quota_holds).where(t.quota_holds.c.id == hold_id))

    async def quota_held(self, user_id: UUID, metric: str) -> float:
        async with self.engine.connect() as conn:
            held = await conn.scalar(
                select(func.coalesce(func.sum(t.quota_holds.c.units), 0)).where(
                    t.quota_holds.c.user_id == user_id, t.quota_holds.c.metric == metric
                )
            )
        return float(held or 0)

    async def quota_sweep(self, older_than: datetime) -> int:
        """Holds left by a crashed process are dropped (usage is recorded separately)."""
        async with self.engine.begin() as conn:
            res = await conn.execute(
                delete(t.quota_holds).where(t.quota_holds.c.created_at < older_than)
            )
        return int(res.rowcount or 0)


class PostgresBudgetStore:
    """Operator budget ledger shared by every API process (atomic per UTC day).

    A reservation locks the day's row, so concurrent reservations from any number of
    processes can never jointly exceed the limit.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def _day_row(self, conn: AsyncConnection, day: date) -> Decimal:
        await conn.execute(
            pg_insert(t.budget_days).values(day=day).on_conflict_do_nothing(index_elements=["day"])
        )
        spent = await conn.scalar(
            select(t.budget_days.c.spent_usd).where(t.budget_days.c.day == day).with_for_update()
        )
        return Decimal(spent or 0)

    async def _held(self, conn: AsyncConnection, day: date) -> Decimal:
        held = await conn.scalar(
            select(func.coalesce(func.sum(t.budget_holds.c.usd), 0)).where(
                t.budget_holds.c.day == day
            )
        )
        return Decimal(held or 0)

    async def committed(self, day: date) -> Decimal:
        async with self.engine.connect() as conn:
            spent = await conn.scalar(
                select(t.budget_days.c.spent_usd).where(t.budget_days.c.day == day)
            )
            return Decimal(spent or 0) + await self._held(conn, day)

    async def reserve(self, day: date, usd: Decimal, limit: Decimal) -> UUID | None:
        async with self.engine.begin() as conn:
            spent = await self._day_row(conn, day)
            if spent + await self._held(conn, day) + usd > limit:
                return None
            hold_id = uuid4()
            await conn.execute(insert(t.budget_holds).values(id=hold_id, day=day, usd=usd))
            return hold_id

    async def settle(self, hold_id: UUID, day: date, actual: Decimal) -> None:
        async with self.engine.begin() as conn:
            await self._day_row(conn, day)
            removed = await conn.scalar(
                delete(t.budget_holds)
                .where(t.budget_holds.c.id == hold_id)
                .returning(t.budget_holds.c.id)
            )
            if removed is None:
                return  # already swept as stale and charged at its worst case
            await conn.execute(
                update(t.budget_days)
                .where(t.budget_days.c.day == day)
                .values(spent_usd=t.budget_days.c.spent_usd + actual)
            )

    async def charge(self, day: date, usd: Decimal) -> None:
        async with self.engine.begin() as conn:
            await self._day_row(conn, day)
            await conn.execute(
                update(t.budget_days)
                .where(t.budget_days.c.day == day)
                .values(spent_usd=t.budget_days.c.spent_usd + usd)
            )

    async def sweep_stale(self, older_than: datetime) -> int:
        """Holds left by a crashed process are charged at their worst case."""
        async with self.engine.begin() as conn:
            rows = (
                await conn.execute(
                    delete(t.budget_holds)
                    .where(t.budget_holds.c.created_at < older_than)
                    .returning(t.budget_holds.c.day, t.budget_holds.c.usd)
                )
            ).all()
            for day, usd in rows:
                await conn.execute(
                    update(t.budget_days)
                    .where(t.budget_days.c.day == day)
                    .values(spent_usd=t.budget_days.c.spent_usd + usd)
                )
        return len(rows)
