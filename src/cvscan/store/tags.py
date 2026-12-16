"""The reviewer's own labels on candidates. Never derived from the CV, so they survive rescoring."""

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


class TagsMixin(StoreBase):
    """Adding, removing and reading tags."""

    def add_tags(self, candidate_id: str, tags: Iterable[str]) -> list[str] | None:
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
                "INSERT INTO tags (candidate_id, tag, tag_norm, added_at) "
                "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT(candidate_id, tag_norm) DO NOTHING",
                [(candidate_id, tag, norm, now, candidate_id) for tag, norm in cleaned],
            )
            # Read back in the same transaction, which by now holds the write lock: whatever it
            # says is what the inserts above were applied against.
            if conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone() is None:
                return None
            rows = conn.execute(
                "SELECT tag FROM tags WHERE candidate_id = ? ORDER BY tag_norm", (candidate_id,)
            ).fetchall()
        return [row["tag"] for row in rows]

    def remove_tags(self, candidate_id: str, tags: Iterable[str]) -> list[str]:
        """Untag a candidate, returning what is left on it."""
        cleaned = _clean_tags(tags)
        with self.connect() as conn:
            conn.executemany(
                "DELETE FROM tags WHERE candidate_id = ? AND tag_norm = ?",
                [(candidate_id, norm) for _, norm in cleaned],
            )
        return self.tags_for(candidate_id)

    def tags_for(self, candidate_id: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT tag FROM tags WHERE candidate_id = ? ORDER BY tag_norm", (candidate_id,)
            ).fetchall()
        return [row["tag"] for row in rows]

    def tags_for_many(self, candidate_ids: Sequence[str]) -> dict[str, list[str]]:
        """Tags for a page of candidates in one query, rather than one query per card."""
        if not candidate_ids:
            return {}
        found: dict[str, list[str]] = {}
        with self.connect() as conn:
            for chunk in _chunked(list(candidate_ids), MAX_PARAMETERS):
                rows = conn.execute(
                    f"SELECT candidate_id, tag FROM tags WHERE candidate_id IN ({','.join('?' * len(chunk))}) "
                    "ORDER BY tag_norm",
                    chunk,
                ).fetchall()
                for row in rows:
                    found.setdefault(row["candidate_id"], []).append(row["tag"])
        return found
