"""Postgres-only guarantees: migrations, schema drift, DB-enforced tenancy, privacy.

Skipped unless JUGAAD_TEST_DATABASE_URL is set (see tests/conftest.py).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.storage import schema as t
from app.storage.postgres import PostgresRepository
from tests.conftest import migrate, pg_fresh
from tests.test_repository import document, session

pytestmark = pytest.mark.postgres


@pytest.fixture
async def repo() -> AsyncIterator[PostgresRepository]:
    url = await asyncio.to_thread(pg_fresh)
    r = PostgresRepository.from_url(url)
    try:
        yield r
    finally:
        await r.aclose()


async def test_migrated_schema_matches_code(repo: PostgresRepository) -> None:
    async with repo.engine.connect() as conn:

        def diff(sync_conn: object) -> list[object]:
            ctx = MigrationContext.configure(sync_conn, opts={"compare_type": True})  # type: ignore[arg-type]
            return list(compare_metadata(ctx, t.metadata))

        assert await conn.run_sync(diff) == []
        assert (
            await conn.scalar(text("SELECT version_num FROM alembic_version")) == t.SCHEMA_REVISION
        )
    assert await repo.ready() is True


async def test_downgrade_and_upgrade_round_trip() -> None:
    url = await asyncio.to_thread(pg_fresh)

    def cycle() -> None:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.attributes["database_url"] = url
        command.downgrade(cfg, "base")
        migrate(url)

    await asyncio.to_thread(cycle)
    r = PostgresRepository.from_url(url)
    try:
        assert await r.ready() is True
    finally:
        await r.aclose()


async def test_0002_backfills_existing_sessions_as_coaching() -> None:
    url = await asyncio.to_thread(pg_fresh)

    def to(revision: str) -> None:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.attributes["database_url"] = url
        command.downgrade(cfg, revision)

    await asyncio.to_thread(to, "0001")
    r = PostgresRepository.from_url(url)
    uid, sid = uuid4(), uuid4()
    try:
        async with r.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (id, external_subject, display_name) VALUES (:u, 's', 'S')"
                ),
                {"u": uid},
            )
            await conn.execute(
                text(
                    "INSERT INTO sessions (id, user_id, mode, status, role, language, "
                    "answer_length, default_style, code_language, save_content, auto_suggest, "
                    "retention_days) VALUES (:s, :u, 'practice', 'ended', 'Dev', 'en', "
                    "'medium', 'quick', 'python', false, false, 30)"
                ),
                {"s": sid, "u": uid},
            )
        await asyncio.to_thread(migrate, url)
        async with r.engine.connect() as conn:
            flow = await conn.scalar(text("SELECT flow FROM sessions WHERE id = :s"), {"s": sid})
        assert flow == "coaching"
        async with r.engine.begin() as conn:
            with pytest.raises(IntegrityError):
                await conn.execute(
                    text("UPDATE sessions SET flow = 'other' WHERE id = :s"), {"s": sid}
                )
    finally:
        await r.aclose()


async def test_ready_is_false_on_schema_mismatch(repo: PostgresRepository) -> None:
    async with repo.engine.begin() as conn:
        await conn.execute(text("UPDATE alembic_version SET version_num = 'old'"))
    try:
        assert await repo.ready() is False
    finally:
        async with repo.engine.begin() as conn:
            await conn.execute(
                text("UPDATE alembic_version SET version_num = :v"), {"v": t.SCHEMA_REVISION}
            )


async def test_database_rejects_cross_tenant_links(repo: PostgresRepository) -> None:
    alice = (await repo.get_or_create_user("test|alice", "Alice")).id
    bob = (await repo.get_or_create_user("test|bob", "Bob")).id
    bobs_doc = await repo.create_document(document(bob))
    s = await repo.create_session(session(alice))
    # Bypass the repository: even raw SQL cannot attach Bob's document to Alice's session
    # or Bob's chunk rows to Alice's document.
    with pytest.raises(IntegrityError):
        async with repo.engine.begin() as conn:
            await conn.execute(
                t.session_documents.insert().values(
                    session_id=s.id, document_id=bobs_doc.id, user_id=alice, position=0
                )
            )
    with pytest.raises(IntegrityError):
        async with repo.engine.begin() as conn:
            await conn.execute(
                t.document_chunks.insert().values(
                    id=uuid4(),
                    document_id=bobs_doc.id,
                    user_id=alice,
                    ordinal=0,
                    section="x",
                    location="x",
                    text="x",
                )
            )
    # And the repository silently drops a foreign document instead of linking it.
    s.document_ids = [bobs_doc.id]
    await repo.update_session(s)
    assert (await repo.get_session(alice, s.id)).document_ids == []


async def test_unsaved_job_description_is_never_written(repo: PostgresRepository) -> None:
    alice = (await repo.get_or_create_user("test|alice", "Alice")).id
    unsaved = await repo.create_session(session(alice, job_description="Secret JD"))
    saved = await repo.create_session(session(alice, job_description="Kept JD", save_content=True))
    async with repo.engine.connect() as conn:
        stored = dict(
            (await conn.execute(select(t.sessions.c.id, t.sessions.c.job_description))).all()
        )
    assert stored[unsaved.id] is None, "unsaved content must not reach the database"
    assert stored[saved.id] == "Kept JD"
    # The live process still has it for answering.
    assert (await repo.get_session(alice, unsaved.id)).job_description == "Secret JD"
    # A new process (fresh repository) does not.
    other = PostgresRepository(repo.engine)
    assert (await other.get_session(alice, unsaved.id)).job_description is None


async def test_user_delete_cascades_everything(repo: PostgresRepository) -> None:
    from tests.test_repository import segment

    alice = (await repo.get_or_create_user("test|alice", "Alice")).id
    doc = await repo.create_document(document(alice))
    s = await repo.create_session(session(alice, document_ids=[doc.id], save_content=True))
    await repo.append_content(alice, s.id, "segment", segment(1))
    async with repo.engine.begin() as conn:
        await conn.execute(t.users.delete().where(t.users.c.id == alice))
        for table in (t.sessions, t.documents, t.session_documents, t.transcript_segments):
            n = await conn.scalar(select(text("count(*)")).select_from(table))
            assert n == 0, table.name


def test_test_database_guard() -> None:
    import tests.conftest as c

    original = c.PG_URL
    try:
        c.PG_URL = "postgresql+asyncpg://u@/production?host=/tmp"
        with pytest.raises(RuntimeError, match="_test"):
            c._require_pg()
    finally:
        c.PG_URL = original
