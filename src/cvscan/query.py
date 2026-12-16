"""Read-only SQL over the store, for the analyst agent and for anyone at a terminal.

The agent used to be handed the corpus as files: a JSON record and the CV's text per candidate, and
`candidates.jsonl` holding every record at once. Three hundred candidates is megabytes, rewritten
before every question and read back a slice at a time, and the questions a reviewer actually asks --
who ranks where, how many hold a doctorate, which of these people has shipped Arabic NLP -- are
questions the database can answer in a sentence of SQL. So the agent asks the database.

Read-only is the SQLite connection's own doing (`mode=ro`, plus `query_only`), not a rule about what
the text of a query may say. A pattern that tries to tell `SELECT` from `UPDATE` is a pattern that
one `WITH` or one comment gets past; a connection opened read-only refuses the write in the engine,
whatever the statement turns out to be. The agent is not sandboxed and could open this file for
itself, so this is not a wall -- it is the difference between a confused model reading the corpus
and a confused model editing it.

Three things are bounded, because an answer that fills the agent's context has cost a turn rather
than saved one: how many rows come back, how wide a single value may print, and how long a query may
run before it is abandoned.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

#: Rows returned when the caller does not say. Enough to read a ranking or a facet off the screen,
#: small enough that a careless `SELECT *` is a paragraph rather than a context window.
MOST_ROWS = 50
#: The ceiling `-n` cannot pass. A query wanting more rows than this wants a count or a group by.
ROW_CEILING = 2000
#: How much of one value prints. `doc` holds the whole candidate as JSON and runs to kilobytes, so
#: an untruncated cell is the entire reason a records file was a bad way to answer questions.
MOST_IN_A_CELL = 300
#: How much an answer may weigh in total, before truncation, across every row read. The row cap and
#: the cell cap each bound one dimension and neither bounds the product: two thousand rows of a
#: four-megabyte value is gigabytes handed to Python before a single cell has been shortened. Read
#: cumulatively as rows arrive, so the query stops rather than the process.
MOST_IN_AN_ANSWER = 64 * 1024 * 1024
#: How long a query may run. A cross join over five tables is not a question anybody meant to ask,
#: and a chat turn that hangs on one reads to a reviewer as cvscan being broken.
SECONDS_TO_ANSWER = 15.0
#: How often the engine is asked whether its time is up, in virtual-machine instructions.
_STEPS_BETWEEN_CHECKS = 10_000


class QueryError(Exception):
    """A query that could not be answered, phrased for whoever wrote it."""


@dataclass(frozen=True, slots=True)
class Rows:
    """What one query returned, and what was left out of it."""

    columns: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    #: True when the query had more rows than were returned. The count itself is deliberately not
    #: computed: knowing there are more costs one extra row, and knowing how many costs the query
    #: again without a limit, which is the read this whole module exists to avoid.
    more: bool = False
    #: Values that were cut to `MOST_IN_A_CELL`, so an answer never quotes half a value as whole.
    shortened: tuple[str, ...] = field(default_factory=tuple)

    def __len__(self) -> int:
        return len(self.rows)


#: The largest a single value may be before SQLite refuses to build it, in bytes. The cell cap
#: shortens what is *printed*, which is too late for `hex(zeroblob(500000000))`: that value is built
#: in memory and handed to Python whole before anything here sees it. Generous beside the longest
#: real value in the store (a CV's text, tens of kilobytes) and far below what would hurt.
MOST_IN_A_VALUE = 4 * 1024 * 1024
#: Columns one row may have. A query selecting thousands of expressions is not a question.
MOST_COLUMNS = 200
#: Databases that may be attached: none. `mode=ro` is about *this* file, and ATTACH names another.
NO_ATTACHED_DATABASES = 0

#: Never returned to the analyst agent, whatever a query asks for. It compares people; it has no use
#: for how to contact them, and a bulk list of addresses is the one thing in this store worth
#: stealing -- which matters because the agent reads CVs, and a CV is written by the person being
#: judged. Enforced by the connection's authorizer rather than by reading the SQL, so an alias, a
#: subquery or a `SELECT *` cannot reach around it -- SQLite substitutes NULL at the point of read.
WITHHELD: dict[str, frozenset[str]] = {"candidates": frozenset({"email", "phone"})}

#: Refused entirely, because withholding a column is no use when the same values sit inside one.
#: `candidates.doc` is the whole record as JSON -- contact details and the CV's full text included --
#: so `json_extract(doc, '$.cv.email')` would walk around the rule above; the fields worth querying
#: out of it are columns of their own. `candidates_fts` is built from the CV's text, which makes it
#: both a way to read that text and, through `MATCH`, a way to ask whether a candidate's CV contains
#: an address. The `_fts_*` shadow tables hold the same content under other names.
REFUSED = ("candidates.doc", "candidates_fts")


def _refused(table: str, column: str | None) -> bool:
    """Whether this read is of something the agent is not given at all."""
    return f"{table}.{column}" in REFUSED or table == "candidates_fts" or table.startswith("candidates_fts_")


def _withholding(action: int, table: str | None, column: str | None, *_rest: object) -> int:
    """Blank what the agent is not given, refuse what it may not read, and forbid another database."""
    if action == sqlite3.SQLITE_ATTACH:
        return sqlite3.SQLITE_DENY
    if action != sqlite3.SQLITE_READ:
        return sqlite3.SQLITE_OK
    named = str(table)
    if _refused(named, column):
        # Denied rather than blanked: a query asking for these should fail loudly and say why, not
        # come back full of empty columns that read as a candidate having no CV text.
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_IGNORE if column in WITHHELD.get(named, frozenset()) else sqlite3.SQLITE_OK


def _connection(db: Path, *, withhold: bool = True) -> sqlite3.Connection:
    """A connection that cannot write, on a database that must already exist.

    `mode=ro` also means a missing file is an error rather than an empty database created on the
    spot -- which is what makes a mistyped path say so instead of answering every question "no rows".

    The limits are the part `mode=ro` does not cover: read-only says nothing about how large a value
    a query may *build*, and a single row is enough to exhaust memory before any cap on rows or on
    printed width has been reached.
    """
    if not Path(db).is_file():
        raise QueryError(f"there is no database at {db}")
    try:
        conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise QueryError(f"could not open {db}: {exc}") from exc
    conn.execute("PRAGMA query_only = ON")
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MOST_IN_A_VALUE)
    conn.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, MOST_COLUMNS)
    conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, NO_ATTACHED_DATABASES)
    if withhold:
        conn.set_authorizer(_withholding)
    return conn


def _deadline(conn: sqlite3.Connection, seconds: float) -> None:
    """Abandon a query that runs past `seconds`, rather than letting a turn hang on it."""
    end = time.monotonic() + seconds
    conn.set_progress_handler(lambda: time.monotonic() > end, _STEPS_BETWEEN_CHECKS)


def _cell(value: object, shortened: list[str]) -> str:
    """One value as a line of a table: flattened, and cut if it is prose or a JSON document."""
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if len(text) > MOST_IN_A_CELL:
        shortened.append(text[:40])
        return text[:MOST_IN_A_CELL] + "..."
    return text


def ask(sql: str, *, db: Path, rows: int = MOST_ROWS, seconds: float = SECONDS_TO_ANSWER) -> Rows:
    """Run one read-only statement and return what it selected.

    `rows` bounds the answer. One row past the limit is fetched rather than counted, so the caller
    can say "there are more" without asking the database how many more -- which is the same full
    scan the limit was there to avoid.
    """
    wanted = max(1, min(rows, ROW_CEILING))
    conn = _connection(db)
    try:
        _deadline(conn, seconds)
        try:
            cursor = conn.execute(sql)
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise QueryError(f"the query ran for more than {seconds:.0f}s and was stopped") from exc
            raise QueryError(str(exc)) from exc
        except sqlite3.Error as exc:
            raise QueryError(str(exc)) from exc
        if cursor.description is None:
            # A statement that selects nothing. Writes never get here -- the connection refuses them
            # -- so this is a pragma or an explain that returned no result set to show.
            return Rows()
        columns = tuple(str(one[0]) for one in cursor.description)
        shortened: list[str] = []
        table: list[tuple[str, ...]] = []
        more = False
        weight = 0
        try:
            # One row at a time, shortened as it arrives and weighed before the next is asked for.
            # `fetchmany` would collect them all first, which is the moment the memory is spent.
            for row in cursor:
                if len(table) == wanted:
                    more = True
                    break
                weight += sum(len(value) if isinstance(value, str | bytes) else 8 for value in row)
                if weight > MOST_IN_AN_ANSWER:
                    raise QueryError(
                        f"the answer passed {MOST_IN_AN_ANSWER // (1024 * 1024)} MB while being read. "
                        "Select the columns you want rather than whole documents."
                    )
                table.append(tuple(_cell(value, shortened) for value in row))
        except sqlite3.OperationalError as exc:
            raise QueryError(f"the query ran for more than {seconds:.0f}s and was stopped") from exc
        return Rows(columns=columns, rows=tuple(table), more=more, shortened=tuple(shortened))
    finally:
        conn.close()


def schema(db: Path, *, tables: Sequence[str] = ()) -> str:
    """Every table's `CREATE` statement, which is what writing SQL against this store needs.

    Read out of the database rather than kept as a document beside it, so it cannot describe a
    schema that has since changed. What it cannot carry is meaning: SQLite does not keep the
    comments the schema was written with, so what a column *means* stays in the workspace README
    and this says only what exists.
    """
    conn = _connection(db, withhold=False)
    try:
        found = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "AND sql IS NOT NULL ORDER BY name"
        ).fetchall()
    finally:
        conn.close()
    wanted = {one.lower() for one in tables}
    kept = [sql for name, sql in found if not wanted or str(name).lower() in wanted]
    if wanted and not kept:
        known = ", ".join(sorted(str(name) for name, _ in found))
        raise QueryError(f"no such table. This store has: {known}")
    written = "\n\n".join(f"{one};" for one in kept)
    if wanted and "candidates" not in wanted:
        return written
    notes = _what_is_not_given(db)
    return f"{written}\n\n{notes}" if notes else written


def _what_is_not_given(db: Path) -> str:
    """What a query cannot reach, and where to look instead.

    Said in the schema rather than discovered by a refused query, because an agent that runs into
    `access to candidates.doc is prohibited` mid-answer has already spent a turn -- and one that
    never tries concludes cvscan does not keep a candidate's AI years, which is false. The columns
    named here are exactly what `doc` used to be read for.
    """
    conn = _connection(db, withhold=False)
    try:
        columns = {str(one[1]) for one in conn.execute("PRAGMA table_info(candidates)")}
    except sqlite3.Error:
        return ""
    finally:
        conn.close()
    promoted = [
        name for name in ("ai_years", "leadership_years", "research_years", "effective_h_index") if name in columns
    ]
    return "\n".join(
        [
            "-- Not readable here: candidates.doc (the whole record as JSON, which holds the CV's",
            "-- full text and contact details) and candidates_fts. A query touching either is",
            "-- refused. candidates.email and candidates.phone read as NULL.",
            f"-- The scoring fields are columns of their own: {', '.join(promoted)}.",
            "-- A candidate's education, experience, skills, languages, certifications and links",
            "-- are their own tables, keyed by candidate_id.",
        ]
    )


def tabulated(answer: Rows) -> str:
    """The rows as a tab-separated table, with a last line saying what is not in it.

    Tab separated because a name holds spaces and commas and none of these values hold a tab, so the
    agent can `cut -f2` the answer without writing a parser for it.
    """
    if not answer.columns:
        return "no rows"
    lines = ["\t".join(answer.columns), *("\t".join(row) for row in answer.rows)]
    notes: list[str] = []
    if answer.more:
        notes.append(f"more rows than the {len(answer.rows)} shown; add LIMIT, or -n for more")
    if answer.shortened:
        notes.append(f"{len(answer.shortened)} value(s) cut to {MOST_IN_A_CELL} characters")
    if not answer.rows:
        notes.append("no rows matched")
    if notes:
        lines.append(f"-- {'; '.join(notes)}")
    return "\n".join(lines)
