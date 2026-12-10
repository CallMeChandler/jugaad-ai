"""M9/M10 routes: code runs, GitHub, provider preferences, BYOK, billing."""

from __future__ import annotations

import html
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Form, Header, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.documents import DocumentOut
from app.api.documents import to_out as document_out
from app.auth import CurrentPrincipal
from app.billing.service import MockProvider
from app.byok import ByokRejected
from app.contracts.api import Preferences
from app.contracts.platform import (
    BillingOut,
    ByokIn,
    ByokStatus,
    CheckoutCreate,
    GitHubImport,
    GitHubRepoList,
    GitHubStatus,
    RedirectOut,
    RunCapabilities,
    RunCreate,
    RunOut,
)
from app.deps import Deps
from app.errors import ApiError, not_found
from app.runs import to_out as run_out

router = APIRouter()

IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", max_length=128, pattern=r"^[A-Za-z0-9_\-:.]+$")
]


def _deps(request: Request) -> Deps:
    deps: Deps = request.app.state.deps
    return deps


# ---------------------------------------------------------------- code runs (M9)


@router.get("/v1/runs/capabilities", tags=["runs"])
async def run_capabilities(principal: CurrentPrincipal, request: Request) -> RunCapabilities:
    return await _deps(request).runs.capabilities()


