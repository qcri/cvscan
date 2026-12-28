"""Erasing a person on request (docs/erasure.md).

An admin names records and cases; cvscan plans the erasure -- what is in scope, what it suggests
adding and why, what blocks it, what it found elsewhere that it will not change -- and executes
exactly that plan, re-planned under the write lock and refused if anything changed since the admin
read it (`PlanChanged`). Nothing is included without being named: an email match is a suggestion.

Execution, in one transaction: open cases the admin chose to end are ended (no hiring outcome);
every case in scope is minimised (`disposition.minimise_cases`); each record's corpus data is removed
(`disposition.remove_corpus`); conversations the admin ticked are deleted; the PDFs' keyed hashes are
suppressed from automatic ingest; one counts-only row goes into `erasures`. The journal's intent is
flushed before that commit and its completion after (`journal`), all under the journal's lock, and
managed files go after it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..accounts import Actor
from ..models import UPLOAD_SOURCE_PREFIX
from .base import StoreBase
from .disposition import held_conversations, minimise_cases, remove_corpus
from .documents import FilesCollected
from .errors import StoreError
from .generation import bump as _bump
from .generation import generation as _generation
from .hold_check import Hold, _held
from .journal import ErasureJournal, Intent, journal_for
from .suppression import suppressed
from .workflow import _event

logger = logging.getLogger(__name__)

#: Tables a candidate's id can be left in after their row is gone: where a re-applied erasure looks
#: for them (with the candidate lists of conversations, read separately).
CANDIDATE_KEYED = (
    "candidates",
    "scholar",
    "research",
    "interviews",
    "focus",
    "embeddings",
    "tags",
    "documents",
    "candidate_units",
    "exposures",
    "cases",
    "unit_events",
)


class ErasureRefused(StoreError):
    """The erasure cannot run as asked; the message says why and what to do."""


class PlanChanged(StoreError):
    """The store changed since the plan was read: read the new plan before erasing."""

    def __init__(self, plan: ErasurePlan) -> None:
        self.plan = plan
        super().__init__("Something changed since you read the plan: read it again before erasing.")


class ReapplyFailed(StoreError):
    """Some journal entries could not be applied again; the others were. Nothing may be served from
    this database as if it were current until they are."""

    def __init__(self, applied: list[ErasureResult], failed: list[tuple[str, Exception]]) -> None:
        self.applied = applied
        self.failed = failed
        first = failed[0][1]
        super().__init__(
            f"{len(failed)} erasure(s) in the journal could not be applied again "
            f"(first: {type(first).__name__}: {first}). Fix the cause and run "
            "`cvscan erasures reapply` again before serving this database."
        )


@dataclass(frozen=True, slots=True)
class PlanRecord:
    id: str
    name: str
    email: str | None
    #: False for a candidate whose record is already deleted but whose data remains elsewhere.
    present: bool
    #: Why it is listed: "chosen", or the reason it is suggested.
    reason: str
    chosen: bool
    #: The units the record is in, by name (none: install-wide, or units are off).
    units: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PlanCase:
    id: str
    title: str
    candidate_name: str
    state: str
    unit_id: str | None
    reason: str
    chosen: bool
    unit_name: str | None = None
    #: The case's candidate ('' once minimised): for hiding what the admin may not see.
    candidate_id: str = ""


@dataclass(frozen=True, slots=True)
class Incidental:
    """Somewhere else the person may be named. Reported; never changed, except a conversation the
    admin chooses to delete whole."""

    kind: str
    where: str
    count: int
    #: For a conversation: its id, so the admin can choose to delete it.
    id: str | None = None
    #: Whose record, or which case, it was found in: for hiding what the admin may not see.
    candidate_id: str | None = None
    case_id: str | None = None
    #: A conversation listing someone on legal hold: it cannot be deleted.
    held: bool = False


@dataclass(frozen=True, slots=True)
class ErasurePlan:
    records: list[PlanRecord]
    cases: list[PlanCase]
    #: How many conversations list a chosen record: deleted with it.
    conversations: int
    #: Active holds covering anything in scope (ids and kinds only: reasons are not for this view).
    holds: list[Hold]
    #: Elsewhere the person may be named.
    incidental: list[Incidental]
    #: The person's files in folders cvscan reads but does not own: cvscan will not delete these.
    outside_files: list[str]
    fingerprint: str
    #: The conversations behind `conversations`.
    conversation_ids: list[str] = field(default_factory=list)

    @property
    def chosen_records(self) -> list[str]:
        return [one.id for one in self.records if one.chosen]

    @property
    def chosen_cases(self) -> list[str]:
        return [one.id for one in self.cases if one.chosen]

    @property
    def open_cases(self) -> list[str]:
        return [one.id for one in self.cases if one.chosen and one.state == "open"]


@dataclass(frozen=True, slots=True)
class ErasureResult:
    id: str
    candidates: int
    cases: int
    conversations: int
    files_pending: int
    storage_pending: bool
    outside_files: list[str] = field(default_factory=list)
    #: A re-applied erasure that left something a legal hold now covers: finished once it is released.
    deferred: bool = False


@dataclass(frozen=True, slots=True)
class ErasureRecord:
    id: str
    at: str
    actor_kind: str
    actor_id: str | None
    request_ref: str
    candidate_count: int
    case_count: int
    conversation_count: int
    files_pending: int
    storage_pending: bool
    deferred: bool = False


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _marks(values: Iterable[str]) -> tuple[str, list[str]]:
    listed = sorted(set(values))
    return ", ".join("?" * len(listed)), listed


def _norm(name: object) -> str:
    """A name as compared: case folded, runs of whitespace (a PDF's line breaks) made one space."""
    return " ".join(str(name or "").casefold().split())


def _whole_words(name: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(part) for part in name.split()) + r"(?!\w)", re.IGNORECASE)


