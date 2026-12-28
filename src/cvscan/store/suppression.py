"""PDFs automatic ingest must not read again, because they were erased (docs/erasure.md).

Keyed hashes only (`suppressed.mac`, made with the erasure journal's key, which is not in the
database). Folder scans refuse a suppressed PDF; an upload by staff is a deliberate new application
and is read, as is `cvscan ingest --force`.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from .errors import StoreError
from .journal import ErasureJournal

#: What a refused PDF is reported as.
SUPPRESSED = (
    "erased on request, so not read again by a folder scan; upload it, or use --force, to read it as a new application"
)


class Suppressed(StoreError):
    """An automatic ingest tried to write a candidate who was erased."""

    def __init__(self) -> None:
        super().__init__(SUPPRESSED)


def suppressed(conn: sqlite3.Connection, journal: ErasureJournal, digest: str) -> bool:
    """Whether this PDF digest is suppressed now. Cheap when nothing is (no key is read or made)."""
    if conn.execute("SELECT 1 FROM suppressed LIMIT 1").fetchone() is None:
        return False
    return (
        conn.execute(
            "SELECT 1 FROM suppressed WHERE mac = ? AND (until IS NULL OR until > ?)",
            (journal.mac(digest), datetime.now(UTC).isoformat()),
        ).fetchone()
        is not None
    )
