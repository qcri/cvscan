"""Retention: periods after which personal data goes by itself (docs/retention.md).

Policy, preview and the sweep. The sweep shares erasure's machinery (`disposition`, the hold check,
the file collector) and none of its policy: it removes only what a period has ended for, never
anything held, and nothing at all until an admin has set a period.

Each subject -- a unit record, a case, a candidate's research, a conversation -- is planned from a
read, then re-checked and acted on in its own write transaction, so a run that meets a new hold, a
reopened case or fresh activity part way through simply leaves that subject. Bulk housekeeping
(events, expired sessions and invites, old suppression entries) is one statement per table: its
eligibility is the row's own date and nothing else.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from ..accounts import Actor
from .disposition import held_conversations, minimise_cases, remove_corpus
from .erasure import ErasureMixin
from .errors import StoreError
from .generation import bump as _bump
from .hold_check import OnHold, _held
from .units import _event as _unit_event

logger = logging.getLogger(__name__)

#: The settings, in the order the page shows them.
SETTINGS: tuple[str, ...] = ("records", "case_content", "case_history", "research", "chats", "events", "backups")

#: A period: not set (None: nothing goes), kept for good, or a number of days.
Period = int | Literal["keep"] | None

#: The longest period accepted: a hundred years is "keep" by another name, and says so.
MOST_DAYS = 36_500

#: Housekeeping with no setting: expired sign-in sessions and unused invites, a month after they
#: lapsed; accepted invites, a year after use.
LAPSED = timedelta(days=30)
USED_INVITE = timedelta(days=365)

#: What each kind of thing the sweep counts is called, for the command line and the API.
KIND_LABELS: dict[str, str] = {
    "record": "Unit records",
    "install_record": "Candidates in no unit, removed with their CV, research and conversations",
    "corpus": "Candidates removed with their last record (CV, research, conversations)",
    "records": "Unit records expired",
    "case_content": "Closed cases minimised",
    "case_history": "Minimised cases deleted",
    "research": "Research and virtual interviews",
    "chat": "Conversations",
    "chats": "Conversations",
    "events": "Events, released holds and skipped files",
    "sessions": "Expired sign-in sessions and unfinished single sign-on attempts",
    "invites": "Lapsed or long-used invites",
    "suppressed": "Kept-out entries that ran out",
    "journal": "Erasure journal entries older than your backups",
}

#: What each setting means, for the command line and the API.
SETTING_HELP: dict[str, str] = {
    "records": "A candidate's record in a unit (or in no unit), from its latest activity",
    "case_content": "A closed case's content (it is minimised), from its closing",
    "case_history": "A minimised case itself, from its closing",
    "research": "Research dossiers and virtual interviews, from when they were made",
    "chats": "Conversations, from their last message",
    "events": "Unit and account events, released holds, skipped files, from when written",
    "backups": "How long you keep backups: erasure journal entries are kept that long",
}

#: Why a subject that is due stays. Shown, counted, never acted on.
HELD = "on legal hold"
OPEN_CASE = "an open case about the candidate"
HELD_CONVERSATION = "a conversation listing them also lists someone on legal hold"
UNREADABLE = "its date cannot be read"

#: How long the API waits after an attempt that did not finish before trying again.
CATCH_UP_RETRY = timedelta(hours=1)
#: How often the API's catch-up runs the sweep.
CATCH_UP_EVERY = timedelta(hours=23)

_POLICY = "retention.policy"
_REVISION = "retention.revision"
_ATTEMPT = "retention.last_attempt"
_SUCCESS = "retention.last_success"
#: Set, to a fresh token, in the transaction of any removal: rows deleted stay readable in the
#: database file until a checkpoint, and some leave managed files or conversation directories;
#: cleared once the file collector and storage settling have both finished, and only if the token is
#: still the one read before they started -- a removal committed meanwhile keeps it owed. A run that
#: stops before then, or a crash, leaves it set, and the next run does the cleanup even if it removes
#: nothing itself.
_CLEANUP_OWED = "retention.cleanup_owed"

Kind = Literal["record", "install_record", "case_content", "case_history", "research", "chat"]


class RetentionRefused(StoreError):
    """A policy that cannot be saved, or a run from a preview the policy has changed under."""


class PolicyChanged(RetentionRefused):
    """The policy is no longer the revision the caller read: look at it again (HTTP 409)."""


class CleanupFailed(StoreError):
    """Rows went, but files they referred to could not be deleted: the run did not finish."""


@dataclass(frozen=True, slots=True)
class Policy:
    periods: dict[str, Period]
    revision: int

    def days(self, setting: str) -> int | None:
        """The period in days, or None when nothing goes under it (not set, or kept)."""
        value = self.periods.get(setting)
        return value if isinstance(value, int) else None

    @property
    def set_up(self) -> bool:
        return any(value is not None for value in self.periods.values())


@dataclass(frozen=True, slots=True)
class Subject:
    """One thing a period may have ended for, as the preview sees it."""

    kind: Kind
    key: tuple[str, ...]
    unit_id: str | None
    #: Why it stays although it is due; None when the sweep will take it.
    protected: str | None = None
    #: How many items it stands for: research and interviews are counted by the row.
    count: int = 1
    #: A unit record that is the candidate's last: expiring it removes the candidate's CV too.
    takes_corpus: bool = False


@dataclass(slots=True)
class Group:
    """The preview's line for one kind of subject in one unit: due, and what stays and why."""

    kind: str
    unit_id: str | None
    due: int = 0
    protected: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Preview:
    policy: Policy
    at: str
    groups: list[Group]


