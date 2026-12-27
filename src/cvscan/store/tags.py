"""The reviewer's own labels on candidates. Never derived from the CV, so they survive rescoring.

With units, a tag belongs to the unit that wrote it (`''` is install-wide). Readers pass `seen`, the
units whose tags they may see (None: all of them, for install-wide staff and admins, and for an
install without units); writers pass the `unit` the tag goes into and, removing, the units they may
change. The same word in two units is two tags, shown once to someone who sees both.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from .base import MAX_PARAMETERS, StoreBase, _chunked


def _clean_tags(tags: Iterable[str]) -> list[tuple[str, str]]:
    """Tags as (display, normalized) pairs: trimmed, whitespace collapsed, blanks and repeats gone.

    Normalized with `casefold` rather than `lower`, so "Ãbc" and "ãbc" are one tag in every script.
    """
    seen: dict[str, str] = {}
    for raw in tags:
        display = " ".join(raw.split())
        if display:
            seen.setdefault(display.casefold(), display)
    return [(display, norm) for norm, display in seen.items()]


def seen_sql(seen: frozenset[str] | None, column: str = "unit_id") -> tuple[str, list[str]]:
    """The `AND ...` clause keeping the tags of the units in `seen`, and its parameters."""
    if seen is None:
        return "", []
    if not seen:
        return " AND 0", []
    units = sorted(seen)
    return f" AND {column} IN ({','.join('?' * len(units))})", units


class TagsMixin(StoreBase):
    """Adding, removing and reading tags."""

    def add_tags(
        self, candidate_id: str, tags: Iterable[str], unit: str = "", seen: frozenset[str] | None = None
    ) -> list[str] | None:
        """Tag a candidate, returning every tag it now carries, or None if there is no such record.

        Checked rather than trusted, because a mistyped id would otherwise leave an annotation
        attached to nothing, invisible in every view and counted in the tag list forever.
        """
        cleaned = _clean_tags(tags)
        now = datetime.now(UTC).isoformat()
        with self.connect() as conn:
            # The existence test rides *inside* the insert rather than preceding it. Checked first
            # and inserted after, a delete landing between the two would leave tag rows attached to
            # nothing -- invisible in every candidate view and still counted in the tag list.
            conn.executemany(
                # The first spelling of a tag wins for display, so "Shortlist" typed once does not
                # flip to "shortlist" because someone later typed it in lower case.
                "INSERT INTO tags (candidate_id, unit_id, tag, tag_norm, added_at) "
                "SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT(candidate_id, unit_id, tag_norm) DO NOTHING",
                [(candidate_id, unit, tag, norm, now, candidate_id) for tag, norm in cleaned],
            )
            # Read back in the same transaction, which by now holds the write lock: whatever it
            # says is what the inserts above were applied against.
            if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                return None
        return self.tags_for(candidate_id, seen)

    def remove_tags(
        self,
        candidate_id: str,
        tags: Iterable[str],
        seen: frozenset[str] | None = None,
        *,
        read: frozenset[str] | None = None,
    ) -> list[str]:
        """Untag a candidate in the units the person may change (`seen`), returning what is left on
        it that they may read (`read`; by default `seen`). Another unit's tag of the same word, and
        an install-wide one for scoped staff, stays."""
        cleaned = _clean_tags(tags)
        clause, units = seen_sql(seen)
        with self.connect() as conn:
            conn.executemany(
                f"DELETE FROM tags WHERE candidate_id = ? AND tag_norm = ?{clause}",
                [(candidate_id, norm, *units) for _, norm in cleaned],
            )
        return self.tags_for(candidate_id, read if read is not None else seen)

    def tags_for(self, candidate_id: str, seen: frozenset[str] | None = None) -> list[str]:
        return self.tags_for_many([candidate_id], seen).get(candidate_id, [])

    def tags_for_many(self, candidate_ids: Sequence[str], seen: frozenset[str] | None = None) -> dict[str, list[str]]:
        """Tags for a page of candidates in one query, rather than one query per card."""
        if not candidate_ids:
            return {}
        clause, units = seen_sql(seen)
        found: dict[str, dict[str, str]] = {}
        with self.connect() as conn:
            for chunk in _chunked(list(candidate_ids), max(100, MAX_PARAMETERS - len(units))):
                rows = conn.execute(
                    f"SELECT candidate_id, tag, tag_norm FROM tags WHERE candidate_id IN ({','.join('?' * len(chunk))})"
                    f"{clause} ORDER BY tag_norm, added_at",
                    [*chunk, *units],
                ).fetchall()
                for row in rows:
                    # One word in two units reads once, in its first spelling.
                    found.setdefault(row["candidate_id"], {}).setdefault(row["tag_norm"], row["tag"])
        return {candidate_id: list(tags.values()) for candidate_id, tags in found.items()}
