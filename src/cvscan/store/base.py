"""What every part of `Store` shares: the path, the scorer, and how a connection is opened.

`Store` is one class assembled from a mixin per aggregate (see `core`). Each mixin reaches the
others only through `self`; the methods one aggregate borrows from another are declared under
`TYPE_CHECKING` below, so a reader can see the seams without running anything.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from ..models import source_label
from ..scoring import Scorer

if TYPE_CHECKING:
    from ..models import Candidate
    from ..scholar.models import ScholarRecord
    from .documents import FilesCollected


#: How long a write waits for another writer before giving up.
LOCK_WAIT_SECONDS = 5.0


#: SQLite's default limit on bound parameters is 999; a page of candidates never approaches it,
#: but `tags_for_many` is also called with a whole corpus, so the reads are chunked.
MAX_PARAMETERS = 900


def _chunked(values: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _casefold(value: str | None) -> str | None:
    """Python's Unicode-aware casefold, exposed to SQL for the substring filters."""
    return value.casefold() if isinstance(value, str) else value


class StoreBase:
    """The state and the connection every aggregate's methods are written against."""

    path: Path
    #: The scorer an automatic rebuild uses.
    scorer: Scorer
    #: The rebuild this store still owes, if the one at open could not run (see `_settled`).
    _owed: tuple[bool, bool] | None

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        # The explicit lock wait matters now that several processes write: the CLI and the API,
        # each perhaps more than once. WAL allows one writer at a time, so a concurrent write waits
        # here rather than failing with "database is locked".
        conn = sqlite3.connect(self.path, timeout=LOCK_WAIT_SECONDS)
        try:
            conn.row_factory = sqlite3.Row
            # Deleted rows are overwritten with zeros, not left in free pages: an erased person's
            # data must not be recoverable from the file (docs/erasure.md). Costs a little I/O.
            conn.execute("PRAGMA secure_delete = ON")
            # Sorting and labelling unnamed candidates has to agree with what they are shown
            # as, and the label rule lives in one place -- in Python.
            conn.create_function("source_label", 1, source_label, deterministic=True)
            # SQLite's own LIKE and LOWER only ignore case for ASCII, so a search for "öre"
            # would not find "Örebro". The substring filters casefold through this instead.
            conn.create_function("casefold", 1, _casefold, deterministic=True)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    if TYPE_CHECKING:
        # Provided by other mixins and called across aggregates.
        def _settled(self) -> None: ...  # maintenance
        def _same_profiles(self, conn: sqlite3.Connection) -> None: ...  # maintenance
        def get(self, candidate_id: str) -> Candidate | None: ...  # candidates
        @staticmethod
        def _delete(conn: sqlite3.Connection, candidate_id: str) -> None: ...  # candidates
        @staticmethod
        def _insert(conn: sqlite3.Connection, candidate: Candidate) -> None: ...  # candidates
        def rescored(
            self, candidate: Candidate, scorer: Scorer | None = None, *, scholar: ScholarRecord | None = None
        ) -> Candidate: ...  # maintenance
        def scholar_for(self, candidate_id: str) -> ScholarRecord | None: ...  # dossiers
        def _scholar_still_theirs(self, candidate: Candidate) -> ScholarRecord | None: ...  # dossiers
        def original_path(self, candidate_id: str) -> Path: ...  # documents
        def _forget_kept_copies(self, digests: Sequence[str]) -> None: ...  # documents
        def forget_chat_files(self, session_id: str) -> None: ...  # chats
        def kept_document_path(self, digest: str) -> Path: ...  # documents
        def same_person(self, candidate_ids: frozenset[str]) -> dict[str, list[str]]: ...  # evidence
        def keep_document(self, digest: str, source: Path) -> Path | None: ...  # documents
        def original(self, candidate_id: str) -> Path | None: ...  # documents
        @property
        def originals(self) -> Path: ...  # documents
        @property
        def kept_documents(self) -> Path: ...  # documents
        def _referenced(self, conn: sqlite3.Connection, kind: str, path: Path) -> bool: ...  # documents
        def _keep_for_evidence(self, digest: str, source_path: str, size: int) -> bool: ...  # evidence
        def chat_workspace(self, session_id: str) -> Path: ...  # chats
        def chat_harness_sessions(self, session_id: str) -> Path: ...  # chats
        def collect_files(self, *, batch: int = 200) -> FilesCollected: ...  # documents
        def _take_evidence(
            self,
            conn: sqlite3.Connection,
            case_id: str,
            idx: int,
            candidate_id: str,
            at: str,
            *,
            at_upgrade: bool = False,
        ) -> None: ...  # evidence