class ErasureMixin(StoreBase):
    """Planning, executing and re-applying erasures; the removal generation slow work checks."""

    @property
    def journal(self) -> ErasureJournal:
        return journal_for(self.path)

    # The removal generation

    def removal_generation(self) -> int:
        with self.connect() as conn:
            return _generation(conn)

    # Planning

    def erasure_plan(self, candidate_ids: Iterable[str] = (), case_ids: Iterable[str] = ()) -> ErasurePlan:
        with self.connect() as conn:
            return self._plan(conn, set(candidate_ids), set(case_ids))

    def _plan(self, conn: sqlite3.Connection, chosen_ids: set[str], chosen_cases: set[str]) -> ErasurePlan:
        chosen_ids = {one for one in chosen_ids if one}
        # A case brings its candidate (whose leftovers go with it, even with the record deleted) and
        # a record brings its cases: they are the same person's data, not suggestions.
        if chosen_cases:
            marks, values = _marks(chosen_cases)
            chosen_ids |= {
                row["candidate_id"]
                for row in conn.execute(f"SELECT candidate_id FROM cases WHERE id IN ({marks})", values)
                if row["candidate_id"]
            }
        if chosen_ids:
            marks, values = _marks(chosen_ids)
            chosen_cases |= {
                row["id"]
                for row in conn.execute(
                    f"SELECT id FROM cases WHERE candidate_id IN ({marks}) AND data_state = 'identified'", values
                )
            }
        present = {}
        if chosen_ids:
            marks, values = _marks(chosen_ids)
            present = {
                row["id"]: row
                for row in conn.execute(
                    f"SELECT id, full_name, email, source_path FROM candidates WHERE id IN ({marks})", values
                )
            }
        known_names: dict[str, str] = {}
        if chosen_ids:
            marks, values = _marks(chosen_ids)
            for row in conn.execute(
                f"SELECT candidate_id, candidate_name FROM cases WHERE candidate_id IN ({marks})", values
            ):
                known_names.setdefault(row["candidate_id"], row["candidate_name"])
        records = [
            PlanRecord(
                id=one,
                name=(present[one]["full_name"] if one in present else known_names.get(one)) or "Unnamed candidate",
                email=present[one]["email"] if one in present else None,
                present=one in present,
                reason="chosen",
                chosen=True,
                units=_units_of(conn, one),
            )
            for one in sorted(chosen_ids)
        ]
        # Suggestions: other records with the same email; cases whose candidate is gone that carry
        # the same name. Never included until chosen.
        emails = {str(row["email"]).strip().lower() for row in present.values() if (row["email"] or "").strip()}
        names = {
            _norm(name)
            for name in [*(row["full_name"] for row in present.values()), *known_names.values()]
            if len(_norm(name).split()) >= 2
        }
        suggested: list[PlanRecord] = []
        for email in sorted(emails):
            for row in conn.execute(
                "SELECT id, full_name, email FROM candidates WHERE LOWER(TRIM(email)) = ? ORDER BY id", (email,)
            ):
                if row["id"] not in chosen_ids:
                    suggested.append(
                        PlanRecord(
                            id=row["id"],
                            name=row["full_name"] or "Unnamed candidate",
                            email=row["email"],
                            present=True,
                            reason=f"Same email ({email})",
                            chosen=False,
                            units=_units_of(conn, row["id"]),
                        )
                    )
        unit_names = {row["id"]: row["name"] for row in conn.execute("SELECT id, name FROM units")}
        case_rows = []
        if chosen_cases:
            marks, values = _marks(chosen_cases)
            case_rows = conn.execute(
                f"SELECT id, title, candidate_name, state, unit_id, candidate_id FROM cases WHERE id IN ({marks}) "
                "ORDER BY opened_at",
                values,
            ).fetchall()
        cases = [
            PlanCase(
                id=row["id"],
                title=row["title"],
                candidate_name=row["candidate_name"],
                state=row["state"],
                unit_id=row["unit_id"],
                reason="chosen",
                chosen=True,
                unit_name=unit_names.get(row["unit_id"]) if row["unit_id"] else None,
                candidate_id=row["candidate_id"],
            )
            for row in case_rows
        ]
        for row in conn.execute(
            "SELECT id, title, candidate_name, state, unit_id, candidate_id FROM cases "
            "WHERE data_state = 'identified' AND candidate_id NOT IN (SELECT id FROM candidates) ORDER BY opened_at"
        ):
            if row["id"] in chosen_cases or row["candidate_id"] in chosen_ids:
                continue
            if _norm(row["candidate_name"]) in names:
                cases.append(
                    PlanCase(
                        id=row["id"],
                        title=row["title"],
                        candidate_name=row["candidate_name"],
                        state=row["state"],
                        unit_id=row["unit_id"],
                        reason="Same name; its record is already deleted",
                        chosen=False,
                        unit_name=unit_names.get(row["unit_id"]) if row["unit_id"] else None,
                        candidate_id=row["candidate_id"],
                    )
                )
        conversations = self._direct_conversations(conn, chosen_ids)
        listed_with = set()
        for session in conversations:
            row = conn.execute("SELECT candidate_ids FROM chat_sessions WHERE id = ?", (session,)).fetchone()
            if row is not None:
                listed_with |= {str(one) for one in json.loads(row["candidate_ids"] or "[]")}
        holds = _held(conn, chosen_ids | listed_with, chosen_cases)
        incidental = self._incidental(conn, chosen_ids, chosen_cases, set(conversations), emails, names)
        outside = sorted({path for path in self._outside_files(conn, chosen_ids, present) if Path(path).is_file()})
        plan = ErasurePlan(
            records=records + suggested,
            cases=cases,
            conversations=len(conversations),
            holds=holds,
            incidental=incidental,
            outside_files=outside,
            fingerprint="",
            conversation_ids=conversations,
        )
        return ErasurePlan(**{**_shallow(plan), "fingerprint": _fingerprint(conn, plan, chosen_ids)})

    @staticmethod
    def _direct_conversations(conn: sqlite3.Connection, candidate_ids: set[str]) -> list[str]:
        if not candidate_ids:
            return []
        marks, values = _marks(candidate_ids)
        return sorted(
            {
                str(row["id"])
                for row in conn.execute(
                    "SELECT DISTINCT chat_sessions.id FROM chat_sessions, "
                    f"json_each(chat_sessions.candidate_ids) AS listed WHERE listed.value IN ({marks})",
                    values,
                )
            }
        )

    def _incidental(
        self,
        conn: sqlite3.Connection,
        candidate_ids: set[str],
        case_ids: set[str],
        direct: set[str],
        emails: set[str],
        names: set[str],
    ) -> list[Incidental]:
        """Where else the person's email, or full name as whole words, appears. A name is looked for
        only if it is at least two words and no other candidate or account has it: a name shared with
        someone else would report the other person's records as this one's."""
        others = {
            _norm(row["full_name"])
            for row in conn.execute("SELECT id, full_name FROM candidates")
            if row["id"] not in candidate_ids
        }
        others |= {_norm(row["name"]) for row in conn.execute("SELECT name FROM users")}
        patterns = [re.compile(re.escape(email), re.IGNORECASE) for email in emails]
        patterns += [_whole_words(name) for name in sorted(names - others)]
        if not patterns:
            return []

        def hits(*texts: str | None) -> int:
            return sum(len(pattern.findall(text)) for text in texts if text for pattern in patterns)

        found: list[Incidental] = []
        sessions = conn.execute(
            "SELECT chat_sessions.id, chat_sessions.title, chat_sessions.updated_at, users.name AS owner "
            "FROM chat_sessions LEFT JOIN users ON users.id = chat_sessions.owner_id"
        ).fetchall()
        mentioned: list[tuple[sqlite3.Row, int]] = []
        for session in sessions:
            if session["id"] in direct:
                continue
            count = hits(session["title"])
            for message in conn.execute(
                "SELECT text, steps FROM chat_messages WHERE session_id = ?", (session["id"],)
            ).fetchall():
                count += hits(message["text"], message["steps"])
            if count:
                mentioned.append((session, count))
        held = held_conversations(conn, [session["id"] for session, _ in mentioned])
        for session, count in mentioned:
            owner = session["owner"] or "no account"
            found.append(
                Incidental(
                    kind="conversation",
                    where=f"{owner}, last active {session['updated_at'][:10]}",
                    count=count,
                    id=session["id"],
                    held=session["id"] in held,
                )
            )
        marks, values = _marks(candidate_ids) if candidate_ids else ("''", [])
        for table, label in (("research", "research dossier"), ("interviews", "virtual interview")):
            per: dict[str, int] = {}
            for row in conn.execute(
                f"SELECT candidate_id, doc FROM {table} WHERE candidate_id NOT IN ({marks})",
                values,
            ).fetchall():
                if count := hits(row["doc"]):
                    per[row["candidate_id"]] = per.get(row["candidate_id"], 0) + count
            for other, count in sorted(per.items()):
                name_row = conn.execute("SELECT full_name FROM candidates WHERE id = ?", (other,)).fetchone()
                who = (name_row["full_name"] if name_row else None) or "an unnamed candidate"
                found.append(Incidental(kind=label, where=f"about {who}", count=count, candidate_id=other))
        case_marks, case_values = _marks(case_ids) if case_ids else ("''", [])
        for kind, sql in (
            (
                "evaluation",
                "SELECT cases.id AS case_id, cases.title AS title, evaluations.answers AS text FROM evaluations "
                f"JOIN cases ON cases.id = evaluations.case_id WHERE evaluations.case_id NOT IN ({case_marks})",
            ),
            (
                "comment",
                "SELECT cases.id AS case_id, cases.title AS title, stage_comments.body AS text FROM stage_comments "
                f"JOIN cases ON cases.id = stage_comments.case_id WHERE stage_comments.case_id NOT IN ({case_marks})",
            ),
            (
                "decision rationale",
                "SELECT cases.id AS case_id, cases.title AS title, stage_decisions.rationale AS text "
                "FROM stage_decisions JOIN cases ON cases.id = stage_decisions.case_id "
                f"WHERE stage_decisions.case_id NOT IN ({case_marks})",
            ),
        ):
            per_case: dict[str, tuple[str, int]] = {}
            for row in conn.execute(sql, case_values).fetchall():
                if count := hits(row["text"]):
                    title, before = per_case.get(row["case_id"], (row["title"], 0))
                    per_case[row["case_id"]] = (title, before + count)
            found.extend(
                Incidental(kind=kind, where=f"in the case {title}", count=n, case_id=case_id)
                for case_id, (title, n) in per_case.items()
            )
        # The institution's own documents: never rewritten for one person, but the admin should know.
        for row in conn.execute("SELECT name, draft FROM templates").fetchall():
            if count := hits(row["name"], row["draft"]):
                found.append(Incidental(kind="template", where=f"the template {row['name']}", count=count))
        for row in conn.execute(
            "SELECT templates.name AS name, template_versions.number AS number, template_versions.doc AS doc "
            "FROM template_versions JOIN templates ON templates.id = template_versions.template_id"
        ).fetchall():
            if count := hits(row["doc"]):
                found.append(
                    Incidental(kind="template", where=f"version {row['number']} of {row['name']}", count=count)
                )
        for row in conn.execute("SELECT label_norm, doc FROM saved_positions").fetchall():
            if count := hits(row["doc"]):
                found.append(Incidental(kind="saved position", where=f"the position {row['label_norm']}", count=count))
        return found

    def _outside_files(self, conn: sqlite3.Connection, candidate_ids: set[str], present: dict) -> list[str]:
        """Source files of these records in folders the store does not own. Not resolved through
        links: a link in a watched folder is that folder's, wherever it points."""
        owned = {self.originals.absolute(), self.kept_documents.absolute()}
        paths = [str(row["source_path"]) for row in present.values() if row["source_path"]]
        if candidate_ids:
            marks, values = _marks(candidate_ids)
            paths += [
                str(row["source_path"])
                for row in conn.execute(f"SELECT source_path FROM documents WHERE candidate_id IN ({marks})", values)
                if row["source_path"]
            ]
        outside = []
        for one in paths:
            if one.startswith(UPLOAD_SOURCE_PREFIX):
                continue
            try:
                parent = Path(one).expanduser().absolute().parent
            except (OSError, RuntimeError):
                continue
            if parent not in owned:
                outside.append(one)
        return outside

    # Executing

    def erase(
        self,
        *,
        candidate_ids: Iterable[str],
        case_ids: Iterable[str] = (),
        fingerprint: str,
        end_cases: Iterable[str] = (),
        conversations: Iterable[str] = (),
        request_ref: str = "",
        actor: Actor,
    ) -> ErasureResult:
        """Erase exactly the plan whose `fingerprint` the admin read; refuse a changed one.

        Raises `PlanChanged` (with the new plan), or `ErasureRefused` for a hold, an open case not
        chosen to end, or a chosen conversation that lists someone on hold.
        """
        erasure_id = uuid.uuid4().hex
        now = _now()
        journal = self.journal
        written = False
        # The journal's lock, then the database's: an erasure's intent, commit and completion are
        # one step to anything else reading the journal (a replay, a prune).
        with journal.lock():
            try:
                with self.connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    plan = self._plan(conn, set(candidate_ids), set(case_ids))
                    if plan.fingerprint != fingerprint:
                        raise PlanChanged(plan)
                    if plan.holds:
                        raise ErasureRefused("On legal hold: release the hold before erasing.")
                    if not plan.chosen_records and not plan.chosen_cases:
                        raise ErasureRefused("Nothing to erase: name a record or a case.")
                    ending = set(end_cases)
                    if missing := [one for one in plan.open_cases if one not in ending]:
                        raise ErasureRefused(
                            f"{len(missing)} open case(s) must be ended first: "
                            "tick each one to end it with the erasure."
                        )
                    deletable = {one.id for one in plan.incidental if one.kind == "conversation" and one.id}
                    extra = [one for one in dict.fromkeys(conversations) if one in deletable]
                    if held_conversations(conn, extra):
                        raise ErasureRefused(
                            "A conversation you chose to delete lists someone on legal hold: leave it, or release "
                            "the hold first."
                        )
                    # Their attached documents are kept out of automatic ingest too -- except one that
                    # is itself another person's CV on record: that person is not being erased.
                    attached = [
                        one
                        for one in _pdfs_of(conn, plan.chosen_records)
                        if one not in plan.chosen_records
                        and conn.execute("SELECT 1 FROM candidates WHERE id = ?", (one,)).fetchone() is None
                    ]
                    intent = Intent(
                        id=erasure_id,
                        at=now,
                        macs=tuple(journal.mac(one) for one in plan.chosen_records),
                        cases=tuple(plan.chosen_cases),
                        conversations=tuple([*plan.conversation_ids, *extra]),
                        documents=tuple(journal.mac(one) for one in attached),
                    )
                    # Before anything is deleted, and flushed: whatever happens next, the obligation is
                    # on disk. Marked first, so a write that fails half way is withdrawn below too.
                    written = True
                    journal.write_intent(intent)
                    counts = self._apply(
                        conn,
                        candidates=plan.chosen_records,
                        cases=plan.chosen_cases,
                        open_cases=plan.open_cases,
                        conversations=extra,
                        macs=[*intent.macs, *intent.documents],
                        how="request",
                        actor=actor,
                        at=now,
                    )
                    # Pending until the files are seen to go: a crash before that leaves the row
                    # saying so, for `settle_pending`, rather than claiming a cleanup never run.
                    conn.execute(
                        "INSERT INTO erasures (id, at, actor_kind, actor_id, request_ref, candidate_count, "
                        "case_count, conversation_count, files_pending, storage_pending) VALUES (?,?,?,?,?,?,?,?,?,1)",
                        (erasure_id, now, actor.kind, actor.id, request_ref.strip()[:200], *counts.row, counts.targets),
                    )
            except Exception:
                # Rolled back, and the caller is told: not an obligation for `reapply_erasures` to
                # finish. Unless it committed after all (a failure closing the connection).
                if written:
                    self._withdraw(erasure_id)
                raise
            try:
                journal.write_done(erasure_id, now)
            except OSError:
                # It committed: the erasure stands. The next replay sees its row and marks it done.
                logger.exception("erasure %s committed but its completion could not be journalled", erasure_id)
        pending, storage = self._after_erasure(plan.chosen_records, counts.sessions, counts_digests=counts.digests)
        self._record_pending(erasure_id, pending, storage)
        return ErasureResult(
            id=erasure_id,
            candidates=counts.candidates,
            cases=counts.cases,
            conversations=counts.conversations,
            files_pending=pending,
            storage_pending=storage,
            outside_files=plan.outside_files,
        )

    def _withdraw(self, erasure_id: str) -> None:
        """Mark a journalled intent failed if its erasure did not commit. If even that cannot be
        written, the intent stands and the next replay finishes the erasure: the safe direction."""
        try:
            with self.connect() as conn:
                landed = conn.execute("SELECT 1 FROM erasures WHERE id = ?", (erasure_id,)).fetchone()
            if landed is None:
                self.journal.write_failed(erasure_id, _now())
        except Exception:
            logger.exception("erasure %s failed and could not be withdrawn from the journal", erasure_id)

    def _record_pending(self, erasure_id: str, files: int, storage: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE erasures SET files_pending = ?, storage_pending = ? WHERE id = ?",
                (files, int(storage), erasure_id),
            )

    def _apply(
        self,
        conn: sqlite3.Connection,
        *,
        candidates: list[str],
        cases: list[str],
        open_cases: list[str],
        conversations: list[str],
        macs: Iterable[str],
        how: str,
        actor: Actor,
        at: str,
        spare_held: bool = False,
    ) -> _Counts:
        for case_id in open_cases:
            conn.execute(
                "UPDATE cases SET state = 'closed', outcome = NULL, close_reason = NULL, closed_by = ?, closed_at = ? "
                "WHERE id = ? AND state = 'open'",
                (actor.id, at, case_id),
            )
            _event(conn, case_id, actor, "case.ended", how="erasure")
        digests: set[str] = set()
        for case_id in cases:
            digests |= {
                str(row["digest"])
                for row in conn.execute("SELECT digest FROM stage_evidence_documents WHERE case_id = ?", (case_id,))
            }
        minimised = minimise_cases(conn, cases, "request" if how == "request" else "retention", at)
        sessions: list[str] = []
        spared: list[str] = []
        removed_candidates = 0
        for candidate_id in candidates:
            digests |= {
                str(row["digest"])
                for row in conn.execute("SELECT digest FROM documents WHERE candidate_id = ?", (candidate_id,))
            }
            removed = remove_corpus(conn, candidate_id, spare_held=spare_held)
            sessions += removed.sessions
            spared += removed.spared
            removed_candidates += removed.changed
        for session in conversations:
            if conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session,)).rowcount:
                sessions.append(session)
        # On request: for good, whatever a retention removal had set before.
        on_conflict = (
            "UPDATE SET reason = excluded.reason, at = excluded.at, until = NULL" if how == "request" else "NOTHING"
        )
        for mac in macs:
            conn.execute(
                f"INSERT INTO suppressed (mac, reason, at) VALUES (?, ?, ?) ON CONFLICT (mac) DO {on_conflict}",
                (mac, "erased on request" if how == "request" else "removed under retention", at),
            )
        if removed_candidates or minimised or sessions:
            # Only a removal voids slow work in flight; a replay that found nothing removes nothing.
            _bump(conn)
        sessions = sorted(set(sessions))
        return _Counts(
            candidates=removed_candidates,
            cases=minimised,
            conversations=len(sessions),
            digests=sorted(digests),
            sessions=sessions,
            spared=sorted(set(spared)),
        )

    def _after_erasure(
        self, candidates: Iterable[str], sessions: Iterable[str], *, counts_digests: Iterable[str]
    ) -> tuple[int, bool]:
        """Remove the managed files the erasure left unreferenced; settle the database's storage.

        Directly, by name, not through the collector and its grace period. Returns how many files
        could not be removed, and whether storage cleanup is still owed.
        """
        failed = 0
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for candidate_id in candidates:
                path = self.original_path(candidate_id)
                if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        failed += 1
        for session in sessions:
            self.forget_chat_files(session)
            failed += sum(
                directory.exists() for directory in (self.chat_workspace(session), self.chat_harness_sessions(session))
            )
        digests = list(counts_digests)
        self._forget_kept_copies(digests)
        failed += sum(
            1 for digest in digests if self.kept_document_path(digest).exists() and not self._digest_referenced(digest)
        )
        return failed, not self._settle_storage()

    def settle_pending(self) -> FilesCollected:
        """Finish what erasures left pending: delete files nothing refers to any more, and merge the
        index and checkpoint the WAL if an erasure could not. Run daily by the API and by
        `cvscan erasures collect`.

        Clears the pending marks only of erasures that were pending before this pass began -- one
        committed meanwhile is not covered by what this pass saw -- and file marks only if nothing
        was left: no failure, and nothing deferred by the collector's grace period.
        """
        with self.connect() as conn:
            files = [row["id"] for row in conn.execute("SELECT id FROM erasures WHERE files_pending > 0")]
            storage = [row["id"] for row in conn.execute("SELECT id FROM erasures WHERE storage_pending = 1")]
        collected = self.collect_files()
        settled = self._settle_storage() if storage else True
        with self.connect() as conn:
            if files and not collected.failed and not collected.deferred:
                marks, values = _marks(files)
                conn.execute(f"UPDATE erasures SET files_pending = 0 WHERE id IN ({marks})", values)
            if storage and settled:
                marks, values = _marks(storage)
                conn.execute(f"UPDATE erasures SET storage_pending = 0 WHERE id IN ({marks})", values)
        return collected

    def _digest_referenced(self, digest: str) -> bool:
        with self.connect() as conn:
            return self._referenced(conn, "document", self.kept_document_path(digest))

    def _settle_storage(self) -> bool:
        """Merge the full-text index's segments (dropping deleted entries) and checkpoint the WAL into
        the main file. True when both finished; a checkpoint a reader holds back is retried later."""
        try:
            with self.connect() as conn:
                conn.execute("INSERT INTO candidates_fts(candidates_fts) VALUES ('optimize')")
            conn2 = sqlite3.connect(self.path, timeout=5)
            try:
                busy, _, _ = conn2.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            finally:
                conn2.close()
        except sqlite3.Error:
            return False
        return busy == 0

    # Reading the record

    def erasures(self) -> list[ErasureRecord]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM erasures ORDER BY at DESC").fetchall()
        return [
            ErasureRecord(
                id=row["id"],
                at=row["at"],
                actor_kind=row["actor_kind"],
                actor_id=row["actor_id"],
                request_ref=row["request_ref"],
                candidate_count=row["candidate_count"],
                case_count=row["case_count"],
                conversation_count=row["conversation_count"],
                files_pending=row["files_pending"],
                storage_pending=bool(row["storage_pending"]),
                deferred=bool(row["deferred"]),
            )
            for row in rows
        ]

    # Re-applying after a restore or a crash

    def reapply_erasures(self, *, actor: Actor) -> list[ErasureResult]:
        """Apply again every journalled erasure this database does not have: one restored from a
        backup taken before it, or a crash between an erasure's intent and its commit. An erasure the
        database already records is never run again -- the same PDF uploaded since by staff is a new
        application -- unless it was deferred by a hold.

        A hold placed since is respected: what it covers is left, the erasure is recorded as
        deferred, and a later replay finishes it once the hold is released. Every entry is tried; if
        any fails, `ReapplyFailed` lists them after the rest were applied.
        """
        journal = self.journal
        results: list[ErasureResult] = []
        failures: list[tuple[str, Exception]] = []
        macs: dict[str, str] = {}  # an id's keyed hash, worked out once per run however many intents

        def mac(candidate_id: str) -> str:
            if candidate_id not in macs:
                macs[candidate_id] = journal.mac(candidate_id)
            return macs[candidate_id]

        # Under the journal's lock throughout: no erasure is between its intent and its completion
        # while this reads them, so none is mistaken for one that crashed.
        with journal.lock():
            intents = journal.intents()
            if intents:
                # Before anything is skipped as already applied: a journal that cannot recognise the
                # CVs it lists is refused here, not discovered on the day it is needed.
                journal.key()
            for intent in intents:
                try:
                    done = self._reapply_one(intent, mac, actor)
                except Exception as exc:
                    logger.exception("could not re-apply erasure %s", intent.id)
                    failures.append((intent.id, exc))
                    continue
                if done is not None:
                    results.append(done)
        if failures:
            raise ReapplyFailed(results, failures)
        return results

    def _reapply_one(self, intent: Intent, mac: Callable[[str], str], actor: Actor) -> ErasureResult | None:
        """One journal entry: None if this database already records it as applied."""
        journal = self.journal
        now = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            recorded = conn.execute(
                "SELECT deferred, files_pending FROM erasures WHERE id = ?", (intent.id,)
            ).fetchone()
            owed_before = int(recorded["files_pending"]) if recorded is not None else 0
            if recorded is not None and not recorded["deferred"]:
                conn.rollback()
                if not intent.done:
                    # It committed and the process stopped before journalling that: say so now.
                    journal.write_done(intent.id, now)
                return None
            ids = self._ids_matching(conn, set(intent.macs), mac)
            cases = {
                row["id"]
                for one in intent.cases
                for row in conn.execute("SELECT id FROM cases WHERE id = ? AND data_state = 'identified'", (one,))
            }
            if ids:
                marks, values = _marks(ids)
                cases |= {
                    row["id"]
                    for row in conn.execute(
                        f"SELECT id FROM cases WHERE candidate_id IN ({marks}) AND data_state = 'identified'",
                        values,
                    )
                }
            # Each thing on its own: a candidate is held by a hold on them or on any case of theirs;
            # a case by a hold on it or on its candidate -- not by a hold on another of their cases.
            held_candidates = {one for one in ids if _held(conn, [one])}
            held_cases = {one for one in cases if _held(conn, (), [one])}
            ids -= held_candidates
            cases -= held_cases
            spared = held_conversations(conn, intent.conversations)
            kept_macs = {mac(one) for one in held_candidates}
            open_cases = [
                row["id"]
                for one in sorted(cases)
                for row in conn.execute("SELECT id FROM cases WHERE id = ? AND state = 'open'", (one,))
            ]
            counts = self._apply(
                conn,
                candidates=sorted(ids),
                cases=sorted(cases),
                open_cases=open_cases,
                conversations=[one for one in intent.conversations if one not in spared],
                macs=[*(one for one in intent.macs if one not in kept_macs), *intent.documents],
                how="request",
                actor=actor,
                at=now,
                spare_held=True,
            )
            deferred = bool(held_candidates or held_cases or spared or counts.spared)
            conn.execute(
                "INSERT INTO erasures (id, at, actor_kind, actor_id, request_ref, candidate_count, case_count, "
                "conversation_count, files_pending, storage_pending, deferred) VALUES (?,?,?,?,?,?,?,?,?,1,?) "
                "ON CONFLICT (id) DO UPDATE SET candidate_count = candidate_count + excluded.candidate_count, "
                "case_count = case_count + excluded.case_count, "
                "conversation_count = conversation_count + excluded.conversation_count, "
                "files_pending = excluded.files_pending, storage_pending = 1, deferred = excluded.deferred",
                (
                    intent.id,
                    intent.at,
                    actor.kind,
                    actor.id,
                    "re-applied from the journal",
                    *counts.row,
                    owed_before + counts.targets,
                    int(deferred),
                ),
            )
        if not deferred and not intent.done:
            journal.write_done(intent.id, now)
        pending, storage = self._after_erasure(sorted(ids), counts.sessions, counts_digests=counts.digests)
        # What an earlier, deferred pass could not delete is still owed: only the collector, having
        # looked at everything, clears it (`settle_pending`).
        pending += owed_before
        self._record_pending(intent.id, pending, storage)
        return ErasureResult(
            id=intent.id,
            candidates=counts.candidates,
            cases=counts.cases,
            conversations=counts.conversations,
            files_pending=pending,
            storage_pending=storage,
            deferred=deferred,
        )

    @staticmethod
    def _ids_matching(conn: sqlite3.Connection, wanted: set[str], mac: Callable[[str], str]) -> set[str]:
        """Every candidate id anywhere in the database whose keyed hash the journal lists."""
        if not wanted:
            return set()
        seen: set[str] = set()
        for table in CANDIDATE_KEYED:
            column = "id" if table == "candidates" else "candidate_id"
            rows = conn.execute(f"SELECT DISTINCT {column} AS id FROM {table}")
            seen |= {str(row["id"]) for row in rows if row["id"]}
        seen |= {
            str(row["id"])
            for row in conn.execute(
                "SELECT DISTINCT listed.value AS id FROM chat_sessions, "
                "json_each(chat_sessions.candidate_ids) AS listed"
            )
            if row["id"]
        }
        return {one for one in seen if mac(one) in wanted}

    def is_suppressed(self, digest: str) -> bool:
        """Whether automatic ingest must leave this PDF alone (it was erased)."""
        with self.connect() as conn:
            return suppressed(conn, self.journal, digest)


