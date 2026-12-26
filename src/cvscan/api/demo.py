"""The public demo: a read-only API over a prepared store, with no way to change it or spend money.

`CVSCAN_DEMO=1` turns it on. The demo is meant to be published to anyone, so what it serves is
decided by an allow-list rather than a deny-list, checked in two steps that `cvscan.api.main` wires
up together:

1. Before routing, a middleware refuses every method but `GET`. Nothing with a body is read, so an
   upload is refused before a byte of it is parsed.
2. After routing, an app-wide dependency refuses a `GET` unless the route actually *selected* --
   not merely one whose shape the path resembles -- is listed in `DEMO_READS`.

A route added later is therefore refused in a demo until somebody decides it belongs on this list:
forgetting it costs a 403, never a write or a model call.

Every route listed reads the store and nothing else. None of them calls a model or the network: the
similar-candidates ranking reads stored vectors and computes none, and every route that runs a model
is a `POST`. Reading what was prepared -- research, interviews, conversations, saved positions --
still works, since that is the point of the demo.
"""

from __future__ import annotations

import os
from collections.abc import Iterable

from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute, Match, Route
from starlette.types import Scope

#: The variable that turns the demo on, and the values it takes.
DEMO_FLAG = "CVSCAN_DEMO"
_ON = frozenset({"1", "true", "yes", "on"})
_OFF = frozenset({"", "0", "false", "no", "off"})

#: Said by every refusal, and by `GET /capabilities` for each feature the demo turns off.
REFUSAL = (
    "This is a read-only demo over sample CVs: it changes nothing and calls no model. "
    "Run cvscan yourself to ingest your own CVs and use every feature."
)

#: Route templates, as the routers spell them, whose `GET` a demo serves. Everything else -- every
#: other method, and every other route -- is refused.
DEMO_READS: frozenset[str] = frozenset(
    {
        # The store's own reads.
        "/health",
        "/candidates",
        "/candidates/{candidate_id}",
        "/candidates/{candidate_id}/pdf",
        "/candidates/{candidate_id}/tags",
        "/candidates/{candidate_id}/lines",
        "/candidates/{candidate_id}/documents",
        "/candidates/{candidate_id}/documents/{digest}",
        "/candidates.csv",
        "/table",
        "/tags",
        "/facets",
        "/duplicates",
        "/institutions/resolve",
        "/employment",
        # What was prepared for the demo.
        "/candidates/{candidate_id}/research/versions",
        "/candidates/{candidate_id}/research",
        "/candidates/{candidate_id}/interview/versions",
        "/candidates/{candidate_id}/interview/basis",
        "/candidates/{candidate_id}/interview",
        "/candidates/{candidate_id}/similar",
        "/embeddings",
        "/chats",
        "/chat-groups",
        "/chats/{session_id}",
        "/saved-positions",
        "/saved-positions/{position_id}",
        # How the deployment is set up and what the scores mean.
        "/capabilities",
        "/positions",
        "/fields-of-work",
        "/scoring",
        # Whether to show a sign-in form: a demo never has accounts.
        "/auth/status",
    }
)

#: The routes FastAPI itself adds, which are not behind the route check (they are not `APIRoute`s):
#: the schema pages, which describe the shape of the data and never any of it.
SCHEMA_PAGES: frozenset[str] = frozenset({"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})

#: The one method a demo serves.
READ_METHOD = "GET"


def demo_enabled() -> bool:
    """Whether this deployment is the public demo. Raises on a value that is neither on nor off.

    A typo in a flag whose whole job is to refuse writes must not quietly leave them allowed, so an
    unknown value stops the boot (the settings are read in the app's lifespan) instead of meaning off.
    """
    value = (os.environ.get(DEMO_FLAG) or "").strip().casefold()
    if value in _ON:
        return True
    if value in _OFF:
        return False
    raise ValueError(f"{DEMO_FLAG}={value!r} is neither on (1, true, yes, on) nor off (0, false, no, off)")


def _behind_the_route_check(route: BaseRoute) -> bool:
    """Whether every request this route takes passes `refuse_unlisted_reads`: a FastAPI route, or a
    router included by FastAPI holding nothing else. Anything else -- a plain route, a mount, a host,
    an included router holding one of those, or a kind of route this does not know -- is not."""
    if isinstance(route, APIRoute):
        return True
    # FastAPI keeps an included router as a route of its own that holds the original. Read by
    # attribute because the wrapper's class is private; if FastAPI changes it, this answers False
    # and the demo refuses every read -- closed, not open.
    included = getattr(route, "original_router", None)
    return isinstance(included, APIRouter) and all(_behind_the_route_check(one) for one in included.routes)


def _schema_page(route: BaseRoute) -> bool:
    """FastAPI's own schema pages: plain routes at those paths. A mount at `/docs` is not one."""
    return type(route) is Route and route.path in SCHEMA_PAGES


def unlisted_plain_route(routes: Iterable[BaseRoute], scope: Scope) -> bool:
    """Whether a route the dependency cannot see would take this request: anything but a FastAPI
    route or the schema pages, whatever its kind. Asked before routing; a demo refuses such a
    request rather than letting a handler nobody listed run."""
    for route in routes:
        if _behind_the_route_check(route) or _schema_page(route):
            continue
        match, _ = route.matches(scope)
        if match is not Match.NONE:
            return True
    return False


def listed(method: str, route_path: str) -> bool:
    """Whether a demo serves this method on the route that was selected for the request."""
    return method.upper() == READ_METHOD and route_path in DEMO_READS
