"""In-memory repository ("fixture mode"): nothing is written to disk.

Used for tests and the offline demo. Data is lost when the process exits — the
UI states this. Not a substitute for the Postgres implementation in production.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

from app.contracts.common import SessionStatus
from app.storage.models import (
    BillingEventStatus,
    ChunkRecord,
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
    content_expires_at,
    document_object_key,
    utcnow,
)

_USER_NS = UUID("6f1f5a3e-2b7c-4c55-9a43-6a0c6b3f1d10")
_MAX_IDEMPOTENCY_KEYS = 10_000
_MAX_RETAINED_ITEMS = 5_000
_MAX_RUNS = 10_000
_ACTIVE_RUN = ("queued", "running")
IDEMPOTENCY_TTL = timedelta(hours=24)


class MemoryRepository:
    kind = "memory"

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._users: dict[str, UserRecord] = {}
        self._sessions: dict[UUID, SessionRecord] = {}
        self._content: dict[UUID, RetainedContent] = {}
        self._documents: dict[UUID, DocumentRecord] = {}
        self._chunks: dict[UUID, list[ChunkRecord]] = {}
        self._usage: list[UsageEventRecord] = []
        self._usage_keys: set[str] = set()
        self._idem: OrderedDict[tuple[UUID, str, str], tuple[datetime, Any]] = OrderedDict()
        self._deletions: dict[UUID, tuple[DeletionJob, datetime]] = {}
        self._runs: OrderedDict[UUID, ExecutionJobRecord] = OrderedDict()
        self._github: dict[UUID, GitHubConnectionRecord] = {}
        self._billing_events: dict[tuple[str, str], tuple[str, BillingEventStatus]] = {}
        self._customers: dict[tuple[UUID, str], str] = {}
        self._subscriptions: dict[tuple[str, str], SubscriptionRecord] = {}
        self._quota_holds: dict[UUID, tuple[UUID, str, float, datetime]] = {}

    async def ready(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None

    async def get_or_create_user(self, external_subject: str, display_name: str) -> UserRecord:
        async with self._lock:
            user = self._users.get(external_subject)
            if user is None:
                user = UserRecord(
                    id=uuid5(_USER_NS, external_subject),
                    external_subject=external_subject,
                    display_name=display_name,
                )
                self._users[external_subject] = user
            return user

    async def get_user(self, user_id: UUID) -> UserRecord | None:
        return next((u for u in self._users.values() if u.id == user_id), None)

    async def update_preferences(self, user_id: UUID, preferences: dict[str, Any]) -> None:
        user = await self.get_user(user_id)
        if user is not None:
            user.preferences = dict(preferences)

    async def set_plan(self, user_id: UUID, plan: str) -> None:
        user = await self.get_user(user_id)
        if user is not None:
            user.plan = plan

    async def create_session(self, record: SessionRecord) -> SessionRecord:
        async with self._lock:
            self._sessions[record.id] = record
            return record

    async def get_session(self, user_id: UUID, session_id: UUID) -> SessionRecord | None:
        s = self._sessions.get(session_id)
        return s if s is not None and s.user_id == user_id else None

    async def list_sessions(
        self, user_id: UUID, limit: int, before: str | None
    ) -> list[SessionRecord]:
        items = sorted(
            (s for s in self._sessions.values() if s.user_id == user_id),
            key=lambda s: s.created_at,
            reverse=True,
        )
        if before:
            cutoff = datetime.fromisoformat(before)
            items = [s for s in items if s.created_at < cutoff]
        return items[:limit]

    async def update_session(self, record: SessionRecord) -> None:
        async with self._lock:
            existing = self._sessions.get(record.id)
            if existing is not None and existing.user_id == record.user_id:
                self._sessions[record.id] = record

    async def delete_session(self, user_id: UUID, session_id: UUID) -> bool:
        async with self._lock:
            s = self._sessions.get(session_id)
            if s is None or s.user_id != user_id:
                return False
            del self._sessions[session_id]
            self._content.pop(session_id, None)
            for rid in [r for r, run in self._runs.items() if run.session_id == session_id]:
                del self._runs[rid]
            return True

    async def count_active_sessions(self, user_id: UUID) -> int:
        active = (SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.RECONNECTING)
        return sum(
            1 for s in self._sessions.values() if s.user_id == user_id and s.status in active
        )

    async def count_active_sessions_global(self) -> int:
        active = (SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.RECONNECTING)
        return sum(1 for s in self._sessions.values() if s.status in active)

    async def append_content(
        self, user_id: UUID, session_id: UUID, kind: str, item: dict[str, Any]
    ) -> None:
        s = await self.get_session(user_id, session_id)
        if s is None or not s.save_content:
            return
        async with self._lock:
            content = self._content.setdefault(session_id, RetainedContent())
            bucket: list[dict[str, Any]]
            if kind == "segment":
                bucket = content.segments
                key = "segment_id"
            elif kind == "question":
                bucket = content.questions
                key = "question_id"
            elif kind == "answer":
                bucket = content.answers
                key = "answer_id"
            elif kind == "review":
                content.review = item
                return
            else:
                raise ValueError("unknown content kind")
            # Upsert by id so edits/revisions replace older versions.
            for i, existing in enumerate(bucket):
                if existing.get(key) == item.get(key):
                    bucket[i] = item
                    break
            else:
                if len(bucket) < _MAX_RETAINED_ITEMS:
                    bucket.append(item)

    async def get_content(self, user_id: UUID, session_id: UUID) -> RetainedContent | None:
        s = await self.get_session(user_id, session_id)
        if s is None:
            return None
        return self._content.get(session_id)

    async def create_document(self, record: DocumentRecord) -> DocumentRecord:
        async with self._lock:
            self._documents[record.id] = record
            return record

    async def get_document(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None:
        d = self._documents.get(document_id)
        return d if d is not None and d.user_id == user_id else None

    async def list_documents(self, user_id: UUID) -> list[DocumentRecord]:
        return sorted(
            (d for d in self._documents.values() if d.user_id == user_id),
            key=lambda d: d.created_at,
            reverse=True,
        )

    async def update_document(self, record: DocumentRecord) -> None:
        async with self._lock:
            existing = self._documents.get(record.id)
            if existing is not None and existing.user_id == record.user_id:
                self._documents[record.id] = record

    async def delete_document(self, user_id: UUID, document_id: UUID) -> bool:
        async with self._lock:
            d = self._documents.get(document_id)
            if d is None or d.user_id != user_id:
                return False
            del self._documents[document_id]
            self._chunks.pop(document_id, None)
            job = DeletionJob(uuid4(), user_id, "object", document_object_key(user_id, document_id))
            self._deletions[job.id] = (job, utcnow())
            for s in self._sessions.values():
                if s.user_id == user_id and document_id in s.document_ids:
                    s.document_ids = [x for x in s.document_ids if x != document_id]
            return True

    async def replace_chunks(
        self, user_id: UUID, document_id: UUID, chunks: list[ChunkRecord]
    ) -> None:
        if any(c.user_id != user_id or c.document_id != document_id for c in chunks):
            raise ValueError("chunk ownership mismatch")
        d = await self.get_document(user_id, document_id)
        if d is None:
            return
        async with self._lock:
            self._chunks[document_id] = list(chunks)

    async def list_chunks(self, user_id: UUID, document_ids: list[UUID]) -> list[ChunkRecord]:
        out: list[ChunkRecord] = []
        for doc_id in document_ids:
            d = self._documents.get(doc_id)
            if d is None or d.user_id != user_id:
                continue
            out.extend(c for c in self._chunks.get(doc_id, []) if c.user_id == user_id)
        return out

    async def record_usage(self, event: UsageEventRecord) -> bool:
        async with self._lock:
            if event.idempotency_key in self._usage_keys:
                return False
            self._usage_keys.add(event.idempotency_key)
            self._usage.append(event)
            return True

    async def usage_totals(self, user_id: UUID, since_iso: str) -> dict[str, float]:
        since = datetime.fromisoformat(since_iso)
        totals: dict[str, float] = {}
        for e in self._usage:
            if e.user_id == user_id and e.created_at >= since:
                totals[e.metric] = totals.get(e.metric, 0.0) + e.units
        return totals

    async def idempotent_get(self, user_id: UUID, scope: str, key: str) -> Any | None:
        hit = self._idem.get((user_id, scope, key))
        return hit[1] if hit is not None else None

    async def idempotent_put(self, user_id: UUID, scope: str, key: str, value: Any) -> None:
        async with self._lock:
            self._idem[(user_id, scope, key)] = (utcnow(), value)
            while len(self._idem) > _MAX_IDEMPOTENCY_KEYS:
                self._idem.popitem(last=False)

    async def purge_expired(self, now: datetime) -> PurgeReport:
        async with self._lock:
            expired = [
                sid
                for sid, s in self._sessions.items()
                if s.save_content and sid in self._content and content_expires_at(s) <= now
            ]
            for sid in expired:
                del self._content[sid]
                self._sessions[sid].job_description = None
            cutoff = now - IDEMPOTENCY_TTL
            stale = [k for k, (at, _) in self._idem.items() if at < cutoff]
            for k in stale:
                del self._idem[k]
            runs = [rid for rid, r in self._runs.items() if r.expires_at <= now]
            for rid in runs:
                del self._runs[rid]
            return PurgeReport(
                expired_sessions=len(expired), idempotency_keys=len(stale), expired_runs=len(runs)
            )

    async def due_deletions(self, now: datetime, limit: int) -> list[DeletionJob]:
        return [job for job, at in self._deletions.values() if at <= now][:limit]

    async def finish_deletion(
        self, job_id: UUID, error: str | None, retry_at: datetime | None
    ) -> None:
        async with self._lock:
            entry = self._deletions.get(job_id)
            if entry is None:
                return
            if error is None:
                del self._deletions[job_id]
            else:
                job = entry[0]
                job.attempts += 1
                self._deletions[job_id] = (job, retry_at or utcnow())

    # ------------------------------------------------------------------ code runs

    async def create_run(self, record: ExecutionJobRecord) -> None:
        async with self._lock:
            self._runs[record.id] = record
            while len(self._runs) > _MAX_RUNS:
                self._runs.popitem(last=False)

    async def get_run(self, user_id: UUID, run_id: UUID) -> ExecutionJobRecord | None:
        r = self._runs.get(run_id)
        return r if r is not None and r.user_id == user_id else None

    async def update_run(self, record: ExecutionJobRecord) -> None:
        async with self._lock:
            existing = self._runs.get(record.id)
            if existing is not None and existing.user_id == record.user_id:
                self._runs[record.id] = record

    async def count_active_runs(self, user_id: UUID) -> int:
        return sum(
            1 for r in self._runs.values() if r.user_id == user_id and r.status in _ACTIVE_RUN
        )

    # ------------------------------------------------------------------ github

    async def list_runs(self, user_id: UUID) -> list[ExecutionJobRecord]:
        return [r for r in reversed(self._runs.values()) if r.user_id == user_id]

    async def delete_user(self, user_id: UUID) -> int:
        async with self._lock:
            subject = next((k for k, u in self._users.items() if u.id == user_id), None)
            if subject is None:
                return 0
            del self._users[subject]
            for sid in [k for k, v in self._sessions.items() if v.user_id == user_id]:
                del self._sessions[sid]
                self._content.pop(sid, None)
            queued = 0
            for did in [k for k, v in self._documents.items() if v.user_id == user_id]:
                del self._documents[did]
                self._chunks.pop(did, None)
                job = DeletionJob(uuid4(), user_id, "object", document_object_key(user_id, did))
                self._deletions[job.id] = (job, utcnow())
                queued += 1
            self._usage = [e for e in self._usage if e.user_id != user_id]
            for key in [k for k in self._idem if k[0] == user_id]:
                del self._idem[key]
            for rid in [k for k, v in self._runs.items() if v.user_id == user_id]:
                del self._runs[rid]
            self._github.pop(user_id, None)
            for ck in [k for k in self._customers if k[0] == user_id]:
                del self._customers[ck]
            for sk in [k for k, v in self._subscriptions.items() if v.user_id == user_id]:
                del self._subscriptions[sk]
            for hid in [k for k, v in self._quota_holds.items() if v[0] == user_id]:
                del self._quota_holds[hid]
            return queued

    async def get_github(self, user_id: UUID) -> GitHubConnectionRecord | None:
        return self._github.get(user_id)

    async def put_github(self, record: GitHubConnectionRecord) -> None:
        async with self._lock:
            record.updated_at = utcnow()
            self._github[record.user_id] = record

    async def delete_github(self, user_id: UUID) -> None:
        async with self._lock:
            self._github.pop(user_id, None)

    # ------------------------------------------------------------------ billing

    async def billing_event_begin(self, provider: str, event_id: str, event_type: str) -> bool:
        async with self._lock:
            existing = self._billing_events.get((provider, event_id))
            if existing is not None and existing[1] in ("processed", "ignored"):
                return False
            self._billing_events[(provider, event_id)] = (event_type, "received")
            return True

    async def billing_event_finish(
        self,
        provider: str,
        event_id: str,
        status: BillingEventStatus,
        user_id: UUID | None,
        error: str | None,
    ) -> None:
        async with self._lock:
            kind = self._billing_events.get((provider, event_id), ("unknown", "received"))[0]
            self._billing_events[(provider, event_id)] = (kind, status)

    def billing_event_status(self, provider: str, event_id: str) -> str | None:
        hit = self._billing_events.get((provider, event_id))
        return hit[1] if hit is not None else None

    async def get_billing_customer(self, user_id: UUID, provider: str) -> str | None:
        return self._customers.get((user_id, provider))

    async def set_billing_customer(self, user_id: UUID, provider: str, customer_id: str) -> None:
        async with self._lock:
            self._customers[(user_id, provider)] = customer_id

    async def find_user_by_customer(self, provider: str, customer_id: str) -> UUID | None:
        return next(
            (u for (u, p), c in self._customers.items() if p == provider and c == customer_id),
            None,
        )

    async def upsert_subscription(self, record: SubscriptionRecord) -> None:
        async with self._lock:
            key = (record.provider, record.subscription_id)
            existing = self._subscriptions.get(key)
            if existing is not None:
                record.id = existing.id
                if existing.user_id != record.user_id:
                    raise ValueError("subscription belongs to another user")
            record.updated_at = utcnow()
            self._subscriptions[key] = record

    async def find_subscription(
        self, provider: str, subscription_id: str
    ) -> SubscriptionRecord | None:
        return self._subscriptions.get((provider, subscription_id))

    async def list_subscriptions(self, user_id: UUID) -> list[SubscriptionRecord]:
        return sorted(
            (s for s in self._subscriptions.values() if s.user_id == user_id),
            key=lambda s: s.updated_at,
            reverse=True,
        )

    # ------------------------------------------------------------------ quota holds

    async def quota_reserve(
        self,
        user_id: UUID,
        metric: str,
        counted: tuple[str, ...],
        since: datetime,
        units: float,
        limit: float,
    ) -> UUID | None:
        async with self._lock:
            used = sum(
                e.units
                for e in self._usage
                if e.user_id == user_id and e.metric in counted and e.created_at >= since
            )
            held = sum(
                u for (uid, m, u, _) in self._quota_holds.values() if uid == user_id and m == metric
            )
            if used + held + units > limit:
                return None
            hold_id = uuid4()
            self._quota_holds[hold_id] = (user_id, metric, units, utcnow())
            return hold_id

    async def quota_release(self, hold_id: UUID) -> None:
        async with self._lock:
            self._quota_holds.pop(hold_id, None)

    async def quota_held(self, user_id: UUID, metric: str) -> float:
        return sum(
            u for (uid, m, u, _) in self._quota_holds.values() if uid == user_id and m == metric
        )

    async def quota_sweep(self, older_than: datetime) -> int:
        async with self._lock:
            stale = [h for h, (_, _, _, at) in self._quota_holds.items() if at < older_than]
            for h in stale:
                del self._quota_holds[h]
            return len(stale)
