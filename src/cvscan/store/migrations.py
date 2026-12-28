"""Bringing a store written by an earlier build up to the current schema, before `SCHEMA` runs."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime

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


def unowned_chats_to_first_admin(conn: sqlite3.Connection) -> tuple[str, int] | None:
    """Give the conversations nobody owns to the earliest admin: that admin's id and how many were
    handed over, or None when there were none or there is no admin to give them to.

    They were started before the install had accounts, under its one shared login, so who asked is
    not known. The admin who set accounts up is the person running the install, and the one it
    makes sense to keep them -- private, like every other conversation from then on -- rather than
    leave them readable by every staff member or reachable by nobody.
    """
    # The earliest admin even if switched off since: that is who turned accounts on, and switching an
    # account off keeps what is attributed to it rather than passing it to a colleague.
    admin = conn.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY created_at, id LIMIT 1").fetchone()
    if admin is None:
        return None
    count = conn.execute("UPDATE chat_sessions SET owner_id = ? WHERE owner_id IS NULL", (admin["id"],)).rowcount
    return (str(admin["id"]), count) if count else None


def _own_chats(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Give conversations an owner, for a store written before they had one.

    The column is added once; the handover happens with it, and only then. Afterwards a conversation
    without an owner is one the operator started from the command line or with the service token,
    and those stay the operator's rather than being swept up on the next open.
    """
    if "chat_sessions" not in tables or _has_owner_column(conn):
        return
    # Under the write lock, and checked again once it is held: two processes opening an old store
    # together (API workers restarting, the CLI beside the API) would otherwise both see no column
    # and the second would fail its open on adding it. And as one unit, because the column is also
    # the record that the handover happened: a crash between the two would leave the conversations
    # unowned for good. SQLite's DDL is transactional; Python only does not open a transaction for it.
    outer = conn.in_transaction
    conn.execute("SAVEPOINT own_chats" if outer else "BEGIN IMMEDIATE")
    try:
        if not _has_owner_column(conn):
            conn.execute("ALTER TABLE chat_sessions ADD COLUMN owner_id TEXT REFERENCES users(id)")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone():
                _hand_over(conn)
    except BaseException:
        conn.execute("ROLLBACK TO own_chats" if outer else "ROLLBACK")
        if outer:
            conn.execute("RELEASE own_chats")
        raise
    conn.execute("RELEASE own_chats" if outer else "COMMIT")


def _has_owner_column(conn: sqlite3.Connection) -> bool:
    return any(row["name"] == "owner_id" for row in conn.execute("PRAGMA table_info(chat_sessions)"))


def _hand_over(conn: sqlite3.Connection) -> None:
    """The upgrade's handover, for an install that had accounts before conversations had owners."""
    handed = unowned_chats_to_first_admin(conn)
    if handed is None:
        return
    admin, count = handed
    logger.info("conversations from before accounts: %d given to the earliest admin", count)
    # In the account history too, where an admin can see why the conversations from before are now
    # in their list alone; written by hand because the history's writer belongs to the accounts
    # store, which this module runs before.
    conn.execute(
        "INSERT INTO account_events (at, actor_kind, actor_id, action, target_id, detail) "
        "VALUES (?, 'upgrade', NULL, 'chats.adopted', ?, ?)",
        (datetime.now(UTC).isoformat(), admin, json.dumps({"conversations": count})),
    )


#: Tables that gained a `unit_id` in their key with units (step 4b): the columns they had, in order.
#: SQLite cannot change a key in place, so each is rebuilt once, every row going to the install-wide
#: unit ('') -- which is what every row written before units was.
_UNIT_KEYED = {
    "tags": ("candidate_id", "tag", "tag_norm", "added_at"),
    "saved_positions": ("id", "label_norm", "doc", "created_at", "updated_at"),
    "documents": ("candidate_id", "digest", "filename", "source_path", "bytes", "found_at"),
}


