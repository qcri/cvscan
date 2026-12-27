"""Reading a request written in words into filters, without applying them.

`cvscan.interpret` reads a sentence as filters. A web client shows the reading
first -- "Read as..." with the filters it would set -- and applies them only when the reviewer says
so, which needs the reading and the merge without the page. Both are `cvscan.interpret`'s: the merge
in particular (bounds tighten, lists union, a conflict is named rather than performed) is a set of
rules a client must not re-derive in another language.

The filters travel in the vocabulary of `GET /candidates`, so what comes back can be sent there as
it is.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...extract import Backend
from ...focus import FieldOfWork
from ...interpret import Reader, as_query, interpret, narrowed_by
from ...models import DegreeLevel, Role
from ...search import DEFAULT_TAGS_MATCH, SearchQuery, SkillsMatch
from ..access import NarrowingDep
from ..deps import SettingsDep, StoreDep

router = APIRouter()


class Filters(BaseModel):
    """The filters of `GET /candidates`, under the same names. Paging and the order are not filters."""

    q: str | None = None
    university: list[str] = Field(default_factory=list)
    country: list[str] = Field(default_factory=list)
    max_world_rank: int | None = Field(default=None, ge=1)
    include_unranked: bool = True
    gpa_min: float | None = Field(default=None, ge=0, le=1)
    gpa_max: float | None = Field(default=None, ge=0, le=1)
    years_min: float | None = Field(default=None, ge=0)
    years_max: float | None = Field(default=None, ge=0)
    skill: list[str] = Field(default_factory=list)
    skills_match: SkillsMatch = SkillsMatch.all
    language: list[str] = Field(default_factory=list)
    certification: list[str] = Field(default_factory=list)
    degree: list[DegreeLevel] = Field(default_factory=list)
    education_score_min: float | None = Field(default=None, ge=0, le=100)
    experience_score_min: float | None = Field(default=None, ge=0, le=100)
    employer: str | None = None
    title: str | None = None
    current_role_only: bool = False
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    headline: str | None = None
    link: str | None = None
    publications_min: int | None = Field(default=None, ge=0)
    in_field_only: bool = False
    featured_only: bool = False
    flagged_only: bool = False
    h_index_min: int | None = None
    doctorate_only: bool = False
    tag: list[str] = Field(default_factory=list)
    tags_match: SkillsMatch = DEFAULT_TAGS_MATCH
    untagged_only: bool = False
    position: list[Role] = Field(default_factory=list)
    positions_match: SkillsMatch = SkillsMatch.any
    exclude_field: list[FieldOfWork] = Field(default_factory=list)
    keep_also_ai: bool = True

    def as_query(self) -> SearchQuery:
        """The filters as a query, positions aside: those are a rung, applied by `GET /candidates`."""
        return SearchQuery(
            q=self.q,
            institutions=list(self.university),
            countries=list(self.country),
            max_world_rank=self.max_world_rank,
            include_unranked=self.include_unranked,
            gpa_min=self.gpa_min,
            gpa_max=self.gpa_max,
            years_min=self.years_min,
            years_max=self.years_max,
            skills=list(self.skill),
            skills_match=self.skills_match,
            languages=list(self.language),
            certifications=list(self.certification),
            degree_levels=list(self.degree),
            education_score_min=self.education_score_min,
            experience_score_min=self.experience_score_min,
            employer=self.employer,
            title=self.title,
            current_role_only=self.current_role_only,
            email=self.email,
            phone=self.phone,
            location=self.location,
            headline=self.headline,
            link=self.link,
            publications_min=self.publications_min,
            in_field_only=self.in_field_only,
            featured_only=self.featured_only,
            flagged_only=self.flagged_only,
            h_index_min=self.h_index_min,
            doctorate_only=self.doctorate_only,
            tags=list(self.tag),
            tags_match=self.tags_match,
            untagged_only=self.untagged_only,
            exclude_fields=list(self.exclude_field),
            keep_also_ai=self.keep_also_ai,
        )

    @classmethod
    def of(cls, query: SearchQuery, *, position: list[Role], positions_match: SkillsMatch) -> Filters:
        return cls(
            q=query.q,
            university=list(query.institutions),
            country=list(query.countries),
            max_world_rank=query.max_world_rank,
            include_unranked=query.include_unranked,
            gpa_min=query.gpa_min,
            gpa_max=query.gpa_max,
            years_min=query.years_min,
            years_max=query.years_max,
            skill=list(query.skills),
            skills_match=query.skills_match,
            language=list(query.languages),
            certification=list(query.certifications),
            degree=list(query.degree_levels),
            education_score_min=query.education_score_min,
            experience_score_min=query.experience_score_min,
            employer=query.employer,
            title=query.title,
            current_role_only=query.current_role_only,
            email=query.email,
            phone=query.phone,
            location=query.location,
            headline=query.headline,
            link=query.link,
            publications_min=query.publications_min,
            in_field_only=query.in_field_only,
            featured_only=query.featured_only,
            flagged_only=query.flagged_only,
            h_index_min=query.h_index_min,
            doctorate_only=query.doctorate_only,
            tag=list(query.tags),
            tags_match=query.tags_match,
            untagged_only=query.untagged_only,
            position=position,
            positions_match=positions_match,
            exclude_field=list(query.exclude_fields),
            keep_also_ai=query.keep_also_ai,
        )


class ReadRequest(BaseModel):
    words: str = Field(min_length=1, max_length=2000, description="What the reviewer is looking for, in words.")
    current: Filters = Field(
        default_factory=Filters, description="The filters already set, which the reading narrows rather than replaces."
    )


class Reading(BaseModel):
    """How a request was read, and the filters it would leave the page with. Nothing is applied."""

    reading: str = Field(description="One sentence on how the request was read.")
    could_not: list[str] = Field(description="Parts of the request no filter could express, and values dropped.")
    conflicts: list[str] = Field(description="Filters already set that applying this would replace, in words.")
    filters: Filters = Field(description="The current filters narrowed by the request: send these to /candidates.")


def get_reader() -> Reader | None:
    """The model reading the request; None for the configured one. Tests override this."""
    return None


ReaderDep = Annotated[Reader | None, Depends(get_reader)]


@router.post("/interpret", tags=["views"], summary="Read a request in words into filters, without applying them")
def read_words(
    body: ReadRequest, store: StoreDep, settings: SettingsDep, reader: ReaderDep, narrowing: NarrowingDep
) -> Reading:
    """409 when this deployment calls no model, 502 when the model did not answer."""
    if reader is None and settings.backend is Backend.sidecar:
        raise HTTPException(
            status_code=409,
            detail="reading a request needs a model, and this deployment calls none (CVSCAN_BACKEND=sidecar)",
        )
    read = interpret(body.words, facets=store.facets(narrowing.reach), reader=reader)
    if read is None:
        raise HTTPException(status_code=502, detail="The request could not be read just now. Nothing was changed.")
    base = body.current.as_query()
    # Positions are a rung rather than a filter: kept as named, applied by `GET /candidates`, and
    # replaced when the sentence names its own -- the conflict saying so comes from `as_query`.
    _, conflicts = as_query(read, replace(base, positions=list(body.current.position)))
    merged, _ = narrowed_by(base, read)
    positions = list(read.positions) or list(body.current.position)
    joined = body.current.positions_match if not read.positions else SkillsMatch.any
    return Reading(
        reading=read.reading,
        could_not=list(read.could_not),
        conflicts=conflicts,
        filters=Filters.of(merged, position=positions, positions_match=joined),
    )
