"""What is known about a candidate from outside their CV: research dossiers and publication records.

Dossiers are versioned per candidate. A publication record (`scholar`) is one row per candidate and
is folded back into the candidate's scores when it is remembered.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from ..models import Candidate
from ..research.models import Dossier
from ..research.models import stamp as research_stamp
from ..scholar.models import ScholarRecord
from ..scholar.names import names_agree
from .base import MAX_PARAMETERS, StoreBase, _chunked
from .generation import StaleWork, check
from .hold_check import refuse_if_held

logger = logging.getLogger(__name__)


def _scholar_record(row: sqlite3.Row) -> ScholarRecord:
    return ScholarRecord(
        orcid=row["orcid"],
        name=row["name"] or "",
        h_index=int(row["h_index"]),
        works=int(row["works"] or 0),
        citations=int(row["citations"] or 0),
        affiliation=row["affiliation"],
        source=row["source"],
    )


def _versioned(row: sqlite3.Row) -> Dossier | None:
    """A stored dossier, numbered by its row rather than by whatever the document says.

    None when the document will not read as one. A version written by an older build, or edited by
    hand, is one unreadable row: it should cost a reviewer that version and not their whole research
    history, so the readers skip it and say so in the log rather than raising at every surface.
    """
    try:
        stored = Dossier.model_validate_json(row["doc"])
    except ValidationError as exc:
        logger.warning("research version %s will not read as a dossier: %s", row["version"], exc)
        return None
    return stored.model_copy(update={"version": int(row["version"])})


class DossiersMixin(StoreBase):
    """Research dossiers and looked-up publication records."""

    def remember_research(self, candidate_id: str, dossier: Dossier, *, started: int | None = None) -> Dossier | None:
        """Store a dossier as the next version for this candidate, and return it as stored.

        The version is allocated inside the insert -- `MAX(version) + 1` read in the same statement
        that writes it -- so two reviewers researching the same candidate at once get two versions
        rather than one overwriting the other.

        None when there is nobody by that id -- including when they are deleted while the research
        is being written: research is *about* a candidate, and a dossier with no candidate to hang
        from would be unreachable from every surface and undeletable from most.
        """
        self._settled()
        # The column is the authority on which version this is, and the stored document carries
        # everything else: a number written into both could disagree, and the one a reviewer deletes
        # by is the column.
        stored = dossier.model_copy(update={"candidate_id": candidate_id, "computed_at": research_stamp()})
        with self.connect() as conn:
            if started is not None:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    check(conn, started)
                except StaleWork:
                    return None
            # The candidate is checked *inside* the insert, and by the write itself: with the
            # foreign key gone, a check in a separate statement leaves a window in which a delete
            # can land, and the row that followed would be a dossier about nobody -- unreachable
            # from every surface and undeletable from most. `HAVING` makes the aggregate produce no
            # row at all when the candidate is not there, so nothing is written.
            row = conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) "
                "SELECT ?, COALESCE((SELECT MAX(version) FROM research WHERE candidate_id = ?), 0) + 1, ?, ? "
                "WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "RETURNING version",
                (candidate_id, candidate_id, stored.model_dump_json(), stored.computed_at, candidate_id),
            ).fetchone()
        return stored.model_copy(update={"version": int(row["version"])}) if row else None

    def research_versions(self, candidate_id: str) -> list[Dossier]:
        """Every dossier for this candidate, newest first."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT version, doc FROM research WHERE candidate_id = ? ORDER BY version DESC", (candidate_id,)
            ).fetchall()
        return [dossier for dossier in (_versioned(row) for row in rows) if dossier is not None]

    def research_for(self, candidate_id: str, version: int | None = None) -> Dossier | None:
        """One dossier: the version asked for, or the newest readable one when none is.

        Readable, not merely newest: a row an older build wrote may no longer parse, and returning
        None for it would look to a caller exactly like having no research at all -- which is how
        `cvscan research` came to spend a lookup on a candidate who already had three dossiers.
        """
        self._settled()
        if version is None:
            return next(iter(self.research_versions(candidate_id)), None)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT version, doc FROM research WHERE candidate_id = ? AND version = ?",
                (candidate_id, version),
            ).fetchone()
        return _versioned(row) if row else None

    def research_numbers(self, candidate_id: str) -> list[int]:
        """Every stored version number, readable or not, newest first.

        The one read that does not parse a document: it is what lets a surface tell "there is no
        version 3" from "version 3 is there and will not read", and the second of those is a thing a
        reviewer can act on -- they can delete it.
        """
        self._settled()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT version FROM research WHERE candidate_id = ? ORDER BY version DESC", (candidate_id,)
            ).fetchall()
        return [int(row["version"]) for row in rows]

    def forget_research(self, candidate_id: str, version: int) -> bool:
        """Delete one version. True if there was one to delete.

        Only the version named; the others are separate judgements and are left alone. Numbering
        counts up from whatever survives, so deleting the newest frees its number for the next run --
        which is why every surface shows a version beside the day it was computed, and never the
        number alone.
        """
        self._settled()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refuse_if_held(conn, [candidate_id])
            deleted = conn.execute(
                "DELETE FROM research WHERE candidate_id = ? AND version = ?", (candidate_id, version)
            ).rowcount
        return bool(deleted)

    def _scholar_still_theirs(self, candidate: Candidate) -> ScholarRecord | None:
        """The stored publication record for this candidate, if it is plausibly about them."""
        record = self.scholar_for(candidate.id)
        if record is None or names_agree(candidate.cv.full_name, record.name):
            return record
        logger.warning("stored publication record for %s names %r; ignored", candidate.id, record.name)
        return None

    def remember_scholar(
        self, candidate_id: str, record: ScholarRecord, *, started: int | None = None
    ) -> Candidate | None:
        """Store what an author's public profile says, and apply it to the candidate.

        Both halves, because the surfaces read the materialized row rather than this table: a
        record remembered without rebuilding the candidate would show the old h-index beside their
        name and stay invisible to `h_index_min` and to the research bars until something else
        happened to rescore them. Returns the candidate as it now stands, or None if there was
        nobody to apply the record to.

        Refused outright if the record does not name this candidate: what may not be applied may not
        be stored either, or an h-index would show now and vanish at the next rescore.

        One transaction for the two writes, and the candidate is read again inside it: the insert
        takes the write lock, so a rescore or a re-ingest running at the same time cannot land
        between that read and the rewrite and have its version thrown away.
        """
        self._settled()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT doc FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
            if row is None:
                # A lookup can outlive the candidate it was about: someone deletes or erases a CV
                # halfway through a backfill. Nothing is kept about nobody.
                return None
            known = Candidate.model_validate_json(row["doc"])
            # Against the record as it is under the lock: a re-extraction that corrected the name
            # since the lookup began must be what the publication record is checked against.
            if not names_agree(known.cv.full_name, record.name):
                return None
            try:
                check(conn, started)
            except StaleWork:
                return None
            conn.execute(
                "INSERT INTO scholar (candidate_id, orcid, name, h_index, works, citations, affiliation, "
                "source, looked_up_at) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(candidate_id) DO UPDATE SET orcid = excluded.orcid, name = excluded.name, "
                "h_index = excluded.h_index, works = excluded.works, citations = excluded.citations, "
                "affiliation = excluded.affiliation, source = excluded.source, looked_up_at = excluded.looked_up_at",
                (
                    candidate_id,
                    record.orcid,
                    record.name,
                    record.h_index,
                    record.works,
                    record.citations,
                    record.affiliation,
                    record.source,
                    datetime.now(UTC).isoformat(),
                ),
            )
            rebuilt = self.rescored(known, scholar=record)
            self._delete(conn, candidate_id)
            self._insert(conn, rebuilt)
        return rebuilt

    def scholar_for(self, candidate_id: str) -> ScholarRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM scholar WHERE candidate_id = ?", (candidate_id,)).fetchone()
        return _scholar_record(row) if row else None

    def scholar_for_many(self, candidate_ids: Sequence[str]) -> dict[str, ScholarRecord]:
        """Looked-up records for a page of candidates, in one query."""
        found: dict[str, ScholarRecord] = {}
        with self.connect() as conn:
            for chunk in _chunked(list(candidate_ids), MAX_PARAMETERS):
                rows = conn.execute(
                    f"SELECT * FROM scholar WHERE candidate_id IN ({','.join('?' * len(chunk))})", chunk
                ).fetchall()
                found.update({row["candidate_id"]: _scholar_record(row) for row in rows})
        return found