@dataclass(frozen=True, slots=True)
class RunRecord:
    id: str
    started_at: str
    finished_at: str | None
    trigger: str
    actor_id: str | None
    revision: int
    counts: dict[str, int]
    error: str | None


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: object) -> datetime | None:
    """A stored ISO time, or None if it cannot be read (reported, never removed on a guess)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _validate(periods: dict[str, object]) -> dict[str, Period]:
    unknown = sorted(set(periods) - set(SETTINGS))
    if unknown:
        raise RetentionRefused(f"No such retention setting: {', '.join(unknown)}.")
    clean: dict[str, Period] = {}
    for name in SETTINGS:
        value = periods.get(name)
        whole_days = isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MOST_DAYS
        if value is None or value == "keep" or whole_days:
            clean[name] = value  # type: ignore[assignment]
        else:
            raise RetentionRefused(f"{name}: a number of days from 1 to {MOST_DAYS}, 'keep', or not set.")
    content, history = clean["case_content"], clean["case_history"]
    if isinstance(history, int) and not (isinstance(content, int) and content <= history):
        # A case's history outlasting its content is the point of minimising first; the other way
        # round would delete a case whose content the policy says to keep.
        raise RetentionRefused(
            "Case content cannot be kept longer than case history: set case content to at most "
            f"{history} days, or keep case history."
        )
    return clean


class RetentionMixin(ErasureMixin):
    # Policy

    def retention_policy(self) -> Policy:
        with self.connect() as conn:
            return _policy(conn)

    def set_retention_policy(
        self, periods: dict[str, object], *, actor: Actor, revision: int | None = None, merge: bool = False
    ) -> Policy:
        """Save the policy: every setting, one left out not set; or with `merge`, only the settings
        named, over what is stored when the write starts. With `revision`, refused (PolicyChanged)
        if another admin saved since it was read, so one save never undoes another unseen."""
        if not merge:
            _validate(periods)  # refused before the write lock, with why
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = _policy(conn)
            if revision is not None and revision != current.revision:
                raise PolicyChanged("Another admin changed the retention periods: look at them again.")
            clean = _validate({**current.periods, **periods} if merge else periods)
            if current.periods == clean:
                return current
            revision = current.revision + 1
            _put(conn, _POLICY, json.dumps(clean, sort_keys=True))
            _put(conn, _REVISION, str(revision))
            conn.execute(
                "INSERT INTO account_events (at, actor_kind, actor_id, action, target_id, detail) "
                "VALUES (?, ?, ?, 'retention.set', NULL, ?)",
                (_now().isoformat(), actor.kind, actor.id, json.dumps(clean, sort_keys=True)),
            )
            return Policy(clean, revision)

    # Preview

    def retention_preview(self, periods: dict[str, object] | None = None) -> Preview:
        """What a run now would remove, grouped by kind and unit, with what stays and why. Counts
        only: no names, so nothing here is narrower or wider than an admin may see. With
        `periods`, what those would remove if saved (refused if invalid); nothing is saved."""
        proposed = _validate(periods) if periods is not None else None
        now = _now()
        with self.connect() as conn:
            # One read transaction: the policy, its revision and every count from one snapshot, so
            # a run confirming this revision runs the policy these figures were worked out under.
            conn.execute("BEGIN")
            policy = _policy(conn)
            if proposed is not None:
                policy = Policy(proposed, policy.revision)
            groups: dict[tuple[str, str | None], Group] = {}
            for subject in _subjects(conn, policy, now, preview=True):
                group = groups.setdefault((subject.kind, subject.unit_id), Group(subject.kind, subject.unit_id))
                if subject.protected is None:
                    group.due += subject.count
                else:
                    group.protected[subject.protected] = group.protected.get(subject.protected, 0) + subject.count
                if subject.takes_corpus and subject.protected is None:
                    groups.setdefault(("corpus", None), Group("corpus", None)).due += 1
            for kind, count in _bulk_counts(conn, policy, now).items():
                if count:
                    groups[(kind, None)] = Group(kind, None, due=count)
            if (days := policy.days("backups")) is not None:
                cut = (now - timedelta(days=days)).isoformat()
                due = sum(1 for one in self.journal.intents() if one.done and one.at < cut)
                if due:
                    groups[("journal", None)] = Group("journal", None, due=due)
        ordered = sorted(groups.values(), key=lambda one: (one.kind, one.unit_id or ""))
        return Preview(policy=policy, at=now.isoformat(), groups=ordered)

    # Running

    def run_retention(
        self, *, actor: Actor, trigger: str, revision: int | None = None, dry_run: bool = False
    ) -> RunRecord | Preview:
        """Run the sweep, or with `dry_run` only say what it would do. `revision` (from a preview)
        refuses a run if the policy has changed since the admin read it."""
        if dry_run:
            return self.retention_preview()
        run_id = uuid.uuid4().hex
        started = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            policy = _policy(conn)
            if revision is not None and revision != policy.revision:
                raise RetentionRefused("The retention policy changed since this preview: look at it again.")
            conn.execute(
                "INSERT INTO retention_runs (id, started_at, trigger, actor_id, revision) VALUES (?, ?, ?, ?, ?)",
                (run_id, started.isoformat(), trigger, actor.id, policy.revision),
            )
        # Filled in as each removal commits (and written with it), so a run that stops part way
        # reports what it removed, and only that.
        counts: dict[str, int] = {}
        error: str | None = None
        try:
            self._sweep(run_id, policy, actor, started, counts, heartbeat=trigger == "daily")
        except PolicyChanged:
            error = "the periods changed during the run"
        except CleanupFailed as exc:
            error = str(exc)
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            with self.connect() as conn:
                # The counts are not written here: each removal wrote them in its own transaction,
                # so what a run reports is what committed, never what a rollback undid.
                conn.execute(
                    "UPDATE retention_runs SET finished_at = ?, error = ? WHERE id = ?",
                    (_now().isoformat(), error, run_id),
                )
        return self.retention_run(run_id)  # type: ignore[return-value]

    def retention_catch_up(self, *, actor: Actor) -> RunRecord | None:
        """The API's daily run: claimed in a write transaction, so of several processes one runs;
        an attempt that never finished is retried after `CATCH_UP_RETRY`. None if not due. Due or
        not, cleanup a removal still owes (files, settling the database) is tried again."""
        now = _now()
        due = False
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            attempt = _parse(_get(conn, _ATTEMPT))
            success = _parse(_get(conn, _SUCCESS))
            unfinished = attempt is not None and (success is None or attempt > success)
            policy = _policy(conn)
            if not policy.set_up:
                # Lapsed sign-ins and invites go whatever the settings; no run is recorded for it.
                if any(_bulk_remove(conn, policy, now).values()):
                    _put(conn, _CLEANUP_OWED, uuid.uuid4().hex)
            elif (success is not None and now - success < CATCH_UP_EVERY) or (
                unfinished and attempt is not None and now - attempt < CATCH_UP_RETRY
            ):
                pass
            else:
                _put(conn, _ATTEMPT, now.isoformat())
                due = True
        if not due:
            if problem := self._settle_owed():
                logger.warning("retention cleanup is still owed: %s", problem)
            return None
        record = self.run_retention(actor=actor, trigger="daily")
        assert not isinstance(record, Preview)  # only a dry run returns a preview
        if record is not None and record.error is None:
            # A run stopped part way is an unfinished attempt: retried, not counted done.
            with self.connect() as conn:
                _put(conn, _SUCCESS, _now().isoformat())
        return record

    def retention_unfinished(self) -> bool:
        """Whether the last daily attempt did not finish, or a removal's cleanup is still owed:
        either is tried again within the hour, so the API's housekeeping looks again sooner than
        tomorrow."""
        with self.connect() as conn:
            attempt = _parse(_get(conn, _ATTEMPT))
            success = _parse(_get(conn, _SUCCESS))
            owed = _get(conn, _CLEANUP_OWED) is not None
        return owed or (attempt is not None and (success is None or attempt > success))

    def retention_runs(self, limit: int = 50) -> list[RunRecord]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM retention_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
        return [_run(row) for row in rows]

    def retention_run(self, run_id: str) -> RunRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM retention_runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row is not None else None

    def _sweep(
        self, run_id: str, policy: Policy, actor: Actor, now: datetime, counts: dict[str, int], *, heartbeat: bool
    ) -> None:
        def add(done: dict[str, int], conn: sqlite3.Connection, *, owes_cleanup: bool = True) -> dict[str, int]:
            """Write the run's counts with `done` added, in the removal's transaction. Returns them
            for `adopt` once that transaction has committed: a rollback never reaches the tally."""
            merged = dict(counts)
            for name, count in done.items():
                if count:
                    merged[name] = merged.get(name, 0) + count
            conn.execute(
                "UPDATE retention_runs SET counts = ? WHERE id = ?", (json.dumps(merged, sort_keys=True), run_id)
            )
            if owes_cleanup and any(done.values()):
                _put(conn, _CLEANUP_OWED, uuid.uuid4().hex)
            if heartbeat:
                # A daily run that is still going is not one that died: another process waits.
                _put(conn, _ATTEMPT, _now().isoformat())
            return merged

        def adopt(merged: dict[str, int]) -> None:
            counts.clear()
            counts.update(merged)

        def current(conn: sqlite3.Connection) -> None:
            if _policy(conn).revision != policy.revision:
                conn.rollback()
                raise PolicyChanged("The retention periods changed during the run.")

        with self.connect() as conn:
            planned = [one for one in _subjects(conn, policy, now) if one.protected is None]
        for subject in planned:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current(conn)
                # Re-checked in the transaction that acts: anything that changed since the plan --
                # a hold, a reopened case, new activity -- leaves the subject where it is.
                fresh = _recheck(conn, policy, now, subject)
                if fresh is None or fresh.protected is not None:
                    conn.rollback()
                    continue
                try:
                    done, sessions = self._act(conn, policy, now, actor, fresh)
                except OnHold:
                    conn.rollback()
                    continue
                merged = add(done, conn)
            adopt(merged)
            # After the commit: directories are not something a rollback can undo. One missed by a
            # crash here is an orphan the file collector finds.
            for session in sessions:
                self.forget_chat_files(session)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current(conn)
            merged = add(_bulk_remove(conn, policy, now), conn)
        adopt(merged)
        days = policy.days("backups")
        if days is not None:
            # The journal's lock, then the database's (the order erasure takes them in): a policy
            # saved while this runs waits, so entries are never pruned under periods just replaced.
            with self.journal.lock():
                with self.connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    current(conn)
                    pruned = self.journal.prune(now - timedelta(days=days))
                    try:
                        # The journal is a file, not rows: nothing for the database to settle.
                        merged = add({"journal": pruned}, conn, owes_cleanup=False)
                        conn.commit()
                        adopt(merged)
                        pruned = 0
                    except sqlite3.Error:
                        conn.rollback()
                if pruned:
                    # Pruned, but the count did not commit with it: recorded on its own, since the
                    # entries are gone and no later run can count them. Only a crash between the
                    # two leaves a run short of its journal count; the entries hold MACs, no data.
                    with self.connect() as conn:
                        merged = add({"journal": pruned}, conn, owes_cleanup=False)
                    adopt(merged)
        if problem := self._settle_owed():
            raise CleanupFailed(problem)

    def _settle_owed(self) -> str | None:
        """Do the cleanup removals owe, if any: collect unreferenced files, settle the database.
        Why it is not finished, or None when nothing is owed any more (or only files too young to
        collect yet are left, which a later pass takes)."""
        with self.connect() as conn:
            token = _get(conn, _CLEANUP_OWED)
        if token is None:
            return None
        collected = self.collect_files()
        settled = self._settle_storage()
        if collected.failed:
            # Personal data still on disk: not finished, whatever the counts say.
            return (
                f"{collected.failed} file{'s' if collected.failed != 1 else ''} could not be deleted; "
                "the next run tries again"
            )
        if not settled:
            # Deleted rows can still be read from the database file or the index's old segments
            # until settling finishes (a reader held it back): not finished either.
            return "the database was in use and could not be settled; the next run tries again"
        if not collected.deferred:
            with self.connect() as conn:
                conn.execute("DELETE FROM meta WHERE key = ? AND value = ?", (_CLEANUP_OWED, token))
        return None

    def _act(
        self, conn: sqlite3.Connection, policy: Policy, now: datetime, actor: Actor, subject: Subject
    ) -> tuple[dict[str, int], list[str]]:
        at = now.isoformat()
        done: dict[str, int] = {}
        sessions: list[str] = []
        if subject.kind == "record":
            candidate_id, unit_id = subject.key
            conn.execute(
                "UPDATE candidate_units SET expired_at = ?, archived_at = COALESCE(archived_at, ?), "
                "archived_by = COALESCE(archived_by, 'retention') WHERE candidate_id = ? AND unit_id = ?",
                (at, at, candidate_id, unit_id),
            )
            conn.execute("DELETE FROM tags WHERE candidate_id = ? AND unit_id = ?", (candidate_id, unit_id))
            conn.execute("DELETE FROM documents WHERE candidate_id = ? AND unit_id = ?", (candidate_id, unit_id))
            _unit_event(conn, actor, "record.expired", unit_id=unit_id, candidate_id=candidate_id)
            done["records"] = 1
            if subject.takes_corpus:
                # The re-check, in this transaction, made sure it is the last record and that no
                # case about the candidate is open anywhere and no conversation of theirs is held.
                sessions = self._remove_corpus(conn, policy, now, candidate_id)
                done["corpus"] = 1
            _bump(conn)
        elif subject.kind == "install_record":
            (candidate_id,) = subject.key
            sessions = self._remove_corpus(conn, policy, now, candidate_id)
            done["corpus"] = 1
            _bump(conn)
        elif subject.kind == "case_content":
            (case_id,) = subject.key
            done["case_content"] = minimise_cases(conn, [case_id], "retention", at)
            _bump(conn)
        elif subject.kind == "case_history":
            (case_id,) = subject.key
            minimise_cases(conn, [case_id], "retention", at)
            _delete_case(conn, case_id)
            done["case_history"] = 1
            _bump(conn)
        elif subject.kind == "research":
            (candidate_id,) = subject.key
            days = policy.days("research")
            assert days is not None  # the re-check returns no research subject otherwise
            removed = 0
            for table, version in _research_rows(conn, now - timedelta(days=days), candidate_id):
                removed += conn.execute(
                    f"DELETE FROM {table} WHERE candidate_id = ? AND version = ?", (candidate_id, version)
                ).rowcount
            done["research"] = removed
        elif subject.kind == "chat":
            (session,) = subject.key
            if conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session,)).rowcount:
                sessions = [session]
                done["chats"] = 1
        return done, sessions

    def _remove_corpus(self, conn: sqlite3.Connection, policy: Policy, now: datetime, candidate_id: str) -> list[str]:
        """The candidate's corpus data, now no record is left; and a suppression entry for one
        `records` period, so a watched folder does not bring the application back with a new clock."""
        removed = remove_corpus(conn, candidate_id)
        if (days := policy.days("records")) is not None:
            until = (now + timedelta(days=days)).isoformat()
            conn.execute(
                "INSERT INTO suppressed (mac, reason, at, until) VALUES (?, 'removed under retention', ?, ?) "
                "ON CONFLICT (mac) DO UPDATE SET until = excluded.until WHERE suppressed.until IS NOT NULL",
                (self.journal.mac(candidate_id), now.isoformat(), until),
            )
        return removed.sessions


# Planning


def _subjects(conn: sqlite3.Connection, policy: Policy, now: datetime, *, preview: bool = False) -> Iterator[Subject]:
    """Everything a period has ended for. For the preview, research and conversations that go with
    a candidate's CV are left out (counted there, not again, and not said to stay); the sweep keeps
    them, so if that CV stays after all -- new activity, a record brought back -- each is still
    re-checked and removed on its own period."""
    gone: set[str] = set()
    if (days := policy.days("records")) is not None:
        for subject in _records(conn, now - timedelta(days=days)):
            if preview and subject.protected is None and (subject.kind == "install_record" or subject.takes_corpus):
                gone.add(subject.key[0])
            yield subject
    if (days := policy.days("case_history")) is not None:
        yield from _cases(conn, "case_history", now - timedelta(days=days))
    if (days := policy.days("case_content")) is not None:
        history = policy.days("case_history")
        history_cut = (now - timedelta(days=history)) if history is not None else None
        for subject in _cases(conn, "case_content", now - timedelta(days=days)):
            # A case due for deletion is counted there, not twice.
            if history_cut is None or not _closed_before(conn, subject.key[0], history_cut):
                yield subject
    if (days := policy.days("research")) is not None:
        yield from (one for one in _research(conn, now - timedelta(days=days)) if one.key[0] not in gone)
    if (days := policy.days("chats")) is not None:
        for subject in _chats(conn, now - timedelta(days=days)):
            listed = conn.execute(
                "SELECT listed.value FROM chat_sessions, json_each(chat_sessions.candidate_ids) AS listed "
                "WHERE chat_sessions.id = ?",
                subject.key,
            ).fetchall()
            if not gone.intersection(str(row[0]) for row in listed):
                yield subject


def _recheck(conn: sqlite3.Connection, policy: Policy, now: datetime, subject: Subject) -> Subject | None:
    """The subject as it stands now, in the acting transaction: None if it is no longer due."""
    if subject.kind == "record":
        days = policy.days("records")
        if days is None:
            return None
        return _record(conn, *subject.key, cut=now - timedelta(days=days))
    if subject.kind == "install_record":
        days = policy.days("records")
        if days is None:
            return None
        return _install_record(conn, subject.key[0], now - timedelta(days=days))
    if subject.kind in ("case_content", "case_history"):
        days = policy.days(subject.kind)
        if days is None:
            return None
        return _case(conn, subject.kind, subject.key[0], now - timedelta(days=days))
    if subject.kind == "research":
        days = policy.days("research")
        if days is None:
            return None
        return next(iter(_research(conn, now - timedelta(days=days), only=subject.key[0])), None)
    if subject.kind == "chat":
        days = policy.days("chats")
        if days is None:
            return None
        return next(iter(_chats(conn, now - timedelta(days=days), only=subject.key[0])), None)
    return None


def _records(conn: sqlite3.Connection, cut: datetime) -> Iterator[Subject]:
    """Every record due, in the order the sweep takes them. Which record is a candidate's last is
    worked out as the sweep will meet it: one taken earlier in the same run is no longer there."""
    rows = conn.execute(
        "SELECT candidate_id, unit_id FROM candidate_units WHERE expired_at IS NULL ORDER BY candidate_id, unit_id"
    ).fetchall()
    by_candidate: dict[str, list[str]] = {}
    for row in rows:
        by_candidate.setdefault(row["candidate_id"], []).append(row["unit_id"])
    for candidate_id, units in by_candidate.items():
        remaining = len(units)
        for unit_id in units:
            subject = _record(conn, candidate_id, unit_id, cut=cut, last=remaining == 1)
            if subject is None:
                continue
            if subject.protected is None:
                remaining -= 1
            yield subject
    for row in conn.execute(
        "SELECT id FROM candidates WHERE id NOT IN (SELECT candidate_id FROM candidate_units) ORDER BY id"
    ).fetchall():
        if (subject := _install_record(conn, row["id"], cut)) is not None:
            yield subject


def _record(
    conn: sqlite3.Connection, candidate_id: str, unit_id: str, *, cut: datetime, last: bool | None = None
) -> Subject | None:
    """A unit record, if its period has ended. `last`: whether no other live record of the
    candidate's will be left when it goes; read from the database when not given."""
    row = conn.execute(
        "SELECT active_at, added_at FROM candidate_units WHERE candidate_id = ? AND unit_id = ? AND expired_at IS NULL",
        (candidate_id, unit_id),
    ).fetchone()
    if row is None:
        return None
    # A row from before retention without a date counts from its arrival; a date that is there
    # but cannot be read is reported, never replaced by an older one.
    active = _parse(row["active_at"] if row["active_at"] is not None else row["added_at"])
    key = (candidate_id, unit_id)
    if active is None:
        return Subject("record", key, unit_id, UNREADABLE)
    if active >= cut:
        return None
    if _held(conn, [candidate_id]):
        return Subject("record", key, unit_id, HELD)
    if _open_case(conn, candidate_id, unit_id):
        return Subject("record", key, unit_id, OPEN_CASE)
    if last is None:
        last = (
            conn.execute(
                "SELECT 1 FROM candidate_units WHERE candidate_id = ? AND unit_id != ? AND expired_at IS NULL",
                (candidate_id, unit_id),
            ).fetchone()
            is None
        )
    if last:
        # Expiring the last record removes the candidate's CV, research and conversations: it waits
        # for a case about them anywhere, and for a held conversation that lists them.
        if _open_case(conn, candidate_id, None, anywhere=True):
            return Subject("record", key, unit_id, OPEN_CASE)
        if _held_conversation(conn, candidate_id):
            return Subject("record", key, unit_id, HELD_CONVERSATION)
    return Subject("record", key, unit_id, takes_corpus=last)


