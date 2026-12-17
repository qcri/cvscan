"""The FastAPI application: construction, the token check, the liveness probe, and the routers.

Routes live in `cvscan.api.routes`, one module per resource; they are included here in the order
the schema lists them.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..store import Store
from .deps import StoreDep, get_settings
from .routes import (
    candidates,
    capabilities,
    chat,
    documents,
    export,
    ingest,
    interviews,
    meta,
    positions,
    research,
    scholar,
    similar,
    tags,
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
    Store(settings.db, create_parents=False)
    yield


app = FastAPI(
    title="cvscan",
    version="0.1.0",
    summary="Ingest PDF CVs, score education and experience, filter and search.",
    description=(
        "Every filter on `GET /candidates` maps onto one field of the same query model the "
        "CLI uses, so the CLI, the API and the web app built on it filter on the same fields."
    ),
    lifespan=lifespan,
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


@app.get("/health", tags=["meta"], summary="Liveness and store size")
def health(store: StoreDep) -> dict[str, object]:
    return {"status": "ok", "candidates": store.count(), "database": str(store.path)}


# Included in this order so the OpenAPI schema -- and so `/docs` -- lists the routes as it always
# has: `/health` first, then the candidates and what hangs off them, and `/capabilities` last.
for module in (candidates, tags, meta, ingest, research, documents, interviews, similar, chat, scholar, capabilities):
    app.include_router(module.router)
# After the rest: what a client needs to present candidates, for the web front end.
app.include_router(views.router)
app.include_router(words.router)
app.include_router(positions.router)
app.include_router(export.router)
