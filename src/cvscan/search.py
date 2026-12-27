"""Filter and free-text query model, and the SQL it compiles to.

Separated from `store` so the query shape is testable on its own and shared verbatim
between the CLI and the API -- both surfaces filter on exactly the same fields.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from . import profiles
from .focus.models import FieldOfWork
from .models import POSITIONS, ROLE_BANDS, ROLE_LABELS, ROLE_LADDERS, DegreeLevel, Role
from .profiles import CustomPosition, Position, Sort
from .workflow.units import EVERYTHING, Reach

#: The CV's repeated string fields, each indexed in a table of its own: `{table: value column}`.
#: The table name is also the field name on `ExtractedCV`. Writes and filters are driven from here
#: rather than written out per field, so a new list field is one row here plus its DDL in `store`.
TOKEN_TABLES: dict[str, str] = {
    "skills": "skill",
    "languages": "language",
    "certifications": "certification",
    "links": "link",
}

#: Word-ish runs, keeping the punctuation that appears inside real skill names (c++, .net, node.js).
_TOKEN = re.compile(r"[\w+#.@'-]+")


class SkillsMatch(StrEnum):
    all = "all"
    any = "any"


#: Tags are the reviewer's own labels, so "show me everything I marked" wants the union by default,
#: unlike skills where every listed one is usually a requirement.
DEFAULT_TAGS_MATCH = SkillsMatch.any


#: How each order reads in a sentence, for a surface that has to explain what it applied.
SORT_DESCRIPTIONS: dict[Sort, str] = {
    Sort.relevance: "how well the CV matches the search text",
    Sort.education: "education score",
    Sort.experience: "experience score",
    Sort.combined: "education and experience together",
    Sort.years: "net experience",
    Sort.rank: "institution rank",
    Sort.name: "name",
    Sort.education_then_experience: "education score, then experience score",
    Sort.experience_then_education: "experience score, then education score",
}


_ORDER_BY: dict[Sort, str] = {
    Sort.education: "c.education_score DESC",
    Sort.experience: "c.experience_score DESC",
    Sort.combined: "(c.education_score + c.experience_score) DESC",
    Sort.years: "c.years_experience DESC",
    # Unranked institutions sort last rather than first.
    Sort.rank: "CASE WHEN c.best_world_rank IS NULL THEN 1 ELSE 0 END, c.best_world_rank ASC",
    # `source_label`, not the raw path: an unnamed CV is listed under the filename it is
    # displayed as, not under the directory it happened to be ingested from.
    Sort.name: "COALESCE(c.full_name, source_label(c.source_path)) COLLATE NOCASE ASC",
    Sort.education_then_experience: "c.education_score DESC, c.experience_score DESC",
    Sort.experience_then_education: "c.experience_score DESC, c.education_score DESC",
}


#: The column each threshold of a position is read from. The same figures `scoring.research_profile`
#: places candidates by: net years, AI years and years leading.
_MEASURE_COLUMNS: dict[str, str] = {
    "years": "c.years_experience",
    "ai_years": "c.ai_years",
    "leadership_years": "c.leadership_years",
}

#: The measures a CV's roles are judged for one by one, with the role flag each is counted from. A
#: CV read before the flags existed has every role unjudged, stores 0 for the measure, and so fails
#: any threshold on it without having been assessed (`Candidate.ai_work_assessed`).
_JUDGED_FLAGS: dict[str, str] = {"ai_years": "ai_work", "leadership_years": "leads"}


def _not_assessed(flag: str) -> str:
    """SQL true when the candidate has roles and none of them carries `flag` -- the stored record's
    own roles, so a record written before the computed `*_assessed` keys existed reads the same."""
    return (
        "(json_array_length(c.doc, '$.cv.experience') > 0 AND NOT EXISTS (SELECT 1 FROM "
        f"json_each(c.doc, '$.cv.experience') r WHERE json_extract(r.value, '$.{flag}') IS NOT NULL))"
    )


def _rule(doctorate: str, needs: dict[str, float], *, not_assessed_left_out: bool) -> tuple[list[str], list[Any]]:
    """A position's requirement as WHERE clauses: its doctorate rule, then strictly more than each
    threshold -- the rule `profiles.Profiles.place` applies.

    With `not_assessed_left_out`, the candidates that rule leaves out only for an AI-work or leading
    figure their CV was never assessed for: they meet everything else, and miss at least one of
    those thresholds, each missed one unassessed. No such threshold, no such candidate.
    """
    where: list[str] = []
    params: list[Any] = []
    if doctorate == "required":
        where.append("c.field_doctorate = 1")
    elif doctorate == "excluded":
        where.append("c.holds_doctorate = 0")
    judged = {name: value for name, value in needs.items() if name in _JUDGED_FLAGS}
    for name, threshold in needs.items():
        if not_assessed_left_out and name in judged:
            where.append(f"({_MEASURE_COLUMNS[name]} > ? OR {_not_assessed(_JUDGED_FLAGS[name])})")
        else:
            where.append(f"{_MEASURE_COLUMNS[name]} > ?")
        params.append(threshold)
    if not_assessed_left_out:
        if not judged:
            where.append("0")
        else:
            where.append("NOT (" + " AND ".join(f"{_MEASURE_COLUMNS[name]} > ?" for name in judged) + ")")
            params.extend(judged.values())
    return where, params


def reads_unassessed_years(query: SearchQuery) -> bool:
    """Whether the position this query shortlists for has a threshold on AI or leading years -- the
    only rules a CV whose roles were never assessed for those can be left out by."""
    if query.custom is not None:
        return any(name in _JUDGED_FLAGS for name in query.custom.more_than.set())
    return any(name in _JUDGED_FLAGS for role in query.positions for name in POSITIONS[role].more_than.set())


@dataclass(slots=True)
class SearchQuery:
    """Every extracted field is filterable, plus full-text `q` over the CV body."""

    q: str | None = None
    institutions: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    max_world_rank: int | None = None
    include_unranked: bool = True
    gpa_min: float | None = None
    gpa_max: float | None = None
    years_min: float | None = None
    #: True when the band starts above `years_min` rather than at it.
    years_min_exclusive: bool = False
    years_max: float | None = None
    skills: list[str] = field(default_factory=list)
    skills_match: SkillsMatch = SkillsMatch.all
    degree_levels: list[DegreeLevel] = field(default_factory=list)
    education_score_min: float | None = None
    experience_score_min: float | None = None
    employer: str | None = None
    title: str | None = None
    current_role_only: bool = False
    languages: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    #: Substring filters over the candidate's own details.
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    headline: str | None = None
    #: Substring over any link on the CV, so "github" finds a GitHub profile.
    link: str | None = None
    publications_min: int | None = None
    #: Drop candidates whose education counts for nothing -- no computing-related degree, or a
    #: career spent entirely inside a university. Both are shown as "out of field", and this is
    #: the filter that removes them.
    in_field_only: bool = False
    #: Fields of work to leave out -- a hiring round for AI engineers is not looking for network
    #: engineers, and deciding that once beats deciding it three hundred times. Candidates whose
    #: field has not been judged yet are kept: "not classified" is not the same as "excluded", and
    #: a new arrival must not vanish from the page because a pass has not run over it.
    exclude_fields: list[FieldOfWork] = field(default_factory=list)
    #: Keep a candidate the exclusion would otherwise drop when their CV still shows real machine
    #: learning work. The RF engineer who has published on deep learning is the exact person an
    #: exclusion loses by accident, and the one worth reading.
    keep_also_ai: bool = True
    #: The reviewer's own tags. `tags_match` decides whether a candidate needs all of them or any.
    tags: list[str] = field(default_factory=list)
    tags_match: SkillsMatch = DEFAULT_TAGS_MATCH
    #: Candidates carrying no tag at all, for finding what has not been triaged yet.
    untagged_only: bool = False
    #: Any of these rungs. "A software or senior software engineer" is a question the stored
    #: placements answer together, where a single band cannot: the rungs a reviewer names need not
    #: be adjacent, and a rung decided on AI years has no band at all. One rung that years alone
    #: decide goes through `for_role` as a band instead, so the sidebar can show what it narrowed.
    positions: list[Role] = field(default_factory=list)
    #: Whether a candidate must fit any of `positions` (the default, and what a shortlist for
    #: "a software or senior software engineer" means) or every one of them -- someone who is both
    #: a Senior Software Engineer and a Principal Scientist, for a post that straddles the two.
    positions_match: SkillsMatch = SkillsMatch.any
    #: A position of the reviewer's own (`profiles.CustomPosition`): its doctorate rule and its
    #: thresholds, read off the measures stored for every candidate. Set by `for_custom`.
    custom: CustomPosition | None = None
    #: Keep only candidates holding a computing-related doctorate -- which is to say, only those
    #: the research ladder applies to at all.
    doctorate_only: bool = False
    #: Drop candidates holding a doctorate of any kind. Set by a position on a ladder closed to them.
    exclude_doctorate: bool = False
    #: Keep only candidates whose CV states an h-index of at least this.
    h_index_min: int | None = None
    #: Keep only featured candidates -- a top-tier institution or a top-tier employer.
    featured_only: bool = False
    #: Only candidates whose CV carries integrity flags: hidden text, invisible characters, wording
    #: addressed to an AI. For a reviewer who wants to see who tried to game the screening.
    flagged_only: bool = False
    #: Read featured candidates first, with `sort` deciding the order inside each group. Set by
    #: the position presets: shortlisting for a role is exactly when the strongest CVs should be
    #: at the top of the page rather than wherever the score puts them.
    featured_first: bool = False
    #: Instead of the shortlist, the candidates its position left out only because their CV was
    #: never assessed for AI work or for leading, where the position's rule has a threshold on one
    #: (`reads_unassessed_years`). Every other filter still applies. Informational: what a reviewer
    #: reads to decide whether to re-extract them. Matches nobody without such a position.
    not_assessed_left_out: bool = False
    #: Candidates the asker may not see here (`cvscan.workflow.narrowing`): left out of the matches
    #: and of their count, so paging and totals are those of what is shown.
    exclude_ids: frozenset[str] = frozenset()
    #: The asker's CV database with units on (`cvscan.workflow.units.Reach`): only candidates in
    #: their units match, and only their units' tags filter. Everything by default.
    reach: Reach = EVERYTHING
    sort: Sort = Sort.combined
    limit: int | None = None
    offset: int = 0

    def __post_init__(self) -> None:
        # SQLite reads a negative LIMIT as "no limit" and a negative OFFSET as zero, so
        # passing one would quietly do the opposite of what it looks like.
        if self.limit is not None and self.limit < 0:
            raise ValueError(f"limit must be zero or more, got {self.limit}")
        if self.offset < 0:
            raise ValueError(f"offset must be zero or more, got {self.offset}")

    def unpaged(self) -> SearchQuery:
        """The same filters over every match, rather than one page of them.

        Paging is how a result set is read; a caller asking what the filters *match* -- to count it,
        to act on all of it, to ask a question about it -- wants this. Named here rather than rebuilt
        per surface, so a later one cannot half-remember the rule and act on the first page instead.
        """
        return replace(self, limit=None, offset=0)


def fts_match_expression(q: str) -> str:
    """Turn user text into an FTS5 MATCH expression.

    Bare words become ANDed prefix terms; text inside a closed pair of double quotes stays
    a phrase. Tokenizing first means FTS5 operators in the raw input cannot make the query
    fail or mean something the user did not ask for.
    """
    terms: list[str] = []
    parts = q.split('"')
    for index, chunk in enumerate(parts):
        words = _TOKEN.findall(chunk)
        if not words:
            continue
        inside_closed_quotes = index % 2 == 1 and index + 1 < len(parts)
        if inside_closed_quotes:
            terms.append('"' + " ".join(words) + '"')
        else:
            terms.extend(f'"{word}"*' for word in words)
    return " AND ".join(terms)


def build_count_sql(query: SearchQuery) -> tuple[str, list[Any]]:
    """The same filters as `build_sql`, counted, without ordering or paging."""
    counted = replace(query, sort=Sort.combined, limit=None, offset=0)
    sql, params = build_sql(counted)
    body = sql[sql.index(" FROM ") : sql.index(" ORDER BY ")]
    return f"SELECT COUNT(*){body}", params


def build_sql(query: SearchQuery) -> tuple[str, list[Any]]:
    """Compile a `SearchQuery` into a SELECT over `candidates`, plus bind parameters."""
    joins: list[str] = []
    where: list[str] = []
    params: list[Any] = []
    order: list[str] = []

    if query.q and (expression := fts_match_expression(query.q)):
        joins.append("JOIN candidates_fts ON candidates_fts.candidate_id = c.id AND candidates_fts MATCH ?")
        params.append(expression)
        if query.sort is Sort.relevance:
            # One weight per FTS column: candidate_id (unindexed), name, text, skills.
            order.append("bm25(candidates_fts, 0.0, 4.0, 1.0, 2.0) ASC")
    elif query.sort is Sort.relevance:
        # Relevance needs search terms. With none -- an empty box, or text that tokenizes to
        # nothing -- fall back to the score ordering rather than erroring: a UI whose user
        # clears the search box should keep listing candidates, not break.
        order.append(_ORDER_BY[Sort.combined])

    # Blank entries are dropped everywhere a list becomes an IN clause: a list of blanks is
    # no filter, and an empty IN () is a syntax error rather than a match-everything.
    if institutions := _present(query.institutions):
        where.append(
            "EXISTS (SELECT 1 FROM education e WHERE e.candidate_id = c.id "
            f"AND e.display_name IN ({_placeholders(institutions)}))"
        )
        params.extend(institutions)

    if query.exclude_ids:
        hidden = sorted(query.exclude_ids)
        where.append(f"c.id NOT IN ({_placeholders(hidden)})")
        params.extend(hidden)

    kept, kept_params = query.reach.candidates_sql("c.id")
    if kept:
        where.append(kept)
        params.extend(kept_params)
    tag_units = sorted(query.reach.seen) if query.reach.seen is not None else None
    tag_seen = (
        "" if tag_units is None else (f" AND t.unit_id IN ({_placeholders(tag_units)})" if tag_units else " AND 0")
    )

    if countries := _present(query.countries):
        where.append(
            "EXISTS (SELECT 1 FROM education e WHERE e.candidate_id = c.id "
            f"AND e.country IN ({_placeholders(countries)}))"
        )
        params.extend(countries)

    if query.max_world_rank is not None:
        clause = "c.best_world_rank <= ?"
        params.append(query.max_world_rank)
        if query.include_unranked:
            clause = f"({clause} OR c.best_world_rank IS NULL)"
        where.append(clause)
    elif not query.include_unranked:
        # Excluding unranked institutions is a filter in its own right; without this the
        # option would do nothing at all unless a rank ceiling was also given.
        where.append("c.best_world_rank IS NOT NULL")

    for column, bound, op in (
        ("c.gpa_fraction", query.gpa_min, ">="),
        ("c.gpa_fraction", query.gpa_max, "<="),
        ("c.years_experience", query.years_min, ">" if query.years_min_exclusive else ">="),
        ("c.years_experience", query.years_max, "<="),
        ("c.education_score", query.education_score_min, ">="),
        ("c.experience_score", query.experience_score_min, ">="),
        ("c.publications_count", query.publications_min, ">="),
    ):
        if bound is not None:
            where.append(f"{column} {op} ?")
            params.append(bound)

    # Substrings over the candidate's own details. Stripped first: a whitespace-only value
    # would compile to LIKE '%%' and quietly mean "has one at all" rather than no filter.
    for column, value in (
        ("c.email", query.email),
        ("c.phone", query.phone),
        ("c.location", query.location),
        ("c.headline", query.headline),
    ):
        if text := (value or "").strip():
            where.append(_substring_clause(column))
            params.append(_substring_pattern(text))

    if normalized := [skill.lower() for skill in _present(query.skills)]:
        if query.skills_match is SkillsMatch.all:
            for skill in normalized:
                where.append("EXISTS (SELECT 1 FROM skills s WHERE s.candidate_id = c.id AND s.skill_norm = ?)")
                params.append(skill)
        else:
            where.append(
                "EXISTS (SELECT 1 FROM skills s WHERE s.candidate_id = c.id "
                f"AND s.skill_norm IN ({_placeholders(normalized)}))"
            )
            params.extend(normalized)

    # Every listed value must be present, so each is its own EXISTS.
    for table, values in (("languages", query.languages), ("certifications", query.certifications)):
        column = TOKEN_TABLES[table]
        for token in (v.lower() for v in _present(values)):
            where.append(f"EXISTS (SELECT 1 FROM {table} t WHERE t.candidate_id = c.id AND t.{column}_norm = ?)")
            params.append(token)

    if link := (query.link or "").strip():
        clause = _substring_clause("t.link")
        where.append(f"EXISTS (SELECT 1 FROM links t WHERE t.candidate_id = c.id AND {clause})")
        params.append(_substring_pattern(link))

    if query.degree_levels:
        where.append(f"c.best_degree_level IN ({_placeholders(query.degree_levels)})")
        params.extend(level.value for level in query.degree_levels)

    # Stripped first: a whitespace-only substring would compile to LIKE '%%' and quietly
    # become "has any experience at all" rather than no filter.
    if employer := (query.employer or "").strip():
        clause = _substring_clause("x.employer")
        where.append(f"EXISTS (SELECT 1 FROM experience x WHERE x.candidate_id = c.id AND {clause})")
        params.append(_substring_pattern(employer))

    if title := (query.title or "").strip():
        clause = _substring_clause("x.title")
        where.append(f"EXISTS (SELECT 1 FROM experience x WHERE x.candidate_id = c.id AND {clause})")
        params.append(_substring_pattern(title))

    if query.current_role_only:
        where.append("EXISTS (SELECT 1 FROM experience x WHERE x.candidate_id = c.id AND x.is_current = 1)")

    if query.exclude_fields:
        # A left join would do, but `NOT EXISTS` says the rule out loud: drop this candidate when a
        # judgement exists AND names an excluded field AND does not rescue them. No judgement, no
        # drop -- which is what keeps a freshly ingested CV on the page.
        holes = ",".join("?" for _ in query.exclude_fields)
        rescued = " AND f.also_ai = 0" if query.keep_also_ai else ""
        where.append(
            f"NOT EXISTS (SELECT 1 FROM focus f WHERE f.candidate_id = c.id AND f.field IN ({holes}){rescued})"
        )
        params.extend(one.value for one in query.exclude_fields)

    if query.in_field_only:
        # On the score, not on the field flag: the score is what the gates zero, so this cannot
        # disagree with the label a reviewer sees beside it, and a gate added later is covered.
        where.append("c.education_score > 0")

    if normalized := [tag.casefold() for tag in _present(query.tags)]:
        if query.tags_match is SkillsMatch.all:
            for tag in normalized:
                where.append(f"EXISTS (SELECT 1 FROM tags t WHERE t.candidate_id = c.id AND t.tag_norm = ?{tag_seen})")
                params.append(tag)
                params.extend(tag_units or [])
        else:
            where.append(
                "EXISTS (SELECT 1 FROM tags t WHERE t.candidate_id = c.id "
                f"AND t.tag_norm IN ({_placeholders(normalized)}){tag_seen})"
            )
            params.extend(normalized)
            params.extend(tag_units or [])

    if query.untagged_only:
        where.append(f"NOT EXISTS (SELECT 1 FROM tags t WHERE t.candidate_id = c.id{tag_seen})")
        params.extend(tag_units or [])

    if query.positions:
        # The placements the scorer stored, as ",one,two,": a rung is decided on measures the
        # scorer owns, so the stored answer is what to filter on, and several rungs are any of them.
        wanted = list(dict.fromkeys(query.positions))
        joiner = " AND " if query.positions_match is SkillsMatch.all else " OR "
        placed = "(" + joiner.join("instr(c.positions, ?) > 0" for _ in wanted) + ")"
        placed_params = [f",{role.value}," for role in wanted]
        if not query.not_assessed_left_out:
            where.append(placed)
            params.extend(placed_params)
        elif query.positions_match is SkillsMatch.all and len({ROLE_LADDERS[role].id for role in wanted}) < len(wanted):
            # Two rungs of one ladder: a candidate holds the highest they reach, so nobody fits both,
            # assessed or not -- the missing assessment is not what keeps anyone out.
            where.append("0")
        else:
            # Not on the shortlist, and kept off it by a rung's AI or leading threshold alone: for
            # any of the rungs, or -- when every rung must fit -- for each rung they do not hold.
            rungs: list[str] = []
            for role in wanted:
                clauses, rung_params = _rule(
                    ROLE_LADDERS[role].doctorate, POSITIONS[role].more_than.set(), not_assessed_left_out=True
                )
                relaxed = "(" + " AND ".join(clauses) + ")"
                if query.positions_match is SkillsMatch.all:
                    rungs.append(f"(instr(c.positions, ?) > 0 OR {relaxed})")
                    params.append(f",{role.value},")
                else:
                    rungs.append(relaxed)
                params.extend(rung_params)
            where.append("(" + joiner.join(rungs) + ")")
            where.append(f"NOT {placed}")
            params.extend(placed_params)

    if query.custom is not None:
        # The same rule `profiles.Profiles.place` applies to a rung, over the columns the scorer
        # stored the measures in: the doctorate flags, then strictly more than each threshold.
        clauses, rule_params = _rule(
            query.custom.doctorate,
            query.custom.more_than.set(),
            not_assessed_left_out=query.not_assessed_left_out,
        )
        where.extend(clauses)
        params.extend(rule_params)
    elif query.not_assessed_left_out and not query.positions:
        # No position, so no rule to have left anybody out.
        where.append("0")

    if query.doctorate_only:
        where.append("c.field_doctorate = 1")

    if query.exclude_doctorate:
        # On the finished-doctorate flag rather than on the highest degree: a candidate three years
        # into a PhD has not got one, carries an engineering position tag, and must therefore appear
        # on the shortlist for it. `--degree doctorate` is unaffected -- someone searching for
        # doctorates is asking about the degree, not about which ladder applies.
        where.append("c.holds_doctorate = 0")

    if query.h_index_min is not None:
        # `>=` on a column that is NULL where the CV said nothing, so asking for an h-index also
        # asks for the CVs that report one -- which is the question being asked.
        where.append("c.h_index >= ?")
        params.append(query.h_index_min)

    if query.featured_only:
        where.append("c.featured = 1")

    if query.flagged_only:
        where.append("c.integrity_flagged = 1")

    if query.featured_first:
        # Ahead of every other term, not instead of them: within the featured block, and within
        # the rest, the position's own ranking still decides the order. `insert`, because a
        # relevance search has already appended its bm25 term and "featured first" means first.
        order.insert(0, "c.featured DESC")
    if query.sort is not Sort.relevance:
        order.append(_ORDER_BY[query.sort])
    order.append("c.id ASC")  # stable tie-break so paging never repeats or drops a row

    sql = f"SELECT c.doc FROM candidates c {' '.join(joins)}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY " + ", ".join(order)
    if query.limit is not None or query.offset:
        # SQLite requires a LIMIT before OFFSET; -1 means "no limit".
        sql += " LIMIT ? OFFSET ?"
        params.extend([query.limit if query.limit is not None else -1, query.offset])
    return sql, params


def _substring_clause(column: str) -> str:
    """A case-insensitive substring test over `column`.

    Through `casefold`, a function the store registers, because SQLite's own LIKE and LOWER
    only ignore case for ASCII: a search for "öre" would otherwise miss "Örebro". Exact-match
    filters need none of this -- their values are normalized in Python when they are written.
    """
    return f"casefold({column}) LIKE ? ESCAPE '\\'"


def _substring_pattern(text: str) -> str:
    """The bind parameter for `_substring_clause`, folded the same way and wildcard-safe."""
    return f"%{escape_like(text.casefold())}%"


def _present(values: list[str]) -> list[str]:
    """The values that carry a filter: stripped, with blanks dropped."""
    return [stripped for value in values if (stripped := value.strip())]


def _placeholders(values: list[Any]) -> str:
    return ", ".join("?" for _ in values)


def escape_like(value: str) -> str:
    """Neutralize LIKE wildcards in user text, so `a_b` matches `a_b` and not `a-b`."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


