"""Operator path for an account deletion request when the user cannot sign in.

  uv run python scripts/admin_delete_account.py --subject '<issuer-scoped subject>' --yes

Verify the requester's identity through the identity provider first (docs/SUPPORT.md).
Runs the same AccountService.delete as `DELETE /v1/me`, against the storage configured
in the environment. Live runtimes in a running API process are not reachable from
here; they end on their own and their writes are no-ops once the rows are gone.
Prints only counts, never content.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from uuid import uuid5

from app.account import AccountService
from app.config import Settings
from app.errors import ApiError
from app.main import build_deps
from app.storage.memory import _USER_NS


async def run(subject: str) -> int:
    settings = Settings()
    if settings.storage != "postgres":
        print("Refusing: storage is not postgres (nothing persistent to delete).", file=sys.stderr)
        return 2
    deps = build_deps(settings)
    try:
        user = await deps.repo.get_user(uuid5(_USER_NS, subject))
        if user is None or user.external_subject != subject:
            print("No account for that subject.", file=sys.stderr)
            return 1
        try:
            out = await AccountService(deps).delete(user)
        except ApiError as exc:
            print(f"Refused: {exc.code}: {exc.message}", file=sys.stderr)
            return 1
        print(json.dumps(out.model_dump(), indent=2))
        return 0
    finally:
        await deps.github.aclose()
        await deps.billing.aclose()
        await deps.repo.aclose()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", required=True, help="external subject (issuer-scoped)")
    ap.add_argument("--yes", action="store_true", help="confirm permanent deletion")
    args = ap.parse_args()
    if not args.yes:
        print("Add --yes to confirm permanent deletion.", file=sys.stderr)
        return 2
    return asyncio.run(run(args.subject))


if __name__ == "__main__":
    raise SystemExit(main())
