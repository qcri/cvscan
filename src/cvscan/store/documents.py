"""Files beside the record: the kept copy of each CV, and the other documents a candidate sent.

The database holds rows; the bytes live in directories beside it (`<db>-originals`,
`<db>-documents`). Every file served is checked against the hash that names it.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import shutil
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from stat import S_ISREG
from typing import IO
from uuid import uuid4

from ..models import UPLOAD_SOURCE_PREFIX, Candidate, SuppliedDocument
from ..pdf import content_hash, document_at, verified_copy
from ..research.models import stamp as research_stamp
from .base import StoreBase
from .hold_check import refuse_if_held
from .records import Attachment, note_activity
from .tags import seen_sql

logger = logging.getLogger(__name__)

#: How old an unreferenced managed file must be before the collector takes it.
GRACE = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class FilesCollected:
    removed: int
    failed: int
    #: Unreferenced, but younger than `GRACE`: left for the next pass, which takes them.
    deferred: int = 0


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

        Only for a candidate still here, checked and copied under the write lock: an erasure removes
        the copy under the same lock after its commit, so a scan that outlived the erasure cannot put
        the PDF back after it.
        """
        target = self.original_path(candidate_id)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                return None
            # The copy is named by the candidate's id, and the collector keeps it while that record
            # exists: so it must hold that PDF and no other. An existing copy is checked; the new one
            # is hashed as it is copied (`verified_copy`), so a file swapped under the path between
            # extraction and now -- someone else's CV -- is refused rather than kept under this name.
            partial: Path | None = None
            try:
                if target.exists():
                    found = _sha256_of(target)
                    if found == candidate_id:
                        return target
                    if found is None:
                        # Unreadable is not wrong: it may be the copy a hold keeps. Left as it is.
                        logger.warning("could not check a kept CV copy; leaving it")
                        return None
                # A wrong copy is never deleted first: only the verified one, renamed over it,
                # replaces it -- so a failure below leaves things as they were.
                copied = verified_copy(source, digest=candidate_id, most=MOST_A_CV_CAN_BE)
                if copied is None:
                    logger.warning("could not keep a CV copy: the file changed since it was read")
                    return None
                self.originals.mkdir(parents=True, exist_ok=True)
                # Written beside the target and renamed, so a crash or a full disk cannot leave a
                # half-copied PDF sitting under a name that says it is complete.
                partial = target.with_name(f"{target.name}.{uuid4().hex[:8]}.partial")
                with copied, partial.open("wb") as writing:
                    while block := copied.read(1 << 20):
                        writing.write(block)
                partial.replace(target)
            except OSError as exc:
                # The candidate is already stored; losing the copy costs the PDF view, not the record.
                # No name or path in the log: both can identify the person, and logs outlive erasure.
                logger.warning("could not keep a CV copy (errno %s)", exc.errno)
                if partial is not None:
                    with contextlib.suppress(OSError):
                        partial.unlink(missing_ok=True)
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
            logger.warning("could not keep a document copy: the file is not the one that was read")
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
            logger.warning("could not keep a document copy (errno %s)", exc.errno)
            # Whatever was written goes: a half-copied file under a `.partial` name is litter, and
            # nothing will ever come back for it.
            partial.unlink(missing_ok=True)
            return None
        return target

    def collect_files(self, *, batch: int = 200) -> FilesCollected:
        """Remove managed files nothing in the database refers to. Safe to run at any time.

        The store's own files only: kept CV copies (`originals`), kept document copies, and each
        conversation's workspace and harness log. Never a file in a folder cvscan reads from.

        Each batch holds the database's write lock while it reads what is referenced and removes the
        rest, so a writer adding a reference either committed before (and is seen) or runs after
        (and finds the file gone, which `remember_document` and the evidence copies re-make). Files
        younger than `GRACE` are left, and counted as `deferred`: a CV copy is written just after its
        row, a conversation's files just after its row, and neither should be taken in between.
        (An erasure removes the files it knows of directly, not through this.) A failure is logged
        by kind and error number only: the file's name holds a digest or a conversation id.
        """
        removed = failed = deferred = 0
        cutoff = time.time() - GRACE.total_seconds()
        listing, unlisted = self._managed_files()
        failed += unlisted
        for kind, paths in listing:
            for start in range(0, len(paths), batch):
                with self.connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    for path in paths[start : start + batch]:
                        try:
                            if self._referenced(conn, kind, path):
                                continue
                            if path.lstat().st_mtime > cutoff:
                                deferred += 1
                                continue
                            if path.is_dir():
                                shutil.rmtree(path)
                            else:
                                path.unlink()
                            removed += 1
                        except FileNotFoundError:
                            continue
                        except OSError as exc:
                            logger.warning("could not remove a managed %s file (errno %s)", kind, exc.errno)
                            failed += 1
        return FilesCollected(removed=removed, failed=failed, deferred=deferred)

    def _managed_files(self) -> tuple[list[tuple[str, list[Path]]], int]:
        """Each kind of managed file, listed; and how many directories could not be listed (counted
        as failures, so nothing is reported finished that was never looked at)."""
        unlisted = 0

        def listed(kind: str, directory: Path) -> list[Path]:
            nonlocal unlisted
            try:
                return sorted(directory.iterdir()) if directory.is_dir() else []
            except OSError as exc:
                logger.warning("could not list the managed %s files (errno %s)", kind, exc.errno)
                unlisted += 1
                return []

        found = [
            ("original", listed("original", self.originals)),
            ("document", listed("document", self.kept_documents)),
        ]
        chats = getattr(self, "chat_root", None)
        if isinstance(chats, Path):
            found.append(("chat", [*listed("chat", chats / "workspaces"), *listed("chat", chats / "harness")]))
        return found, unlisted

    def _referenced(self, conn: sqlite3.Connection, kind: str, path: Path) -> bool:
        """Whether the database still refers to this managed file, read in the caller's transaction."""
        name = path.name
        if name.endswith(".partial"):
            # A copy that never finished, older than the grace period: nobody is coming back for it.
            return False
        if kind == "chat":
            return conn.execute("SELECT 1 FROM chat_sessions WHERE id = ?", (name,)).fetchone() is not None
        if not name.endswith(".pdf"):
            return True
        digest = name[: -len(".pdf")]
        if kind == "original":
            return conn.execute("SELECT 1 FROM candidates WHERE id = ?", (digest,)).fetchone() is not None
        return any(
            conn.execute(sql, (digest,)).fetchone() is not None
            for sql in (
                "SELECT 1 FROM documents WHERE digest = ? LIMIT 1",
                "SELECT 1 FROM stage_evidence_documents WHERE digest = ? AND kept = 1 LIMIT 1",
                "SELECT 1 FROM hold_evidence_documents WHERE digest = ? AND kept = 1 LIMIT 1",
            )
        )

    def _forget_kept_copies(self, digests: Sequence[str]) -> None:
        """Remove the store's own copies of these documents if nothing refers to them any more.

        Called after the rows are gone and committed, never inside that transaction: a crash between
        an unlink and its commit would leave a live record pointing at a missing file, a lie the store
        cannot detect, while an orphaned file is recoverable (`collect_files` takes it later). Each
        check-and-remove holds the write lock, as the collector does, so it cannot cross a writer
        adding a reference. Only the store's own copies: a document attached from a corpus folder is
        somebody else's file and stays where it is.
        """
        if not digests:
            return
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for digest in dict.fromkeys(digests):
                path = self.kept_document_path(digest)
                if not self._referenced(conn, "document", path):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError as exc:
                        # Left for the collector; the rows are already gone, which is what was asked.
                        logger.warning("could not remove a kept document copy (errno %s)", exc.errno)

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
            logger.warning("a CV file is %d bytes, too large to be a CV; not reading it", stat.st_size)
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
                logger.warning("could not read a CV file to check it (errno %s)", getattr(exc, "errno", None))
        return None

    def remember_document(
        self, candidate_id: str, document: SuppliedDocument, unit: str = "", *, original: Path | None = None
    ) -> Attachment:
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
            conn.execute("BEGIN IMMEDIATE")
            # Before any file is made: a candidate erased while this document was on its way must
            # not get a fresh copy of it, made after the erasure and referenced by nothing.
            if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                return Attachment.no_candidate
            # A row pointing at the store's own copy is written only while that copy is there. The
            # collector removes unreferenced copies holding this same lock, so the check and the
            # insert cannot fall either side of its removal; a copy it took is made again from the
            # file it came from (`original`), which the caller still has.
            kept = self.kept_document_path(document.digest)
            if (
                Path(document.source_path) == kept
                and not kept.is_file()
                and (original is None or self.keep_document(document.digest, original) is None)
            ):
                return Attachment.no_candidate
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
                # A document added is activity on the record it was added to (retention counts from
                # it): the unit's, or the one outside units.
                if unit:
                    conn.execute(
                        "UPDATE candidate_units SET active_at = ? WHERE candidate_id = ? AND unit_id = ?",
                        (research_stamp(), candidate_id, unit),
                    )
                else:
                    note_activity(conn, candidate_id, research_stamp())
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
            conn.execute("BEGIN IMMEDIATE")
            refuse_if_held(conn, [candidate_id])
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


def _sha256_of(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None
