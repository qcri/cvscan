"""How a page of candidates is summarised for a reviewer: the table and its CSV, where each one
works, the line explaining a scientist's rung, and the groups a chat can be about.

Pure functions of `Candidate` records: no store, no model, nothing drawn. Lifted out of the former
UI so every client of the API reaches the same answers to "which columns does the CSV carry", "is
the employer worth showing" and "who counts as Featured in a chat picker". The group names are the
ones `profiles.RESERVED_LABELS` keeps a position's label from taking.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping, Sequence

from .. import profiles
from ..models import NOT_ASSESSED, POSITIONS, ROLE_LABELS, Candidate, Role, source_label
from ..profiles import label_key
from ..scoring import current_or_last_employment, is_ongoing_role

#: The table's columns, in order. The CSV a reviewer sends on is the same table.
TABLE_COLUMNS = (
    "name",
    "institution",
    "employer",
    "world_rank",
    "gpa_fraction",
    "degree",
    "tags",
    "featured",
    "fits",
    "h_index",
    "publications",
    "ai_years",
    "leadership_years",
    "net_years_experience",
    "education_score",
    "experience_score",
    "skills",
    "email",
    "source",
)


def table_columns() -> tuple[str, ...]:
    """`TABLE_COLUMNS` as this deployment has them: without `featured` when the label is turned off."""
    if profiles.FEATURED.enabled:
        return TABLE_COLUMNS
    return tuple(column for column in TABLE_COLUMNS if column != "featured")


#: The chat picker's two cross-cutting groups, after the positions themselves.
FEATURED_GROUP = "Featured"
NO_POSITION_GROUP = "No open position"
#: The group that is every candidate offered. First, because "all of them" is the most common
#: thing to want and reading past nine positions to find it is not obvious.
EVERYONE_GROUP = "Everyone"


def shows_employment(candidate: Candidate) -> bool:
    """Whether where this candidate works belongs on the overview line.

    Unless every position they fit says otherwise (`show_employer` in the profiles file): at
    Research Assistant level the question is what someone studied, but a scientist's employer is as
    much the headline as an engineer's -- a lab, a university or a company, and which of the three
    matters. A candidate no ladder admits is shown with it too: where they work is still worth
    knowing.
    """
    if not candidate.fits_roles:
        return True
    return any(POSITIONS[role].show_employer for role in candidate.fits_roles)


def shown_employment(candidate: Candidate) -> tuple[str, bool] | None:
    """Where this candidate works or last worked, and whether they still do -- or None when that
    does not belong on their overview (see `shows_employment`) or the record names no employer.

    Internships never stand in for it. "Still there" and "last there" are told apart because which
    it is changes what the line tells a reviewer, and the record already knows.
    """
    if not shows_employment(candidate):
        return None
    role = current_or_last_employment(candidate.cv, today=candidate.scored_as_of)
    if role is None or not role.employer:
        return None
    return role.employer, is_ongoing_role(role, today=candidate.scored_as_of)


def employer_column(candidate: Candidate) -> str:
    """The table's plain-text employer: the name, `(last)` after one they have left, else empty."""
    shown = shown_employment(candidate)
    if shown is None:
        return ""
    employer, ongoing = shown
    return employer if ongoing else f"{employer} (last)"


def table_row(candidate: Candidate, tags: Sequence[str] = ()) -> dict[str, object]:
    """One candidate as a row of the table, keyed by `TABLE_COLUMNS`."""
    fraction = candidate.representative_gpa
    on_research_ladder = candidate.research_role is not None
    return {
        "name": candidate.display_name,
        "institution": candidate.primary_institution,
        # Beside the institution in the table too, and so in the CSV a reviewer sends on.
        "employer": employer_column(candidate),
        # None, not a placeholder, for an unranked institution: the cell is left empty.
        "world_rank": candidate.best_world_rank,
        "gpa_fraction": round(fraction, 3) if fraction is not None else None,
        "degree": candidate.best_degree_level.value,
        "tags": ", ".join(tags),
        # The reasons rather than a flag: a column of "Google" and "MIT (#1)" is worth reading down.
        "featured": ", ".join(candidate.featured_for),
        "fits": " / ".join(ROLE_LABELS[role] for role in candidate.fits_roles),
        "h_index": candidate.effective_h_index,
        "publications": candidate.cv.publications_count,
        # The two numbers a research rung is decided on, for the candidates that have a rung. Blank
        # for everyone else: nothing on the engineering ladder is decided by them.
        # "not assessed" rather than 0.0 for a CV read before its roles were judged for either.
        "ai_years": (candidate.ai_years if candidate.ai_work_assessed else NOT_ASSESSED)
        if on_research_ladder
        else None,
        "leadership_years": (candidate.leadership_years if candidate.leading_assessed else NOT_ASSESSED)
        if on_research_ladder
        else None,
        "net_years_experience": candidate.years_experience,
        "education_score": candidate.education_score.total,
        "experience_score": candidate.experience_score.total,
        "skills": ", ".join(candidate.cv.skills),
        "email": candidate.cv.email,
        # Not a filename, because there is no file: a column reading "Layla Haddad" under the
        # heading "source" would say the record came from the person it is about.
        "source": "web search — no CV" if candidate.from_search else source_label(candidate.source_path),
    }


