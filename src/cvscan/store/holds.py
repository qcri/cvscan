"""Legal holds: while one is active, nothing it covers is deleted (docs/design/hiring-workflow.md, "Holds").

A hold on a **candidate** covers their corpus data and every case about them; a hold on a **case**
covers that case and its candidate's corpus data, not the candidate's other cases. Holds can be placed
before any case exists -- a complaint at screening. Several can cover one subject; each is released on
its own, with a reason.

Placing a hold also *preserves*: each covered candidate's record and documents, CV included, are
copied as they stand (`hold_evidence`), the way a stage's evidence is, so a rescore or a re-ingest
after the complaint cannot change what was preserved. Refusing deletes is `_held`, called inside the
deleting transaction by every path that deletes candidate or case data.
"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from ..accounts import Actor
from .base import StoreBase
from .documents import copies_by_digest
from .errors import StoreError
from .hold_check import Hold, HoldKind, OnHold, _held, _hold, refuse_if_held

__all__ = ["Hold", "HoldKind", "HoldRefused", "HoldsMixin", "OnHold", "refuse_if_held"]


class HoldRefused(StoreError):
    """A hold cannot be placed or released as asked."""


class HoldsMixin(StoreBase):
    """Placing, releasing and listing legal holds, and what they preserved."""

    def place_hold(self, kind: HoldKind, subject_id: str, *, reason: str, actor: Actor) -> Hold:
        """Place a hold and preserve what it covers, in one transaction."""
        reason = reason.strip()
        if not reason:
            raise HoldRefused("Say why the hold is placed.")
        now = datetime.now(UTC).isoformat()
        hold_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if kind == "candidate":
                known = conn.execute("SELECT 1 FROM candidates WHERE id = ?", (subject_id,)).fetchone() or (
                    conn.execute("SELECT 1 FROM cases WHERE candidate_id = ? LIMIT 1", (subject_id,)).fetchone()
                )
                if not subject_id or not known:
                    raise HoldRefused("No such candidate.")
                covered = [subject_id]
            elif kind == "case":
                row = conn.execute("SELECT candidate_id, data_state FROM cases WHERE id = ?", (subject_id,)).fetchone()
                if row is None:
                    raise HoldRefused("No such case.")
                covered = [row["candidate_id"]] if row["candidate_id"] else []
            else:
                raise HoldRefused("A hold is on a candidate or a case.")
            conn.execute(
                "INSERT INTO holds (id, kind, subject_id, reason, placed_by, placed_at) VALUES (?,?,?,?,?,?)",
                (hold_id, kind, subject_id, reason, actor.id, now),
            )
            for candidate_id in covered:
                self._preserve(conn, hold_id, candidate_id, now)
            row = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
        return _hold(row)

    def _preserve(self, conn: sqlite3.Connection, hold_id: str, candidate_id: str, at: str) -> None:
        """Copy a candidate's record and documents, CV first, into the hold's evidence.

        Nothing to copy for a candidate already deleted (a case whose candidate went before the hold):
        the case keeps its own stage evidence, which the hold now protects.
        """
        row = conn.execute("SELECT doc, source_path FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
        if row is None:
            return
        conn.execute(
            "INSERT OR IGNORE INTO hold_evidence (hold_id, candidate_id, taken_at, record) VALUES (?,?,?,?)",
            (hold_id, candidate_id, at, row["doc"]),
        )
        # The CV: its digest is the candidate's id, so it is kept as a document copy under that name.
        sources = [] if (kept := self.original(candidate_id)) is None else [str(kept)]
        sources.append(row["source_path"])
        kept_cv = any(self._keep_for_hold(candidate_id, source) for source in sources)
        conn.execute(
            "INSERT OR IGNORE INTO hold_evidence_documents (hold_id, candidate_id, digest, filename, bytes, kept) "
            "VALUES (?,?,?,?,?,?)",
            (hold_id, candidate_id, candidate_id, "CV.pdf", self._size_of(candidate_id), int(kept_cv)),
        )
        documents = conn.execute(
            "SELECT digest, filename, source_path, bytes FROM documents WHERE candidate_id = ? "
            "ORDER BY found_at, rowid",
            (candidate_id,),
        ).fetchall()
        for copies in copies_by_digest(documents).values():
            keepable = (
                one for one in copies if self._keep_for_evidence(one["digest"], one["source_path"], int(one["bytes"]))
            )
            one = next(keepable, None)
            kept_one = one is not None
            one = one or copies[0]
            conn.execute(
                "INSERT OR IGNORE INTO hold_evidence_documents (hold_id, candidate_id, digest, filename, bytes, kept) "
                "VALUES (?,?,?,?,?,?)",
                (hold_id, candidate_id, one["digest"], one["filename"], int(one["bytes"]), int(kept_one)),
            )

    def _keep_for_hold(self, digest: str, source: str) -> bool:
        """Whether the hold's copy of this CV is there and is the CV: an existing copy is checked
        against its digest (a hold that protects the wrong bytes protects nothing) and replaced
        from `source` if it does not match."""
        kept = self.kept_document_path(digest)
        if kept.is_file():
            if _digest_of(kept) == digest:
                return True
            kept.unlink(missing_ok=True)
        path = Path(source)
        return path.is_file() and self.keep_document(digest, path) is not None

    def _size_of(self, digest: str) -> int:
        path = self.kept_document_path(digest)
        return path.stat().st_size if path.is_file() else 0

    def release_hold(self, hold_id: str, *, reason: str, actor: Actor) -> Hold:
        reason = reason.strip()
        if not reason:
            raise HoldRefused("Say why the hold is released.")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "UPDATE holds SET released_by = ?, released_at = ?, release_reason = ? "
                "WHERE id = ? AND released_at IS NULL",
                (actor.id, datetime.now(UTC).isoformat(), reason, hold_id),
            ).rowcount:
                if conn.execute("SELECT 1 FROM holds WHERE id = ?", (hold_id,)).fetchone() is None:
                    raise HoldRefused("No such hold.")
                raise HoldRefused("That hold is already released.")
            row = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
            # What it preserved had no purpose but the hold; another hold keeps its own copy.
            digests = [
                str(one["digest"])
                for one in conn.execute("SELECT digest FROM hold_evidence_documents WHERE hold_id = ?", (hold_id,))
            ]
            conn.execute("DELETE FROM hold_evidence_documents WHERE hold_id = ?", (hold_id,))
            conn.execute("DELETE FROM hold_evidence WHERE hold_id = ?", (hold_id,))
        # After the commit: copies nobody else refers to now go, checked under the write lock.
        self._forget_kept_copies(digests)
        return _hold(row)

    def hold(self, hold_id: str) -> Hold | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
        return _hold(row) if row else None

    def holds(self, *, active: bool | None = None) -> list[Hold]:
        """Every hold, newest first; `active` True or False to keep only those."""
        where = "" if active is None else ("WHERE released_at IS NULL" if active else "WHERE released_at IS NOT NULL")
        with self.connect() as conn:
            rows = conn.execute(f"SELECT * FROM holds {where} ORDER BY placed_at DESC").fetchall()
        return [_hold(row) for row in rows]

    def holds_covering(self, *, candidate_ids: Iterable[str] = (), case_ids: Iterable[str] = ()) -> list[Hold]:
        with self.connect() as conn:
            return _held(conn, candidate_ids, case_ids)


def _digest_of(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None
