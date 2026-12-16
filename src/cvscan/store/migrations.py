"""Bringing a store written by an earlier build up to the current schema, before `SCHEMA` runs."""

from __future__ import annotations

import logging
import sqlite3

from .schema import ADDED_COLUMNS, RETIRED_COLUMNS, SCHEMA_VERSION

logger = logging.getLogger(__name__)


def _unlink_research(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Drop the foreign key from `research`, for a store written before it was known to be wrong.

    The first build of the research table cascaded on candidate delete, which meant a rescore threw
    away every dossier. SQLite cannot drop a constraint in place, so the table is rebuilt: same rows,
    same version numbers, no cascade. Idempotent -- it looks at the stored SQL and does nothing once
    the constraint is gone.
    """
    if "research" not in tables:
        return
    declared = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'research'").fetchone()
    if not declared or "REFERENCES candidates" not in (declared["sql"] or ""):
        return
    logger.info("rebuilding the research table without its foreign key, so a rescore keeps dossiers")
    conn.executescript(
        """
        -- IF EXISTS: a store whose last open died mid-rebuild still has the scratch table, and
        -- failing to open a database over that is a worse outcome than doing the copy again.
        DROP TABLE IF EXISTS research_kept;
        CREATE TABLE research_kept (
            candidate_id TEXT    NOT NULL,
            version      INTEGER NOT NULL,
            doc          TEXT    NOT NULL,
            computed_at  TEXT    NOT NULL,
            PRIMARY KEY (candidate_id, version)
        );
        INSERT INTO research_kept SELECT candidate_id, version, doc, computed_at FROM research;
        DROP TABLE research;
        ALTER TABLE research_kept RENAME TO research;
        """
    )


def _own_chat_claims(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Drop a claims table written before claims had an owner.

    Dropped rather than migrated: a row here is one turn's claim on one conversation, worth seconds,
    and rebuilding it would preserve claims that are about to be released anyway. The worst case is
    a turn in flight losing its claim once, on one upgrade.
    """
    if "chat_claims" not in tables:
        return
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(chat_claims)")}
    if "token" in columns:
        return
    logger.info("rebuilding the chat claims table so a claim knows who holds it")
    conn.execute("DROP TABLE chat_claims")


def _upgrade(conn: sqlite3.Connection) -> bool:
    """Bring an existing database up to the current schema. True if its rows need re-indexing.

    Additive and idempotent. Called before `SCHEMA` runs, because `SCHEMA` indexes columns this
    adds. Whether the rows still need rebuilding is decided by the recorded version rather than
    by the shape of the schema, which is complete the moment the script finishes.
    """
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    # Before anything decides this is a new database, because "no `candidates` table" and "no
    # tables" are not the same thing: a creation interrupted halfway leaves some of them behind,
    # and stamping the current version over them without migrating is how a store ends up
    # recording a schema it does not have.
    for table, added in ADDED_COLUMNS.items():
        if table not in tables:
            continue  # `SCHEMA` is about to create it complete
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column, declaration in added.items():
            if column not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {declaration}")
    for table, retired in RETIRED_COLUMNS.items():
        if table not in tables:
            continue
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column, index in retired.items():
            if column in columns:
                conn.execute(f"DROP INDEX IF EXISTS {index}")
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    if "candidates" not in tables:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return False  # nothing to re-index: `SCHEMA` creates what is missing, complete and empty
    _unlink_research(conn, tables)
    _own_chat_claims(conn, tables)
    return int(conn.execute("PRAGMA user_version").fetchone()[0]) < SCHEMA_VERSION
