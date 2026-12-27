"""Files beside the record: the kept copy of each CV, and the other documents a candidate sent.

The database holds rows; the bytes live in directories beside it (`<db>-originals`,
`<db>-documents`). Every file served is checked against the hash that names it.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from stat import S_ISREG
from typing import IO
from uuid import uuid4

from ..models import UPLOAD_SOURCE_PREFIX, Candidate, SuppliedDocument
from ..pdf import content_hash, document_at, verified_copy
from ..research.models import stamp as research_stamp
from .base import StoreBase
from .records import Attachment
from .tags import seen_sql

logger = logging.getLogger(__name__)

#: Beyond this a file is not a CV, whatever a record says, and is refused without being read. Four
#: times the largest upload cvscan accepts by default, so a real scanned CV is never near it, and
#: small enough that a `source_path` repointed at a disk image costs a stat instead of a copy.
MOST_A_CV_CAN_BE = 128 * 1024 * 1024


def copies_by_digest(rows: Sequence[sqlite3.Row]) -> dict[str, list[sqlite3.Row]]:
    """Rows (oldest first) grouped by document, each group oldest first."""
    by_digest: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_digest.setdefault(row["digest"], []).append(row)
    return by_digest


def one_per_digest(rows: Sequence[sqlite3.Row]) -> list[sqlite3.Row]:
    """One whole row for each document, from rows ordered oldest first.

    The same file can be attached for two units, from two places under two names. Each is kept
    whole: the first whose file is still where it was attached, else the oldest, so a name is
    never paired with another copy's path."""
    return [
        next((row for row in copies if document_at(row["source_path"], int(row["bytes"])) is not None), copies[0])
        for copies in copies_by_digest(rows).values()
    ]


