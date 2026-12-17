"""Keeping stored rows in line with this build: the owed-rebuild guard, rescoring and re-indexing.

A store records the scoring version and the profiles file its rows were placed under (`meta`), and
the schema version they were indexed for (`PRAGMA user_version`). When either is behind, the rows are
rewritten from their own stored extraction. Every write that places rows checks, under the write
lock, that the store is still placed under this process's profiles file (`_same_profiles`).
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
from collections.abc import Callable

from pydantic import ValidationError

from ..models import Candidate
from ..profiles import PROFILES, PROFILES_ENV
from ..scholar.models import ScholarRecord
from ..scoring import SCORING_VERSION, Scorer
from .base import StoreBase
from .errors import ProfilesMismatch, StoreUpgradePending
from .schema import PROFILES_KEY, RESCORING, SCHEMA_VERSION, SCORING_KEY

logger = logging.getLogger(__name__)

#: Candidates re-derived at a time while rebuilding, rather than the whole corpus at once.
REINDEX_CHUNK = 200


class MaintenanceMixin(StoreBase):
    """Upgrade, rescore and re-index: how a store catches up with the build reading it."""

    def _settled(self) -> None:
        """Finish an owed rebuild before answering a query, or refuse to answer it.

        The usual reason a rebuild is skipped is another process holding the write lock, which
        clears in seconds -- so the retry happens here, on the query that would otherwise read
        rows the upgrade never reached, rather than only when the store is next opened. A second
        failure is raised: a shortlist missing every doctorate-holder is worse than an error
        saying the database is mid-upgrade.
        """
        if self._owed is None:
            return
        if self.is_current():
            # Another process finished it meanwhile -- two surfaces share this file, and the one
            # that was not locked out does the work. Nothing left to redo.
            self._owed = None
            return
        schema, scores = self._owed
        self._rebuild(schema=schema, scores=scores)
        if self._owed is not None:
            raise StoreUpgradePending(
                f"{self.path} is part-way through an upgrade to this build and could not finish it; "
                "another process may be writing to it. Try again in a moment."
            )

    def is_current(self) -> bool:
        """Whether the stored rows match this build's schema and scoring rules.

        An upgrade that could not finish -- typically because another process held the write lock
        -- is deliberately left for the next open to retry, so anything holding a `Store` for a
        long time needs to be able to ask whether that retry is still pending.
        """
        with self.connect() as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        return version >= SCHEMA_VERSION and not self._scores_are_stale()

    def _scores_are_stale(self) -> bool:
        """Whether the stored scores were computed by an older build of `scoring`.

        Scores, and the net years the sort and the filters read, come from rules that change.
        Without this check, rows written before a rule change would rank against rows written
        after it, under the same column names, with nothing to show they mean different things.
        """
        with self.connect() as conn:
            recorded = conn.execute("SELECT value FROM meta WHERE key = ?", (SCORING_KEY,)).fetchone()
            profiles = conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()
        if recorded is None or int(recorded["value"]) < SCORING_VERSION:
            return True
        # Placed under another profiles file: the positions stored on every row are another file's.
        return profiles is None or profiles["value"] != PROFILES.fingerprint()

    def _placed_under_ours(self) -> bool:
        """Whether the store records a finished placement under this process's profiles file."""
        with self.connect() as conn:
            recorded = conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()
        return recorded is not None and recorded["value"] == PROFILES.fingerprint()

    def _rebuild(self, *, schema: bool, scores: bool) -> None:
        """Bring stored rows in line with the current schema and scoring rules.

        One pass for both: rescoring rewrites every row from its stored extraction, which is
        what re-indexing does as well, so when both are pending only the rescore runs. Each
        marker is recorded only after the pass that earns it has finished, so an upgrade cut
        short is retried on the next open rather than skipped.
        """
        try:
            self.rescore(self.scorer) if scores else self.reindex()
        except (sqlite3.Error, ValidationError) as exc:
            logger.warning("could not finish upgrading %s; retrying before the next query: %s", self.path, exc)
            self._owed = (schema, scores)
            return
        if scores and not self._placed_under_ours():
            # Another process under the same file took the rescore over and is still walking it.
            # Owed rather than done, so a query waits for it -- or finishes it -- instead of
            # reading rows half of which still carry the old placements.
            self._owed = (schema, scores)
            return
        self._owed = None
        with self.connect() as conn:
            if schema:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            if scores:
                # The profiles file is recorded by `rescore` itself, which checks it still owns the store.
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (SCORING_KEY, str(SCORING_VERSION)),
                )

    def rescore(self, scorer: Scorer) -> int:
        """Rebuild every candidate, re-running the ranking lookup and the scoring.

        Extraction is the expensive half and it is already saved, so this costs only CPU. Use
        after changing the ranking table or the weights; the store also runs it unprompted when
        it finds rows scored by an older build.
        """
        # Every row is placed again under this process's profiles file, so the store records that it
        # is -- marked as under way first, then done. A rescore cut short leaves the mark, which
        # reads as stale to every process, so the next open finishes the job; a writer under
        # another file is refused throughout, so it cannot slip a row in between chunks.
        # The mark carries a token of this rescore's own: a later one takes it over (one that crashed
        # must not block the store for ever), and every chunk and the completion check it is still
        # ours, so the rescore that lost it stops instead of recording a file it did not finish.
        ours = PROFILES.fingerprint()
        mark = f"{RESCORING}{ours}:{secrets.token_hex(8)}"
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (PROFILES_KEY, mark),
            )

        def still_ours(conn: sqlite3.Connection) -> bool:
            """Whether this rescore still owns the store. False when another rescore under the same
            file took it over -- the UI and the API opening a stale store together -- which then
            finishes the job; raised when one under another file did."""
            conn.execute("BEGIN IMMEDIATE")
            recorded = conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()
            value = recorded["value"] if recorded is not None else ""
            if value == mark:
                return True
            if value == ours or value.startswith(f"{RESCORING}{ours}:"):
                return False
            raise ProfilesMismatch(
                f"{self.path} is being rescored under a different profiles file; this rescore stopped. "
                f"Every surface sharing a database must read the same file ({PROFILES_ENV})."
            )

        rebuilt = self._walk_rebuilding(lambda candidate: self.rescored(candidate, scorer), before_chunk=still_ours)
        with self.connect() as conn:
            if still_ours(conn):
                conn.execute("UPDATE meta SET value = ? WHERE key = ?", (ours, PROFILES_KEY))
        return rebuilt

    def rescored(
        self, candidate: Candidate, scorer: Scorer | None = None, *, scholar: ScholarRecord | None = None
    ) -> Candidate:
        """`candidate` scored again from its own stored extraction, keeping its provenance.

        The one statement of what rescoring a *stored* candidate means, so a caller that has
        learned something new about one -- a rescore, a publication lookup -- cannot rebuild it a
        slightly different way and lose a field nobody notices for a week. Public because a caller
        deciding what to *do* about a candidate needs them as this build reads them, not as an
        older one wrote them; nothing is stored until someone upserts the result.

        `scholar` is for a caller holding a record it has not committed yet: reading the table from
        this connection would not see it.
        """
        return (scorer or self.scorer).build(
            candidate_id=candidate.id,
            source_path=candidate.source_path,
            cv=candidate.cv,
            raw_text=candidate.raw_text,
            source_pages=candidate.source_pages,
            extraction_model=candidate.extraction_model,
            ingested_at=candidate.ingested_at,
            # Found when the PDF was read, which a rescore does not do again.
            integrity_flags=candidate.integrity_flags,
            # Looked up from outside the extraction, so this has to carry it back in or a confirmed
            # h-index would quietly vanish the next time the rules changed -- but only while it
            # still looks like this candidate's, since an older build matched a record on the ORCID
            # alone and a CV carries other people's.
            scholar=scholar if scholar is not None else self._scholar_still_theirs(candidate),
        )

    def reindex(self) -> int:
        """Re-derive every candidate's filterable rows from its own stored extraction.

        Adding a table or column does not fill it, and the data is already in `doc`: without
        this, a filter on a newly indexed field silently misses every candidate ingested before
        that field existed. Scores are left exactly as stored -- this is not a `rescore`.
        """
        return self._walk_rebuilding(lambda candidate: candidate)

    def _walk_rebuilding(
        self,
        rebuild: Callable[[Candidate], Candidate],
        *,
        before_chunk: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> int:
        """Replace every stored candidate with `rebuild(candidate)`, a chunk at a time.

        Each chunk is read and rewritten inside one transaction, and the walk pages by primary
        key rather than by offset. Both matter because another process may write between chunks:
        a long-lived snapshot would resurrect a candidate deleted meanwhile or overwrite one
        edited meanwhile, and an OFFSET window would step over a row a delete had shifted.
        """
        rebuilt = 0
        after = ""  # below every id: they are lowercase hex content hashes
        while True:
            with self.connect() as conn:
                if before_chunk is None:
                    # The write lock before the read, so no write can land between reading a row
                    # and rewriting it from what was read.
                    conn.execute("BEGIN IMMEDIATE")
                elif not before_chunk(conn):  # takes the lock itself
                    return rebuilt  # see `rescore`: another process is doing this walk
                rows = conn.execute(
                    "SELECT id, doc FROM candidates WHERE id > ? ORDER BY id LIMIT ?", (after, REINDEX_CHUNK)
                ).fetchall()
                if not rows:
                    return rebuilt
                for row in rows:
                    candidate = rebuild(Candidate.model_validate_json(row["doc"]))
                    self._delete(conn, candidate.id)
                    self._insert(conn, candidate)
                after = rows[-1]["id"]
                rebuilt += len(rows)

    def _same_profiles(self, conn: sqlite3.Connection) -> None:
        """Refuse a write when another process has since placed this store under another file.

        Takes the write lock first, so no rebuild under another file can land between this check
        and the write it guards: the caller's rows go in the same transaction.
        """
        conn.execute("BEGIN IMMEDIATE")
        recorded = conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()
        ours = PROFILES.fingerprint()
        value = recorded["value"] if recorded is not None else ours
        if value != ours and not value.startswith(f"{RESCORING}{ours}:"):
            raise ProfilesMismatch(
                f"{self.path} has been placed under a different profiles file since this process opened it. "
                f"Every surface sharing a database must read the same file ({PROFILES_ENV}); restart this one "
                "with the file the others use."
            )
