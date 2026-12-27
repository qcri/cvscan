"""Store-wide lookups: the filter vocabulary, probable duplicates, institution resolution."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ...models import UniversityMatch
from ...store import Facets
from ..access import NarrowingDep, left_out
from ..deps import (
    StoreDep,
)
from ..schemas import (
    DuplicateGroup,
)

router = APIRouter()


@router.get("/facets", tags=["meta"], summary="Filter vocabulary and ranges present in the store")
def facets(store: StoreDep, narrowing: NarrowingDep) -> Facets:
    """Over the asker's units only, with units on: the counts say nothing about another unit's."""
    return store.facets(narrowing.reach)


@router.get("/duplicates", tags=["meta"], summary="Candidates sharing an email address")
def duplicates(store: StoreDep, narrowing: NarrowingDep) -> list[DuplicateGroup]:
    return [
        DuplicateGroup(email=email, names=names)
        for email, names in store.probable_duplicates(exclude_ids=left_out(narrowing, store))
    ]


@router.get("/institutions/resolve", tags=["meta"], summary="Resolve a name against the ranking table")
def resolve_institution(
    name: Annotated[str, Query(min_length=1)],
    country: Annotated[str | None, Query()] = None,
) -> UniversityMatch:
    from ...rankings import load_table

    return load_table().lookup(name, country)