def _install_record(conn: sqlite3.Connection, candidate_id: str, cut: datetime) -> Subject | None:
    """A candidate never filed in a unit: their record is install-wide, active as of the later of
    arriving and their latest activity (a document added, a case about them closing), which is
    kept apart from those rows so deleting a case never makes the record look older."""
    row = conn.execute(
        "SELECT c.ingested_at, a.at AS active_at FROM candidates c LEFT JOIN record_activity a "
        "ON a.candidate_id = c.id WHERE c.id = ? AND c.id NOT IN (SELECT candidate_id FROM candidate_units)",
        (candidate_id,),
    ).fetchone()
    if row is None:
        return None
    key = (candidate_id,)
    arrived = _parse(row["ingested_at"])
    active = _parse(row["active_at"]) if row["active_at"] is not None else arrived
    if arrived is None or active is None:
        return Subject("install_record", key, None, UNREADABLE)
    if max(arrived, active) >= cut:
        return None
    if _held(conn, [candidate_id]):
        return Subject("install_record", key, None, HELD)
    if _open_case(conn, candidate_id, None, anywhere=True):
        return Subject("install_record", key, None, OPEN_CASE)
    if _held_conversation(conn, candidate_id):
        return Subject("install_record", key, None, HELD_CONVERSATION)
    return Subject("install_record", key, None)


