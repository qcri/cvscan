"""Positions of the reviewer's own, saved beside the profiles file's. Nothing else reads this table.

A saved position is a set of rules, read against the measures every candidate already has stored
when a shortlist asks for it. So writing one touches nothing in `candidates`: no placement moves and
no score is recomputed, and deleting one forgets a rule rather than a judgement.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from ..profiles import SavedPosition, label_key
from .base import StoreBase


class LabelTaken(ValueError):
    """Another saved position already has this label."""


class PositionsMixin(StoreBase):
    """Saving, reading and deleting positions of one's own."""

    def saved_positions(self) -> list[SavedPosition]:
        """Every saved position, in the order they were first saved."""
        with self.connect() as conn:
            rows = conn.execute("SELECT doc FROM saved_positions ORDER BY created_at, id").fetchall()
        return [SavedPosition.model_validate_json(row["doc"]) for row in rows]

    def saved_position(self, position_id: str) -> SavedPosition | None:
        with self.connect() as conn:
            row = conn.execute("SELECT doc FROM saved_positions WHERE id = ?", (position_id,)).fetchone()
        return SavedPosition.model_validate_json(row["doc"]) if row else None

    def add_saved_position(self, saved: SavedPosition) -> bool:
        """Store a new position. False when its id is already taken; `LabelTaken` for its label."""
        now = datetime.now(UTC).isoformat()
        try:
            with self.connect() as conn:
                written = conn.execute(
                    "INSERT INTO saved_positions (id, label_norm, doc, created_at, updated_at) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(id) DO NOTHING",
                    (saved.id, label_key(saved.position.label), saved.model_dump_json(), now, now),
                ).rowcount
        except sqlite3.IntegrityError as exc:
            raise LabelTaken(saved.position.label) from exc
        return bool(written)

    def update_saved_position(self, saved: SavedPosition) -> bool:
        """Replace a saved position's rules, keeping its id. False when there is no such position."""
        try:
            with self.connect() as conn:
                written = conn.execute(
                    "UPDATE saved_positions SET label_norm = ?, doc = ?, updated_at = ? WHERE id = ?",
                    (label_key(saved.position.label), saved.model_dump_json(), datetime.now(UTC).isoformat(), saved.id),
                ).rowcount
        except sqlite3.IntegrityError as exc:
            raise LabelTaken(saved.position.label) from exc
        return bool(written)

    def delete_saved_position(self, position_id: str) -> bool:
        with self.connect() as conn:
            return bool(conn.execute("DELETE FROM saved_positions WHERE id = ?", (position_id,)).rowcount)
