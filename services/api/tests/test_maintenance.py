"""Private file object store and the periodic maintenance pass."""

from __future__ import annotations

import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import maintenance
from app.contracts.common import SessionStatus
from app.deps import Deps
from app.documents import FileObjectStore
from app.storage.models import document_object_key
from tests.conftest import ALICE
from tests.test_repository import segment, session


async def test_file_store_is_private_atomic_and_traversal_proof(tmp_path: Path) -> None:
    store = FileObjectStore(tmp_path / "objects")
    key = document_object_key(uuid4(), uuid4())
    await store.put(key, b"secret resume")
    path = tmp_path / "objects" / key
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert await store.get(key) == b"secret resume"
    assert not list(path.parent.glob(".*.tmp")), "no temp files left behind"
    await store.delete(key)
    assert await store.get(key) is None
    await store.delete(key)  # idempotent
    for bad in (
        "../../etc/passwd",
        "users/../../x",
        f"users/{uuid4()}/documents/../../../x",
        "/abs/path",
        f"users/{uuid4()}/documents/{uuid4()}/extra",
    ):
        with pytest.raises(ValueError, match="invalid object key"):
            await store.put(bad, b"x")


def test_maintenance_pass_purges_retention_and_sweeps(
    client_factory: Callable[..., TestClient],
) -> None:
    client = client_factory()
    deps: Deps = client.app.state.deps  # type: ignore[attr-defined]
    me = client.get("/v1/me", headers=ALICE).json()
    from uuid import UUID

    alice = UUID(me["id"])
    now = datetime.now(UTC)

    async def setup() -> None:
        old = await deps.repo.create_session(
            session(
                alice,
                save_content=True,
                retention_days=1,
                status=SessionStatus.ENDED,
                created_at=now - timedelta(days=3),
                ended_at=now - timedelta(days=2),
            )
        )
        await deps.repo.append_content(alice, old.id, "segment", segment(1))
        await deps.budget.store.reserve(now.date(), Decimal("0.5"), Decimal("1"))

    client.portal.call(setup)
    report = client.portal.call(maintenance.run_once, deps, now + timedelta(hours=1))
    assert report.expired_sessions == 1
    assert report.stale_holds == 1
    again = client.portal.call(maintenance.run_once, deps, now + timedelta(hours=1))
    assert (again.expired_sessions, again.stale_holds) == (0, 0)