def _open_case(conn: sqlite3.Connection, candidate_id: str, unit_id: str | None, *, anywhere: bool = False) -> bool:
    params: tuple[str, ...]
    if anywhere:
        sql, params = "SELECT 1 FROM cases WHERE candidate_id = ? AND state = 'open'", (candidate_id,)
    else:
        # In that unit, or in no unit (a case in no unit is about every record of theirs).
        sql = "SELECT 1 FROM cases WHERE candidate_id = ? AND state = 'open' AND COALESCE(unit_id, '') IN ('', ?)"
        params = (candidate_id, unit_id or "")
    return conn.execute(sql + " LIMIT 1", params).fetchone() is not None


def _held_conversation(conn: sqlite3.Connection, candidate_id: str) -> bool:
    listing = [
        str(row["id"])
        for row in conn.execute(
            "SELECT chat_sessions.id FROM chat_sessions, json_each(chat_sessions.candidate_ids) AS listed "
            "WHERE listed.value = ?",
            (candidate_id,),
        )
    ]
    return bool(held_conversations(conn, listing))


def _cases(conn: sqlite3.Connection, kind: Kind, cut: datetime) -> Iterator[Subject]:
    state = "AND data_state = 'identified'" if kind == "case_content" else ""
    for row in conn.execute(f"SELECT id FROM cases WHERE state = 'closed' {state} ORDER BY id").fetchall():
        if (subject := _case(conn, kind, row["id"], cut)) is not None:
            yield subject