#: Each threshold as a requirement in words.
THRESHOLD_PHRASES: dict[str, str] = {
    "years": "over {:g} years of net experience",
    "ai_years": "over {:g} years of AI work",
    "leadership_years": "over {:g} years leading",
}

#: Each doctorate rule as a requirement in words.
DOCTORATE_PHRASES: dict[str, str] = {
    "excluded": "no doctorate",
    "required": "a computing or mathematics doctorate",
}


def reads_featured_first(position: Position | CustomPosition) -> bool:
    """Whether this position's shortlist reads featured candidates first.

    Its own `featured_first`, unless the profiles file has turned the Featured label off, when
    there is nothing to read first and no rule should say there is.
    """
    return profiles.FEATURED.enabled and position.featured_first


def _ranking(sort: Sort, featured_first: bool) -> str:
    """The order part of a position's rule in words."""
    if featured_first:
        return f"featured first, then {SORT_DESCRIPTIONS[sort]}"
    return f"ranked by {SORT_DESCRIPTIONS[sort]}"


@dataclass(frozen=True, slots=True)
class RolePreset:
    """What a position looks for, and what to rank the candidates for it by.

    Both come from the profiles file, which the scorer places candidates by too, so the tag a
    candidate carries and the filter a shortlist applies cannot disagree about where the
    boundaries are.
    """

    sort: Sort
    role: Role

    @property
    def label(self) -> str:
        return ROLE_LABELS[self.role]

    @property
    def band(self) -> tuple[float | None, float | None] | None:
        """The net-experience band, or None for a rung decided on more than years."""
        return ROLE_BANDS.get(self.role)

    @property
    def featured_first(self) -> bool:
        return reads_featured_first(POSITIONS[self.role])

    def describe(self) -> str:
        """The requirement in words, for a surface that has to say what it applied."""
        ranking = _ranking(self.sort, self.featured_first)
        doctorate = DOCTORATE_PHRASES.get(ROLE_LADDERS[self.role].doctorate)
        if self.band is not None:
            lower, upper = self.band
            if lower is None and upper is None:
                band = "any"
            elif lower is None:
                band = f"up to {upper:g} years"
            elif upper is None:
                band = f"over {lower:g} years"
            else:
                band = f"over {lower:g} up to {upper:g} years"
            parts = [one for one in (doctorate, f"net experience {band}") if one]
            return ", ".join([*parts, ranking])
        return _requirement(
            ROLE_LADDERS[self.role].doctorate, POSITIONS[self.role].more_than.set(), self.sort, self.featured_first
        )


