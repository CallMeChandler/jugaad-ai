"""Repository, object store and budget-ledger selection from settings."""

from __future__ import annotations

from app.budget import BudgetStore, MemoryBudgetStore
from app.config import Settings
from app.documents import FileObjectStore, MemoryObjectStore, ObjectStore
from app.storage.base import Repository
from app.storage.memory import MemoryRepository


def build_storage(settings: Settings) -> tuple[Repository, ObjectStore, BudgetStore]:
    if settings.storage == "memory":
        return MemoryRepository(), MemoryObjectStore(), MemoryBudgetStore()
    from app.storage.postgres import PostgresBudgetStore, PostgresRepository

    repo = PostgresRepository.from_url(
        settings.database_url_value, settings.database_pool_size, settings.database_timeout_s
    )
    return repo, FileObjectStore(settings.object_store_dir), PostgresBudgetStore(repo.engine)
