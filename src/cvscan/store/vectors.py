"""One embedding per candidate, for "who else is like this one"."""

from __future__ import annotations

from collections.abc import Sequence

from .base import MAX_PARAMETERS, StoreBase, _chunked
from .generation import StaleWork, check
from .records import Vector, pack, unpack


class VectorsMixin(StoreBase):
    """Storing, reading and dropping candidate vectors."""

    def remember_vectors(self, vectors: Sequence[Vector], *, started: int | None = None) -> int:
        """Store these vectors, replacing whatever was held for those candidates. Returns how many.

        One statement per vector inside one transaction: a corpus is embedded in batches, and a
        batch that lands should land whole rather than leaving half a model's worth of vectors
        beside half of another's.
        """
        self._settled()
        if not vectors:
            return 0
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                check(conn, started)
            except StaleWork:
                return 0
            # Only for candidates still here: a vector about nobody is a copy of a removed record.
            before = conn.total_changes
            conn.executemany(
                "INSERT INTO embeddings (candidate_id, model, text_hash, dimensions, vector, computed_at) "
                "SELECT ?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM candidates WHERE id = ?) "
                "ON CONFLICT(candidate_id) DO UPDATE SET model = excluded.model, "
                "text_hash = excluded.text_hash, dimensions = excluded.dimensions, vector = excluded.vector, "
                "computed_at = excluded.computed_at",
                [
                    (
                        one.candidate_id,
                        one.model,
                        one.text_hash,
                        one.dimensions,
                        pack(one.values),
                        one.computed_at,
                        one.candidate_id,
                    )
                    for one in vectors
                ],
            )
            written = conn.total_changes - before
        return written

    def vectors(self, candidate_ids: Sequence[str] | None = None) -> dict[str, Vector]:
        """Stored vectors, for these candidates or for everybody."""
        self._settled()
        with self.connect() as conn:
            if candidate_ids is None:
                rows = conn.execute(
                    "SELECT candidate_id, model, text_hash, vector, computed_at FROM embeddings"
                ).fetchall()
            else:
                rows = []
                for chunk in _chunked(list(dict.fromkeys(candidate_ids)), MAX_PARAMETERS):
                    rows += conn.execute(
                        "SELECT candidate_id, model, text_hash, vector, computed_at FROM embeddings "
                        f"WHERE candidate_id IN ({','.join('?' * len(chunk))})",
                        chunk,
                    ).fetchall()
        return {
            row["candidate_id"]: Vector(
                candidate_id=row["candidate_id"],
                model=row["model"],
                text_hash=row["text_hash"],
                values=unpack(row["vector"]),
                computed_at=row["computed_at"],
            )
            for row in rows
        }

    def forget_vectors(self) -> int:
        """Drop every stored vector. For a change of model, where none of them mean anything now."""
        self._settled()
        with self.connect() as conn:
            return int(conn.execute("DELETE FROM embeddings").rowcount)
