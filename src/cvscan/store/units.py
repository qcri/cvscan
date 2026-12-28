"""Units, who belongs to them, who may use their CV database, and their records of candidates.

`cvscan.workflow.units` says what a unit scopes; this keeps it. Every change is recorded in
`unit_events` in the same transaction as the change, like the account history.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from ..accounts import AccountRole, Actor, User
from ..workflow.units import EVERYTHING, Reach, RecordHow, unit_name
from .base import StoreBase

#: `meta` key saying units are on. One-way: nothing turns them off again.
UNITS_KEY = "units"


class UnitRefused(Exception):
    """A change to units the rules do not allow, in words for the person who asked."""


@dataclass(frozen=True, slots=True)
class Unit:
    id: str
    name: str
    created_at: str
    archived_at: str | None


@dataclass(frozen=True, slots=True)
class UnitRecord:
    """A unit's record of a candidate."""

    candidate_id: str
    unit_id: str
    unit_name: str
    how: str
    position_ref: str | None
    added_at: str
    archived_at: str | None


@dataclass(frozen=True, slots=True)
class UnitEvent:
    id: int
    at: str
    actor_kind: str
    actor_id: str | None
    action: str
    unit_id: str | None
    user_id: str | None
    candidate_id: str | None
    detail: dict[str, object]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _unit(row: sqlite3.Row) -> Unit:
    return Unit(id=row["id"], name=row["name"], created_at=row["created_at"], archived_at=row["archived_at"])


_UNFILED = "SELECT id FROM candidates WHERE id NOT IN (SELECT candidate_id FROM candidate_units)"


def _checked_name(raw: str) -> str:
    try:
        return unit_name(raw)
    except ValueError as exc:
        raise UnitRefused(str(exc)) from exc


def _event(
    conn: sqlite3.Connection,
    actor: Actor,
    action: str,
    *,
    unit_id: str | None = None,
    user_id: str | None = None,
    candidate_id: str | None = None,
    **detail: object,
) -> None:
    conn.execute(
        "INSERT INTO unit_events (at, actor_kind, actor_id, action, unit_id, user_id, candidate_id, detail) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (_now(), actor.kind, actor.id, action, unit_id, user_id, candidate_id, json.dumps(detail, sort_keys=True)),
    )