def _case(conn: sqlite3.Connection, kind: Kind, case_id: str, cut: datetime) -> Subject | None:
    row = conn.execute(
        "SELECT candidate_id, unit_id, state, data_state, closed_at FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if row is None or row["state"] != "closed":
        return None
    if kind == "case_content" and row["data_state"] != "identified":
        return None
    closed = _parse(row["closed_at"])
    unit = row["unit_id"] or None
    if closed is None:
        return Subject(kind, (case_id,), unit, UNREADABLE)
    if closed >= cut:
        return None
    if _held(conn, [row["candidate_id"]] if row["candidate_id"] else [], [case_id]):
        return Subject(kind, (case_id,), unit, HELD)
    return Subject(kind, (case_id,), unit)


def _closed_before(conn: sqlite3.Connection, case_id: str, cut: datetime) -> bool:
    row = conn.execute("SELECT closed_at FROM cases WHERE id = ?", (case_id,)).fetchone()
    closed = _parse(row["closed_at"]) if row is not None else None
    return closed is not None and closed < cut


def _research(conn: sqlite3.Connection, cut: datetime, *, only: str | None = None) -> Iterator[Subject]:
    """Per candidate, their research and interviews made before the cut (counted by the row), then
    those whose date cannot be read: reported, never removed, whatever else of theirs is due."""
    sql = (
        "SELECT 'research' AS kind, candidate_id, computed_at FROM research "
        "UNION ALL SELECT 'interviews', candidate_id, computed_at FROM interviews"
    )
    params: tuple[str, ...] = ()
    if only is not None:
        sql = f"SELECT * FROM ({sql}) WHERE candidate_id = ?"
        params = (only,)
    due: dict[str, int] = {}
    unreadable: dict[str, int] = {}
    for row in conn.execute(sql, params).fetchall():
        made = _parse(row["computed_at"])
        if made is None:
            unreadable[row["candidate_id"]] = unreadable.get(row["candidate_id"], 0) + 1
        elif made < cut:
            due[row["candidate_id"]] = due.get(row["candidate_id"], 0) + 1
    for candidate_id in sorted(set(due) | set(unreadable)):
        key = (candidate_id,)
        if count := due.get(candidate_id):
            if _held(conn, [candidate_id]):
                yield Subject("research", key, None, HELD, count=count)
            elif _open_case(conn, candidate_id, None, anywhere=True):
                yield Subject("research", key, None, OPEN_CASE, count=count)
            else:
                yield Subject("research", key, None, count=count)
        if count := unreadable.get(candidate_id):
            yield Subject("research", key, None, UNREADABLE, count=count)


def _research_rows(conn: sqlite3.Connection, cut: datetime, candidate_id: str) -> list[tuple[str, int]]:
    """(table, version) of each of the candidate's research and interviews made before the cut,
    compared as times, not as text: an offset or a malformed value never decides it."""
    found = []
    for table in ("research", "interviews"):
        for row in conn.execute(f"SELECT version, computed_at FROM {table} WHERE candidate_id = ?", (candidate_id,)):
            made = _parse(row["computed_at"])
            if made is not None and made < cut:
                found.append((table, int(row["version"])))
    return found


def _chats(conn: sqlite3.Connection, cut: datetime, *, only: str | None = None) -> Iterator[Subject]:
    sql = "SELECT id, updated_at FROM chat_sessions" + (" WHERE id = ?" if only else "") + " ORDER BY id"
    for row in conn.execute(sql, (only,) if only else ()).fetchall():
        last = _parse(row["updated_at"])
        if last is None:
            yield Subject("chat", (row["id"],), None, UNREADABLE)
        elif last < cut:
            protected = HELD_CONVERSATION if held_conversations(conn, [row["id"]]) else None
            yield Subject("chat", (row["id"],), None, protected)


def _delete_case(conn: sqlite3.Connection, case_id: str) -> None:
    """A minimised case and everything under it, children first (the deletion graph)."""
    conn.execute("DELETE FROM stage_comments WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_decisions WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM evaluations WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_declarations WHERE case_id = ?", (case_id,))
    # Replacements first: an assignment may name the one it replaced.
    while conn.execute(
        "DELETE FROM assignments WHERE case_id = ? AND id NOT IN "
        "(SELECT replaces FROM assignments WHERE case_id = ? AND replaces IS NOT NULL)",
        (case_id, case_id),
    ).rowcount:
        pass
    conn.execute("DELETE FROM stage_evidence_documents WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM stage_evidence WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM exposures WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_stages WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM case_events WHERE case_id = ?", (case_id,))
    conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))


