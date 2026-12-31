"""`Store`: one class over one SQLite file, assembled from a mixin per aggregate.

Opening a store (`__init__`) checks the path and the SQLite build, migrates and creates the schema,
and starts any rebuild the rows are owed. Everything else lives with its aggregate.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..scoring import Scorer
from .candidates import CandidatesMixin
from .case_deletion import CaseDeletionMixin
from .chats import ChatsMixin
from .documents import DocumentsMixin
from .dossiers import DossiersMixin
from .erasure import ErasureMixin
from .errors import StoreNotFound, StoreUnusable
from .evidence import EvidenceMixin
from .holds import HoldsMixin
from .identities import IdentitiesMixin
from .interviews import InterviewsMixin
from .judgements import JudgementsMixin
from .maintenance import MaintenanceMixin
from .migrations import _upgrade
from .positions import PositionsMixin
from .queries import QueriesMixin
from .retention import RetentionMixin
from .schema import NEEDS_SQLITE, SCHEMA
from .stages import StagesMixin
from .tags import TagsMixin
from .units import UnitsMixin
from .vectors import VectorsMixin
from .workflow import WorkflowMixin


class Store(
    MaintenanceMixin,
    CandidatesMixin,
    QueriesMixin,
    DocumentsMixin,
    EvidenceMixin,
    InterviewsMixin,
    DossiersMixin,
    JudgementsMixin,
    VectorsMixin,
    TagsMixin,
    ChatsMixin,
    PositionsMixin,
    IdentitiesMixin,
    WorkflowMixin,
    CaseDeletionMixin,
    StagesMixin,
    UnitsMixin,
    HoldsMixin,
    RetentionMixin,
    ErasureMixin,
):
    """Thin, synchronous SQLite wrapper. One connection per operation, WAL enabled."""

    def __init__(
        self,
        path: str | Path,
        *,
        create: bool = True,
        create_parents: bool = True,
        scorer: Scorer | None = None,
    ) -> None:
        # The scorer an automatic rebuild uses. Default weights and the configured ranking table
        # unless the caller says otherwise -- a store does not remember the policy it was scored
        # with, so a caller using custom weights has to supply them here to keep them.
        self.scorer = scorer or Scorer()
        self.path = Path(path)
        if not create and not self.path.exists():
            # Reading a mistyped path must not silently produce an empty database and then
            # report "no matches", which looks like an answer about the user's CVs.
            raise StoreNotFound(f"no database at {self.path}")
        if self.path.is_dir():
            raise StoreUnusable(f"{self.path} is a directory, not a database file")
        if self.path.parent != Path():
            if create_parents:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            elif not self.path.parent.is_dir():
                raise StoreUnusable(f"{self.path.parent} does not exist")
        if sqlite3.sqlite_version_info < NEEDS_SQLITE:
            # Checked here rather than discovered in the middle of a request. Several writes are one
            # statement on purpose -- a version allocated by the insert that stores it, a message
            # appended only while its turn still holds the conversation -- and `RETURNING` is what
            # makes that possible. Splitting them to suit an older SQLite would trade a clear
            # failure at startup for a race nobody would see until it corrupted something.
            wanted = ".".join(str(part) for part in NEEDS_SQLITE)
            raise StoreUnusable(
                f"cvscan needs SQLite {wanted} or newer; this Python is built against {sqlite3.sqlite_version}."
            )
        try:
            with self.connect() as conn:
                upgraded = _upgrade(conn)
                conn.executescript(SCHEMA)
        except sqlite3.Error as exc:
            # A path that exists but is not a database (a text file, a socket) must read as
            # a bad path, not as a traceback.
            raise StoreUnusable(f"{self.path} is not a usable database: {exc}") from exc
        #: The rebuild this store still owes, if the one at open could not run. Queries finish it
        #: before answering rather than serving rows an upgrade has not reached.
        self._owed: tuple[bool, bool] | None = None
        # Outside the transaction above: these write through fresh connections, and WAL allows
        # one writer at a time.
        if (stale := self._scores_are_stale()) or upgraded:
            self._rebuild(schema=upgraded, scores=stale)
        # Stages opened before the store kept evidence get theirs now, marked as such, so nobody
        # reading one silently reads a record that moves under them (`EvidenceMixin`).
        self._evidence_for_open_stages()
