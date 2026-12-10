"""Account-wide export and deletion (PRD P10, release blocker 3).

Export bundles everything the service holds about one user, without secrets.
Deletion revokes the GitHub grant, stops the user's live runtimes, then
hard-deletes the user and every owned row in one transaction; stored document
originals are removed by the deletion worker (`deletion_jobs`, retried).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from app.api.documents import to_out as document_out
from app.api.sessions import to_out as session_out
from app.billing.service import ENTITLED
from app.contracts.api import AccountDeleted
from app.deps import Deps
from app.errors import ApiError
from app.observability import get_logger
from app.runs import to_out as run_out
from app.storage.models import UserRecord

log = get_logger(__name__)

EXPORT_FORMAT = "jugaad-account-export"
EXPORT_VERSION = 1
_PAGE = 100
MAX_EXPORT_SESSIONS = 5_000

RETAINED_AFTER_DELETION = [
    "Payment-provider event IDs and types (no content), for financial reconciliation.",
    "Invoices and payment records held by the payment provider under its own policy.",
    "Operational logs and metrics, which never contain content, until they expire.",
]


class AccountService:
    def __init__(self, deps: Deps) -> None:
        self.deps = deps

    async def export(self, user: UserRecord) -> dict[str, Any]:
        deps, uid = self.deps, user.id
        mode = deps.settings.provider_mode
        sessions: list[dict[str, Any]] = []
        cursor: str | None = None
        while len(sessions) < MAX_EXPORT_SESSIONS:
            page = await deps.repo.list_sessions(uid, _PAGE, cursor)
            for rec in page:
                content = await deps.repo.get_content(uid, rec.id)
                sessions.append(
                    {
                        "session": session_out(rec, mode).model_dump(mode="json"),
                        "content": None
                        if content is None
                        else {
                            "segments": content.segments,
                            "questions": content.questions,
                            "answers": content.answers,
                            "review": content.review,
                        },
                    }
                )
            if len(page) < _PAGE:
                break
            cursor = page[-1].created_at.isoformat()

        documents: list[dict[str, Any]] = []
        for doc in await deps.repo.list_documents(uid):
            chunks = await deps.repo.list_chunks(uid, [doc.id])
            documents.append(
                {
                    "document": document_out(doc).model_dump(mode="json"),
                    "extracted_text": [
                        {
                            "ordinal": c.ordinal,
                            "section": c.section,
                            "location": c.location,
                            "text": c.text,
                        }
                        for c in sorted(chunks, key=lambda c: c.ordinal)
                    ],
                }
            )

        github = (
            None
            if deps.settings.github == "disabled"
            else (await deps.github.status(uid)).model_dump(mode="json")
        )
        subs = await deps.repo.list_subscriptions(uid)
        runs = await deps.repo.list_runs(uid)
        return {
            "format": EXPORT_FORMAT,
            "version": EXPORT_VERSION,
            "exported_at": datetime.now(UTC).isoformat(),
            "account": {
                "id": str(uid),
                "display_name": user.display_name,
                "plan": user.plan,
                "created_at": user.created_at.isoformat(),
                "preferences": user.preferences,
            },
            "usage": (await deps.usage.quota(uid, user.plan)).model_dump(mode="json"),
            "sessions": sessions,
            "sessions_truncated": len(sessions) >= MAX_EXPORT_SESSIONS,
            "documents": documents,
            "code_runs": [run_out(r).model_dump(mode="json") for r in runs],
            "github": github,
            "subscriptions": [
                {
                    "provider": s.provider,
                    "plan": s.plan,
                    "status": s.status,
                    "cancel_at_period_end": s.cancel_at_period_end,
                    "current_period_end": s.current_period_end.isoformat()
                    if s.current_period_end
                    else None,
                }
                for s in subs
            ],
            "notes": [
                "Unsaved sessions keep no transcript or answers, so they appear without content.",
                "Code runs store only a hash of the code, never the code itself.",
                "Uploaded originals are not included; their extracted text is.",
                "Access tokens and keys are never exported.",
            ],
        }

    async def delete(self, user: UserRecord) -> AccountDeleted:
        deps, uid = self.deps, user.id
        subs = await deps.repo.list_subscriptions(uid)
        if any(s.status in ENTITLED and not s.cancel_at_period_end for s in subs):
            raise ApiError(
                409,
                "subscription_active",
                "Cancel your subscription in Plan & usage before deleting the account.",
            )

        github: Literal["revoked", "not_confirmed", "not_connected"] = "not_connected"
        if deps.settings.github != "disabled" and await deps.repo.get_github(uid) is not None:
            github = "revoked" if await deps.github.disconnect(uid) else "not_confirmed"

        # Stop live work first so nothing writes after the rows are gone.
        for runtime in deps.manager.runtimes_for(uid):
            sid = runtime.record.id
            await deps.manager.discard(sid)
            deps.snapshots.drop_session(sid)
            deps.practice.drop(sid)

        session_ids = await self._all_session_ids(uid)
        for sid in session_ids:
            deps.snapshots.drop_session(sid)
            deps.practice.drop(sid)
        documents = len(await deps.repo.list_documents(uid))
        queued = await deps.repo.delete_user(uid)
        log.info(
            "account_deleted",
            user_id=str(uid),
            session_count=len(session_ids),
            document_count=documents,
            github=github,
        )
        return AccountDeleted(
            sessions_deleted=len(session_ids),
            documents_deleted=documents,
            originals_queued=queued,
            github=github,
            retained=RETAINED_AFTER_DELETION,
        )

    async def _all_session_ids(self, uid: UUID) -> list[UUID]:
        ids: list[UUID] = []
        cursor: str | None = None
        while True:
            page = await self.deps.repo.list_sessions(uid, _PAGE, cursor)
            ids.extend(r.id for r in page)
            if len(page) < _PAGE:
                return ids
            cursor = page[-1].created_at.isoformat()
