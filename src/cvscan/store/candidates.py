"""Candidates: writing a record and its materialized index, reading records back, deleting them.

`candidates.doc` is the source of truth; `_insert` derives every index row and the full-text row
from it in the same transaction. Also the not-a-CV ledger (`skipped`), which ingest consults.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any

from ..models import Candidate, holds_doctorate
from ..scoring import doctorate_in_field, gpa_fraction, is_ongoing_role
from ..search import TOKEN_TABLES
from .base import MAX_PARAMETERS, StoreBase, _chunked
from .generation import bump
from .hold_check import refuse_if_held
from .journal import journal_for
from .suppression import Suppressed, suppressed


class CandidatesMixin(StoreBase):
    """Upserting, reading and deleting candidates."""

    def upsert(self, candidate: Candidate, *, refuse_erased: bool = False) -> None:
        """Write a candidate, replacing any record with the same id.

        `refuse_erased`: an automatic ingest (a folder scan), which must not bring back someone
        erased -- `Suppressed` whenever their PDF is, even if a record with that id exists again
        (a deliberate re-application by staff, which a scan started before the erasure must not
        overwrite with what it read then). Checked in the writing transaction, so an erasure landing
        while the CV was being read is still honoured.
        """
        self._settled()
        with self.connect() as conn:
            self._same_profiles(conn)  # takes the write lock
            if refuse_erased and suppressed(conn, journal_for(self.path), candidate.id):
                raise Suppressed()
            self._delete(conn, candidate.id)
            self._insert(conn, candidate)
            self._drop_stale_focus(conn, candidate)

    def upsert_many(self, candidates: list[Candidate]) -> None:
        self._settled()
        with self.connect() as conn:
            self._same_profiles(conn)
            for candidate in candidates:
                self._delete(conn, candidate.id)
                self._insert(conn, candidate)
                self._drop_stale_focus(conn, candidate)

    @staticmethod
    def _drop_stale_focus(conn: sqlite3.Connection, candidate: Candidate) -> None:
        """Forget a field-of-work judgement that was made from an earlier reading of this record.

        Here rather than in the search, because the alternative is checking every row against a
        freshly computed hash on every query -- the filter would have to read three hundred records
        to answer one page. A re-ingest is the only thing that makes a judgement stale, so this is
        the one place that has to notice, and afterwards every reader can trust the rows it finds.

        Not in `_delete`: that is the first half of this same upsert, and a re-ingest of identical
        bytes must keep the judgement it is about to find still valid.
        """
        from ..focus.models import fingerprint

        conn.execute(
            "DELETE FROM focus WHERE candidate_id = ? AND read_from <> ?",
            (candidate.id, fingerprint(candidate)),
        )

    def delete(self, candidate_id: str) -> bool:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            refuse_if_held(conn, [candidate_id])
            existed = conn.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
            self._delete(conn, candidate_id)
            # Slow work started before this (research, a chat turn) must not write about them now.
            # Only when something went: a repeated delete must not void everyone's work in flight.
            if existed:
                bump(conn)
            # Here rather than inside `_delete`, which also runs as the first half of an upsert and
            # must not throw away the tags it is about to rewrite the record for -- but in the same
            # transaction as the row, so no reader ever sees tags belonging to a deleted candidate.
            conn.execute("DELETE FROM tags WHERE candidate_id = ?", (candidate_id,))
            conn.execute("DELETE FROM scholar WHERE candidate_id = ?", (candidate_id,))
            conn.execute("DELETE FROM research WHERE candidate_id = ?", (candidate_id,))
            conn.execute("DELETE FROM interviews WHERE candidate_id = ?", (candidate_id,))
            theirs = [
                str(row["digest"])
                for row in conn.execute("SELECT digest FROM documents WHERE candidate_id = ?", (candidate_id,))
            ]
            conn.execute("DELETE FROM documents WHERE candidate_id = ?", (candidate_id,))
            conn.execute("DELETE FROM embeddings WHERE candidate_id = ?", (candidate_id,))
            conn.execute("DELETE FROM focus WHERE candidate_id = ?", (candidate_id,))
            # Conversations stay: each is its owner's record of questions that were asked, about
            # several people as often as one. One about this candidate alone returns to its owner's
            # conversation list, since the profile that showed it is gone (`chat_sessions`).
        # After the commit, never inside it. Kept copies this candidate was the last to hold; a
        # reference letter sent for two people stays for the other one.
        self._forget_kept_copies(theirs)
        kept = self.original_path(candidate_id)
        kept.unlink(missing_ok=True)
        return existed is not None

    @staticmethod
    def _delete(conn: sqlite3.Connection, candidate_id: str) -> None:
        conn.execute("DELETE FROM candidates WHERE id = ?", (candidate_id,))
        conn.execute("DELETE FROM candidates_fts WHERE candidate_id = ?", (candidate_id,))

    @staticmethod
    def _insert(conn: sqlite3.Connection, candidate: Candidate) -> None:
        cv = candidate.cv
        # Whether a role is still being held is a fact about a date, and the index has to answer
        # it as of the date this candidate was scored for -- taken from the record rather than
        # from the clock, or `current_role_only` disagrees with the score beside it.
        reference = candidate.scored_as_of
        conn.execute(
            """INSERT INTO candidates (
                   id, source_path, source_pages, ingested_at, extraction_model, full_name, email, phone,
                   location, headline, primary_institution, best_degree_level, best_world_rank, gpa_fraction,
                   publications_count, education_in_field, positions, field_doctorate, holds_doctorate, h_index,
                   featured, years_experience, ai_years, leadership_years, research_years, effective_h_index,
                   education_score, experience_score, doc, integrity_flagged)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                candidate.id,
                candidate.source_path,
                candidate.source_pages,
                candidate.ingested_at.isoformat(),
                candidate.extraction_model,
                cv.full_name,
                cv.email,
                cv.phone,
                cv.location,
                cv.headline,
                candidate.primary_institution,
                candidate.best_degree_level.value,
                candidate.best_world_rank,
                candidate.representative_gpa,
                cv.publications_count,
                int(candidate.education_in_field),
                "".join(f",{role.value}" for role in candidate.fits_roles) + "," if candidate.fits_roles else "",
                int(doctorate_in_field(cv) is not None),
                int(holds_doctorate(cv.education)),
                # The looked-up index where the CV states none, so an h-index filter finds a
                # candidate whose figure came from a register -- the same number shown beside
                # their name, rather than a stricter one nobody is told about.
                candidate.effective_h_index,
                int(candidate.featured),
                candidate.years_experience,
                candidate.ai_years,
                candidate.leadership_years,
                candidate.research_years,
                candidate.effective_h_index,
                candidate.education_score.total,
                candidate.experience_score.total,
                candidate.model_dump_json(),
                int(bool(candidate.integrity_warnings)),
            ),
        )

        matches = candidate.university_matches
        conn.executemany(
            """INSERT INTO education (candidate_id, position, institution, matched_name, display_name, country,
                                      world_rank, degree, degree_level, field_of_study, gpa_raw, gpa_fraction,
                                      end_year)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    candidate.id,
                    index,
                    edu.institution,
                    matches[index].matched_name if index < len(matches) else None,
                    (matches[index].matched_name if index < len(matches) else None) or edu.institution,
                    (matches[index].country if index < len(matches) else None) or edu.institution_country,
                    matches[index].world_rank if index < len(matches) else None,
                    edu.degree,
                    edu.degree_level.value,
                    edu.field_of_study,
                    edu.gpa_raw,
                    gpa_fraction(edu),
                    edu.end_year,
                )
                for index, edu in enumerate(cv.education)
            ],
        )
        conn.executemany(
            """INSERT INTO experience (candidate_id, position, employer, title, seniority, start, end,
                                       is_current, is_internship)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            [
                (
                    candidate.id,
                    index,
                    role.employer,
                    role.title,
                    role.seniority.value,
                    role.start,
                    role.end,
                    int(is_ongoing_role(role, today=reference)),
                    int(role.is_internship),
                )
                for index, role in enumerate(cv.experience)
            ],
        )
        for table, column in TOKEN_TABLES.items():
            conn.executemany(
                f"INSERT OR IGNORE INTO {table} (candidate_id, {column}, {column}_norm) VALUES (?,?,?)",
                [(candidate.id, v.strip(), v.strip().lower()) for v in getattr(cv, table) if v.strip()],
            )
        conn.execute(
            "INSERT INTO candidates_fts (candidate_id, name, text, skills) VALUES (?,?,?,?)",
            (
                candidate.id,
                candidate.display_name,
                candidate.raw_text or _synthetic_text(candidate),
                " ".join(cv.skills),
            ),
        )

    def get(self, candidate_id: str) -> Candidate | None:
        # Guarded like the shortlists: the stored document is what a reviewer reads a candidate
        # from, and until the rebuild has run it holds the rung, the score and the featured reasons
        # an older build wrote. An ingest that finds the store mid-upgrade fails loudly here rather
        # than adding rows beside ones the upgrade has not reached.
        self._settled()
        with self.connect() as conn:
            row = conn.execute("SELECT doc FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
        return Candidate.model_validate_json(row["doc"]) if row else None

    def candidate_sources(self) -> list[tuple[str, str]]:
        """Every candidate id with the path its CV came from, for associating loose documents."""
        self._settled()
        with self.connect() as conn:
            rows = conn.execute("SELECT id, source_path FROM candidates").fetchall()
        return [(row["id"], row["source_path"] or "") for row in rows]

    def get_many(self, candidate_ids: Sequence[str]) -> dict[str, Candidate]:
        """Several candidates by id, in one query and one connection.

        For a caller holding a list of ids -- a chat conversation's candidates, a selection carried
        across filters -- where `get` in a loop would open a connection and parse a document apiece.
        Ids that are not in the store are simply absent from the result, as `get` returns None.
        """
        self._settled()
        if not candidate_ids:
            return {}
        found: dict[str, Candidate] = {}
        with self.connect() as conn:
            for chunk in _chunked(list(dict.fromkeys(candidate_ids)), MAX_PARAMETERS):
                rows = conn.execute(
                    f"SELECT doc FROM candidates WHERE id IN ({','.join('?' * len(chunk))})", chunk
                ).fetchall()
                for row in rows:
                    candidate = Candidate.model_validate_json(row["doc"])
                    found[candidate.id] = candidate
        return found

    def known_ids(self) -> set[str]:
        with self.connect() as conn:
            return {row["id"] for row in conn.execute("SELECT id FROM candidates")}

    def iter_candidates(self) -> Iterator[Candidate]:
        self._settled()
        with self.connect() as conn:
            for row in conn.execute("SELECT doc FROM candidates ORDER BY id"):
                yield Candidate.model_validate_json(row["doc"])

    def count(self) -> int:
        with self.connect() as conn:
            return int(conn.execute("SELECT COUNT(*) AS n FROM candidates").fetchone()["n"])

    def skipped_ids(self) -> dict[str, str]:
        """Content hashes already found not to be CVs, and why, so a rescan can pass them over."""
        with self.connect() as conn:
            return {row["digest"]: row["reason"] for row in conn.execute("SELECT digest, reason FROM skipped")}

    def remember_skipped(self, digest: str, reason: str, source_path: str) -> None:
        """Record that this document is not a CV. Idempotent, and the newest path wins."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO skipped (digest, reason, source_path, seen_at) VALUES (?,?,?,?) "
                "ON CONFLICT(digest) DO UPDATE SET "
                "reason = excluded.reason, source_path = excluded.source_path, seen_at = excluded.seen_at",
                (digest, reason, source_path, datetime.now(UTC).isoformat()),
            )

    def forget_skipped(self, digest: str) -> None:
        """Drop a document from the not-a-CV ledger, so the next ingest reads it again."""
        with self.connect() as conn:
            conn.execute("DELETE FROM skipped WHERE digest = ?", (digest,))


def _synthetic_text(candidate: Candidate) -> str:
    """Searchable text for a candidate ingested without a text layer."""
    cv = candidate.cv
    parts: list[Any] = [cv.full_name, cv.headline, cv.location, *cv.skills, *cv.certifications]
    parts += [f"{e.degree or ''} {e.field_of_study or ''} {e.institution}" for e in cv.education]
    parts += [f"{x.title or ''} {x.employer} {x.summary or ''}" for x in cv.experience]
    return "\n".join(str(p) for p in parts if p)