def _requirement(doctorate_rule: str, needs: dict[str, float], sort: Sort, featured_first: bool) -> str:
    """A rule that is not a band of years, in words: the doctorate, each threshold, the order."""
    ranking = _ranking(sort, featured_first)
    doctorate = DOCTORATE_PHRASES.get(doctorate_rule)
    parts = [
        one for one in (doctorate, *(THRESHOLD_PHRASES[name].format(value) for name, value in needs.items())) if one
    ]
    if not parts:
        return f"anyone, {ranking}"
    said = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"{said}, {ranking}"


def describe_custom(position: CustomPosition) -> str:
    """A position of one's own's rule in words, as `RolePreset.describe` says a file position's."""
    return _requirement(position.doctorate, position.more_than.set(), position.sort, reads_featured_first(position))


#: Shortlisting rules per position, from the profiles file: each ranks by its own `sort`, within
#: the rung, so a candidate is considered against the level they are actually applying for.
ROLE_PRESETS: dict[Role, RolePreset] = {
    role: RolePreset(sort=position.sort, role=role) for role, position in POSITIONS.items()
}


def for_roles(query: SearchQuery, roles: Sequence[Role]) -> SearchQuery:
    """`query` narrowed to candidates who fit any of these rungs.

    One rung goes through `for_role`, which sets the band itself: a reviewer shortlisting for a
    single position should see the years it narrowed to, and a plain band is a simpler query than a
    predicate. Several rungs cannot be shown as one band -- they need not be adjacent, and the
    science ladder has none -- so they become `positions` and an OR in the SQL.

    The ranking comes from the first rung named, because a list has to be sorted by something and
    the first is the one the reviewer led with.
    """
    wanted = list(dict.fromkeys(roles))
    if not wanted:
        return query
    if len(wanted) == 1:
        return for_role(query, wanted[0])
    preset = ROLE_PRESETS[wanted[0]]
    return replace(
        query,
        positions=wanted,
        custom=None,
        years_min=None,
        years_max=None,
        doctorate_only=False,
        exclude_doctorate=False,
        sort=preset.sort,
        featured_first=preset.featured_first,
    )


