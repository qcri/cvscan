"""Virtual interviews, stored as numbered versions per candidate."""

from __future__ import annotations

import logging
import sqlite3

from pydantic import ValidationError

from ..interview.models import Interview, interview_stamp
from .base import StoreBase
from .generation import StaleWork, check
from .hold_check import refuse_if_held
from .records import InterviewSummary

logger = logging.getLogger(__name__)


def _interviewed(row: sqlite3.Row) -> Interview | None:
    """A stored virtual interview, numbered by its row. None when it will not read, for the same
    reason `_versioned` returns None: one unreadable row should cost that version and not the lot."""
    try:
        stored = Interview.model_validate_json(row["doc"])
    except ValidationError as exc:
        logger.warning("interview version %s will not read: %s", row["version"], exc)
        return None
    return stored.model_copy(update={"version": int(row["version"])})


class InterviewsMixin(StoreBase):
    """Remembering, listing, reading and forgetting virtual interviews."""

    def remember_interview(
        self, candidate_id: str, interview: Interview, *, started: int | None = None
    ) -> Interview | None:
        """Store a virtual interview as the next version for this candidate, and return it as stored.

        The same shape as `remember_research` and for the same reasons: the version is allocated
        inside the insert so two reviewers do not overwrite each other, and the candidate is checked
        by the write itself so an interview about nobody is never written.
        """
        self._settled()
        stored = interview.model_copy(update={"candidate_id": candidate_id, "computed_at": interview_stamp()})
        with self.connect() as conn:
            if started is not None:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    check(conn, started)
                except StaleWork:
                    return None
            row = conn.execute(
                "INSERT INTO interviews (candidate_id, version, doc, computed_at) "
                "SELECT ?, COALESCE((SELECT MAX(version) FROM interviews WHERE candidate_id = ?), 0) + 1, ?, ? "
                "WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "RETURNING version",
                (candidate_id, candidate_id, stored.model_dump_json(), stored.computed_at, candidate_id),
            ).fetchone()
        return stored.model_copy(update={"version": int(row["version"])}) if row else None

    def interview_versions(self, candidate_id: str) -> list[Interview]:
        """Every virtual interview for this candidate, newest first."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT version, doc FROM interviews WHERE candidate_id = ? ORDER BY version DESC", (candidate_id,)
            ).fetchall()
        return [one for one in (_interviewed(row) for row in rows) if one is not None]

    def interview_summaries(self, candidate_id: str) -> dict[int, InterviewSummary]:
        """Enough of each stored interview to label it in a picker, newest first.

        Not the documents. An interview holds every question, every answer and every grader note,
        and a version list that parsed all of them to print "v3 · hire" grew with the volume of
        generated prose rather than with the number of runs. SQLite reads the four values out of
        the JSON itself, so nothing here is proportional to how much was written.
        """
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                # `json_valid` first, and not only for tidiness: `json_extract` raises on a
                # malformed document, so one hand-edited row would take the whole version list with
                # it. A row that will not parse is simply absent here, and the caller lists it as
                # unreadable -- which is what a reviewer needs in order to delete it.
                # Valid JSON carrying the one field `Interview` actually requires. Testing
                # `$.verdict` was stricter than what `_interviewed()` applies -- that field has a
                # default, so an older build's row read as "will not read" in the picker while
                # `interview_for()` parsed it fine -- and testing only `json_valid` is looser, which
                # labels a row in the picker that then refuses to open. `candidate_id` is the model's
                # only required field, so this is the same question the parser asks.
                "SELECT version, computed_at, "
                "COALESCE(json_extract(doc, '$.verdict'), '') AS verdict, "
                "COALESCE(json_extract(doc, '$.role'), '') AS role, "
                "COALESCE(json_array_length(doc, '$.exchanges'), 0) AS questions "
                "FROM interviews WHERE candidate_id = ? AND json_valid(doc) "
                "AND json_extract(doc, '$.candidate_id') IS NOT NULL "
                "ORDER BY version DESC",
                (candidate_id,),
            ).fetchall()
        return {
            int(row["version"]): InterviewSummary(
                version=int(row["version"]),
                computed_at=row["computed_at"] or "",
                verdict=row["verdict"] or "",
                role=row["role"] or "",
                questions=int(row["questions"] or 0),
            )
            for row in rows
        }

    def interview_for(self, candidate_id: str, version: int | None = None) -> Interview | None:
        """One interview: the version asked for, or the newest readable one when none is."""
        self._settled()
        with self.connect() as conn:
            if version is None:
                rows = conn.execute(
                    "SELECT version, doc FROM interviews WHERE candidate_id = ? ORDER BY version DESC",
                    (candidate_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT version, doc FROM interviews WHERE candidate_id = ? AND version = ?",
                    (candidate_id, version),
                ).fetchall()
        for row in rows:
            if (one := _interviewed(row)) is not None:
                return one
        return None

    def interview_numbers(self, candidate_id: str) -> list[int]:
        """Every stored interview version, readable or not, newest first."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT version FROM interviews WHERE candidate_id = ? ORDER BY version DESC", (candidate_id,)
            ).fetchall()
        return [int(row["version"]) for row in rows]

    def forget_interview(self, candidate_id: str, version: int) -> bool:
        """Delete one stored interview. True when there was one to delete."""
        self._settled()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refuse_if_held(conn, [candidate_id])
            deleted = conn.execute(
                "DELETE FROM interviews WHERE candidate_id = ? AND version = ?", (candidate_id, version)
            ).rowcount
        return bool(deleted)
