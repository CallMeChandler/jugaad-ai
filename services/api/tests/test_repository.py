"""Repository contract: identical behaviour for memory and Postgres storage.

Each test runs twice (`storage` fixture); the Postgres variant is skipped unless
JUGAAD_TEST_DATABASE_URL is set (see tests/conftest.py).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.ai.retrieval import ParsedSection, chunk_sections
from app.contracts.common import AnswerLength, AnswerStyle, SessionMode, SessionStatus
from app.documents import DocumentService
from app.storage.models import (
    ConsentRecord,
    DocumentRecord,
    ExecutionJobRecord,
    GitHubConnectionRecord,
    SessionRecord,
    SubscriptionRecord,
    UsageEventRecord,
    document_object_key,
)
from app.storage.postgres import _consent_record

Storage = tuple[Any, Any, Any]


def session(user_id: UUID, **kw: Any) -> SessionRecord:
    base: dict[str, Any] = {
        "id": uuid4(),
        "user_id": user_id,
        "mode": SessionMode.PRACTICE,
        "status": SessionStatus.CREATED,
        "role": "Backend engineer",
        "company": None,
        "job_description": None,
        "language": "en",
        "answer_length": AnswerLength.MEDIUM,
        "default_style": AnswerStyle.STAR,
        "code_language": "python",
        "document_ids": [],
        "save_content": False,
        "auto_suggest": True,
        "retention_days": 30,
    }
    base.update(kw)
    return SessionRecord(**base)


def document(user_id: UUID, **kw: Any) -> DocumentRecord:
    base: dict[str, Any] = {
        "id": uuid4(),
        "user_id": user_id,
        "filename": "resume.md",
        "doc_type": "resume",
        "mime": "text/markdown",
        "size": 10,
        "sha256": "0" * 64,
        "parse_status": "ready",
    }
    base.update(kw)
    return DocumentRecord(**base)


def segment(i: int, text: str = "hello") -> dict[str, Any]:
    return {
        "segment_id": str(UUID(int=i)),
        "source": "mic",
        "speaker_label": "interviewer",
        "start_ms": i * 1000,
        "end_ms": i * 1000 + 900,
        "revision": 1,
        "text": text,
        "edited": False,
    }


async def two_users(repo: Any) -> tuple[UUID, UUID]:
    alice = await repo.get_or_create_user("test|alice", "Alice")
    bob = await repo.get_or_create_user("test|bob", "Bob")
    return alice.id, bob.id


async def test_presenter_privacy_consent_round_trips(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    record = session(alice, mode=SessionMode.AUTHORIZED_LIVE)
    await repo.create_session(record)
    record.consent = ConsentRecord(
        consent_version="test",
        consented_at=datetime.now(UTC),
        sources=[],
        screen_snapshots=False,
        organizer_permits_ai=True,
        participants_consent=True,
        presenter_privacy=True,
    )
    await repo.update_session(record)
    stored = await repo.get_session(alice, record.id)
    assert stored and stored.consent and stored.consent.presenter_privacy is True


def test_legacy_postgres_consent_defaults_presenter_privacy_to_false() -> None:
    record = _consent_record(
        {
            "consent_version": "test",
            "consented_at": "2026-12-09T12:00:00+00:00",
            "sources": [],
            "screen_snapshots": False,
            "organizer_permits_ai": True,
            "participants_consent": True,
        }
    )
    assert record and record.presenter_privacy is False


async def test_users_are_stable_per_subject(storage: Storage) -> None:
    repo = storage[0]
    a1 = await repo.get_or_create_user("test|alice", "Alice")
    a2 = await repo.get_or_create_user("test|alice", "Renamed")
    assert a1.id == a2.id
    assert (await repo.get_user(a1.id)).external_subject == "test|alice"
    assert await repo.get_user(uuid4()) is None


async def test_tenant_isolation_everywhere(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await two_users(repo)
    doc = await repo.create_document(document(alice))
    chunks = chunk_sections(alice, doc.id, [ParsedSection(("Work",), "Led payments work.", "s1")])
    await repo.replace_chunks(alice, doc.id, chunks)
    s = await repo.create_session(session(alice, document_ids=[doc.id], save_content=True))
    await repo.append_content(alice, s.id, "segment", segment(1))
    await repo.record_usage(UsageEventRecord(alice, s.id, "mock", "stt_seconds", 5.0, "k-alice"))
    await repo.idempotent_put(alice, "sessions.create", "key-1", str(s.id))

    # Bob sees none of it and can change none of it.
    assert await repo.get_session(bob, s.id) is None
    assert await repo.list_sessions(bob, 10, None) == []
    assert await repo.get_content(bob, s.id) is None
    assert await repo.get_document(bob, doc.id) is None
    assert await repo.list_documents(bob) == []
    assert await repo.list_chunks(bob, [doc.id]) == []
    assert await repo.usage_totals(bob, "2000-01-01T00:00:00+00:00") == {}
    assert await repo.idempotent_get(bob, "sessions.create", "key-1") is None
    assert await repo.delete_session(bob, s.id) is False
    assert await repo.delete_document(bob, doc.id) is False
    await repo.append_content(bob, s.id, "segment", segment(2, "injected"))
    hijack = session(bob, id=s.id, role="hijacked")
    await repo.update_session(hijack)
    await repo.replace_chunks(bob, doc.id, [])

    # Alice's data is intact.
    mine = await repo.get_session(alice, s.id)
    assert mine is not None and mine.role == "Backend engineer"
    assert mine.document_ids == [doc.id]
    content = await repo.get_content(alice, s.id)
    assert [x["text"] for x in content.segments] == ["hello"]
    assert len(await repo.list_chunks(alice, [doc.id])) == 1
    assert (await repo.usage_totals(alice, "2000-01-01T00:00:00+00:00"))["stt_seconds"] == 5.0
    with pytest.raises(ValueError, match="ownership"):
        await repo.replace_chunks(bob, doc.id, chunks)  # chunks carry alice's user_id


async def test_unsaved_sessions_never_store_content(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    s = await repo.create_session(session(alice, save_content=False))
    await repo.append_content(alice, s.id, "segment", segment(1))
    await repo.append_content(alice, s.id, "review", {"score": 3})
    assert await repo.get_content(alice, s.id) is None


async def test_content_upsert_keeps_position_and_kinds(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    s = await repo.create_session(session(alice, save_content=True))
    for i in (1, 2, 3):
        await repo.append_content(alice, s.id, "segment", segment(i, f"t{i}"))
    await repo.append_content(alice, s.id, "segment", {**segment(2, "edited"), "revision": 2})
    q = {
        "question_id": str(uuid4()),
        "revision": 1,
        "text": "Why?",
        "confidence": 0.9,
        "kind": "behavioral",
        "origin": "detected",
        "segment_ids": [str(UUID(int=1))],
        "is_follow_up": False,
    }
    a = {
        "answer_id": str(uuid4()),
        "question_id": q["question_id"],
        "revision": 1,
        "markdown": "Because [E1]",
        "sections": [],
        "evidence": [{"evidence_id": "E1", "label": "Resume"}],
        "missing_evidence": [],
        "first_token_ms": 10,
        "latency_ms": 50,
        "usage": {},
    }
    await repo.append_content(alice, s.id, "question", q)
    await repo.append_content(alice, s.id, "answer", a)
    await repo.append_content(alice, s.id, "review", {"rubric_version": "1", "score": 4})
    content = await repo.get_content(alice, s.id)
    assert [x["text"] for x in content.segments] == ["t1", "edited", "t3"]
    assert content.questions == [q]
    assert content.answers == [a]
    assert content.review == {"rubric_version": "1", "score": 4}


async def test_session_listing_paging_and_active_count(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    made = []
    for i in range(5):
        made.append(await repo.create_session(session(alice, created_at=t0 + timedelta(minutes=i))))
    page1 = await repo.list_sessions(alice, 2, None)
    assert [s.id for s in page1] == [made[4].id, made[3].id]
    page2 = await repo.list_sessions(alice, 2, page1[-1].created_at.isoformat())
    assert [s.id for s in page2] == [made[2].id, made[1].id]
    made[0].status = SessionStatus.RUNNING
    await repo.update_session(made[0])
    assert await repo.count_active_sessions(alice) == 1


async def test_document_delete_cascades_and_removes_original(storage: Storage) -> None:
    repo, objects, _ = storage
    alice, _ = await two_users(repo)
    docs = DocumentService(repo, objects, None, 1024 * 1024)
    doc = await docs.ingest(alice, "notes.md", "notes", b"# Work\n\nBuilt a ledger service.\n")
    assert doc.parse_status == "ready"
    key = document_object_key(alice, doc.id)
    assert await objects.get(key) is not None
    s = await repo.create_session(session(alice, document_ids=[doc.id]))
    assert await docs.delete(alice, doc.id) is True
    assert await repo.get_document(alice, doc.id) is None
    assert await repo.list_chunks(alice, [doc.id]) == []
    assert (await repo.get_session(alice, s.id)).document_ids == []
    assert await objects.get(key) is None, "original upload must be gone"
    assert await repo.due_deletions(datetime.now(UTC) + timedelta(days=1), 10) == []


async def test_failed_object_deletion_is_retried(storage: Storage) -> None:
    repo, objects, _ = storage
    alice, _ = await two_users(repo)
    docs = DocumentService(repo, objects, None, 1024 * 1024)
    doc = await docs.ingest(alice, "notes.md", "notes", b"# Work\n\nBuilt a ledger service.\n")
    real_delete = objects.delete
    calls = 0

    async def flaky(key: str) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("disk busy")
        await real_delete(key)

    objects.delete = flaky
    assert await docs.delete(alice, doc.id) is True  # the request succeeds regardless
    key = document_object_key(alice, doc.id)
    assert await objects.get(key) is not None
    later = datetime.now(UTC) + timedelta(hours=2)
    assert await docs.process_deletions(later) == 1
    assert await objects.get(key) is None


async def test_session_delete_removes_content(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    s = await repo.create_session(session(alice, save_content=True))
    await repo.append_content(alice, s.id, "segment", segment(1))
    assert await repo.delete_session(alice, s.id) is True
    assert await repo.get_session(alice, s.id) is None
    assert await repo.get_content(alice, s.id) is None


async def test_retention_purges_only_expired_content(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    now = datetime.now(UTC)
    old = await repo.create_session(
        session(
            alice,
            save_content=True,
            retention_days=30,
            job_description="Pasted JD",
            created_at=now - timedelta(days=40),
            ended_at=now - timedelta(days=31),
            status=SessionStatus.ENDED,
        )
    )
    fresh = await repo.create_session(
        session(alice, save_content=True, retention_days=30, created_at=now - timedelta(days=2))
    )
    for s in (old, fresh):
        await repo.append_content(alice, s.id, "segment", segment(1))
    await repo.idempotent_put(alice, "scope", "k", "v")

    report = await repo.purge_expired(now)
    assert report.expired_sessions == 1
    assert await repo.get_content(alice, old.id) is None
    kept = await repo.get_session(alice, old.id)
    assert kept is not None and kept.job_description is None  # metadata stays for history
    assert await repo.get_content(alice, fresh.id) is not None
    assert (await repo.purge_expired(now)).expired_sessions == 0  # idempotent
    # Idempotency keys expire after 24 h.
    assert (await repo.purge_expired(now + timedelta(days=2))).idempotency_keys == 1
    assert await repo.idempotent_get(alice, "scope", "k") is None


async def test_usage_events_are_idempotent(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    e = UsageEventRecord(alice, None, "mock", "llm_input_tokens", 100.0, "same-key")
    assert await repo.record_usage(e) is True
    assert (
        await repo.record_usage(
            UsageEventRecord(alice, None, "mock", "llm_input_tokens", 100.0, "same-key")
        )
        is False
    )
    await repo.record_usage(UsageEventRecord(alice, None, "mock", "llm_input_tokens", 50.0, "k2"))
    assert (await repo.usage_totals(alice, "2000-01-01T00:00:00+00:00")) == {
        "llm_input_tokens": 150.0
    }


async def test_embeddings_round_trip(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    doc = await repo.create_document(document(alice))
    chunks = chunk_sections(
        alice, doc.id, [ParsedSection(("A",), "first", "s1"), ParsedSection(("B",), "second", "s2")]
    )
    chunks[0].embedding, chunks[0].embedding_model = [0.25, -0.5, 1.0], "emb-test"
    await repo.replace_chunks(alice, doc.id, chunks)
    got = await repo.list_chunks(alice, [doc.id])
    assert [c.ordinal for c in got] == [0, 1]
    assert got[0].embedding == pytest.approx([0.25, -0.5, 1.0])
    assert got[0].embedding_model == "emb-test"
    assert got[1].embedding is None and got[1].embedding_model is None


# ---------------------------------------------------------------- M9 / M10 additions


async def test_preferences_plan_and_document_source(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    await repo.update_preferences(alice, {"allow_provider_fallback": True})
    await repo.set_plan(alice, "pro")
    user = await repo.get_user(alice)
    assert user.preferences == {"allow_provider_fallback": True}
    assert user.plan == "pro"
    src = {"kind": "github", "repo": "o/r", "commit": "a" * 40}
    doc = await repo.create_document(document(alice, doc_type="repository", source=src))
    assert (await repo.get_document(alice, doc.id)).source == src
    doc.source = {**src, "commit": "b" * 40}
    await repo.update_document(doc)
    assert (await repo.get_document(alice, doc.id)).source["commit"] == "b" * 40


async def test_runs_are_tenant_scoped_and_expire(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await two_users(repo)
    s = await repo.create_session(session(alice))
    now = datetime.now(UTC)
    run = ExecutionJobRecord(
        id=uuid4(),
        user_id=alice,
        session_id=s.id,
        language="python",
        status="queued",
        code_sha256="c" * 64,
        test_count=1,
        expires_at=now + timedelta(hours=1),
    )
    await repo.create_run(run)
    assert await repo.count_active_runs(alice) == 1
    assert await repo.get_run(bob, run.id) is None
    hijack = ExecutionJobRecord(**{**_fields(run), "user_id": bob, "status": "completed"})
    await repo.update_run(hijack)
    assert (await repo.get_run(alice, run.id)).status == "queued"
    run.status, run.result, run.runner_ms = "completed", {"status": "passed"}, 42
    await repo.update_run(run)
    got = await repo.get_run(alice, run.id)
    assert (got.status, got.result, got.runner_ms) == ("completed", {"status": "passed"}, 42)
    assert await repo.count_active_runs(alice) == 0
    expired = ExecutionJobRecord(
        **{**_fields(run), "id": uuid4(), "expires_at": now - timedelta(seconds=1)}
    )
    await repo.create_run(expired)
    report = await repo.purge_expired(now)
    assert report.expired_runs == 1
    assert await repo.get_run(alice, expired.id) is None
    assert await repo.get_run(alice, run.id) is not None
    # Deleting the session removes its runs.
    assert await repo.delete_session(alice, s.id) is True
    assert await repo.get_run(alice, run.id) is None


def _fields(rec: Any) -> dict[str, Any]:
    return {f: getattr(rec, f) for f in rec.__slots__}


async def test_github_connection_round_trip(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await two_users(repo)
    assert await repo.get_github(alice) is None
    rec = GitHubConnectionRecord(user_id=alice, status="pending", device_code_ct=b"\x01ct")
    await repo.put_github(rec)
    rec.status, rec.login, rec.token_ct = "active", "octo", b"\x02tok"
    await repo.put_github(rec)
    got = await repo.get_github(alice)
    assert (got.status, got.login, got.token_ct) == ("active", "octo", b"\x02tok")
    assert await repo.get_github(bob) is None
    await repo.delete_github(alice)
    assert await repo.get_github(alice) is None


async def test_billing_events_dedupe_and_retry_failed(storage: Storage) -> None:
    repo = storage[0]
    alice, _ = await two_users(repo)
    assert await repo.billing_event_begin("mock", "evt_1", "invoice.paid") is True
    await repo.billing_event_finish("mock", "evt_1", "processed", alice, None)
    assert await repo.billing_event_begin("mock", "evt_1", "invoice.paid") is False
    assert await repo.billing_event_begin("mock", "evt_2", "invoice.paid") is True
    await repo.billing_event_finish("mock", "evt_2", "failed", None, "boom")
    assert await repo.billing_event_begin("mock", "evt_2", "invoice.paid") is True


async def test_billing_customers_and_subscriptions_are_per_user(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await two_users(repo)
    await repo.set_billing_customer(alice, "mock", "cus_a")
    assert await repo.get_billing_customer(alice, "mock") == "cus_a"
    assert await repo.get_billing_customer(bob, "mock") is None
    assert await repo.find_user_by_customer("mock", "cus_a") == alice
    sub = SubscriptionRecord(
        id=uuid4(),
        user_id=alice,
        provider="mock",
        customer_id="cus_a",
        subscription_id="sub_1",
        plan="pro",
        status="active",
    )
    await repo.upsert_subscription(sub)
    sub.status = "canceled"
    await repo.upsert_subscription(sub)
    assert (await repo.find_subscription("mock", "sub_1")).status == "canceled"
    assert [s.subscription_id for s in await repo.list_subscriptions(alice)] == ["sub_1"]
    assert await repo.list_subscriptions(bob) == []
    stolen = SubscriptionRecord(**{**_fields(sub), "id": uuid4(), "user_id": bob})
    with pytest.raises(ValueError, match="another user"):
        await repo.upsert_subscription(stolen)
    assert (await repo.find_subscription("mock", "sub_1")).user_id == alice


async def test_global_active_session_count(storage: Storage) -> None:
    repo = storage[0]
    alice, bob = await two_users(repo)
    before = await repo.count_active_sessions_global()
    await repo.create_session(session(alice))  # created, not active
    await repo.create_session(session(alice, status=SessionStatus.RUNNING))
    await repo.create_session(session(bob, status=SessionStatus.PAUSED))
    assert await repo.count_active_sessions_global() == before + 2


async def test_delete_user_removes_every_owned_row(storage: Storage) -> None:
    """Release blocker 3: account deletion across sessions, content, documents, chunks,
    usage, runs, GitHub, billing mapping, quota holds and idempotency keys."""
    repo, objects, _ = storage
    alice, bob = await two_users(repo)
    docs = DocumentService(repo, objects, None, 1024 * 1024)
    seeded: dict[UUID, UUID] = {}
    for uid in (alice, bob):
        s = await repo.create_session(session(uid, save_content=True))
        await repo.append_content(uid, s.id, "segment", segment(1, "private words"))
        doc = await docs.ingest(uid, "notes.md", "notes", b"# Work\n\nBuilt a ledger.\n")
        await repo.record_usage(
            UsageEventRecord(
                id=uuid4(),
                user_id=uid,
                session_id=s.id,
                provider="mock",
                metric="llm_input_tokens",
                units=10,
                idempotency_key=f"u-{uid}",
            )
        )
        await repo.idempotent_put(uid, "runs", "k", {"x": 1})
        await repo.create_run(
            ExecutionJobRecord(
                id=uuid4(),
                user_id=uid,
                session_id=s.id,
                language="python",
                status="passed",
                code_sha256="c" * 64,
                test_count=1,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        await repo.put_github(GitHubConnectionRecord(user_id=uid, status="active", token_ct=b"t"))
        await repo.set_billing_customer(uid, "mock", f"cus_{uid}")
        await repo.quota_reserve(
            uid, "llm_tokens", ("llm_tokens",), datetime.now(UTC) - timedelta(days=1), 5, 1000
        )
        seeded[uid] = doc.id
    assert await repo.billing_event_begin("mock", "evt_keep", "invoice.paid") is True
    await repo.billing_event_finish("mock", "evt_keep", "processed", alice, None)

    assert await repo.delete_user(alice) == 1
    assert await repo.delete_user(alice) == 0  # idempotent
    assert await repo.get_user(alice) is None
    assert await repo.list_sessions(alice, 10, None) == []
    assert await repo.list_documents(alice) == []
    assert await repo.list_chunks(alice, [seeded[alice]]) == []
    assert await repo.usage_totals(alice, "2000-01-01T00:00:00+00:00") == {}
    assert await repo.idempotent_get(alice, "runs", "k") is None
    assert await repo.list_runs(alice) == []
    assert await repo.get_github(alice) is None
    assert await repo.get_billing_customer(alice, "mock") is None
    assert await repo.quota_held(alice, "llm_tokens") == 0
    # Provider event ids are kept for reconciliation (dedupe still works).
    assert await repo.billing_event_begin("mock", "evt_keep", "invoice.paid") is False
    # The stored original is queued for the deletion worker.
    jobs = await repo.due_deletions(datetime.now(UTC) + timedelta(seconds=1), 10)
    assert [j.target_id for j in jobs] == [document_object_key(alice, seeded[alice])]

    # Bob keeps everything.
    assert len(await repo.list_sessions(bob, 10, None)) == 1
    assert [d.id for d in await repo.list_documents(bob)] == [seeded[bob]]
    assert await repo.list_chunks(bob, [seeded[bob]]) != []
    assert await repo.get_github(bob) is not None
    assert await repo.quota_held(bob, "llm_tokens") == 5

    if repo.kind == "postgres":
        from sqlalchemy import func, select

        from app.storage import schema as t

        keep = {"billing_events", "deletion_jobs"}
        async with repo.engine.connect() as conn:
            for table in t.metadata.sorted_tables:
                if "user_id" not in table.c or table.name in keep:
                    continue
                n = await conn.scalar(
                    select(func.count()).select_from(table).where(table.c.user_id == alice)
                )
                assert n == 0, f"{table.name} still has rows for the deleted user"