# Bulk housekeeping


#: Candidates covered by an active hold, directly or through a case about them.
_HELD_CANDIDATES = (
    "SELECT subject_id FROM holds WHERE released_at IS NULL AND kind = 'candidate' "
    "UNION SELECT candidate_id FROM cases WHERE candidate_id IS NOT NULL AND id IN "
    "(SELECT subject_id FROM holds WHERE released_at IS NULL AND kind = 'case')"
)


#: Released holds about a candidate or case an active hold covers now: part of what that hold keeps.
_STILL_HELD_SUBJECT = (
    f"((kind = 'candidate' AND subject_id IN ({_HELD_CANDIDATES})) OR (kind = 'case' AND ("
    "subject_id IN (SELECT subject_id FROM holds WHERE released_at IS NULL AND kind = 'case') "
    f"OR subject_id IN (SELECT id FROM cases WHERE candidate_id IN ({_HELD_CANDIDATES})))))"
)


def _seconds(value: object) -> float | None:
    """A stored time as seconds since the epoch, read by the same strict parser as everything
    else retention dates; None (never removed) for anything it cannot read. SQLite's own
    `julianday` reads '0' as a date in 4713 BC, which would make a damaged row the oldest one."""
    parsed = _parse(value)
    return parsed.timestamp() if parsed is not None else None


