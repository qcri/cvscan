"""Questions asked across the corpus: lookup by name, filtered search, duplicates, filter facets."""

from __future__ import annotations

from contextlib import closing

from ..models import Candidate, DegreeLevel, source_label
from ..search import SearchQuery, build_count_sql, build_sql, escape_like
from ..workflow.units import EVERYTHING, Reach
from .base import StoreBase
from .records import Facets
from .tags import seen_sql


class QueriesMixin(StoreBase):
    """Finding candidates and summarising what the store holds."""

    def find(self, needle: str) -> list[Candidate]:
        """Look up by id prefix, or by a substring of the candidate's name or filename.

        Wildcards in `needle` are escaped: a filename like `a_b.pdf` must not also match
        `a-b.pdf` and turn a precise request into a false ambiguity.
        """
        self._settled()
        pattern = escape_like(needle)
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT doc FROM candidates
                   WHERE id LIKE ? ESCAPE '\\' OR source_path LIKE ? ESCAPE '\\'
                      OR full_name LIKE ? ESCAPE '\\'
                   ORDER BY id""",
                (f"{pattern}%", f"%{pattern}%", f"%{pattern}%"),
            ).fetchall()
        return [Candidate.model_validate_json(row["doc"]) for row in rows]

    def search(self, query: SearchQuery) -> list[Candidate]:
        self._settled()
        sql, params = build_sql(query)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [Candidate.model_validate_json(row["doc"]) for row in rows]

    def count_matching(self, query: SearchQuery) -> int:
        """How many candidates match, ignoring limit and offset."""
        self._settled()
        sql, params = build_count_sql(query)
        with self.connect() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def probable_duplicates(self, exclude_ids: frozenset[str] = frozenset()) -> list[tuple[str, list[str]]]:
        """Emails held by more than one candidate: the same person under two files.

        Candidate identity is the PDF's content hash, so an updated CV is a second
        candidate. Nothing merges them automatically -- that is a judgment call -- but
        hiding the collision would let a reviewer double-count a person.

        `exclude_ids`: candidates the asker may not see. They are left out before the grouping, so a
        hidden candidate neither appears nor turns a visible one into a "duplicate".
        """
        self._settled()
        hidden = sorted(exclude_ids)
        leave_out = f"AND id NOT IN ({', '.join('?' * len(hidden))})" if hidden else ""
        with self.connect() as conn:
            # Rows, not a GROUP_CONCAT of labels: a candidate with no name is labelled by where
            # it came from, and that needs `source_label` rather than the stored provenance.
            rows = conn.execute(
                f"""SELECT email, full_name, source_path
                   FROM candidates
                   WHERE email IS NOT NULL AND TRIM(email) != '' {leave_out}
                     AND LOWER(TRIM(email)) IN (
                         SELECT LOWER(TRIM(email)) FROM candidates
                         WHERE email IS NOT NULL AND TRIM(email) != '' {leave_out}
                         GROUP BY LOWER(TRIM(email))
                         HAVING COUNT(*) > 1)
                   ORDER BY email""",
                [*hidden, *hidden],
            ).fetchall()
        groups: dict[str, tuple[str, list[str]]] = {}
        for row in rows:
            _, labels = groups.setdefault(row["email"].strip().lower(), (row["email"], []))
            labels.append(row["full_name"] or source_label(row["source_path"]))
        return list(groups.values())

    def facets(self, reach: Reach = EVERYTHING) -> Facets:
        """Counts for the filters, over the candidates in `reach` only: a scoped staff member's
        sidebar says nothing about another unit's candidates, nor about its tags."""
        self._settled()
        kept, kept_params = reach.candidates_sql("candidate_id")
        whole, whole_params = reach.candidates_sql("id")
        among = f" WHERE {whole}" if whole else ""
        tag_clause, tag_params = seen_sql(reach.seen)
        with self.connect() as conn, closing(conn.cursor()) as cur:

            def tally(sql: str, params: list[str] | None = None) -> list[tuple[str, int]]:
                # Every tally reads one table with a `candidate_id`; the reach goes in front of
                # its GROUP BY, after any WHERE it has (whose parameters come first).
                params = list(params or [])
                if kept:
                    head, _, tail = sql.partition(" GROUP BY ")
                    joiner = " AND " if " WHERE " in head else " WHERE "
                    sql = f"{head}{joiner}{kept} GROUP BY {tail}"
                    params += kept_params
                return [(row[0], int(row[1])) for row in cur.execute(sql, params).fetchall() if row[0]]

            institutions = tally(
                """SELECT display_name AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM education GROUP BY label ORDER BY n DESC, label ASC"""
            )
            countries = tally(
                """SELECT country AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM education WHERE country IS NOT NULL GROUP BY label ORDER BY n DESC, label ASC"""
            )
            skills = tally(
                """SELECT MIN(skill) AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM skills GROUP BY skill_norm ORDER BY n DESC, label ASC"""
            )
            languages = tally(
                """SELECT MIN(language) AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM languages GROUP BY language_norm ORDER BY n DESC, label ASC"""
            )
            certifications = tally(
                """SELECT MIN(certification) AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM certifications GROUP BY certification_norm ORDER BY n DESC, label ASC"""
            )
            tags = tally(
                # `MIN(added_at)` rather than `MIN(tag)`: SQLite takes the bare `tag` from the row
                # the aggregate matched, which makes this the spelling the tag was first given --
                # the same rule `add_tags` follows, so the sidebar and the cards cannot disagree
                # about whether it is "Shortlist" or "shortlist". Ordered case-insensitively for
                # the same reason.
                f"""SELECT tag AS label, COUNT(DISTINCT candidate_id) AS n, MIN(added_at)
                   FROM tags WHERE 1{tag_clause} GROUP BY tag_norm ORDER BY n DESC, label COLLATE NOCASE ASC""",
                tag_params,
            )
            employers = tally(
                """SELECT employer AS label, COUNT(DISTINCT candidate_id) AS n
                   FROM experience GROUP BY label ORDER BY n DESC, label ASC"""
            )
            fields_of_work = tally(
                """SELECT f.field AS label, COUNT(*) AS n FROM focus f
                   JOIN candidates c ON c.id = f.candidate_id GROUP BY label ORDER BY n DESC, label ASC"""
            )
            levels_present = {
                row[0]: int(row[1])
                for row in cur.execute(
                    f"SELECT best_degree_level, COUNT(*) FROM candidates{among} GROUP BY best_degree_level",
                    whole_params,
                ).fetchall()
            }
            aggregate = cur.execute(
                f"""SELECT COUNT(*) AS total,
                          COALESCE(MIN(years_experience), 0) AS min_years,
                          COALESCE(MAX(years_experience), 0) AS max_years,
                          MIN(best_world_rank) AS min_rank,
                          MAX(best_world_rank) AS max_rank
                   FROM candidates{among}""",
                whole_params,
            ).fetchone()

        # DegreeLevel is declared highest-first, so this reads like a qualification ladder.
        degree_levels = [
            (level.value, levels_present[level.value]) for level in DegreeLevel if level.value in levels_present
        ]
        return Facets(
            institutions=institutions,
            countries=countries,
            skills=skills,
            languages=languages,
            certifications=certifications,
            tags=tags,
            degree_levels=degree_levels,
            employers=employers,
            fields_of_work=fields_of_work,
            years_experience=(float(aggregate["min_years"]), float(aggregate["max_years"])),
            world_ranks=(
                (int(aggregate["min_rank"]), int(aggregate["max_rank"])) if aggregate["min_rank"] is not None else None
            ),
            total=int(aggregate["total"]),
        )