@dataclass(frozen=True, slots=True)
class _Counts:
    candidates: int
    cases: int
    conversations: int
    digests: list[str]
    sessions: list[str]
    #: Conversations a re-applied erasure left because they list someone on hold.
    spared: list[str] = field(default_factory=list)

    @property
    def row(self) -> tuple[int, int, int]:
        """The counts the erasure row stores, in its column order."""
        return (self.candidates, self.cases, self.conversations)

    @property
    def targets(self) -> int:
        """The managed files this erasure owes removing, at most: pending until seen gone."""
        return self.candidates + 2 * len(self.sessions) + len(self.digests)


def _shallow(plan: ErasurePlan) -> dict:
    return {name: getattr(plan, name) for name in plan.__dataclass_fields__}


def _units_of(conn: sqlite3.Connection, candidate_id: str) -> list[str]:
    return [
        row["name"]
        for row in conn.execute(
            "SELECT units.name FROM candidate_units JOIN units ON units.id = candidate_units.unit_id "
            "WHERE candidate_units.candidate_id = ? ORDER BY units.name",
            (candidate_id,),
        )
    ]


def _pdfs_of(conn: sqlite3.Connection, candidate_ids: list[str]) -> list[str]:
    """The digests automatic ingest must not read again: each record's CV (its id) and every
    document attached to it, any of which may still sit in a watched folder."""
    found: dict[str, None] = dict.fromkeys(candidate_ids)
    if candidate_ids:
        marks, values = _marks(candidate_ids)
        found.update(
            dict.fromkeys(
                str(row["digest"])
                for row in conn.execute(
                    f"SELECT DISTINCT digest FROM documents WHERE candidate_id IN ({marks})", values
                )
            )
        )
    return list(found)


