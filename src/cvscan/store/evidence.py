"""What each stage's evaluators read, fixed as the stage opened; and what each person was shown.

Two records the hiring workflow keeps beside the case, both written by the store and read by the
API: `stage_evidence` (one per opened stage) and `exposures` (the ledger
`cvscan.workflow.independence` reads).
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..models import Candidate
from ..pdf import document_at
from ..workflow.independence import Exposure, ExposureKind, ExposureSource
from .base import StoreBase
from .documents import copies_by_digest


def fingerprint(record_json: str) -> str:
    """A short hash of a candidate's stored record, to tell whether it changed since a snapshot."""
    return hashlib.sha256(record_json.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class EvidenceDocument:
    digest: str
    filename: str
    bytes: int
    #: The store holds its own copy, so it can be served whatever happens to the original.
    kept: bool


@dataclass(frozen=True, slots=True)
class StageEvidence:
    case_id: str
    stage_idx: int
    taken_at: str
    candidate: Candidate
    fingerprint: str
    documents: list[EvidenceDocument]
    #: Kept when the store was upgraded, after the stage had opened: what it opened with is unknown.
    at_upgrade: bool = False


class EvidenceMixin(StoreBase):
    """Stage evidence snapshots and the exposures ledger."""

    # Evidence

    def _take_evidence(
        self, conn: sqlite3.Connection, case_id: str, idx: int, candidate_id: str, at: str, *, at_upgrade: bool = False
    ) -> None:
        """Fix the evidence of stage `idx` as it opens, in the opening's transaction.

        The record is copied as stored. Each attached document is copied into the store's own
        document copies -- named by its hash, so a copy already there is reused -- and listed with
        whether the copy could be made: a document whose file is gone or changed is listed as such
        rather than silently dropped, since the evaluators should know something was sent.
        """
        row = conn.execute("SELECT doc FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
        if row is None:
            return
        record = row["doc"]
        conn.execute(
            "INSERT OR IGNORE INTO stage_evidence (case_id, stage_idx, taken_at, record, fingerprint, at_upgrade) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (case_id, idx, at, record, fingerprint(record), int(at_upgrade)),
        )
        # The documents of the case's unit and the institution's (no unit); a case with no unit
        # (opened before units, or install-wide) reads every one, as it did before units.
        unit = conn.execute("SELECT unit_id FROM cases WHERE id = ?", (case_id,)).fetchone()
        unit_id = unit["unit_id"] if unit is not None else None
        documents = conn.execute(
            "SELECT digest, filename, source_path, bytes FROM documents WHERE candidate_id = ?"
            + (" AND unit_id IN (?, '')" if unit_id else "")
            + " ORDER BY found_at, rowid",
            (candidate_id, unit_id) if unit_id else (candidate_id,),
        ).fetchall()
        for copies in copies_by_digest(documents).values():
            # The first copy that can be kept, verified against its digest; else the oldest, unkept.
            keep = self._keep_for_evidence
            keepable = (row for row in copies if keep(row["digest"], row["source_path"], int(row["bytes"])))
            one = next(keepable, None)
            kept = one is not None
            one = one or copies[0]
            conn.execute(
                "INSERT OR IGNORE INTO stage_evidence_documents (case_id, stage_idx, digest, filename, bytes, kept) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, idx, one["digest"], one["filename"], int(one["bytes"]), int(kept)),
            )

    def _evidence_for_open_stages(self) -> int:
        """Keep evidence now for stages opened before the store kept it; how many got some.

        Their evidence as they opened is lost, so the next best true thing is kept: the record from
        here on, marked as kept at the upgrade, so every later reader of the stage at least reads
        the same record and is told when it was fixed. Idempotent; run as the store opens.
        """
        now = datetime.now(UTC).isoformat()
        with self.connect() as conn:
            owed = conn.execute(
                """SELECT s.case_id, s.idx, c.candidate_id FROM case_stages s
                   JOIN cases c ON c.id = s.case_id
                   WHERE s.opened_at IS NOT NULL AND c.data_state = 'identified'
                     AND NOT EXISTS (SELECT 1 FROM stage_evidence e
                                     WHERE e.case_id = s.case_id AND e.stage_idx = s.idx)"""
            ).fetchall()
            for one in owed:
                self._take_evidence(conn, one["case_id"], one["idx"], one["candidate_id"], now, at_upgrade=True)
        return len(owed)

    def _keep_for_evidence(self, digest: str, source_path: str, size: int) -> bool:
        if self.kept_document_path(digest).is_file():
            return True
        found = document_at(source_path, size)
        return found is not None and self.keep_document(digest, found) is not None

    def stage_evidence(self, case_id: str, idx: int) -> StageEvidence | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT taken_at, record, fingerprint, at_upgrade FROM stage_evidence "
                "WHERE case_id = ? AND stage_idx = ?",
                (case_id, idx),
            ).fetchone()
            if row is None:
                return None
            documents = conn.execute(
                "SELECT digest, filename, bytes, kept FROM stage_evidence_documents "
                "WHERE case_id = ? AND stage_idx = ? ORDER BY rowid",
                (case_id, idx),
            ).fetchall()
        return StageEvidence(
            case_id=case_id,
            stage_idx=idx,
            taken_at=row["taken_at"],
            candidate=Candidate.model_validate_json(row["record"]),
            fingerprint=row["fingerprint"],
            at_upgrade=bool(row["at_upgrade"]),
            documents=[
                EvidenceDocument(
                    digest=one["digest"], filename=one["filename"], bytes=int(one["bytes"]), kept=bool(one["kept"])
                )
                for one in documents
            ],
        )

    def evidence_stages(self, case_id: str) -> set[int]:
        with self.connect() as conn:
            rows = conn.execute("SELECT stage_idx FROM stage_evidence WHERE case_id = ?", (case_id,)).fetchall()
        return {row["stage_idx"] for row in rows}

    def record_fingerprint(self, candidate_id: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT doc FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
        return fingerprint(row["doc"]) if row else None

    def evidence_document(self, digest: str) -> Path:
        """Where the store's own copy of an evidence document is, whether or not it is there."""
        return self.kept_document_path(digest)

    # Exposures

    def record_exposures(
        self,
        user_id: str,
        candidate_ids: Iterable[str],
        kind: ExposureKind,
        source: ExposureSource,
        *,
        case_id: str | None = None,
        stage_idx: int | None = None,
    ) -> None:
        """Note that `user_id` was just shown `kind` about these candidates. The first time is kept."""
        ids = list(dict.fromkeys(candidate_ids))
        if not ids:
            return
        at = datetime.now(UTC).isoformat()
        with self.connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO exposures (user_id, candidate_id, kind, source, case_id, stage_idx, first_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (user_id, one, kind.value, source.value, case_id or "", -1 if stage_idx is None else stage_idx, at)
                    for one in ids
                ],
            )

    def same_person(self, candidate_ids: frozenset[str]) -> dict[str, list[str]]:
        """For each candidate, the other records holding the same email: the same person's other CVs."""
        if not candidate_ids:
            return {}
        marks = ", ".join("?" * len(candidate_ids))
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT a.id AS source, b.id AS other FROM candidates a
                    JOIN candidates b ON LOWER(TRIM(b.email)) = LOWER(TRIM(a.email)) AND b.id != a.id
                    WHERE a.id IN ({marks}) AND a.email IS NOT NULL AND TRIM(a.email) != ''""",
                sorted(candidate_ids),
            ).fetchall()
        others: dict[str, list[str]] = {}
        for row in rows:
            others.setdefault(row["source"], []).append(row["other"])
        return others

    def exposures_about(self, candidate_id: str, user_ids: Sequence[str]) -> list[Exposure]:
        """What cvscan showed these people about this candidate, earliest first.

        Under any of the person's records: what someone read about their earlier CV weighs on an
        evaluation of the later one just the same. Each exposure keeps the record it was about.
        """
        with self.connect() as conn:
            return exposures_in(conn, candidate_id, user_ids)


def exposures_in(conn: sqlite3.Connection, candidate_id: str, user_ids: Sequence[str]) -> list[Exposure]:
    """`EvidenceMixin.exposures_about`, in the caller's transaction."""
    if not user_ids or not candidate_id:
        return []
    people = list(dict.fromkeys(user_ids))
    others = conn.execute(
        """SELECT b.id FROM candidates a
           JOIN candidates b ON LOWER(TRIM(b.email)) = LOWER(TRIM(a.email)) AND b.id != a.id
           WHERE a.id = ? AND a.email IS NOT NULL AND TRIM(a.email) != ''""",
        (candidate_id,),
    ).fetchall()
    records = [candidate_id, *(row["id"] for row in others)]
    rows = conn.execute(
        "SELECT user_id, candidate_id, kind, source, case_id, stage_idx, first_at FROM exposures "
        f"WHERE candidate_id IN ({','.join('?' * len(records))}) "
        f"AND user_id IN ({','.join('?' * len(people))}) ORDER BY first_at",
        (*records, *people),
    ).fetchall()
    return [
        Exposure(
            user_id=row["user_id"],
            candidate_id=row["candidate_id"],
            kind=ExposureKind(row["kind"]),
            source=ExposureSource(row["source"]),
            case_id=row["case_id"] or None,
            stage_idx=None if row["stage_idx"] < 0 else row["stage_idx"],
            first_at=row["first_at"],
        )
        for row in rows
    ]