class UnitsMixin(StoreBase):
    """Units, affiliations, grants and records."""

    # -- the switch -------------------------------------------------------------------------------

    def units_on(self) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (UNITS_KEY,)).fetchone()
        return bool(row and row["value"] == "on")

    def turn_units_on(self, *, actor: Actor) -> int:
        """Turn units on, for good. The staff of this moment keep the whole CV database (an explicit
        install-wide grant each); staff made or promoted later start with none. Returns how many
        staff were granted it; 0 when units were on already."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (UNITS_KEY,)).fetchone()
            if row and row["value"] == "on":
                return 0
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, 'on') ON CONFLICT(key) DO UPDATE SET value = 'on'",
                (UNITS_KEY,),
            )
            staff = [
                r["id"]
                for r in conn.execute(
                    # Active staff only: an account switched off is not someone of this moment, and
                    # switching it back on later should not bring every unit with it.
                    "SELECT id FROM users WHERE role = ? AND active = 1 AND all_units = 0",
                    (AccountRole.STAFF.value,),
                )
            ]
            conn.executemany("UPDATE users SET all_units = 1 WHERE id = ?", [(one,) for one in staff])
            _event(conn, actor, "units.on", staff_kept_everything=len(staff))
            for one in staff:
                _event(conn, actor, "grant.everything", user_id=one, why="units turned on")
        return len(staff)

    # -- units -------------------------------------------------------------------------------------

    def units(self, *, archived: bool = False) -> list[Unit]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM units" + ("" if archived else " WHERE archived_at IS NULL") + " ORDER BY name_norm"
            ).fetchall()
        return [_unit(row) for row in rows]

    def unit(self, unit_id: str) -> Unit | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
        return _unit(row) if row else None

    def create_unit(self, name: str, *, actor: Actor) -> Unit:
        if not self.units_on():
            raise UnitRefused("Turn units on first.")
        clean = _checked_name(name)
        unit_id = uuid.uuid4().hex
        try:
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO units (id, name, name_norm, created_by, created_at) VALUES (?,?,?,?,?)",
                    (unit_id, clean, clean.casefold(), actor.id, _now()),
                )
                _event(conn, actor, "unit.created", unit_id=unit_id, name=clean)
        except sqlite3.IntegrityError as exc:
            raise UnitRefused(f"There is already a unit called {clean}.") from exc
        found = self.unit(unit_id)
        assert found is not None
        return found

    def rename_unit(self, unit_id: str, name: str, *, actor: Actor) -> Unit:
        clean = _checked_name(name)
        try:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                before = conn.execute("SELECT name FROM units WHERE id = ?", (unit_id,)).fetchone()
                if before is None:
                    raise UnitRefused("No such unit.")
                conn.execute(
                    "UPDATE units SET name = ?, name_norm = ? WHERE id = ?", (clean, clean.casefold(), unit_id)
                )
                _event(conn, actor, "unit.renamed", unit_id=unit_id, before=before["name"], after=clean)
        except sqlite3.IntegrityError as exc:
            raise UnitRefused(f"There is already a unit called {clean}.") from exc
        found = self.unit(unit_id)
        assert found is not None
        return found

    def archive_unit(self, unit_id: str, *, actor: Actor) -> Unit:
        """Archive a unit: no new records, uploads, cases, templates or invites into it, and its grants
        stop giving access. Refused while it has open cases. Its records and closed cases stay."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
            if row is None:
                raise UnitRefused("No such unit.")
            if row["archived_at"] is not None:
                return _unit(row)
            open_cases = conn.execute(
                "SELECT COUNT(*) FROM cases WHERE unit_id = ? AND state = 'open'", (unit_id,)
            ).fetchone()[0]
            if open_cases:
                raise UnitRefused(
                    f"{row['name']} has {open_cases} open {'case' if open_cases == 1 else 'cases'}: close "
                    f"{'it' if open_cases == 1 else 'them'} first."
                )
            conn.execute("UPDATE units SET archived_at = ? WHERE id = ?", (_now(), unit_id))
            _event(conn, actor, "unit.archived", unit_id=unit_id)
        found = self.unit(unit_id)
        assert found is not None
        return found

    def _live_unit(self, conn: sqlite3.Connection, unit_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            raise UnitRefused("No such unit.")
        if row["archived_at"] is not None:
            raise UnitRefused(f"{row['name']} is archived.")
        return row

    # -- people: affiliation and grants ------------------------------------------------------------

    def affiliate(self, unit_id: str, user_id: str, *, actor: Actor) -> None:
        """List someone among a unit's people. Gives them no access to anything."""
        with self.connect() as conn:
            self._live_unit(conn, unit_id)
            done = conn.execute(
                "INSERT INTO unit_members (unit_id, user_id, added_by, added_at) VALUES (?,?,?,?) "
                "ON CONFLICT(unit_id, user_id) DO NOTHING",
                (unit_id, user_id, actor.id, _now()),
            ).rowcount
            if done:
                _event(conn, actor, "member.added", unit_id=unit_id, user_id=user_id)

    def unaffiliate(self, unit_id: str, user_id: str, *, actor: Actor) -> None:
        with self.connect() as conn:
            if conn.execute("DELETE FROM unit_members WHERE unit_id = ? AND user_id = ?", (unit_id, user_id)).rowcount:
                _event(conn, actor, "member.removed", unit_id=unit_id, user_id=user_id)

    def unit_people(self, unit_ids: frozenset[str] | None) -> dict[str, list[str]]:
        """Each unit's affiliated people (user ids), for the units given (None: every unit)."""
        sql = "SELECT unit_id, user_id FROM unit_members"
        params: list[str] = []
        if unit_ids is not None:
            if not unit_ids:
                return {}
            sql += f" WHERE unit_id IN ({','.join('?' * len(unit_ids))})"
            params = sorted(unit_ids)
        found: dict[str, list[str]] = {}
        with self.connect() as conn:
            for row in conn.execute(sql + " ORDER BY added_at", params):
                found.setdefault(row["unit_id"], []).append(row["user_id"])
        return found

    def granted_to(self, unit_id: str) -> list[str]:
        """The staff granted a unit's CV database (user ids)."""
        with self.connect() as conn:
            rows = conn.execute("SELECT user_id FROM unit_grants WHERE unit_id = ? ORDER BY granted_at", (unit_id,))
            return [r["user_id"] for r in rows]

    def unit_counts(self) -> dict[str, dict[str, int]]:
        """Per unit: live records, granted staff, listed people and open cases."""
        found: dict[str, dict[str, int]] = {}
        queries = {
            "records": "SELECT unit_id, COUNT(*) FROM candidate_units WHERE archived_at IS NULL GROUP BY unit_id",
            "staff": "SELECT unit_id, COUNT(*) FROM unit_grants GROUP BY unit_id",
            "members": "SELECT unit_id, COUNT(*) FROM unit_members GROUP BY unit_id",
            "open_cases": "SELECT unit_id, COUNT(*) FROM cases WHERE state = 'open' AND unit_id IS NOT NULL "
            "GROUP BY unit_id",
        }
        with self.connect() as conn:
            for key, sql in queries.items():
                for unit_id, count in conn.execute(sql):
                    found.setdefault(unit_id, {"records": 0, "staff": 0, "members": 0, "open_cases": 0})[key] = count
        return found

    def affiliations(self, user_id: str) -> list[str]:
        with self.connect() as conn:
            return [
                r["unit_id"] for r in conn.execute("SELECT unit_id FROM unit_members WHERE user_id = ?", (user_id,))
            ]

    def grant(self, unit_id: str, user_id: str, *, actor: Actor) -> None:
        """Let a staff member use a unit's CV database."""
        with self.connect() as conn:
            self._live_unit(conn, unit_id)
            user = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
            if user is None:
                raise UnitRefused("No such account.")
            if user["role"] != AccountRole.STAFF.value:
                raise UnitRefused("Only staff are granted units: admins see every unit, members only their cases.")
            done = conn.execute(
                "INSERT INTO unit_grants (unit_id, user_id, granted_by, granted_at) VALUES (?,?,?,?) "
                "ON CONFLICT(unit_id, user_id) DO NOTHING",
                (unit_id, user_id, actor.id, _now()),
            ).rowcount
            if done:
                _event(conn, actor, "grant.added", unit_id=unit_id, user_id=user_id)

    def revoke(self, unit_id: str, user_id: str, *, actor: Actor) -> None:
        with self.connect() as conn:
            if conn.execute("DELETE FROM unit_grants WHERE unit_id = ? AND user_id = ?", (unit_id, user_id)).rowcount:
                _event(conn, actor, "grant.removed", unit_id=unit_id, user_id=user_id)

    def set_everything(self, user_id: str, on: bool, *, actor: Actor) -> None:
        """Give or take a staff member's access to every unit's CV database."""
        with self.connect() as conn:
            user = conn.execute("SELECT role, all_units FROM users WHERE id = ?", (user_id,)).fetchone()
            if user is None:
                raise UnitRefused("No such account.")
            if on and user["role"] != AccountRole.STAFF.value:
                raise UnitRefused("Only staff are given every unit: admins have it already, members never.")
            if bool(user["all_units"]) == on:
                return
            conn.execute("UPDATE users SET all_units = ? WHERE id = ?", (int(on), user_id))
            _event(conn, actor, "grant.everything" if on else "grant.everything_removed", user_id=user_id)

    def grants(self, user_id: str) -> list[str]:
        """The unarchived units a staff member is granted."""
        with self.connect() as conn:
            return [
                r["unit_id"]
                for r in conn.execute(
                    "SELECT g.unit_id FROM unit_grants g JOIN units u ON u.id = g.unit_id "
                    "WHERE g.user_id = ? AND u.archived_at IS NULL ORDER BY u.name_norm",
                    (user_id,),
                )
            ]

    def reach_for(self, user: User) -> Reach:
        """What `user`'s CV database spans. Everything with units off, for admins, and for staff with
        install-wide access; otherwise their granted, unarchived units (none: nothing). Members have
        no CV database at all, which the access policy settles before this is asked."""
        if not self.units_on() or user.role is AccountRole.ADMIN:
            return EVERYTHING
        with self.connect() as conn:
            row = conn.execute("SELECT all_units FROM users WHERE id = ?", (user.id,)).fetchone()
        if row is not None and row["all_units"]:
            return EVERYTHING
        return Reach(frozenset(self.grants(user.id)))

    # -- records -----------------------------------------------------------------------------------

    def add_record(
        self,
        candidate_id: str,
        unit_id: str,
        how: RecordHow,
        *,
        actor: Actor,
        position_ref: str | None = None,
    ) -> bool:
        """Give `unit_id` a record of the candidate (or bring back an archived one). True if it is new
        or was archived; False if the unit had it already."""
        return self.add_records([candidate_id], unit_id, how, actor=actor, position_ref=position_ref) == 1

    def add_records(
        self,
        candidate_ids: Sequence[str],
        unit_id: str,
        how: RecordHow,
        *,
        actor: Actor,
        position_ref: str | None = None,
    ) -> int:
        """`add_record` for several candidates in one transaction: all filed, or (the unit gone or
        archived, a candidate missing) none. How many records are new or brought back."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._live_unit(conn, unit_id)
            return sum(
                self._add_record(conn, candidate_id, unit_id, how, actor=actor, position_ref=position_ref)
                for candidate_id in dict.fromkeys(candidate_ids)
            )

    def _add_record(
        self,
        conn: sqlite3.Connection,
        candidate_id: str,
        unit_id: str,
        how: RecordHow,
        *,
        actor: Actor,
        position_ref: str | None,
    ) -> bool:
        if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
            raise UnitRefused("No such candidate.")
        held = conn.execute(
            "SELECT archived_at FROM candidate_units WHERE candidate_id = ? AND unit_id = ?",
            (candidate_id, unit_id),
        ).fetchone()
        if held is not None and held["archived_at"] is None:
            return False
        if held is None:
            at = _now()
            conn.execute(
                "INSERT INTO candidate_units (candidate_id, unit_id, how, position_ref, added_by, added_at, active_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (candidate_id, unit_id, how.value, position_ref, actor.id, at, at),
            )
            _event(conn, actor, "record.added", unit_id=unit_id, candidate_id=candidate_id, how=how.value)
        else:
            # Brought back as a new arrival: how and when it came now, which retention counts from.
            # An expired record comes back the same way: a new arrival, with a fresh clock.
            at = _now()
            conn.execute(
                "UPDATE candidate_units SET archived_at = NULL, archived_by = NULL, expired_at = NULL, how = ?, "
                "position_ref = ?, added_by = ?, added_at = ?, active_at = ? WHERE candidate_id = ? AND unit_id = ?",
                (how.value, position_ref, actor.id, at, at, candidate_id, unit_id),
            )
            _event(conn, actor, "record.restored", unit_id=unit_id, candidate_id=candidate_id, how=how.value)
        return True

    def archive_record(self, candidate_id: str, unit_id: str, *, actor: Actor) -> None:
        """Archive a unit's record of a candidate: out of the unit's CV database, kept for history.
        Refused while the unit has an open case for the candidate."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            held = conn.execute(
                "SELECT archived_at FROM candidate_units WHERE candidate_id = ? AND unit_id = ?",
                (candidate_id, unit_id),
            ).fetchone()
            if held is None:
                raise UnitRefused("The unit has no record of this candidate.")
            if held["archived_at"] is not None:
                return
            case = conn.execute(
                "SELECT title FROM cases WHERE candidate_id = ? AND unit_id = ? AND state = 'open' LIMIT 1",
                (candidate_id, unit_id),
            ).fetchone()
            if case is not None:
                raise UnitRefused(f"The unit has an open case for this candidate ({case['title']}): close it first.")
            at = _now()
            conn.execute(
                "UPDATE candidate_units SET archived_at = ?, archived_by = ?, active_at = ? "
                "WHERE candidate_id = ? AND unit_id = ?",
                (at, actor.id, at, candidate_id, unit_id),
            )
            _event(conn, actor, "record.archived", unit_id=unit_id, candidate_id=candidate_id)

    def records_of(self, candidate_id: str, seen: frozenset[str] | None, *, archived: bool = False) -> list[UnitRecord]:
        """The candidate's records in the units given (None: every unit). Another unit's record is
        never listed to someone outside it: not even its name."""
        sql = (
            "SELECT cu.*, u.name AS unit_name FROM candidate_units cu JOIN units u ON u.id = cu.unit_id "
            "WHERE cu.candidate_id = ?"
        )
        params: list[str] = [candidate_id]
        if seen is not None:
            if not seen:
                return []
            sql += f" AND cu.unit_id IN ({','.join('?' * len(seen))})"
            params += sorted(seen)
        if not archived:
            sql += " AND cu.archived_at IS NULL"
        with self.connect() as conn:
            rows = conn.execute(sql + " ORDER BY u.name_norm", params).fetchall()
        return [
            UnitRecord(
                candidate_id=row["candidate_id"],
                unit_id=row["unit_id"],
                unit_name=row["unit_name"],
                how=row["how"],
                position_ref=row["position_ref"],
                added_at=row["added_at"],
                archived_at=row["archived_at"],
            )
            for row in rows
        ]

    def unfiled(self) -> frozenset[str]:
        """Candidates no unit has ever had a record of: the corpus from before units, and uploads into
        no unit since. A candidate archived from every unit is not among them: that was a choice."""
        with self.connect() as conn:
            rows = conn.execute(_UNFILED).fetchall()
        return frozenset(row["id"] for row in rows)

    def file_unfiled(self, unit_id: str, *, actor: Actor) -> int:
        """Give `unit_id` a record of every unfiled candidate, all at once; how many it got.
        Refused, filing nothing, when the unit is gone or archived."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._live_unit(conn, unit_id)
            ids = [row["id"] for row in conn.execute(_UNFILED + " ORDER BY id").fetchall()]
            at = _now()
            for candidate_id in ids:
                conn.execute(
                    "INSERT INTO candidate_units (candidate_id, unit_id, how, position_ref, added_by, added_at, "
                    "active_at) VALUES (?,?,?,NULL,?,?,?)",
                    (candidate_id, unit_id, RecordHow.MANUAL.value, actor.id, at, at),
                )
                _event(
                    conn, actor, "record.added", unit_id=unit_id, candidate_id=candidate_id, how=RecordHow.MANUAL.value
                )
        return len(ids)

    def candidates_in(self, reach: Reach) -> frozenset[str]:
        """The candidates in `reach` (every one, for everything)."""
        kept, params = reach.candidates_sql("id")
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM candidates" + (f" WHERE {kept}" if kept else ""), params).fetchall()
        return frozenset(row["id"] for row in rows)

    def in_reach(self, candidate_id: str, reach: Reach) -> bool:
        if reach.units is None:
            return True
        return bool(self.records_of(candidate_id, reach.units))

    def unit_events(self, unit_id: str | None = None, *, limit: int = 200) -> list[UnitEvent]:
        sql = "SELECT * FROM unit_events"
        params: list[object] = []
        if unit_id is not None:
            sql += " WHERE unit_id = ?"
            params.append(unit_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            UnitEvent(
                id=row["id"],
                at=row["at"],
                actor_kind=row["actor_kind"],
                actor_id=row["actor_id"],
                action=row["action"],
                unit_id=row["unit_id"],
                user_id=row["user_id"],
                candidate_id=row["candidate_id"],
                detail=json.loads(row["detail"]),
            )
            for row in rows
        ]
