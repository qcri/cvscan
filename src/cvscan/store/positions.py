"""Positions of the reviewer's own, saved beside the profiles file's. Nothing else reads this table.

A saved position is a set of rules, read against the measures every candidate already has stored
when a shortlist asks for it. So writing one touches nothing in `candidates`: no placement moves and
no score is recomputed, and deleting one forgets a rule rather than a judgement.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from ..profiles import SavedPosition, label_key
from .accounts import UnitGone
from .base import StoreBase
from .tags import seen_sql


class LabelTaken(ValueError):
    """Another saved position already has this label."""


def _saved(row: sqlite3.Row) -> SavedPosition:
    # The unit is the column's, not the document's: the column is what every query filters on.
    return SavedPosition.model_validate_json(row["doc"]).model_copy(update={"unit_id": row["unit_id"]})


def _clash(conn: sqlite3.Connection, saved: SavedPosition) -> None:
    """`LabelTaken` when someone would read `saved` as another position, checked inside the write's
    transaction so two saves at once cannot both pass. A unit's position clashes with the unit's
    others and the install-wide ones; an install-wide one with every unit's."""
    beside = " AND unit_id IN (?, '')" if saved.unit_id else ""
    row = conn.execute(
        f"SELECT 1 FROM saved_positions WHERE label_norm = ? AND id <> ?{beside} LIMIT 1",
        (label_key(saved.position.label), saved.id, *([saved.unit_id] if saved.unit_id else [])),
    ).fetchone()
    if row is not None:
        raise LabelTaken(saved.position.label)


class PositionsMixin(StoreBase):
    """Saving, reading and deleting positions of one's own.

    `seen` (`cvscan.workflow.units.Reach.seen` or `.editable`): the units whose positions to read or
    change; None for every unit's.
    """

    def saved_positions(self, seen: frozenset[str] | None = None) -> list[SavedPosition]:
        """The saved positions in `seen`, in the order they were first saved."""
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT doc, unit_id FROM saved_positions WHERE 1{clause} ORDER BY created_at, id", units
            ).fetchall()
        return [_saved(row) for row in rows]

    def saved_position(self, position_id: str, seen: frozenset[str] | None = None) -> SavedPosition | None:
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT doc, unit_id FROM saved_positions WHERE id = ?{clause}", (position_id, *units)
            ).fetchone()
        return _saved(row) if row else None

    def add_saved_position(self, saved: SavedPosition) -> bool:
        """Store a new position in its unit. False when its id is already taken; `LabelTaken` for a
        label the unit already uses."""
        now = datetime.now(UTC).isoformat()
        try:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("SELECT 1 FROM saved_positions WHERE id = ?", (saved.id,)).fetchone():
                    return False
                if (
                    saved.unit_id
                    and not conn.execute(
                        "SELECT 1 FROM units WHERE id = ? AND archived_at IS NULL", (saved.unit_id,)
                    ).fetchone()
                ):
                    raise UnitGone(saved.unit_id)
                _clash(conn, saved)
                written = conn.execute(
                    "INSERT INTO saved_positions (id, unit_id, label_norm, doc, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (saved.id, saved.unit_id, label_key(saved.position.label), saved.model_dump_json(), now, now),
                ).rowcount
        except sqlite3.IntegrityError as exc:
            raise LabelTaken(saved.position.label) from exc
        return bool(written)

    def update_saved_position(self, saved: SavedPosition, seen: frozenset[str] | None = None) -> bool:
        """Replace a saved position's rules, keeping its id and unit. False when there is no such
        position in `seen`."""
        clause, units = seen_sql(seen)
        try:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                # The unit is the stored row's, whatever the caller's copy says; a position outside
                # `seen` is not there, before any label is compared.
                stored = conn.execute(
                    f"SELECT unit_id FROM saved_positions WHERE id = ?{clause}", (saved.id, *units)
                ).fetchone()
                if stored is None:
                    return False
                saved = saved.model_copy(update={"unit_id": stored["unit_id"]})
                _clash(conn, saved)
                written = conn.execute(
                    f"UPDATE saved_positions SET label_norm = ?, doc = ?, updated_at = ? WHERE id = ?{clause}",
                    (
                        label_key(saved.position.label),
                        saved.model_dump_json(),
                        datetime.now(UTC).isoformat(),
                        saved.id,
                        *units,
                    ),
                ).rowcount
        except sqlite3.IntegrityError as exc:
            raise LabelTaken(saved.position.label) from exc
        return bool(written)

    def delete_saved_position(self, position_id: str, seen: frozenset[str] | None = None) -> bool:
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            return bool(
                conn.execute(f"DELETE FROM saved_positions WHERE id = ?{clause}", (position_id, *units)).rowcount
            )
