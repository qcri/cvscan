"""The FastAPI application: construction, the token check, the liveness probe, and the routers.

Routes live in `cvscan.api.routes`, one module per resource; they are included here in the order
the schema lists them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..accounts import Actor
from ..store import Store
from ..store.generation import StaleWork
from ..store.hold_check import OnHold
from .access import ACCOUNTS_MISSING, Access, declare, enforce_access
from .demo import READ_METHOD, REFUSAL, listed, unlisted_plain_route
from .deps import StoreDep, get_settings, get_store
from .routes import (
    accounts,
    candidates,
    capabilities,
    cases,
    chat,
    documents,
    erasures,
    export,
    ingest,
    interviews,
    meta,
    positions,
    research,
    retention,
    scholar,
    similar,
    sso,
    stages,
    tags,
    templates,
    units,
    views,
    words,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Resolve settings and open the store before serving, so a bad deployment fails the boot.

    Without this, `CVSCAN_EFFORT=medum` or a `CVSCAN_DB` under a directory that does not exist
    starts cleanly and then fails every request -- live from the outside, useless in fact.
    """
    settings = get_settings()
    store = Store(settings.db, create_parents=False)
    task = None
    if not settings.demo:
        # Before the first request: a database restored from before an erasure, or an erasure a
        # crash interrupted, must not be served as if it were current.
        await asyncio.to_thread(_recover, store)
        task = asyncio.create_task(_housekeeping(store))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


logger = logging.getLogger(__name__)

#: Erasures the API finishes on its own are recorded as the service's.
SERVICE_ACTOR = Actor("service")

#: How often the API finishes erasures and deletes managed files nothing refers to.
HOUSEKEEPING_EVERY = 24 * 60 * 60
#: How soon a housekeeping step that failed is tried again.
HOUSEKEEPING_RETRY = 60 * 60
#: Startup recovery: how many attempts, and the pause before each retry (a database briefly locked
#: by another process starting at the same moment is not a reason to refuse to start).
RECOVERY_PAUSES = (2, 10)


def _recover(store: Store) -> None:
    """Apply every journalled erasure this database lacks, or refuse to start. A failure that
    persists (an unreadable journal, a missing key, an entry that cannot be applied) stops the boot
    with the reason: serving the database as it is could bring an erased person back."""
    for pause in (*RECOVERY_PAUSES, None):
        try:
            store.reapply_erasures(actor=SERVICE_ACTOR)
            return
        except Exception:
            if pause is None:
                raise
            logger.warning("erasure recovery failed at startup; trying again in %ss", pause, exc_info=True)
            time.sleep(pause)


async def _housekeeping(store: Store) -> None:
    """Daily, after the startup recovery: finish erasures a hold has deferred, delete files the
    database no longer refers to, and run retention when it is due. Each step on its own: one failing
    does not stop the others, and a failure is logged and retried within the hour, never allowed to
    stop the server."""
    first = True
    while True:
        failed = False
        if not first:
            try:
                await asyncio.to_thread(store.reapply_erasures, actor=SERVICE_ACTOR)
            except Exception:
                logger.exception("re-applying erasures failed")
                failed = True
        first = False
        try:
            collected = await asyncio.to_thread(store.settle_pending)
            # A file that could not be deleted, or one still too young to be, is personal data still
            # on disk: tried again within the hour, not tomorrow.
            failed = failed or bool(collected.failed or collected.deferred)
        except Exception:
            logger.exception("settling erasures' pending files failed")
            failed = True
        try:
            # Due once a day, claimed in the database: of several API processes, one runs it.
            await asyncio.to_thread(store.retention_catch_up, actor=SERVICE_ACTOR)
            # A run that stopped part way, here or in a process that died, is due again within the
            # hour: looked at again soon, not tomorrow.
            failed = failed or await asyncio.to_thread(store.retention_unfinished)
        except Exception:
            logger.exception("the retention run failed")
            failed = True
        await asyncio.sleep(HOUSEKEEPING_RETRY if failed else HOUSEKEEPING_EVERY)


def refuse_unlisted_reads(request: Request) -> None:
    """In the public demo, refuse a GET unless the route it was routed to is on the demo's list.

    The second of the demo's two checks, on every route the app holds (an app-wide dependency), and
    on the route actually selected rather than on the path's shape: a new route whose path happens
    to look like a listed one is still refused until it is listed itself.
    """
    if not get_settings().demo:
        return
    route = request.scope.get("route")
    if not listed(request.method, getattr(route, "path", "")):
        raise HTTPException(status_code=403, detail=REFUSAL)


app = FastAPI(
    title="cvscan",
    version="0.1.0",
    summary="Ingest PDF CVs, score education and experience, filter and search.",
    description=(
        "Every filter on `GET /candidates` maps onto one field of the same query model the "
        "CLI uses, so the CLI, the API and the web app built on it filter on the same fields."
    ),
    lifespan=lifespan,
    # The demo's check first: a demo refuses an unlisted route before anything reads the store.
    dependencies=[Depends(refuse_unlisted_reads), Depends(enforce_access)],
)


