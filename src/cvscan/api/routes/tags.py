"""Reviewers' own tags on candidates."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..access import NarrowingDep, writing_unit
from ..deps import (
    StoreDep,
    require_candidate,
)
from ..schemas import (
    TagCount,
    TagRequest,
    TagResponse,
)

router = APIRouter()


@router.get("/candidates/{candidate_id}/tags", tags=["tags"], summary="One candidate's tags")
def get_tags(candidate_id: str, store: StoreDep, narrowing: NarrowingDep) -> TagResponse:
    """Your units' tags only, with units on: another unit's tags are its own."""
    require_candidate(store, candidate_id)
    return TagResponse(candidate_id=candidate_id, tags=store.tags_for(candidate_id, narrowing.reach.seen))


@router.post("/candidates/{candidate_id}/tags", tags=["tags"], summary="Tag a candidate")
def add_tags(candidate_id: str, body: TagRequest, store: StoreDep, narrowing: NarrowingDep) -> TagResponse:
    unit = writing_unit(store, narrowing, candidate_id, body.unit_id)
    tags = store.add_tags(candidate_id, body.tags, unit=unit, seen=narrowing.reach.seen)
    if tags is None:
        # Checked by the store, so a mistyped id cannot leave an annotation attached to nothing.
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}")
    return TagResponse(candidate_id=candidate_id, tags=tags)


@router.delete("/candidates/{candidate_id}/tags/{tag}", tags=["tags"], summary="Remove one tag")
def remove_tag(candidate_id: str, tag: str, store: StoreDep, narrowing: NarrowingDep) -> TagResponse:
    """Removes the tag in your units only; another unit's tag of the same word stays."""
    require_candidate(store, candidate_id)
    return TagResponse(
        candidate_id=candidate_id,
        tags=store.remove_tags(candidate_id, [tag], seen=narrowing.reach.editable, read=narrowing.reach.seen),
    )


@router.get("/tags", tags=["tags"], summary="Every tag in use, with how many candidates carry it")
def list_tags(store: StoreDep, narrowing: NarrowingDep) -> list[TagCount]:
    """The asker's units' tags, counted over the candidates in their units."""
    return [TagCount(tag=tag, candidates=count) for tag, count in store.facets(narrowing.reach).tags]