def table_rows(
    candidates: Iterable[Candidate], tags: Mapping[str, Sequence[str]] | None = None
) -> list[dict[str, object]]:
    """The table for these candidates, with each one's own tags from `tags` (by candidate id)."""
    return [table_row(candidate, (tags or {}).get(candidate.id, ())) for candidate in candidates]


def to_csv(rows: Iterable[Mapping[str, object]]) -> str:
    """Rows from `table_rows` as CSV text, header first. A missing value is an empty cell."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=table_columns(), lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _bar(bar: int | None) -> str:
    """A position's expected figure beside the candidate's, when the profiles file sets one."""
    return f" (bar {bar})" if bar is not None else ""


def ladder_years(candidate: Candidate) -> str:
    """The two figures a research rung is decided on, as words: "7.2 yrs of AI work, 5.8 leading",
    with "not assessed" for one no role of the CV was judged for."""
    ai = f"{candidate.ai_years:.1f} yrs of AI work" if candidate.ai_work_assessed else f"AI work {NOT_ASSESSED}"
    leading = f"{candidate.leadership_years:.1f} leading" if candidate.leading_assessed else f"leading {NOT_ASSESSED}"
    return f"{ai}, {leading}"


def research_summary(candidate: Candidate) -> str:
    """Why a scientist sits at this rung, and how their published record reads against its bars.

    Both halves are the useful part: the AI and leading years are what chose the rung, and
    "h-index 18 (bar 30)" tells a reviewer how far off the mark a candidate is, which the Featured
    badge alone cannot, since it says nothing when the bar is missed. Empty for anyone off the
    research ladder, where none of this applies.
    """
    rung = candidate.research_role
    if rung is None:
        return ""
    origin = f" via {candidate.scholar_source}" if candidate.h_index_from_register else ""
    position = POSITIONS[rung]
    stated = [
        f"h-index {candidate.effective_h_index}{origin}{_bar(position.h_index_bar)}"
        if candidate.effective_h_index is not None
        else "",
        f"{candidate.cv.publications_count} publications{_bar(position.publications_bar)}"
        if candidate.cv.publications_count is not None
        else "",
    ]
    said = " · ".join(part for part in stated if part)
    # The rung's own basis first: it is what a reviewer questioning the tag wants, and the two
    # numbers are what separate this rung from the one above it.
    ladder = f"{ROLE_LABELS[rung]} — {ladder_years(candidate)}"
    if not said:
        return f"{ladder}. The CV states neither an h-index nor a publication count."
    return f"{ladder} · {said}"


def candidate_groups(
    candidates: Sequence[Candidate], saved: Mapping[str, list[str]] | None = None
) -> dict[str, list[str]]:
    """The groups these candidates fall into, each with the ids in it, for picking who a chat is
    about.

    `EVERYONE_GROUP` first, then the positions they carry in the ladders' own order, then Featured
    and No open position. Built from the candidates themselves rather than from the ladder, so a
    position nobody matches is not offered and every group has somebody in it. `fits_roles` is the
    same tag the cards show, so what a reviewer picks is what they were just reading. Empty for no
    candidates.

    `saved` is each saved position's label with the ids it shortlists (`services.positions.saved_groups`),
    listed after the file's positions. A label that is already a group's is skipped rather than merged.

    No Featured group when the profiles file turns the label off.
    """
    groups: dict[str, list[str]] = {}
    featured = profiles.FEATURED.enabled
    for candidate in candidates:
        for role in candidate.fits_roles:
            groups.setdefault(ROLE_LABELS[role], []).append(candidate.id)
        if featured and candidate.featured:
            groups.setdefault(FEATURED_GROUP, []).append(candidate.id)
        if not candidate.fits_roles:
            groups.setdefault(NO_POSITION_GROUP, []).append(candidate.id)
    order = [ROLE_LABELS[role] for role in Role] + [FEATURED_GROUP, NO_POSITION_GROUP]
    taken = {label_key(name) for name in [EVERYONE_GROUP, *order]}
    mine = {name: ids for name, ids in (saved or {}).items() if ids and label_key(name) not in taken}
    # The saved positions after the file's, and before Featured and No open position.
    order = [*order[:-2], *mine, *order[-2:]]
    groups.update(mine)
    listed = {name: groups[name] for name in order if name in groups}
    return {EVERYONE_GROUP: [candidate.id for candidate in candidates], **listed} if candidates else {}