#: Paths reachable without the token when one is set. `/health` so a container health check and a
#: load balancer keep working, and the schema pages so the interactive docs still open -- they
#: describe the shape of the data, never any of it.
OPEN_PATHS = frozenset({"/health", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})


@app.middleware("http")
async def require_token(request: Request, call_next):
    """Reject anything without the shared secret, once one is configured.

    A middleware rather than a per-route dependency so a route added later cannot forget it: the
    default is protected and the exemptions are listed above. Compared with `compare_digest`, since
    a token check that returns early on the first wrong byte tells an attacker how far they got.

    This is one shared secret, not user accounts: enough to keep a service holding candidates'
    contact details off the open network, and not a substitute for a proxy that authenticates
    people if this is ever exposed beyond a trusted network.
    """
    token = get_settings().api_token
    if token and request.url.path not in OPEN_PATHS:
        supplied = request.headers.get("x-api-token", "")
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        if not (supplied and secrets.compare_digest(supplied, token)):
            return JSONResponse(
                status_code=401,
                content={"detail": "This service requires a token. Send it as `Authorization: Bearer <token>`."},
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(request)


@app.middleware("http")
async def refuse_in_demo(request: Request, call_next):
    """In the public demo, refuse every method but GET, before routing and before a body is read --
    and a GET any route the route check cannot see would answer (a plain route, a mount, a host).

    The first of the demo's two checks (see `cvscan.api.demo`); `refuse_unlisted_reads` is the second.
    A middleware for the reason the token check is one: nothing added later can skip it.
    """
    if get_settings().demo and (
        request.method != READ_METHOD or unlisted_plain_route(app.router.routes, request.scope)
    ):
        return JSONResponse(status_code=403, content={"detail": REFUSAL})
    return await call_next(request)


@app.middleware("http")
async def refuse_an_install_without_its_accounts(request: Request, call_next):
    """With `CVSCAN_ACCOUNTS=required` and no account in the database, refuse everything but the
    health and status checks: a restore from before accounts or a wrong volume, not an open install.

    A middleware, before routing, so the schema pages, unknown paths and redirects are refused too.
    """
    if (
        (request.method, request.url.path) not in {("GET", "/health"), ("GET", "/auth/status")}
        and get_settings().accounts_required
        and not get_store(get_settings()).has_accounts()
    ):
        return JSONResponse(status_code=503, content={"detail": ACCOUNTS_MISSING})
    return await call_next(request)


@app.middleware("http")
async def private_by_default(request: Request, call_next):
    """Mark every response `private, no-store` unless its route chose otherwise.

    What a response holds depends on who asked -- a person's session, or the token -- and neither
    is a credential a shared cache in front of the API knows to key on. Set here, at the API,
    rather than in one front end, so it holds whatever reaches the API.
    """
    response = await call_next(request)
    response.headers.setdefault("cache-control", "private, no-store")
    return response


class RefuseWebSocketsInDemo:
    """In the public demo, close every WebSocket before it opens.

    The app has no WebSocket route, and the HTTP middleware above never sees one: this keeps a route
    added later behind the same default as everything else. Pure ASGI, since that is the only layer
    a WebSocket passes through before its handler.
    """

    def __init__(self, inner: ASGIApp) -> None:
        self.inner = inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket" and get_settings().demo:
            await send({"type": "websocket.close", "code": 1008, "reason": "read-only demo"})
            return
        await self.inner(scope, receive, send)


app.add_middleware(RefuseWebSocketsInDemo)


@app.get("/health", tags=["meta"], summary="Liveness and store size")
def health(store: StoreDep) -> dict[str, object]:
    return {"status": "ok", "candidates": store.count(), "database": str(store.path)}


# Included in this order so the OpenAPI schema -- and so `/docs` -- lists the routes as it always
# has: `/health` first, then the candidates and what hangs off them, and `/capabilities` last.
# Every corpus router is declared staff-only as it is included: admins, staff and the service.
for module in (candidates, tags, meta, ingest, research, documents, interviews, similar, chat, scholar, capabilities):
    app.include_router(declare(module.router, Access.STAFF))
# After the rest: what a client needs to present candidates, for the web front end.
for module in (views, words, positions, export):
    app.include_router(declare(module.router, Access.STAFF))
# Account routes declare their access one by one in `cvscan.api.access.ROUTE_ACCESS`.
app.include_router(accounts.router)
app.include_router(sso.router)
# Hiring workflow routes: likewise declared one by one.
app.include_router(templates.router)
app.include_router(cases.router)
app.include_router(stages.router)
# Units: declared one by one too.
app.include_router(units.router)
# Erasure and legal holds: likewise.
app.include_router(erasures.router)
app.include_router(retention.router)


@app.exception_handler(StaleWork)
def _stale(_request, exc: StaleWork) -> JSONResponse:
    """Slow work a removal (an erasure, a delete) overtook: nothing was saved, and running it again
    is the fix. A conflict, not "not found": the candidate it was about may well still be here."""
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(OnHold)
def _on_hold(_request, exc: OnHold) -> JSONResponse:
    """Any delete refused by a legal hold, from any route: one answer, the same everywhere."""
    return JSONResponse(
        status_code=409, content={"detail": "On legal hold: an admin must release the hold before this can be deleted."}
    )