def _before(column: str) -> str:
    """`column` is a time before the parameter (seconds since the epoch), compared as times."""
    return f"retention_seconds({column}) < ?"


def _bulk_statements(policy: Policy, now: datetime) -> list[tuple[str, str, tuple[float, ...]]]:
    """(count name, the WHERE clause on its table, parameters) for every bulk removal due. The
    connection running them needs `retention_seconds` (`_bulk_counts`, `_bulk_remove`)."""
    lapsed = (now - LAPSED).timestamp()
    statements: list[tuple[str, str, tuple[float, ...]]] = [
        ("sessions", f"sessions WHERE {_before('expires_at')}", (lapsed,)),
        # Single sign-on attempts nobody came back from: ten minutes to live, and each new attempt
        # clears the lapsed ones, so this only catches the last few before a quiet spell.
        ("sessions", f"sso_flows WHERE {_before('expires_at')}", (now.timestamp(),)),
        ("invites", f"invites WHERE used_at IS NULL AND {_before('expires_at')}", (lapsed,)),
        ("invites", f"invites WHERE used_at IS NOT NULL AND {_before('used_at')}", ((now - USED_INVITE).timestamp(),)),
        ("suppressed", f"suppressed WHERE until IS NOT NULL AND {_before('until')}", (now.timestamp(),)),
    ]
    if (days := policy.days("events")) is not None:
        cut = (now - timedelta(days=days)).timestamp()
        statements += [
            # What a hold covers includes its history: events about a held candidate stay.
            (
                "events",
                f"unit_events WHERE {_before('at')} AND COALESCE(candidate_id, '') NOT IN ({_HELD_CANDIDATES})",
                (cut,),
            ),
            (
                "events",
                f"account_events WHERE {_before('at')} AND COALESCE(target_id, '') NOT IN ({_HELD_CANDIDATES})",
                (cut,),
            ),
            (
                "events",
                f"holds WHERE released_at IS NOT NULL AND {_before('released_at')} AND NOT {_STILL_HELD_SUBJECT}",
                (cut,),
            ),
            ("events", f"skipped WHERE {_before('seen_at')}", (cut,)),
        ]
    return statements


