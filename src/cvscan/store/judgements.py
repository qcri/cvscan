"""A candidate's field of work, judged once from the record and kept until the record changes."""

from __future__ import annotations

from collections.abc import Mapping

from ..focus.models import FieldOfWork, Focus
from ..research.models import stamp as research_stamp
from .base import StoreBase
from .generation import StaleWork, check


class JudgementsMixin(StoreBase):
    """Remembering and reading field-of-work judgements."""

    def remember_focus(
        self, candidate_id: str, focus: Focus, read_from: str = "", *, started: int | None = None
    ) -> bool:
        """Record what kind of work this candidate does. False when there is no such candidate.

        One row per candidate, replaced rather than versioned: unlike a research dossier, this is
        not a judgement about a moment in the world -- it is a reading of a record that only
        changes when the record does, and a reviewer comparing two of them would be comparing two
        runs of the same question.
        """
        self._settled()
        with self.connect() as conn:
            if started is not None:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    check(conn, started)
                except StaleWork:
                    return False
            changed = conn.execute(
                "INSERT INTO focus (candidate_id, field, because, also_ai, read_from, decided_at) "
                "SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT (candidate_id) DO UPDATE SET "
                "field = excluded.field, because = excluded.because, also_ai = excluded.also_ai, "
                "read_from = excluded.read_from, decided_at = excluded.decided_at",
                (
                    candidate_id,
                    focus.field.value,
                    focus.because,
                    int(focus.also_ai),
                    read_from,
                    research_stamp(),
                    candidate_id,
                ),
            ).rowcount
        return bool(changed)

    def focus_for(self, candidate_id: str, read_from: str | None = None) -> Focus | None:
        """What kind of work this candidate does, if it has been decided from the record as it is.

        `read_from` is the fingerprint of the record now. Pass it and a judgement made from an
        earlier reading comes back as None -- the same answer as never having been judged, which is
        the honest one: the filter then keeps the candidate and the next pass decides them again.
        """
        self._settled()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT field, because, also_ai, read_from FROM focus WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
        if row is None:
            return None
        if read_from is not None and str(row["read_from"]) != read_from:
            return None
        try:
            return Focus(field=FieldOfWork(row["field"]), because=row["because"], also_ai=bool(row["also_ai"]))
        except ValueError:
            # A value written by a later build, read by an earlier one. Unknown is nearer the truth
            # than a wrong label, and leaves the row for a build that understands it.
            return None

    def focus_counts(self) -> dict[str, int]:
        """How many candidates fall in each field of work, for a filter that says what it offers."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT f.field AS field, COUNT(*) AS n FROM focus f "
                "JOIN candidates c ON c.id = f.candidate_id GROUP BY f.field"
            ).fetchall()
        return {row["field"]: int(row["n"]) for row in rows}

    def unjudged_candidates(self, fingerprints: Mapping[str, str] | None = None) -> list[str]:
        """Candidates whose field of work has not been decided from the record as it stands now.

        With `fingerprints` -- candidate id to the hash of their record text -- this also returns
        anyone whose judgement was made from an earlier reading. A re-ingest that rewrites a record
        makes its judgement stale, and a pass that skipped those would leave last month's answer
        excluding somebody the CV no longer describes.
        """
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT c.id AS id, f.candidate_id AS judged, f.read_from AS read_from "
                "FROM candidates c LEFT JOIN focus f ON f.candidate_id = c.id "
                "ORDER BY c.ingested_at, c.id"
            ).fetchall()
        waiting = []
        for row in rows:
            candidate_id = str(row["id"])
            if row["judged"] is None or (
                fingerprints is not None and str(row["read_from"]) != fingerprints.get(candidate_id, "")
            ):
                waiting.append(candidate_id)
        return waiting
