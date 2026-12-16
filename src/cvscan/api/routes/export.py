"""The list as a spreadsheet: the same filters as `GET /candidates`, answered as rows or as CSV."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...services.listing import TABLE_COLUMNS, table_rows, to_csv
from ..schemas import SearchResponse
from .candidates import search_candidates

router = APIRouter()

#: A cell a spreadsheet would run as a formula. Written with a leading `'` so it reads as text: a CV
#: is written by its candidate, and `=HYPERLINK(...)` in a name should not become a link.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _defused(value: object) -> object:
    return f"'{value}" if isinstance(value, str) and value.startswith(_FORMULA_START) else value


@router.get(
    "/candidates.csv",
    tags=["candidates"],
    summary="The same search as GET /candidates, as CSV",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "One row per candidate on the page."}},
)
def candidates_csv(found: Annotated[SearchResponse, Depends(search_candidates)]) -> Response:
    """Takes every parameter `GET /candidates` takes, `limit` and `offset` included, so a client
    downloads the page it is showing. The columns are `services.listing.TABLE_COLUMNS`."""
    return Response(
        to_csv([{key: _defused(value) for key, value in row.items()} for row in table_rows(found.items, found.tags)]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="cvscan-results.csv"'},
    )


class TableRows(BaseModel):
    total: int = Field(description="Candidates matching the filters, ignoring paging.")
    columns: list[str] = Field(description="The column names, in order: `services.listing.TABLE_COLUMNS`.")
    ids: list[str] = Field(description="The candidate each row is, in the same order as `rows`.")
    rows: list[dict[str, str | int | float | None]]


@router.get("/table", tags=["candidates"], summary="The same search as GET /candidates, as table rows")
def candidates_table(found: Annotated[SearchResponse, Depends(search_candidates)]) -> TableRows:
    """The page in the table's columns -- the ones the CSV has -- for a client showing more of them
    than a card does. Takes every parameter `GET /candidates` takes."""
    return TableRows(
        total=found.total,
        columns=list(TABLE_COLUMNS),
        ids=[one.id for one in found.items],
        rows=table_rows(found.items, found.tags),
    )