def _bulk_counts(conn: sqlite3.Connection, policy: Policy, now: datetime) -> dict[str, int]:
    conn.create_function("retention_seconds", 1, _seconds, deterministic=True)
    counts: dict[str, int] = {}
    for name, where, params in _bulk_statements(policy, now):
        counts[name] = counts.get(name, 0) + int(conn.execute(f"SELECT COUNT(*) FROM {where}", params).fetchone()[0])
    return counts


def _bulk_remove(conn: sqlite3.Connection, policy: Policy, now: datetime) -> dict[str, int]:
    conn.create_function("retention_seconds", 1, _seconds, deterministic=True)
    counts: dict[str, int] = {}
    for name, where, params in _bulk_statements(policy, now):
        if where.startswith("holds "):
            # A released hold's copies went with its release; any left go with it.
            conn.execute(f"DELETE FROM hold_evidence_documents WHERE hold_id IN (SELECT id FROM {where})", params)
            conn.execute(f"DELETE FROM hold_evidence WHERE hold_id IN (SELECT id FROM {where})", params)
        counts[name] = counts.get(name, 0) + conn.execute(f"DELETE FROM {where}", params).rowcount
    return counts


# Meta


def _get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None else None


def _put(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _policy(conn: sqlite3.Connection) -> Policy:
    # One statement, so the periods and their revision are always read together.
    stored = {
        str(row["key"]): str(row["value"])
        for row in conn.execute("SELECT key, value FROM meta WHERE key IN (?, ?)", (_POLICY, _REVISION))
    }
    raw = stored.get(_POLICY)
    try:
        loaded = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        logger.error("the stored retention policy cannot be read; nothing will be removed until it is set again")
        loaded = {}
    try:
        periods = _validate(loaded if isinstance(loaded, dict) else {})
    except RetentionRefused:
        logger.error("the stored retention policy is not valid; nothing will be removed until it is set again")
        periods = dict.fromkeys(SETTINGS)
    revision = stored.get(_REVISION)
    return Policy(periods, int(revision) if revision and revision.isdigit() else 0)


def _run(row: sqlite3.Row) -> RunRecord:
    try:
        counts = {str(k): int(v) for k, v in json.loads(row["counts"] or "{}").items()}
    except (json.JSONDecodeError, AttributeError, TypeError, ValueError):
        counts = {}
    return RunRecord(
        id=row["id"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        trigger=row["trigger"],
        actor_id=row["actor_id"],
        revision=int(row["revision"]),
        counts=counts,
        error=row["error"],
    )