class DocumentsMixin(StoreBase):
    """Kept original PDFs and supplied documents."""

    @property
    def originals(self) -> Path:
        """Directory holding PDFs the store keeps a copy of.

        Beside the database and named after it, so a directory holding two stores keeps them
        apart, and so a backup that copies the database file's neighbours takes the PDFs too.
        """
        return self.path.with_name(self.path.name + "-originals")

    def keep_original(self, candidate_id: str, source: Path) -> Path | None:
        """Keep a copy of the PDF a candidate was extracted from. Returns where it went.

        For uploads, which are read from a temporary directory that is deleted immediately: the
        record would otherwise be all that survives, and a reviewer could never see the document
        behind it. Named by candidate id, which is the PDF's SHA-256, so the same bytes uploaded
        twice are stored once and a kept file can always be checked against the record it claims
        to belong to.
        """
        target = self.original_path(candidate_id)
        if target.exists():
            return target
        try:
            self.originals.mkdir(parents=True, exist_ok=True)
            # Written beside the target and renamed, so a crash or a full disk cannot leave a
            # half-copied PDF sitting under a name that says it is complete.
            partial = target.with_suffix(".partial")
            partial.write_bytes(source.read_bytes())
            partial.replace(target)
        except OSError as exc:
            # The candidate is already stored; losing the copy costs the PDF view, not the record.
            logger.warning("could not keep a copy of %s: %s", source.name, exc)
            return None
        return target

    def original_path(self, candidate_id: str) -> Path:
        """Where a kept copy lives, whether or not one is there."""
        return self.originals / f"{candidate_id}.pdf"

    def original(self, candidate_id: str) -> Path | None:
        """The kept copy of a candidate's PDF, if the store has one."""
        path = self.original_path(candidate_id)
        return path if path.is_file() else None

    @property
    def kept_documents(self) -> Path:
        """Directory holding supplied documents the store keeps a copy of.

        Beside the database and named after it, as `originals` is, so a directory holding two
        stores keeps them apart and a backup that takes the database's neighbours takes these too.
        """
        return self.path.with_name(self.path.name + "-documents")

    def kept_document_path(self, digest: str) -> Path:
        """Where a kept copy of that document lives, whether or not one is there.

        Named by the document's own hash rather than by the candidate: the same reference letter
        sent for two people is one file, and a name that says what the bytes are is a name that can
        be checked against the record claiming them.
        """
        return self.kept_documents / f"{digest}.pdf"

    def keep_document(self, digest: str, source: Path) -> Path | None:
        """Keep a copy of a supplied document. Returns where it went, or None if it could not be.

        For uploads, which are read from a temporary directory that is deleted as the response is
        written. A document attached from there would be a record pointing at a file that no longer
        exists -- indistinguishable, later, from one somebody moved.

        Copied through `verified_copy`, the same hash-while-reading the CVs are served through, for
        two reasons beyond not writing the loop twice. A whole upload is never resident, so several
        large scans at once cannot exhaust the process. And the bytes are hashed *as they are
        copied*, so a source that changed between being measured and being copied is refused rather
        than stored under a digest it no longer has.
        """
        target = self.kept_document_path(digest)
        if target.exists():
            return target
        copied = verified_copy(source, digest=digest, most=MOST_A_CV_CAN_BE)
        if copied is None:
            # The candidate is already stored; losing the copy costs the document, not the record.
            logger.warning("could not keep a copy of %s: it is not %s", source.name, digest[:12])
            return None
        # Written under a name of its own and renamed, so a crash or a full disk cannot leave a
        # half-copied file under a name that says it is complete -- and so two passes keeping the
        # same document cannot write over each other's half-written file.
        partial = target.with_name(f"{target.name}.{uuid4().hex[:8]}.partial")
        try:
            self.kept_documents.mkdir(parents=True, exist_ok=True)
            with copied, partial.open("wb") as writing:
                while block := copied.read(1 << 20):
                    writing.write(block)
            partial.replace(target)
        except OSError as exc:
            logger.warning("could not keep a copy of %s: %s", source.name, exc)
            # Whatever was written goes: a half-copied file under a `.partial` name is litter, and
            # nothing will ever come back for it.
            partial.unlink(missing_ok=True)
            return None
        return target

    def _unreferenced(self, digests: Sequence[str]) -> list[str]:
        """Which of these digests no document row mentions any more.

        Asked in its own connection, after the rows are gone and committed. Deleting the file while
        the transaction is still open is the wrong order: a crash between the unlink and the commit
        rolls the row back and leaves a live record pointing at a file that is not there, which is
        a lie the store cannot detect. An orphaned file is the other way round -- recoverable, and
        invisible to a reviewer.
        """
        if not digests:
            return []
        with self.connect() as conn:
            return [
                digest
                for digest in dict.fromkeys(digests)
                if conn.execute("SELECT 1 FROM documents WHERE digest = ? LIMIT 1", (digest,)).fetchone() is None
                # A stage's evidence holds on to its copy: what evaluators read stays readable.
                and conn.execute(
                    "SELECT 1 FROM stage_evidence_documents WHERE digest = ? AND kept = 1 LIMIT 1", (digest,)
                ).fetchone()
                is None
            ]

    def _forget_kept_copies(self, digests: Sequence[str]) -> None:
        """Remove the store's own copies of documents nothing refers to any more.

        Only the store's own: a document attached from a corpus folder is somebody else's file and
        stays where it is. A kept copy is named by the digest and shared by every record holding
        those bytes, so the last record to go is the one that takes the file.
        """
        for digest in self._unreferenced(digests):
            self.kept_document_path(digest).unlink(missing_ok=True)

    def _pdf_candidates(self, candidate: Candidate) -> list[Path]:
        """The files that could be this candidate's PDF, best first.

        The store's own copy leads, which is what an upload leaves behind; then the path the record
        was ingested from, which only a CLI or a server-side ingest has. Anything too large to be a
        CV is dropped by its size before a byte of it is read: a `source_path` that has come to name
        something enormous is refused for nothing, and only the hash could refuse it otherwise.
        """
        found = [] if (kept := self.original(candidate.id)) is None else [kept]
        if not candidate.source_path.startswith(UPLOAD_SOURCE_PREFIX):
            found.append(Path(candidate.source_path))
        return [path for path in found if path.suffix.lower() == ".pdf" and self._worth_reading(path)]

    @staticmethod
    def _worth_reading(path: Path) -> bool:
        try:
            stat = path.stat()
        except OSError:
            return False
        if not S_ISREG(stat.st_mode):
            # A fifo or a device at this path would read forever, and neither is a CV.
            return False
        if stat.st_size > MOST_A_CV_CAN_BE:
            logger.warning("%s is %d bytes, too large to be a CV; not reading it", path, stat.st_size)
            return False
        return True

    def open_source_pdf(self, candidate: Candidate) -> IO[bytes] | None:
        """The PDF this candidate was extracted from, checked and ready to read from its start.

        Every candidate file is checked against the candidate's id, which is the SHA-256 of the PDF
        it was read from: a stored source is only a path, the CLI records relative ones that resolve
        against whatever directory a surface was started in, and any path can be rewritten
        afterwards. Handing back a different CV under this candidate's name would be worse than
        handing back none -- and that check is what makes this safe to serve over HTTP, because the
        only bytes it can return are ones that hash to the id being asked about.

        What comes back is a copy taken in the same pass that hashed it, not the file itself -- see
        `verified_copy`, which supplied documents are served through too, for why a handle alone
        would not do. A `source_path` that has come to name something enormous is refused by
        `_worth_reading` for a stat rather than read into a copy at all.

        The caller closes it.
        """
        for path in self._pdf_candidates(candidate):
            copy = verified_copy(path, digest=candidate.id, most=MOST_A_CV_CAN_BE)
            if copy is not None:
                return copy
        return None

    def source_pdf(self, candidate: Candidate) -> Path | None:
        """Where the candidate's own PDF is, for a caller that wants the path rather than the bytes.

        Checked the same way, so a path only comes back once the file at it has been proved to be
        this candidate's. A caller that is about to *read* the file should ask for the bytes
        instead: between this answering and that caller opening the path, the file can change.
        """
        for path in self._pdf_candidates(candidate):
            try:
                if content_hash(path) == candidate.id:
                    return path
            except OSError as exc:
                logger.warning("could not read %s to check it is %s: %s", path, candidate.id, exc)
        return None

    def remember_document(self, candidate_id: str, document: SuppliedDocument, unit: str = "") -> Attachment:
        """Attach one supplied document to a candidate, and say which of three things happened.

        Three, not two. "Already attached" and "there is no such candidate any more" are both a row
        that was not written, and reporting the second as the first would tell an operator a
        document is on a record when it is on nothing at all -- a silent loss during the seconds
        between one process scanning a folder and another deleting the candidate.

        Nothing is read out of the file. This records that the candidate sent it, where it came
        from and how big it is, so a reviewer can open it -- which is the whole of what a cover
        letter is for. A document already attached is left alone rather than re-dated, so a
        re-scan of a growing folder does not rewrite the history of what arrived when. Where it
        now sits is a separate question, answered by `repoint_document`: a folder that moved has
        not changed what arrived, only where the copy is.
        """
        self._settled()
        with self.connect() as conn:
            changed = conn.execute(
                "INSERT INTO documents (candidate_id, unit_id, digest, filename, source_path, bytes, found_at) "
                "SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT (candidate_id, unit_id, digest) DO NOTHING",
                (
                    candidate_id,
                    unit,
                    document.digest,
                    document.filename,
                    document.source_path,
                    document.bytes,
                    document.found_at or research_stamp(),
                    candidate_id,
                ),
            ).rowcount
            if changed:
                return Attachment.attached
            # Nothing was written, and the two reasons are worth telling apart: the row is already
            # there, or the candidate is not. Asked in the same connection so the answer is about
            # the database the insert just failed against.
            here = conn.execute(
                "SELECT 1 FROM documents WHERE candidate_id = ? AND unit_id = ? AND digest = ?",
                (candidate_id, unit, document.digest),
            ).fetchone()
        return Attachment.already if here else Attachment.no_candidate

    def repoint_document(self, candidate_id: str, digest: str, *, filename: str, source_path: str) -> bool:
        """Record that an already-attached document now lives somewhere else. True when it moved.

        The digest is the document's identity, so a renamed or moved file is the same document at a
        new address -- and without this, re-scanning a corpus whose folders were tidied would leave
        every record pointing at a path that no longer exists, reporting documents as lost while
        the files sat one directory away. `found_at` is deliberately untouched: when the document
        arrived is not what changed.
        """
        self._settled()
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE documents SET filename = ?, source_path = ? "
                "WHERE candidate_id = ? AND digest = ? AND source_path <> ?",
                (filename, source_path, candidate_id, digest, source_path),
            ).rowcount
        return bool(changed)

    def documents_for(self, candidate_id: str, seen: frozenset[str] | None = None) -> list[SuppliedDocument]:
        """Everything else this candidate sent, oldest first: with units on, what came with the
        applications of the units in `seen` (None: every unit's). One file sent to two units is
        listed once."""
        self._settled()
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT digest, filename, source_path, bytes, found_at FROM documents "
                f"WHERE candidate_id = ?{clause} ORDER BY found_at, rowid",
                (candidate_id, *units),
            ).fetchall()
        rows = one_per_digest(rows)
        return [
            SuppliedDocument(
                digest=row["digest"],
                filename=row["filename"],
                source_path=row["source_path"],
                bytes=int(row["bytes"]),
                found_at=row["found_at"],
            )
            for row in rows
        ]

    def document_copies(
        self, candidate_id: str, digest: str, seen: frozenset[str] | None = None
    ) -> list[SuppliedDocument]:
        """Every attachment of one document in `seen`, oldest first: the same file sent to two units
        from two places. Serving tries each, so one copy replaced since does not hide another."""
        self._settled()
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT digest, filename, source_path, bytes, found_at FROM documents "
                f"WHERE candidate_id = ? AND digest = ?{clause} ORDER BY found_at, rowid",
                (candidate_id, digest, *units),
            ).fetchall()
        return [
            SuppliedDocument(
                digest=row["digest"],
                filename=row["filename"],
                source_path=row["source_path"],
                bytes=int(row["bytes"]),
                found_at=row["found_at"],
            )
            for row in rows
        ]

    def forget_document(self, candidate_id: str, digest: str, seen: frozenset[str] | None = None) -> bool:
        """Detach one document.

        A document attached from a folder is somebody else's file and is left exactly where it is.
        A copy the store made for itself -- an upload, whose own file was in a directory deleted
        minutes later -- goes when the last record referring to it does, because nothing else will
        ever remove it.
        """
        self._settled()
        with self.connect() as conn:
            clause, units = seen_sql(seen)
            gone = conn.execute(
                f"DELETE FROM documents WHERE candidate_id = ? AND digest = ?{clause}", (candidate_id, digest, *units)
            ).rowcount
        # Outside the transaction: the row is gone and committed before its file is, so a crash
        # between the two leaves a file nothing refers to rather than a record pointing at nothing.
        if gone:
            self._forget_kept_copies([digest])
        return bool(gone)

    def document_counts(self) -> dict[str, int]:
        """How many documents each candidate has, for surfaces listing many at once."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute("SELECT candidate_id, COUNT(*) AS n FROM documents GROUP BY candidate_id").fetchall()
        return {row["candidate_id"]: int(row["n"]) for row in rows}
