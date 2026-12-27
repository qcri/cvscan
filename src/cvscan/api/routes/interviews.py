"""The virtual interview: read, list, run a new version, delete one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...extract import (
    ExtractionError,
)
from ...interview import (
    Interview,
    InterviewUnavailable,
    position_for,
)
from ...search import Role
from ...services import interviews as service
from ...services.errors import CandidateGone, NeedsConfirmation, NoneReadable, VersionNotFound, VersionUnreadable
from ...store import InterviewSummary
from ...workflow.independence import ExposureSource
from ..access import PrincipalDep, shown_assessment
from ..deps import (
    StoreDep,
    require_candidate,
)
from ..schemas import (
    InterviewBasisView,
    InterviewDeleted,
    InterviewVersion,
    InterviewView,
)

router = APIRouter()


def _view(interview: Interview) -> InterviewView:
    """The interview with each folded exchange's reason, so no client words it differently."""
    return InterviewView(
        **interview.model_dump(),
        set_aside={str(one.number): reason for one in interview.exchanges if (reason := service.why_set_aside(one))},
    )


def _interview_row(number: int, summary: InterviewSummary | None) -> InterviewVersion:
    if summary is None:
        return InterviewVersion(version=number, readable=False)
    return InterviewVersion(
        version=number,
        computed_at=summary.computed_at,
        verdict=summary.verdict,
        role=summary.role,
        questions=summary.questions,
    )


@router.get(
    "/candidates/{candidate_id}/interview/versions",
    tags=["interview"],
    summary="Every virtual interview held for a candidate",
)
def interview_versions(candidate_id: str, store: StoreDep) -> list[InterviewVersion]:
    """Newest first, including any row that will no longer read -- which is a thing to act on."""
    require_candidate(store, candidate_id)
    return [_interview_row(number, summary) for number, summary in service.interview_versions(store, candidate_id)]


@router.get(
    "/candidates/{candidate_id}/interview/basis",
    tags=["interview"],
    summary="What a virtual interview run now would be answered from",
)
def interview_basis(candidate_id: str, store: StoreDep) -> InterviewBasisView:
    """Read before offering the button: whether there is research to use, and anything a run would
    have to be confirmed past (`anyway=true` on the POST). Costs nothing."""
    candidate = require_candidate(store, candidate_id)
    basis = service.interview_basis(store, candidate_id)
    return InterviewBasisView(
        research_version=basis.dossier.version if basis.dossier else None,
        told="" if basis.dossier else basis.told,
        warning=basis.warning,
        position=position_for(candidate),
    )


@router.get(
    "/candidates/{candidate_id}/interview",
    tags=["interview"],
    summary="A candidate's virtual interview",
)
def get_interview(
    candidate_id: str,
    store: StoreDep,
    principal: PrincipalDep,
    version: Annotated[int | None, Query(ge=1, description="A specific version. Default is the newest.")] = None,
) -> InterviewView:
    """What the record answered when pushed with the questions for their position.

    Nobody was asked any of it: the answers are what the gathered evidence supports this candidate
    saying, each carrying the sources it was drawn from. Reads what is stored and costs nothing.

    The default is the newest version that will *read*. A row an older build wrote may no longer
    parse, and returning nothing at all would be worse -- but so would returning an older interview
    while saying "newest", so when that happens the answer says which versions were skipped.
    """
    require_candidate(store, candidate_id)
    try:
        interview = service.read_interview(store, candidate_id, version)
    except VersionUnreadable:
        # "Stored but will not read" is a thing an operator can act on -- delete it -- and a generic
        # 404 tells them to run an interview that already exists.
        raise HTTPException(
            status_code=404,
            detail=(
                f"interview version {version} for {candidate_id} is stored but will not read. "
                f"DELETE it at this path, or POST to run a fresh one."
            ),
        ) from None
    except NoneReadable as exc:
        raise HTTPException(
            status_code=404,
            detail=(
                f"no readable interview for {candidate_id}: version(s) "
                f"{', '.join(str(one) for one in exc.stored)} are stored and none of them will read. "
                "DELETE them, or POST to run a fresh one."
            ),
        ) from None
    except VersionNotFound:
        interview = None
    if interview is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"no interview for {candidate_id}"
                + (f" at version {version}" if version else "")
                + ". POST to this path to run one."
            ),
        )
    shown_assessment(principal, store, [candidate_id], ExposureSource.INTERVIEW)
    return _view(service.with_notices(store, candidate_id, interview, newest=version is None))


@router.post(
    "/candidates/{candidate_id}/interview",
    tags=["interview"],
    summary="Run a virtual interview and keep the result as a new version",
    status_code=201,
)
def make_interview(
    candidate_id: str,
    store: StoreDep,
    role: Annotated[Role | None, Query(description="Position to interview for. Default is the one they fit.")] = None,
    anyway: Annotated[
        bool,
        Query(description="Run even though newer research is stored and will not read."),
    ] = False,
) -> InterviewView:
    """Write the questions, answer them from the record, grade the evidence, store the lot.

    Three model calls, so this is one of the routes that spends money on every call; `GET` serves
    what is already stored. The dossier is read from the store rather than researched here: an
    interview is a reading of what cvscan already knows, and a route that quietly went and searched
    the web would be a different, slower and more expensive thing than it says on the tin.
    """
    candidate = require_candidate(store, candidate_id)
    try:
        # Annotated like the `GET`: the service attaches today's notices to what it returns.
        return _view(service.run_interview(store, candidate, role, confirmed=anyway))
    except NeedsConfirmation as exc:
        # Refused by default rather than annotated afterwards. The panel puts this in front of a
        # reviewer *before* they press the button; an operator calling this route cannot see a
        # warning that arrives with the result, and by then three model calls have been spent.
        # `anyway=true` is the same informed choice the reviewer makes by clicking through it.
        against = f" to run against v{exc.against}" if exc.against is not None else ""
        raise HTTPException(status_code=409, detail=f"{exc.warning} Pass anyway=true{against}.") from None
    except (InterviewUnavailable, ExtractionError) as exc:
        raise HTTPException(status_code=502, detail=f"could not interview {candidate.display_name}: {exc}") from exc
    except CandidateGone as exc:
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}") from exc


@router.delete(
    "/candidates/{candidate_id}/interview/{version}",
    tags=["interview"],
    summary="Delete one version of a candidate's virtual interview",
)
def delete_interview(candidate_id: str, version: int, store: StoreDep) -> InterviewDeleted:
    """Only the version named. The others are separate judgements and are left alone."""
    require_candidate(store, candidate_id)
    if not store.forget_interview(candidate_id, version):
        raise HTTPException(status_code=404, detail=f"no interview version {version} for {candidate_id}")
    return InterviewDeleted(candidate_id=candidate_id, deleted=version)
