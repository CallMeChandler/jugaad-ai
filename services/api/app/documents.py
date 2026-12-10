"""Document ingestion: validation, private object storage, isolated parsing,
chunking and (optional) embedding.

Accepted: PDF, DOCX, TXT, MD up to `max_upload_bytes`. Validation uses magic
bytes, not the client-declared MIME type. DOCX archives containing macros
(vbaProject.bin) or a macro-enabled content type are rejected. Nothing is fetched
from URLs inside documents.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import resource
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID, uuid4, uuid5

from app.ai.embedding_service import EmbeddingService
from app.ai.retrieval import ParsedSection, chunk_sections
from app.errors import ApiError
from app.integrations.github import Snapshot, line_windows
from app.observability import get_logger
from app.storage.base import Repository
from app.storage.models import ChunkRecord, DocumentRecord, document_object_key, utcnow

log = get_logger("documents")

DocKind = Literal["pdf", "docx", "md", "txt"]
DocType = Literal["resume", "job_description", "notes", "other"]
PARSE_TIMEOUT_S = 20.0
PARSE_MEMORY_BYTES = 512 * 1024 * 1024
PARSE_CPU_SECONDS = 15
_API_ROOT = Path(__file__).resolve().parents[1]
_DEMO_NS = UUID("9b1f0c52-0d8f-4f7b-8f0e-77b9d5a0c111")
_REPO_CHUNK_NS = UUID("3c0b6a7e-6d43-4b8e-9a51-2f4f3f1d0e21")


class ObjectStore(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...
    async def get(self, key: str) -> bytes | None: ...
    async def delete(self, key: str) -> None: ...


class MemoryObjectStore:
    """Fixture-mode private object store (process memory only)."""

    def __init__(self, max_total_bytes: int = 200 * 1024 * 1024) -> None:
        self._objects: dict[str, bytes] = {}
        self._max = max_total_bytes

    async def put(self, key: str, data: bytes) -> None:
        if sum(len(v) for v in self._objects.values()) + len(data) > self._max:
            raise ApiError(507, "storage_full", "Local fixture storage is full.", retryable=False)
        self._objects[key] = data

    async def get(self, key: str) -> bytes | None:
        return self._objects.get(key)

    async def delete(self, key: str) -> None:
        self._objects.pop(key, None)


_OBJECT_KEY = re.compile(
    r"^users/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"/documents/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


class FileObjectStore:
    """Private on-disk object store (Postgres storage mode, single host).

    Keys are validated against the exact `users/<uuid>/documents/<uuid>` shape, so
    no path traversal is possible; directories are 0700 and files 0600. Writes are
    atomic (temp file + rename). Use an encrypted volume for the root in production.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        if not _OBJECT_KEY.fullmatch(key):
            raise ValueError("invalid object key")
        return self.root / key

    def _put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        old = os.umask(0o077)
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            os.umask(old)

    def _get(self, key: str) -> bytes | None:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None

    def _delete(self, key: str) -> None:
        path = self._path(key)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        with contextlib.suppress(OSError):  # remove now-empty parent dirs
            path.parent.rmdir()
            path.parent.parent.rmdir()

    async def put(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(self._put, key, data)

    async def get(self, key: str) -> bytes | None:
        return await asyncio.to_thread(self._get, key)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._delete, key)


def sniff_kind(filename: str, data: bytes) -> DocKind:
    """Determine type from content (magic bytes), cross-checked with the extension."""
    ext = Path(filename).suffix.lower()
    if data.startswith(b"%PDF-"):
        if ext != ".pdf":
            raise ApiError(415, "type_mismatch", "File content does not match its extension.")
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        if ext != ".docx":
            raise ApiError(415, "unsupported_type", "Archives are not accepted.")
        _check_docx(data)
        return "docx"
    if ext in (".md", ".markdown", ".txt"):
        if b"\x00" in data[:8192]:
            raise ApiError(415, "unsupported_type", "Binary content is not a text document.")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ApiError(415, "invalid_encoding", "Text files must be UTF-8.") from exc
        return "md" if ext != ".txt" else "txt"
    raise ApiError(415, "unsupported_type", "Supported types: PDF, DOCX, TXT, MD.")


