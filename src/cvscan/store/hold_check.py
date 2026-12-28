"""Whether a legal hold covers something about to be deleted: the one check every deleting path makes.

Its own module, with nothing of the store's in it, so the aggregates that delete (candidates,
documents, research, conversations) can import it without importing the holds aggregate itself.
See `holds` for what a hold is.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .errors import StoreError

HoldKind = Literal["candidate", "case"]


class OnHold(StoreError):
    """Something a request would delete is covered by an active legal hold."""

    def __init__(self, holds: list[Hold]) -> None:
        self.holds = holds
        super().__init__("On legal hold: nothing it covers can be deleted until the hold is released.")


@dataclass(frozen=True, slots=True)
class Hold:
    id: str
    kind: HoldKind
    subject_id: str
    reason: str
    placed_by: str | None
    placed_at: str
    released_by: str | None = None
    released_at: str | None = None
    release_reason: str | None = None

    @property
    def active(self) -> bool:
        return self.released_at is None


def _hold(row: sqlite3.Row) -> Hold:
    return Hold(
        id=row["id"],
        kind=row["kind"],
        subject_id=row["subject_id"],
        reason=row["reason"],
        placed_by=row["placed_by"],
        placed_at=row["placed_at"],
        released_by=row["released_by"],
        released_at=row["released_at"],
        release_reason=row["release_reason"],
    )


def _marks(values: Iterable[str]) -> tuple[str, list[str]]:
    listed = sorted(set(values))
    return ", ".join("?" * len(listed)), listed


def _held(conn: sqlite3.Connection, candidate_ids: Iterable[str] = (), case_ids: Iterable[str] = ()) -> list[Hold]:
    """The active holds covering any of these candidates or cases, read in the caller's transaction.

    A candidate is covered by a hold on them or on any case about them; a case by a hold on it or on
    its candidate.
    """
    candidates = {one for one in candidate_ids if one}
    cases = {one for one in case_ids if one}
    found: dict[str, Hold] = {}
    if candidates:
        marks, values = _marks(candidates)
        rows = conn.execute(
            f"""SELECT * FROM holds WHERE released_at IS NULL AND (
                    (kind = 'candidate' AND subject_id IN ({marks}))
                 OR (kind = 'case' AND subject_id IN (SELECT id FROM cases WHERE candidate_id IN ({marks}))))""",
            (*values, *values),
        ).fetchall()
        found.update((row["id"], _hold(row)) for row in rows)
    if cases:
        marks, values = _marks(cases)
        rows = conn.execute(
            f"""SELECT * FROM holds WHERE released_at IS NULL AND (
                    (kind = 'case' AND subject_id IN ({marks}))
                 OR (kind = 'candidate' AND subject_id IN (
                        SELECT candidate_id FROM cases WHERE id IN ({marks}) AND candidate_id != '')))""",
            (*values, *values),
        ).fetchall()
        found.update((row["id"], _hold(row)) for row in rows)
    return sorted(found.values(), key=lambda hold: hold.placed_at)


def refuse_if_held(conn: sqlite3.Connection, candidate_ids: Iterable[str] = (), case_ids: Iterable[str] = ()) -> None:
    if holds := _held(conn, candidate_ids, case_ids):
        raise OnHold(holds)
