"""Positions of the reviewer's own: drafted from a job advert, then saved, edited and deleted.

The profiles file's positions are `GET /positions` and read-only. These are kept in the database and
listed by `GET /saved-positions`; either kind shortlists through `GET /candidates` (`position` for
the file's, `saved_position` for these, `custom_position` for a draft not saved yet).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...drafting import Draft, Drafter, DraftUnavailable
from ...extract import Backend
from ...profiles import MOST_OF_A_JOB_DESCRIPTION, CustomPosition, Quote, SavedPosition
from ...search import describe_custom
from ...services import positions as service
from ..access import NarrowingDep, receiving_unit
from ..deps import SettingsDep, StoreDep
from ..schemas import DeleteResponse

router = APIRouter()


class DraftRequest(BaseModel):
    job_description: str = Field(
        min_length=1, max_length=MOST_OF_A_JOB_DESCRIPTION, description="The job advert, as text."
    )


class PositionDraft(Draft):
    """A position read from a job advert. Nothing is applied or saved until the client says so."""

    rule: str = Field(description="What a shortlist for the drafted position would apply, in words.")


class SavedPositionView(SavedPosition):
    rule: str = Field(description="What a shortlist for this position applies, in words.")


class SavePositionRequest(BaseModel):
    position: CustomPosition
    evidence: list[Quote] | None = Field(
        default=None,
        description="The advert's words behind each part, from the draft. On an edit, left out keeps "
        "the ones already saved.",
    )
    job_description: str | None = Field(default=None, max_length=MOST_OF_A_JOB_DESCRIPTION)
    unit_id: str | None = Field(
        default=None,
        max_length=64,
        description="With units on, the unit a new position is for: one of yours (needed only if you "
        "have several). Install-wide staff who leave it out save it install-wide. Ignored on an edit: "
        "a position keeps its unit.",
    )


def get_drafter() -> Drafter | None:
    """The models reading an advert and checking its rules; None for the configured one. Tests override this."""
    return None


DrafterDep = Annotated[Drafter | None, Depends(get_drafter)]


def _rule(position: CustomPosition) -> str:
    said = describe_custom(position)
    return said[:1].upper() + said[1:] + "."


def _view(saved: SavedPosition) -> SavedPositionView:
    return SavedPositionView(**saved.model_dump(), rule=_rule(saved.position))


@router.post(
    "/positions/draft",
    tags=["positions"],
    summary="Draft a position from a job advert, without saving or applying it",
)
def draft_position(body: DraftRequest, settings: SettingsDep, drafter: DrafterDep) -> PositionDraft:
    """Each rule is quoted from the advert and checked by a second model call; only confirmed rules
    are applied, the rest are in `left_out` with why. When the check fails, `verified` is false and
    no rule is applied. 409 when this deployment calls no model, 502 when the model did
    not answer."""
    if drafter is None and settings.backend is Backend.sidecar:
        raise HTTPException(
            status_code=409,
            detail="drafting a position needs a model, and this deployment calls none (CVSCAN_BACKEND=sidecar)",
        )
    try:
        drafted = service.draft(body.job_description, drafter=drafter)
    except DraftUnavailable as exc:
        raise HTTPException(
            status_code=502, detail="The advert could not be read just now. Nothing was changed."
        ) from exc
    return PositionDraft(**drafted.model_dump(), rule=_rule(drafted.position))


@router.get("/saved-positions", tags=["positions"], summary="The positions saved in the database")
def list_saved(store: StoreDep, narrowing: NarrowingDep) -> list[SavedPositionView]:
    """In the order they were first saved: with units on, your units' and the install-wide ones.
    The profiles file's positions are `GET /positions`."""
    return [_view(one) for one in store.saved_positions(narrowing.reach.seen)]


@router.get("/saved-positions/{position_id}", tags=["positions"], summary="One saved position")
def get_saved(position_id: str, store: StoreDep, narrowing: NarrowingDep) -> SavedPositionView:
    try:
        return _view(service.find_position(store, position_id, narrowing.reach.seen))
    except service.PositionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/saved-positions", tags=["positions"], summary="Save a position", status_code=201)
def save(body: SavePositionRequest, store: StoreDep, narrowing: NarrowingDep) -> SavedPositionView:
    """cvscan chooses the id from the label. 409 when the label is already a position's or a group's."""
    unit = receiving_unit(store, narrowing, body.unit_id)
    try:
        saved = service.save_position(
            store, body.position, evidence=body.evidence or [], job_description=body.job_description, unit=unit
        )
    except service.PositionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _view(saved)


@router.put("/saved-positions/{position_id}", tags=["positions"], summary="Edit a saved position")
def edit(position_id: str, body: SavePositionRequest, store: StoreDep, narrowing: NarrowingDep) -> SavedPositionView:
    """The id stays, so a bookmarked shortlist follows the edit. 404 for no such position, 409 for a
    label in use."""
    try:
        saved = service.update_position(
            store,
            position_id,
            body.position,
            evidence=body.evidence,
            job_description=body.job_description,
            seen=narrowing.reach.editable,
        )
    except service.PositionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PositionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _view(saved)


@router.delete("/saved-positions/{position_id}", tags=["positions"], summary="Delete a saved position")
def delete(position_id: str, store: StoreDep, narrowing: NarrowingDep) -> DeleteResponse:
    """Forgets the rule; no candidate is touched. 404 for no such position, or none you may change."""
    try:
        service.delete_position(store, position_id, narrowing.reach.editable)
    except service.PositionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return DeleteResponse(deleted=position_id)