def _check_docx(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if len(names) > 2000:
                raise ApiError(415, "unsupported_type", "Document archive is too complex.")
            total = sum(i.file_size for i in z.infolist())
            if total > 100 * 1024 * 1024:
                raise ApiError(415, "unsupported_type", "Document expands too large.")
            if "word/document.xml" not in names:
                raise ApiError(415, "unsupported_type", "Not a Word document.")
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise ApiError(415, "macros_rejected", "Documents with macros are not accepted.")
            ct = z.read("[Content_Types].xml").decode("utf-8", "replace")
            if "macroEnabled" in ct:
                raise ApiError(415, "macros_rejected", "Macro-enabled documents are not accepted.")
    except zipfile.BadZipFile as exc:
        raise ApiError(415, "unsupported_type", "Corrupt document archive.") from exc
    except KeyError as exc:
        raise ApiError(415, "unsupported_type", "Not a Word document.") from exc


def _limit_child() -> None:  # pragma: no cover - runs in the child process
    resource.setrlimit(resource.RLIMIT_AS, (PARSE_MEMORY_BYTES, PARSE_MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (PARSE_CPU_SECONDS, PARSE_CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


async def parse_isolated(kind: DocKind, data: bytes) -> tuple[list[ParsedSection], int | None]:
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(_API_ROOT), "LANG": "C.UTF-8"}
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        f"import sys; sys.path.insert(0, {str(_API_ROOT)!r}); "
        "from app.parsing_worker import main; main()",
        kind,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
        cwd=str(_API_ROOT),
        preexec_fn=_limit_child,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), timeout=PARSE_TIMEOUT_S)
    except TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise ApiError(422, "parse_timeout", "Parsing took too long.") from exc
    if proc.returncode != 0 or not out:
        raise ApiError(422, "parse_failed", "The document could not be parsed.")
    try:
        result = json.loads(out)
    except json.JSONDecodeError as exc:
        raise ApiError(422, "parse_failed", "The document could not be parsed.") from exc
    if "error" in result:
        raise ApiError(422, str(result["error"])[:40], "The document could not be parsed.")
    sections = [
        ParsedSection(tuple(s["heading_path"]), s["text"], s["location"])
        for s in result["sections"]
    ]
    return sections, result.get("page_count")


class DocumentService:
    def __init__(
        self,
        repo: Repository,
        store: ObjectStore,
        embeddings: EmbeddingService | None,
        max_bytes: int,
    ) -> None:
        self.repo = repo
        self.store = store
        self.embeddings = embeddings
        self.max_bytes = max_bytes

    async def ingest(
        self,
        user_id: UUID,
        filename: str,
        doc_type: DocType,
        data: bytes,
        *,
        document_id: UUID | None = None,
        synthetic: bool = False,
    ) -> DocumentRecord:
        if not data:
            raise ApiError(422, "empty_file", "The file is empty.")
        if len(data) > self.max_bytes:
            raise ApiError(413, "file_too_large", "Files are limited to 20 MB.")
        safe_name = Path(filename).name[:120] or "document"
        kind = sniff_kind(safe_name, data)
        doc = DocumentRecord(
            id=document_id or uuid4(),
            user_id=user_id,
            filename=safe_name,
            doc_type=doc_type,
            mime={
                "pdf": "application/pdf",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "md": "text/markdown",
                "txt": "text/plain",
            }[kind],
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            parse_status="parsing",
            synthetic=synthetic,
        )
        await self.repo.create_document(doc)
        await self.store.put(self.object_key(doc), data)
        try:
            sections, pages = await parse_isolated(kind, data)
            chunks = chunk_sections(user_id, doc.id, sections)
            if not chunks:
                raise ApiError(422, "no_text", "No extractable text found (scanned PDF?).")
            if self.embeddings is not None:
                vectors = await self.embeddings.embed(
                    [c.section + "\n" + c.text for c in chunks],
                    user_id=user_id,
                    session_id=None,
                    purpose="document",
                )
                if vectors is None:
                    log.info("document_keyword_only", document_id=str(doc.id))
                else:
                    for c, v in zip(chunks, vectors, strict=True):
                        c.embedding = v
                        c.embedding_model = self.embeddings.model
            await self.repo.replace_chunks(user_id, doc.id, chunks)
            doc.parse_status = "ready"
            doc.page_count = pages
            doc.chunk_count = len(chunks)
        except ApiError as exc:
            doc.parse_status = "failed"
            doc.error = exc.code
        await self.repo.update_document(doc)
        log.info("document_ingested", document_id=str(doc.id), status=doc.parse_status)
        return doc

    async def store_repository(
        self, user_id: UUID, snapshot: Snapshot, existing: DocumentRecord | None = None
    ) -> DocumentRecord:
        """Index an imported repository snapshot as one `repository` document.

        Only chunks (60-line windows, location `path:Lx-Ly`) are stored; no copy of
        the repository is kept in the object store. Re-import replaces the chunks
        and updates the commit in `source`.
        """
        if not snapshot.files:
            raise ApiError(422, "no_text", "No importable text files were found.")
        source = {
            "kind": "github",
            "repo": snapshot.repo,
            "ref": snapshot.ref,
            "commit": snapshot.commit,
            "html_url": snapshot.html_url,
            "files_indexed": len(snapshot.files),
            "files_skipped": sum(snapshot.skipped.values()),
            "truncated": snapshot.truncated,
        }
        size = sum(len(f.text.encode()) for f in snapshot.files)
        if existing is None:
            doc = DocumentRecord(
                id=uuid4(),
                user_id=user_id,
                filename=snapshot.repo[:120],
                doc_type="repository",
                mime="application/vnd.jugaad.repository",
                size=size,
                sha256=snapshot.commit[:64].ljust(64, "0"),
                parse_status="parsing",
                source=source,
            )
            await self.repo.create_document(doc)
        else:
            doc = existing
            doc.parse_status, doc.size, doc.source = "parsing", size, source
            doc.sha256 = snapshot.commit[:64].ljust(64, "0")
            await self.repo.update_document(doc)
        chunks: list[ChunkRecord] = []
        for f in snapshot.files:
            for first, last, text in line_windows(f.text):
                ordinal = len(chunks)
                chunks.append(
                    ChunkRecord(
                        id=uuid5(_REPO_CHUNK_NS, f"{doc.id}:{snapshot.commit}:{ordinal}"),
                        document_id=doc.id,
                        user_id=user_id,
                        ordinal=ordinal,
                        section=f.path,
                        location=f"{f.path}:L{first}-L{last}",
                        text=text,
                    )
                )
        if self.embeddings is not None:
            vectors = await self.embeddings.embed(
                [c.section + "\n" + c.text for c in chunks],
                user_id=user_id,
                session_id=None,
                purpose="document",
            )
            if vectors is not None:
                for c, v in zip(chunks, vectors, strict=True):
                    c.embedding = v
                    c.embedding_model = self.embeddings.model
        await self.repo.replace_chunks(user_id, doc.id, chunks)
        doc.parse_status, doc.chunk_count, doc.error = "ready", len(chunks), None
        await self.repo.update_document(doc)
        log.info("repository_indexed", document_id=str(doc.id), chunks=len(chunks))
        return doc

    @staticmethod
    def object_key(doc: DocumentRecord) -> str:
        return document_object_key(doc.user_id, doc.id)

    async def delete(self, user_id: UUID, document_id: UUID) -> bool:
        """Delete the record, chunks and session links atomically; the stored
        original is removed by a deletion job (tried now, retried until done)."""
        if not await self.repo.delete_document(user_id, document_id):
            return False
        await self.process_deletions()
        return True

    async def process_deletions(self, now: datetime | None = None, limit: int = 100) -> int:
        now = now or utcnow()
        done = 0
        for job in await self.repo.due_deletions(now, limit):
            try:
                await self.store.delete(job.target_id)
            except Exception as exc:  # retried with backoff; never blocks the request
                backoff = timedelta(seconds=min(3600, 30 * 2**job.attempts))
                await self.repo.finish_deletion(job.id, type(exc).__name__, now + backoff)
                log.warning("deletion_job_failed", job_id=str(job.id), attempts=job.attempts + 1)
                continue
            await self.repo.finish_deletion(job.id, None, None)
            done += 1
        return done

    async def seed_demo(self, user_id: UUID) -> list[UUID]:
        """Synthetic resume + JD for the local demo user (idempotent)."""
        from app.fixtures import profile_text

        ids: list[UUID] = []
        for name, doc_type in (
            ("resume-synthetic.md", "resume"),
            ("jd-backend-engineer.md", "job_description"),
        ):
            doc_id = uuid5(_DEMO_NS, f"{user_id}:{name}")
            if await self.repo.get_document(user_id, doc_id) is None:
                await self.ingest(
                    user_id,
                    name,
                    doc_type,  # type: ignore[arg-type]
                    profile_text(name).encode("utf-8"),
                    document_id=doc_id,
                    synthetic=True,
                )
            ids.append(doc_id)
        return ids
