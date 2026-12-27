"""Research dossiers on a candidate: read, list, make a new version, delete one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...extract import (
    ExtractionError,
)
from ...research import Dossier, ResearchUnavailable
from ...services import research as service
from ...services.errors import CandidateGone, NoneReadable, NotConfigured, VersionNotFound, VersionUnreadable
from ...workflow.independence import ExposureSource
from ..access import PrincipalDep, shown_assessment
from ..deps import (
    ResearcherDep,
    StoreDep,
    require_candidate,
)
from ..schemas import (
    ResearchDeleted,
    ResearchVersion,
    ResearchView,
)

router = APIRouter()


def _version_row(number: int, dossier: Dossier | None) -> ResearchVersion:
    if dossier is None:
        return ResearchVersion(version=number, readable=False)
    return ResearchVersion(
        version=number,
        computed_at=dossier.computed_at,
        identity=dossier.identity,
        confidence=dossier.confidence,
        findings=len(dossier.findings),
        confirmed=len(dossier.confirmed),
        rejected=dossier.rejected,
    )


@router.get(
    "/candidates/{candidate_id}/research/versions",
    tags=["research"],
    summary="Every dossier held for a candidate",
)
def research_versions(candidate_id: str, store: StoreDep) -> list[ResearchVersion]:
    """Newest first, including any row that will no longer read -- which is a thing to act on."""
    require_candidate(store, candidate_id)
    return [_version_row(number, dossier) for number, dossier in service.research_versions(store, candidate_id)]


@router.get("/candidates/{candidate_id}/research", tags=["research"], summary="A candidate's dossier")
def get_research(
    candidate_id: str,
    store: StoreDep,
    principal: PrincipalDep,
    version: Annotated[int | None, Query(ge=1, description="A specific version. Default is the newest.")] = None,
) -> ResearchView:
    """What the public record said about this candidate on the day it was researched.

    Never researches: this reads what is stored, so it costs nothing and cannot spend search quota.
    `POST` to the same path is what does the work.
    """
    candidate = require_candidate(store, candidate_id)
    try:
        dossier = service.read_research(store, candidate_id, version)
    except VersionUnreadable:
        # Stored but unreadable is not the same as absent, and only the first can be acted on.
        raise HTTPException(
            status_code=409,
            detail=f"version {version} is stored but will not read as a dossier; delete it and research again",
        ) from None
    except VersionNotFound:
        raise HTTPException(status_code=404, detail=f"no research version {version} for {candidate_id}") from None
    except NoneReadable as exc:
        raise HTTPException(
            status_code=404,
            detail=(
                f"{candidate_id} has {len(exc.stored)} stored version(s), none of which will read as a dossier: "
                f"{', '.join(f'v{one}' for one in exc.stored)}"
            ),
        ) from None
    if dossier is None:
        raise HTTPException(status_code=404, detail=f"no research on {candidate_id} yet; POST to this path to start it")
    shown_assessment(principal, store, [candidate_id], ExposureSource.RESEARCH)
    return ResearchView(**dossier.model_dump(), reading=service.reading(dossier, candidate))


@router.post(
    "/candidates/{candidate_id}/research",
    tags=["research"],
    summary="Research a candidate and keep the result as a new version",
    status_code=201,
)
def make_research(candidate_id: str, store: StoreDep, researcher: ResearcherDep) -> Dossier:
    """Search the public record, judge whether it is the same person, and store the judgement.

    Always a new version, never an overwrite: a dossier is what the web said on one day rather than
    a fact to be corrected, and the previous ones stay readable and deletable. So this is the one
    route here that spends money and search quota on every call -- `GET` serves what is already
    stored. Takes a minute or two; the connection is held for it.
    """
    candidate = require_candidate(store, candidate_id)
    try:
        return service.run_research(store, candidate, researcher=researcher)
    except NotConfigured as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (ResearchUnavailable, ExtractionError) as exc:
        raise HTTPException(status_code=502, detail=f"could not research {candidate.display_name}: {exc}") from exc
    except CandidateGone as exc:
        # Deleted while the research was running. The dossier is dropped rather than left hanging
        # from nobody, which is what the store refusing the write means.
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}") from exc


@router.delete(
    "/candidates/{candidate_id}/research/{version}",
    tags=["research"],
    summary="Delete one version of a candidate's research",
)
def delete_research(candidate_id: str, version: int, store: StoreDep) -> ResearchDeleted:
    """Only the version named. The others are separate judgements and are left alone."""
    require_candidate(store, candidate_id)
    if not store.forget_research(candidate_id, version):
        raise HTTPException(status_code=404, detail=f"no research version {version} for {candidate_id}")
    return ResearchDeleted(candidate_id=candidate_id, deleted=version)
