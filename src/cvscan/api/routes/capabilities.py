"""Which optional features this deployment has configured."""

from __future__ import annotations

import os

from fastapi import APIRouter

from ... import profiles
from ...chat import confined
from ...extract import (
    Backend,
    build_reviewer,
)
from ...research import lookup_enabled as research_enabled
from ...research import why_not_ready as why_no_research
from ...scholar import LOOKUP_FLAG as SCHOLAR_FLAG
from ...scholar import lookup_enabled
from ...similar import Vectorise
from ...websearch import API_KEY_ENV as SEARCH_KEY_ENV
from ..demo import REFUSAL
from ..deps import (
    ChatSettingsDep,
    EmbedderDep,
    Settings,
    SettingsDep,
)
from ..schemas import (
    Capabilities,
    Capability,
)

router = APIRouter()


def embedding_capability(embed: Vectorise) -> Capability:
    """Whether vectors can be asked for. A test's stand-in, with no settings of its own, counts as set up."""
    if not getattr(embed, "configured", True):
        # Only the live `Embedder` can be unconfigured, and it says why; `Vectorise` is just a callable.
        return Capability(ready=False, detail=embed.why_not_ready())  # type: ignore[attr-defined]
    return Capability(
        ready=True,
        detail=f"{getattr(embed, 'model', '') or 'a model'} at {getattr(embed, 'endpoint', '') or 'a service'}",
    )


def interview_capability(settings: Settings) -> Capability:
    """An interview is three calls to the extraction model, so a sidecar-only store cannot run one.

    Whether a credential resolves is not guessed at, for the reason `research.lookup_enabled` gives:
    a run without one fails with a sentence, which the surfaces show.
    """
    if settings.backend is Backend.sidecar:
        return Capability(
            ready=False,
            detail="A virtual interview needs a model, and this deployment is sidecar-only "
            "(CVSCAN_BACKEND=sidecar), which never calls one.",
        )
    return Capability(ready=True, detail=f"{settings.model} · three model calls a run")


def demo_capabilities() -> Capabilities:
    """The public demo: everything that would change the store or call a model is off, saying why.

    Reported off whatever the deployment holds, since the demo refuses those routes regardless (see
    `cvscan.api.demo`), and a client offering a button that can only answer 403 would be wrong.
    Featured is a reading of the store, so it stays as the profiles file says.
    """
    off = Capability(ready=False, detail=REFUSAL)
    return Capabilities(
        extraction=off,
        reviews=off,
        server_side_ingest=off,
        chat=off,
        research=off,
        web_search=off,
        embeddings=off,
        interview=off,
        scholar=off,
        featured=Capability(ready=profiles.FEATURED.enabled, detail=profiles.FEATURED.describe()),
        demo=True,
    )


@router.get("/capabilities", tags=["meta"], summary="Which optional features this deployment has")
def capabilities(settings: SettingsDep, chat: ChatSettingsDep, embed: EmbedderDep) -> Capabilities:
    """What is configured, not what is reachable.

    Every one of these needs a service that could be down at the moment it is asked, and probing
    them all on a capabilities call would be a handful of network round trips per request -- so this
    reports how the deployment is set up, and the routes themselves answer 502 when a service that
    is configured does not respond. Worth asking before offering somebody a button: each of these
    features answers 409 with the same sentence when it is not configured at all.
    """
    if settings.demo:
        return demo_capabilities()
    extraction = settings.backend is not Backend.sidecar
    reviews = build_reviewer() is not None
    return Capabilities(
        extraction=Capability(
            ready=extraction,
            detail=f"{settings.backend.value} · {settings.model}"
            if extraction
            else "CVSCAN_BACKEND=sidecar: this deployment reads pre-extracted sidecars and never calls a model",
        ),
        reviews=Capability(
            ready=reviews,
            detail="the assessment and interview questions are written at ingest"
            if reviews
            else "turned off (CVSCAN_ANALYSIS=0)",
        ),
        server_side_ingest=Capability(
            ready=settings.cv_root is not None,
            detail=str(settings.cv_root)
            if settings.cv_root
            else "CVSCAN_CV_ROOT is unset, so POST /ingest/path is off",
        ),
        chat=Capability(
            ready=chat.ready,
            detail=f"{chat.model} · {'sandboxed' if confined() else 'not sandboxed'}"
            if chat.ready
            else chat.why_not_ready(),
        ),
        research=Capability(
            ready=research_enabled(),
            detail="web search and a model to judge what it finds" if research_enabled() else why_no_research(),
        ),
        web_search=Capability(
            ready=bool(os.environ.get(SEARCH_KEY_ENV)),
            detail="configured" if os.environ.get(SEARCH_KEY_ENV) else f"{SEARCH_KEY_ENV} is unset",
        ),
        embeddings=embedding_capability(embed),
        interview=interview_capability(settings),
        scholar=Capability(
            ready=lookup_enabled(),
            detail="ORCID lookups are on" if lookup_enabled() else f"turned off ({SCHOLAR_FLAG})",
        ),
        featured=Capability(ready=profiles.FEATURED.enabled, detail=profiles.FEATURED.describe()),
    )