def _rows(conn: sqlite3.Connection, sql: str, values: list[str]) -> str:
    """The rows a query returns, as one digest: which rows, and what is in them."""
    listed = sorted(json.dumps(list(row), default=str) for row in conn.execute(sql, values))
    return hashlib.sha256("\n".join(listed).encode()).hexdigest()


def _fingerprint(conn: sqlite3.Connection, plan: ErasurePlan, chosen: set[str]) -> str:
    """What the admin read, and what the erasure would touch, by identity: a document swapped for
    another, a new evaluation, a conversation started since -- any change is a different plan."""
    touched: dict[str, str] = {}
    if chosen:
        marks, values = _marks(chosen)
        touched["candidates"] = _rows(conn, f"SELECT * FROM candidates WHERE id IN ({marks})", values)
        for table in ("documents", "candidate_units", "tags", "research", "interviews", "scholar", "focus"):
            touched[table] = _rows(conn, f"SELECT * FROM {table} WHERE candidate_id IN ({marks})", values)
    if cases := plan.chosen_cases:
        marks, values = _marks(cases)
        # Whole rows: an answer edited in place is as much a change to what is minimised as a new one.
        for table in (
            "cases",
            "case_stages",
            "assignments",
            "case_declarations",
            "evaluations",
            "stage_decisions",
            "stage_comments",
            "stage_evidence_documents",
        ):
            column = "id" if table == "cases" else "case_id"
            touched[table] = _rows(conn, f"SELECT * FROM {table} WHERE {column} IN ({marks})", values)
    payload = {
        "records": [asdict(one) for one in plan.records],
        "cases": [asdict(one) for one in plan.cases],
        "conversations": plan.conversation_ids,
        "holds": sorted(hold.id for hold in plan.holds),
        "incidental": [asdict(one) for one in plan.incidental],
        "outside": plan.outside_files,
        "touched": touched,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]
