"""The removal generation: a counter slow work checks before it writes.

Every removal of a candidate's corpus data or minimisation of a case counts it up, in the removing
transaction. Work that takes long enough for a removal to land in the middle -- research, a virtual
interview, an h-index lookup, a field-of-work reading, embeddings, a chat turn -- reads it when it
starts and writes only if it is unchanged, so it never writes about someone erased meanwhile. Any
removal invalidates all such work: removals are rare, and rerunning is cheap beside writing about a
person who asked to be forgotten.
"""

from __future__ import annotations

import sqlite3

#: The `meta` key holding it.
GENERATION_KEY = "removal_generation"


class StaleWork(Exception):
    """A removal happened while this work ran; nothing was written."""

    def __init__(self) -> None:
        super().__init__("The store changed while this ran (a record was removed). Nothing was saved: run it again.")


def generation(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (GENERATION_KEY,)).fetchone()
    return int(row["value"]) if row else 0


def bump(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, '1') "
        "ON CONFLICT (key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)",
        (GENERATION_KEY,),
    )


def check(conn: sqlite3.Connection, started: int | None) -> None:
    """Refuse a write by work that started at generation `started`, if a removal happened since.
    `None`: the caller did not ask for the check (short writes, made in one request)."""
    if started is not None and generation(conn) != started:
        raise StaleWork()