def for_custom(query: SearchQuery, position: CustomPosition) -> SearchQuery:
    """`query` shortlisted for a position of one's own, leaving its other filters alone.

    As `for_role` does for a file position: the position's requirement replaces any years bound,
    rung or doctorate filter the caller set, because each is an answer to "which level is being
    hired for" and two answers intersect to nobody.
    """
    return replace(
        query,
        custom=position,
        positions=[],
        years_min=None,
        years_min_exclusive=False,
        years_max=None,
        doctorate_only=False,
        exclude_doctorate=False,
        sort=position.sort,
        featured_first=reads_featured_first(position),
    )


def for_role(query: SearchQuery, role: Role) -> SearchQuery:
    """`query` with the position's requirement and ranking applied, leaving its other filters alone.

    The requirement replaces any years or rung the caller set rather than intersecting with it: a
    preset is a statement about which level is being hired for, and two answers to that question
    would only produce an empty list nobody asked for.
    """
    preset = ROLE_PRESETS[role]
    doctorate = ROLE_LADDERS[role].doctorate
    if preset.band is None:
        # A rung decided on more than years has no band to show, so the stored placement is the
        # filter, exactly as for several rungs.
        return replace(
            query,
            positions=[role],
            custom=None,
            years_min=None,
            years_max=None,
            sort=preset.sort,
            featured_first=preset.featured_first,
            doctorate_only=False,
            exclude_doctorate=False,
        )
    lower, upper = preset.band
    return replace(
        query,
        years_min=lower,
        # The band starts above its lower bound, so the position below keeps the boundary.
        years_min_exclusive=lower is not None,
        years_max=upper,
        sort=preset.sort,
        featured_first=preset.featured_first,
        # The ladder's doctorate rule is part of the requirement, said as the filters that state it.
        doctorate_only=doctorate == "required",
        exclude_doctorate=doctorate == "excluded",
        # One rung, so the several-rung predicate goes. Left behind it is ANDed with this band --
        # an OR over the rungs somebody asked for *before* this one -- and two different answers to
        # "which position" almost always intersect to nobody.
        positions=[],
        custom=None,
    )