def _key_by_unit(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Rebuild the unit-keyed tables of a store written before units. Idempotent: a table that has
    `unit_id` already is left alone."""
    from .schema import SCHEMA

    for table, columns in _UNIT_KEYED.items():
        if table not in tables:
            continue
        if any(row["name"] == "unit_id" for row in conn.execute(f"PRAGMA table_info({table})")):
            continue
        logger.info("rebuilding %s so each row belongs to a unit (all install-wide for now)", table)
        start = SCHEMA.index(f"CREATE TABLE IF NOT EXISTS {table} (")
        # The statement's own end: ");" at the start of a line, never one inside a comment.
        create = SCHEMA[start : SCHEMA.index("\n);", start) + 3].replace(
            f"CREATE TABLE IF NOT EXISTS {table} (", f"CREATE TABLE {table}_keyed ("
        )
        listed = ", ".join(columns)
        outer = conn.in_transaction
        conn.execute(f"SAVEPOINT key_{table}" if outer else "BEGIN IMMEDIATE")
        try:
            conn.execute(f"DROP TABLE IF EXISTS {table}_keyed")
            conn.execute(create)
            conn.execute(f"INSERT INTO {table}_keyed ({listed}) SELECT {listed} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}_keyed RENAME TO {table}")
        except BaseException:
            conn.execute(f"ROLLBACK TO key_{table}" if outer else "ROLLBACK")
            if outer:
                conn.execute(f"RELEASE key_{table}")
            raise
        conn.execute(f"RELEASE key_{table}" if outer else "COMMIT")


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
    # Before the early return below, like the columns above: `SCHEMA` indexes `owner_id`, so a
    # conversations table from before it must have the column whatever else the store is missing.
    _own_chats(conn, tables)
    # Before `SCHEMA` too: it indexes `tags(tag_norm, unit_id)`.
    _key_by_unit(conn, tables)
    _date_records(conn, tables)
    _date_install_records(conn, tables)
    if "candidates" not in tables:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return False  # nothing to re-index: `SCHEMA` creates what is missing, complete and empty
    _unlink_research(conn, tables)
    _own_chat_claims(conn, tables)
    return int(conn.execute("PRAGMA user_version").fetchone()[0]) < SCHEMA_VERSION


def _date_records(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Give unit records from before retention the activity date it counts from: the latest of its
    arrival, its archiving, a document added to it, and a case about the candidate closing in its
    unit or in none. Idempotent: only rows without one."""
    if "candidate_units" not in tables:
        return
    rows = conn.execute(
        "SELECT candidate_id, unit_id, added_at, archived_at FROM candidate_units WHERE active_at IS NULL"
    ).fetchall()
    for candidate_id, unit_id, added_at, archived_at in rows:
        stamps = [added_at, archived_at]
        if "documents" in tables:
            stamps += [
                one[0]
                for one in conn.execute(
                    "SELECT found_at FROM documents WHERE candidate_id = ? AND unit_id = ?", (candidate_id, unit_id)
                )
            ]
        if "cases" in tables:
            # A case in this unit, or in none (about every record of theirs), that has closed.
            stamps += [
                one[0]
                for one in conn.execute(
                    "SELECT closed_at FROM cases WHERE candidate_id = ? AND closed_at IS NOT NULL "
                    "AND COALESCE(unit_id, '') IN ('', ?)",
                    (candidate_id, unit_id),
                )
            ]
        conn.execute(
            "UPDATE candidate_units SET active_at = ? WHERE candidate_id = ? AND unit_id = ?",
            (_latest(*stamps), candidate_id, unit_id),
        )


def _date_install_records(conn: sqlite3.Connection, tables: set[str]) -> None:
    """Give records outside units from before retention their latest activity: the latest document
    added outside units and the latest case about them closing. Once, when the table is new:
    from then on closing a case and adding a document keep it."""
    if "candidates" not in tables or "record_activity" in tables:
        return
    from .schema import SCHEMA

    start = SCHEMA.index("CREATE TABLE IF NOT EXISTS record_activity (")
    conn.execute(SCHEMA[start : SCHEMA.index("\n);", start) + 3])
    found: dict[str, list[str | None]] = {}
    if "documents" in tables:
        for candidate_id, at in conn.execute(
            "SELECT candidate_id, found_at FROM documents WHERE COALESCE(unit_id, '') = ''"
        ).fetchall():
            found.setdefault(candidate_id, []).append(at)
    if "cases" in tables:
        for candidate_id, at in conn.execute(
            "SELECT candidate_id, closed_at FROM cases WHERE candidate_id IS NOT NULL AND closed_at IS NOT NULL"
        ).fetchall():
            found.setdefault(candidate_id, []).append(at)
    for candidate_id, stamps in found.items():
        conn.execute(
            "INSERT INTO record_activity (candidate_id, at) SELECT ?, ? "
            "WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) ON CONFLICT (candidate_id) DO NOTHING",
            (candidate_id, _latest(*stamps), candidate_id),
        )


def _latest(*stamps: str | None) -> str | None:
    """The latest of these stored times, compared as times. One that is there but cannot be read
    wins, so the record is reported as undatable rather than dated by an older, readable one."""
    latest: tuple[datetime, str] | None = None
    for stamp in stamps:
        if stamp is None:
            continue
        try:
            parsed = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            return stamp
        parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        if latest is None or parsed > latest[0]:
            latest = (parsed, stamp)
    return latest[1] if latest else None
