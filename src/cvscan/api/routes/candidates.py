"""Listing, filtering, reading and deleting candidates, and the PDF behind each record."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from ...focus import FieldOfWork
from ...interpret import within_positions
from ...models import UPLOAD_SOURCE_PREFIX, Candidate, DegreeLevel, basename
from ...profiles import CustomPosition
from ...search import DEFAULT_TAGS_MATCH, Role, SearchQuery, SkillsMatch, Sort, describe_custom, for_custom, for_role
from ...services.positions import PositionNotFound, find_position
from ...workflow.independence import ExposureSource
from ..access import NarrowingDep, PrincipalDep, shown_assessment
from ..deps import (
    StoreDep,
    file_chunks,
    require_candidate,
)
from ..schemas import (
    DeleteResponse,
    SearchResponse,
)

router = APIRouter()


#: `raw_text` is the whole CV; it is excluded from responses unless explicitly requested,
#: so a listing does not ship a megabyte of prose per candidate.
WITHOUT_TEXT = {"items": {"__all__": {"raw_text"}}}


# ------------------------------------------------------------------------- search


@router.get(
    "/candidates",
    tags=["candidates"],
    summary="Filter and search candidates",
    response_model=SearchResponse,
    response_model_exclude=WITHOUT_TEXT,
)
def search_candidates(
    request: Request,
    store: StoreDep,
    narrowing: NarrowingDep,
    principal: PrincipalDep,
    q: Annotated[str | None, Query(description='Free text over the whole CV. `"quoted"` for phrases.')] = None,
    university: Annotated[list[str] | None, Query(description="Exact institution name; repeatable.")] = None,
    country: Annotated[list[str] | None, Query(description="Institution country; repeatable.")] = None,
    max_world_rank: Annotated[int | None, Query(ge=1, description="Best institution rank at or above this.")] = None,
    include_unranked: Annotated[bool, Query(description="Keep candidates whose institutions are unranked.")] = True,
    gpa_min: Annotated[float | None, Query(ge=0, le=1, description="Grade as a fraction of its scale.")] = None,
    gpa_max: Annotated[float | None, Query(ge=0, le=1)] = None,
    years_min: Annotated[
        float | None, Query(ge=0, description="Net experience: study-time work counts at 10%.")
    ] = None,
    years_max: Annotated[float | None, Query(ge=0)] = None,
    skill: Annotated[list[str] | None, Query(description="Repeatable; see skills_match.")] = None,
    skills_match: Annotated[SkillsMatch, Query(description="Require all listed skills, or any.")] = SkillsMatch.all,
    language: Annotated[list[str] | None, Query(description="Repeatable; all must match.")] = None,
    certification: Annotated[list[str] | None, Query(description="Repeatable; all must match.")] = None,
    degree: Annotated[list[DegreeLevel] | None, Query(description="Highest degree level; repeatable.")] = None,
    education_score_min: Annotated[float | None, Query(ge=0, le=100)] = None,
    experience_score_min: Annotated[float | None, Query(ge=0, le=100)] = None,
    employer: Annotated[str | None, Query(description="Substring of an employer name.")] = None,
    title: Annotated[str | None, Query(description="Substring of a job title.")] = None,
    current_role_only: Annotated[bool, Query(description="Only candidates in a current role.")] = False,
    email: Annotated[str | None, Query(description="Substring of the email, e.g. a domain.")] = None,
    phone: Annotated[str | None, Query(description="Substring of the phone number.")] = None,
    location: Annotated[str | None, Query(description="Substring of the candidate's own location.")] = None,
    headline: Annotated[str | None, Query(description="Substring of the CV's summary line.")] = None,
    link: Annotated[str | None, Query(description="Substring of any link on the CV, e.g. github.")] = None,
    publications_min: Annotated[int | None, Query(ge=0, description="At least this many publications.")] = None,
    in_field_only: Annotated[
        bool, Query(description="Drop CVs whose education scored zero (out of field, or academic only).")
    ] = False,
    featured_only: Annotated[
        bool,
        Query(
            description="Keep only featured CVs, by the profiles file's `featured` rule (by default a top-tier "
            "institution or employer). Matches nobody when that rule is turned off: see `GET /capabilities`."
        ),
    ] = False,
    flagged_only: Annotated[
        bool,
        Query(
            description="Only CVs carrying integrity flags: hidden text, invisible characters, or wording "
            "addressed to an AI."
        ),
    ] = False,
    h_index_min: Annotated[int | None, Query(description="Only CVs stating an h-index of at least this.")] = None,
    doctorate_only: Annotated[bool, Query(description="Only candidates with a computing-related doctorate.")] = False,
    tag: Annotated[list[str] | None, Query(description="Repeatable. Your own tags.")] = None,
    tags_match: Annotated[
        SkillsMatch, Query(description="Whether a candidate needs every listed tag or any of them.")
    ] = DEFAULT_TAGS_MATCH,
    untagged_only: Annotated[bool, Query(description="Only candidates carrying no tags at all.")] = False,
    role: Annotated[
        Role | None,
        Query(
            description="Shortlist for a position: replaces the years filters and the sort with that position's rule."
        ),
    ] = None,
    sort: Annotated[Sort | None, Query()] = None,
    limit: Annotated[int, Query(ge=0, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    position: Annotated[
        list[Role] | None,
        Query(
            description="Shortlist for one or more positions; repeatable, and joined with `role` when both are "
            "given. Unlike `role`, a years bound given alongside is kept where it is tighter than the "
            "positions' bands, never widened. The ranking is the first position's."
        ),
    ] = None,
    positions_match: Annotated[
        SkillsMatch, Query(description="With several positions: fit any of them (default) or all of them.")
    ] = SkillsMatch.any,
    exclude_field: Annotated[
        list[FieldOfWork] | None,
        Query(description="Leave out candidates judged to work in this field; repeatable. Unjudged ones stay."),
    ] = None,
    keep_also_ai: Annotated[
        bool, Query(description="With `exclude_field`: keep those whose CV still shows real machine learning work.")
    ] = True,
    saved_position: Annotated[
        str | None,
        Query(
            description="Shortlist for a saved position (`GET /saved-positions`), by id: its rule replaces the "
            "years and doctorate filters and the sort. Not with `role`, `position` or `custom_position`."
        ),
    ] = None,
    not_assessed_left_out: Annotated[
        bool,
        Query(
            description="Instead of the shortlist, the CVs its position left out only because they were never "
            "assessed for AI work or for leading (`Candidate.ai_work_assessed`, `leading_assessed`), where the "
            "position has a threshold on AI or leading years. Every other filter still applies; with `limit=0`, "
            "how many there are. Matches nobody without such a position."
        ),
    ] = False,
    custom_position: Annotated[
        str | None,
        Query(
            description="Shortlist for a position that is not saved, such as a draft from `POST /positions/draft`: "
            "a `CustomPosition` as JSON. Applied as `saved_position` is. Not with `role`, `position` or "
            "`saved_position`."
        ),
    ] = None,
) -> SearchResponse:
    query = SearchQuery(
        q=q,
        institutions=university or [],
        countries=country or [],
        max_world_rank=max_world_rank,
        include_unranked=include_unranked,
        gpa_min=gpa_min,
        gpa_max=gpa_max,
        years_min=years_min,
        years_max=years_max,
        skills=skill or [],
        skills_match=skills_match,
        languages=language or [],
        degree_levels=degree or [],
        education_score_min=education_score_min,
        experience_score_min=experience_score_min,
        employer=employer,
        title=title,
        current_role_only=current_role_only,
        certifications=certification or [],
        email=email,
        phone=phone,
        location=location,
        headline=headline,
        link=link,
        publications_min=publications_min,
        in_field_only=in_field_only,
        featured_only=featured_only,
        flagged_only=flagged_only,
        h_index_min=h_index_min,
        doctorate_only=doctorate_only,
        tags=tag or [],
        tags_match=tags_match,
        untagged_only=untagged_only,
        exclude_fields=exclude_field or [],
        keep_also_ai=keep_also_ai,
        not_assessed_left_out=not_assessed_left_out,
        exclude_ids=narrowing.ids,
        reach=narrowing.reach,
        # No sort asked for: rank by relevance when there are terms to rank against, by score
        # otherwise. An explicit `sort` is honoured either way -- "filter by text, order by
        # score" is a real request, and it used to be silently overridden.
        sort=sort or (Sort.relevance if q else Sort.combined),
        limit=limit,
        offset=offset,
    )
    own = _own_position(
        store,
        saved_position,
        custom_position,
        file_positions=bool(position) or role is not None,
        seen=narrowing.reach.seen,
    )
    if own is not None:
        query = for_custom(query, own)
    elif position:
        # The newer, repeatable form. Unlike `role` alone, it keeps a years bound sent alongside
        # where that is tighter than the positions' bands -- as a sentence read by `interpret` does.
        query, _ = within_positions(query, [*([role] if role is not None else []), *position])
        if positions_match is SkillsMatch.all and len(query.positions) > 1:
            query = replace(query, positions_match=SkillsMatch.all)
    elif role is not None:
        query = for_role(query, role)
    found = store.search(query)
    # Every row carries cvscan's scores. An export reaches here as a dependency of its own route.
    source = ExposureSource.LIST if request.url.path.rstrip("/").endswith("/candidates") else ExposureSource.EXPORT
    shown_assessment(principal, store, [one.id for one in found], source)
    return SearchResponse(
        total=store.count_matching(query),
        limit=limit,
        offset=offset,
        items=found,
        tags=store.tags_for_many([candidate.id for candidate in found], narrowing.reach.seen),
        rule=_sentence(describe_custom(own)) if own is not None else None,
        hidden_for_you=narrowing.hidden_count,
    )


def _sentence(rule: str) -> str:
    return rule[:1].upper() + rule[1:] + "."


def _own_position(
    store: StoreDep,
    saved: str | None,
    custom: str | None,
    *,
    file_positions: bool,
    seen: frozenset[str] | None = None,
) -> CustomPosition | None:
    """The position of one's own a search names, if any: 404 for an unknown id, 422 for a bad one.

    One position decides a shortlist, so naming one of these beside any other is refused rather than
    resolved by a precedence the caller would have to know.
    """
    if saved is None and custom is None:
        return None
    if (saved is not None and custom is not None) or file_positions:
        raise HTTPException(
            status_code=422,
            detail="name one position: `role`/`position`, `saved_position` or `custom_position`, not several",
        )
    if saved is not None:
        try:
            return find_position(store, saved, seen).position
        except PositionNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        return CustomPosition.model_validate_json(custom or "")
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'position'}: {error['msg']}" for error in exc.errors()
        )
        raise HTTPException(
            status_code=422, detail=f"custom_position is not a position cvscan can use: {problems}"
        ) from exc


@router.get("/candidates/{candidate_id}", tags=["candidates"], summary="One candidate in full")
def get_candidate(
    candidate_id: str,
    store: StoreDep,
    principal: PrincipalDep,
    include_text: Annotated[bool, Query(description="Include the full CV text.")] = False,
) -> Candidate:
    candidate = require_candidate(store, candidate_id)
    shown_assessment(principal, store, [candidate.id], ExposureSource.SHEET)
    return candidate if include_text else candidate.model_copy(update={"raw_text": ""})


@router.get(
    "/candidates/{candidate_id}/pdf",
    tags=["candidates"],
    summary="The PDF this candidate was extracted from",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/pdf": {}}, "description": "The original document."}},
)
def get_pdf(candidate_id: str, store: StoreDep) -> StreamingResponse:
    """The document behind the record, so a reader can check the extraction against it.

    Served only when the file's SHA-256 is the candidate's id -- which it is, because that is where
    the id comes from. So this can hand back exactly one file per candidate and never another: not
    a CV that replaced theirs at the same path, and nothing at all for a `source_path` that has been
    edited to point somewhere interesting.
    """
    candidate = require_candidate(store, candidate_id)
    handle = store.open_source_pdf(candidate)
    if handle is None:
        # Three different reasons, and the caller can act on only one of them, so say which.
        if candidate.from_search:
            detail = (
                f"{candidate.display_name} has no document: this profile was built from a web "
                "search. What it rests on is in `sourced` on the candidate record."
            )
        elif candidate.source_path.startswith(UPLOAD_SOURCE_PREFIX):
            detail = (
                f"{basename(candidate.source_path)} was uploaded before this store kept copies. "
                "Uploading the same file again keeps one; the record is recognised by its content, "
                "so nothing is duplicated."
            )
        else:
            detail = (
                f"{candidate.source_path} is not readable from here, or is no longer the document "
                "this record was extracted from."
            )
        raise HTTPException(status_code=404, detail=detail)
    # Streamed from the handle the store checked rather than reopened from its path: the bytes sent
    # are then the bytes that were hashed, whatever happens to that path in between. The filename is
    # percent-encoded, as Starlette encodes its own: it comes out of a CV, and a name holding a
    # newline would otherwise be a second header.
    name = quote(f"{candidate.display_name}.pdf")
    return StreamingResponse(
        file_chunks(handle),
        media_type="application/pdf",
        headers={"content-disposition": f"attachment; filename*=utf-8''{name}"},
    )


@router.delete("/candidates/{candidate_id}", tags=["candidates"], summary="Delete a candidate")
def delete_candidate(candidate_id: str, store: StoreDep) -> DeleteResponse:
    if not store.delete(candidate_id):
        raise HTTPException(status_code=404, detail=f"no candidate {candidate_id}")
    return DeleteResponse(deleted=candidate_id)
