"""Backfilling candidates' h-index from public publication registers."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...pipeline import lookup_indexes
from ...scholar import LOOKUP_FLAG as SCHOLAR_FLAG
from ...services.settings import scholar_lookup as configured_lookup
from ..access import INSTALL_WIDE_ONLY
from ..deps import (
    StoreDep,
)
from ..schemas import (
    ScholarResponse,
)

router = APIRouter()


@router.post(
    "/scholar/lookup",
    tags=["meta"],
    dependencies=INSTALL_WIDE_ONLY,
    summary="Look up the h-index of candidates who need one",
)
def scholar_lookup(
    store: StoreDep,
    only_missing: Annotated[
        bool, Query(description="False re-checks every candidate on the research ladder, not only those missing one.")
    ] = True,
) -> ScholarResponse:
    """The other half of the Featured rule: ingest asks about a CV as it lands, this asks about the
    ones already stored -- after a rule change, or as registers catch up with papers a CV predates."""
    if (lookup := configured_lookup()) is None:
        raise HTTPException(status_code=409, detail=f"h-index lookup is turned off ({SCHOLAR_FLAG}).")
    tally = lookup_indexes(store, lookup, only_missing=only_missing)
    if tally.unreachable and not tally.looked_up:
        # Nothing was learned and the register is down. A 200 with a tally of "not found" would say
        # this corpus has no published authors in it, which is a different and much worse claim.
        raise HTTPException(status_code=502, detail=tally.unreachable)
    return ScholarResponse(
        looked_up=tally.looked_up,
        no_orcid=tally.no_orcid,
        not_found=tally.not_found,
        discarded=tally.discarded,
        stopped=tally.unreachable or None,
    )