@router.post("/v1/runs", status_code=201, tags=["runs"])
async def create_run(
    body: RunCreate,
    principal: CurrentPrincipal,
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Run code the user typed, in the isolated runner. Never model-generated code."""
    deps = _deps(request)
    user = principal.user
    if idempotency_key:
        prior = await deps.repo.idempotent_get(user.id, "runs.create", idempotency_key)
        if prior is not None:
            existing = await deps.repo.get_run(user.id, UUID(str(prior)))
            if existing is not None:
                return run_out(existing)
    mode = None
    if body.session_id is not None:
        session = await deps.repo.get_session(user.id, body.session_id)
        if session is None:
            raise not_found("session")
        mode = session.mode
    deps.limiter.check("run", user.id, deps.settings.runs_per_minute, 60)
    record = await deps.runs.create(user.id, user.plan, body, mode)
    if idempotency_key:
        await deps.repo.idempotent_put(user.id, "runs.create", idempotency_key, str(record.id))
    return run_out(record)


@router.get("/v1/runs/{run_id}", tags=["runs"])
async def get_run(run_id: UUID, principal: CurrentPrincipal, request: Request) -> RunOut:
    return run_out(await _deps(request).runs.get(principal.user.id, run_id))


# ---------------------------------------------------------------- GitHub (M9)


@router.get("/v1/integrations/github", tags=["integrations"])
async def github_status(principal: CurrentPrincipal, request: Request) -> GitHubStatus:
    return await _deps(request).github.status(principal.user.id)


@router.post("/v1/integrations/github/connect", tags=["integrations"])
async def github_connect(principal: CurrentPrincipal, request: Request) -> GitHubStatus:
    deps = _deps(request)
    deps.limiter.check("github_connect", principal.user.id, 10, 3600)
    return await deps.github.start(principal.user.id)


@router.post("/v1/integrations/github/poll", tags=["integrations"])
async def github_poll(principal: CurrentPrincipal, request: Request) -> GitHubStatus:
    return await _deps(request).github.poll(principal.user.id)


@router.delete("/v1/integrations/github", tags=["integrations"])
async def github_disconnect(principal: CurrentPrincipal, request: Request) -> GitHubStatus:
    deps = _deps(request)
    confirmed = await deps.github.disconnect(principal.user.id)
    status = await deps.github.status(principal.user.id)
    if not confirmed:
        status.message = (
            "Stored tokens were deleted, but GitHub did not confirm the revocation. "
            "Review authorized apps on github.com."
        )
    return status


@router.get("/v1/integrations/github/repos", tags=["integrations"])
async def github_repos(principal: CurrentPrincipal, request: Request) -> GitHubRepoList:
    return GitHubRepoList(items=await _deps(request).github.repos(principal.user.id))


@router.post("/v1/integrations/github/import", status_code=201, tags=["integrations"])
async def github_import(
    body: GitHubImport, principal: CurrentPrincipal, request: Request
) -> DocumentOut:
    deps = _deps(request)
    user_id = principal.user.id
    deps.limiter.check("github_import", user_id, deps.settings.github_imports_per_hour, 3600)
    snapshot = await deps.github.snapshot(user_id, body.repo, body.ref)
    existing = next(
        (
            d
            for d in await deps.repo.list_documents(user_id)
            if d.doc_type == "repository"
            and d.source
            and d.source.get("repo") == body.repo
            and d.source.get("ref") == snapshot.ref
        ),
        None,
    )
    doc = await deps.documents.store_repository(user_id, snapshot, existing)
    return document_out(doc)


@router.post("/v1/documents/{document_id}/reindex", tags=["documents"])
async def reindex_document(
    document_id: UUID, principal: CurrentPrincipal, request: Request
) -> DocumentOut:
    deps = _deps(request)
    user_id = principal.user.id
    doc = await deps.repo.get_document(user_id, document_id)
    if doc is None:
        raise not_found("document")
    if doc.doc_type != "repository" or not doc.source:
        raise ApiError(409, "not_reindexable", "Only imported repositories can be re-indexed.")
    deps.limiter.check("github_import", user_id, deps.settings.github_imports_per_hour, 3600)
    snapshot = await deps.github.snapshot(
        user_id, str(doc.source["repo"]), str(doc.source.get("ref") or "") or None
    )
    return document_out(await deps.documents.store_repository(user_id, snapshot, doc))


# ---------------------------------------------------------------- preferences / BYOK (M9)


@router.put("/v1/me/preferences", tags=["account"])
async def put_preferences(
    body: Preferences, principal: CurrentPrincipal, request: Request
) -> Preferences:
    deps = _deps(request)
    await deps.repo.update_preferences(principal.user.id, body.model_dump())
    # Live sessions read preferences from their user object: update them too.
    for runtime in deps.manager.runtimes_for(principal.user.id):
        runtime.user.preferences = body.model_dump()
    return body


async def _live_session(deps: Deps, user_id: UUID, session_id: UUID) -> None:
    if await deps.repo.get_session(user_id, session_id) is None:
        raise not_found("session")


@router.get("/v1/sessions/{session_id}/byok", tags=["sessions"])
async def byok_status(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> ByokStatus:
    deps = _deps(request)
    await _live_session(deps, principal.user.id, session_id)
    return ByokStatus(
        provider=deps.byok.status(session_id, principal.user.id), available=deps.byok.providers
    )


@router.put("/v1/sessions/{session_id}/byok", tags=["sessions"])
async def byok_put(
    session_id: UUID, body: ByokIn, principal: CurrentPrincipal, request: Request
) -> ByokStatus:
    """Hold the user's own provider key in memory for this session only."""
    deps = _deps(request)
    await _live_session(deps, principal.user.id, session_id)
    try:
        await deps.byok.put(session_id, principal.user.id, body.provider, body.api_key)
    except ByokRejected as exc:
        message = (
            "Your own key cannot be used on this server."
            if str(exc) == "byok_unavailable"
            else "That does not look like a valid key for this provider."
        )
        raise ApiError(422, str(exc), message) from None
    return ByokStatus(provider=body.provider, available=deps.byok.providers)


@router.delete("/v1/sessions/{session_id}/byok", tags=["sessions"])
async def byok_delete(
    session_id: UUID, principal: CurrentPrincipal, request: Request
) -> ByokStatus:
    deps = _deps(request)
    await _live_session(deps, principal.user.id, session_id)
    if deps.byok.status(session_id, principal.user.id) is not None:
        await deps.byok.clear(session_id)
    return ByokStatus(provider=None, available=deps.byok.providers)


# ---------------------------------------------------------------- billing (M10)


@router.get("/v1/billing", tags=["billing"])
async def billing(principal: CurrentPrincipal, request: Request) -> BillingOut:
    return await _deps(request).billing.overview(principal.user)


@router.post("/v1/billing/checkout", tags=["billing"])
async def billing_checkout(
    body: CheckoutCreate, principal: CurrentPrincipal, request: Request
) -> RedirectOut:
    deps = _deps(request)
    deps.limiter.check("billing", principal.user.id, 20, 3600)
    return RedirectOut(url=await deps.billing.checkout(principal.user, body.plan))


@router.post("/v1/billing/portal", tags=["billing"])
async def billing_portal(principal: CurrentPrincipal, request: Request) -> RedirectOut:
    deps = _deps(request)
    deps.limiter.check("billing", principal.user.id, 20, 3600)
    return RedirectOut(url=await deps.billing.portal(principal.user))


@router.post("/v1/billing/webhook/{provider}", tags=["billing"], include_in_schema=False)
async def billing_webhook(
    provider: Literal["stripe", "mock"],
    request: Request,
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
) -> dict[str, str]:
    deps = _deps(request)
    payload = await request.body()  # raw bytes: verified before parsing
    outcome = await deps.billing.handle_webhook(provider, payload, stripe_signature)
    return {"received": outcome}


# -- mock pages (billing=mock only; local/test environments) ----------------------


def _page_csp(return_url: str) -> str:
    # form-action also governs the post-submit redirect back to the configured app.
    parts = urlsplit(return_url)
    back = f"{parts.scheme}://{parts.netloc}"
    return f"default-src 'none'; style-src 'unsafe-inline'; form-action 'self' {back}"


def _mock(deps: Deps) -> MockProvider:
    provider = deps.billing.provider
    if not isinstance(provider, MockProvider):
        raise not_found("page")
    return provider


def _page(title: str, body: str, return_url: str) -> HTMLResponse:
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem;
color:#1b1b1f}}.banner{{background:#fff4d6;border:1px solid #c99a2e;padding:.75rem 1rem;
border-radius:.5rem}}button{{font:inherit;padding:.6rem 1.2rem;margin:.25rem .5rem .25rem 0;
border-radius:.4rem;border:1px solid #444;cursor:pointer}}button.primary{{background:#1f4fd1;
color:#fff;border-color:#1f4fd1}}
button:focus-visible{{outline:3px solid #f0a500;outline-offset:2px}}
</style></head><body><main><h1>{html.escape(title)}</h1>
<p class="banner" role="note"><strong>Mock billing.</strong> No payment is taken and no
card details are requested. This page simulates a payment provider for local development.</p>
{body}</main></body></html>"""
    return HTMLResponse(doc, headers={"Content-Security-Policy": _page_csp(return_url)})


@router.get("/v1/billing/mock/checkout", include_in_schema=False)
async def mock_checkout_page(
    request: Request, token: Annotated[str, Query(max_length=4096)]
) -> HTMLResponse:
    data = _mock(_deps(request)).read_token(token)
    if data.get("a") != "checkout":
        raise ApiError(403, "invalid_token", "This link is invalid.")
    plan = html.escape(str(data.get("p")))
    t = html.escape(token)
    return _page(
        f"Subscribe to {plan.title()} (mock)",
        f"""<p>Simulate the result of a checkout for the <strong>{plan}</strong> plan.</p>
<form method="post" action="/v1/billing/mock/checkout">
<input type="hidden" name="token" value="{t}">
<button class="primary" name="action" value="pay">Simulate successful payment</button>
<button name="action" value="cancel">Cancel</button></form>""",
        _deps(request).settings.billing_return_url,
    )


@router.post("/v1/billing/mock/checkout", include_in_schema=False)
async def mock_checkout_submit(
    request: Request,
    token: Annotated[str, Form(max_length=4096)],
    action: Annotated[Literal["pay", "cancel"], Form()],
) -> Response:
    deps = _deps(request)
    provider = _mock(deps)
    data = provider.read_token(token)
    if data.get("a") != "checkout":
        raise ApiError(403, "invalid_token", "This link is invalid.")
    if action == "cancel":
        return RedirectResponse(str(data["no"]), status_code=303)
    payload, signature = provider.simulate_checkout(str(data["c"]), str(data["price"]))
    # Delivered through the same verified webhook path a real provider would use.
    await deps.billing.handle_webhook("mock", payload, signature)
    return RedirectResponse(str(data["ok"]), status_code=303)


@router.get("/v1/billing/mock/portal", include_in_schema=False)
async def mock_portal_page(
    request: Request, token: Annotated[str, Query(max_length=4096)]
) -> HTMLResponse:
    provider = _mock(_deps(request))
    data = provider.read_token(token)
    if data.get("a") != "portal":
        raise ApiError(403, "invalid_token", "This link is invalid.")
    t = html.escape(token)
    rows = []
    for sub in provider.customer_subscriptions(str(data["c"])):
        sid = html.escape(str(sub["id"]))
        price = html.escape(str(sub["items"]["data"][0]["price"]["id"]))
        status = html.escape(str(sub["status"]))
        button = (
            f'<button name="sub" value="{sid}">Cancel this subscription</button>'
            if sub["status"] != "canceled"
            else ""
        )
        rows.append(f"<li>{price} — {status} {button}</li>")
    items = "".join(rows) or "<li>No subscriptions.</li>"
    back = html.escape(str(data["r"]))
    return _page(
        "Manage subscription (mock)",
        f"""<form method="post" action="/v1/billing/mock/portal">
<input type="hidden" name="token" value="{t}"><ul>{items}</ul></form>
<p><a href="{back}">Return to Jugaad</a></p>""",
        _deps(request).settings.billing_return_url,
    )


@router.post("/v1/billing/mock/portal", include_in_schema=False)
async def mock_portal_submit(
    request: Request,
    token: Annotated[str, Form(max_length=4096)],
    sub: Annotated[str, Form(max_length=64)],
) -> Response:
    deps = _deps(request)
    provider = _mock(deps)
    data = provider.read_token(token)
    if data.get("a") != "portal":
        raise ApiError(403, "invalid_token", "This link is invalid.")
    owned = {s["id"] for s in provider.customer_subscriptions(str(data["c"]))}
    if sub not in owned:
        raise not_found("subscription")
    payload, signature = provider.simulate_cancel(sub)
    await deps.billing.handle_webhook("mock", payload, signature)
    return RedirectResponse(str(data["r"]), status_code=303)
