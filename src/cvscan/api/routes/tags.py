"""Reviewers' own tags on candidates."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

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
def get_tags(candidate_id: str, store: StoreDep) -> TagResponse:
    require_candidate(store, candidate_id)
    return TagResponse(candidate_id=candidate_id, tags=store.tags_for(candidate_id))


@router.post("/candidates/{candidate_id}/tags", tags=["tags"], summary="Tag a candidate")
def add_tags(candidate_id: str, body: TagRequest, store: StoreDep) -> TagResponse:
    tags = store.add_tags(candidate_id, body.tags)
    if tags is None:
        # Checked by the store, so a mistyped id cannot leave an annotation attached to nothing.
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}")
    return TagResponse(candidate_id=candidate_id, tags=tags)


@router.delete("/candidates/{candidate_id}/tags/{tag}", tags=["tags"], summary="Remove one tag")
def remove_tag(candidate_id: str, tag: str, store: StoreDep) -> TagResponse:
    require_candidate(store, candidate_id)
    return TagResponse(candidate_id=candidate_id, tags=store.remove_tags(candidate_id, [tag]))


@router.get("/tags", tags=["tags"], summary="Every tag in use, with how many candidates carry it")
def list_tags(store: StoreDep) -> list[TagCount]:
    return [TagCount(tag=tag, candidates=count) for tag, count in store.facets().tags]
