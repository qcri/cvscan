"""What a client needs to *present* candidates, beyond the records themselves.

The positions a shortlist can be for, with the rule each applies in words, and where each candidate
works now or last worked. Both are judgements the library already makes for the CLI; serving them
here means a web client shows the same rule and the same employer rather
than re-deriving either in another language, where the two could quietly disagree.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from ...focus import FIELD_LABELS, FIELD_MEANINGS, FieldOfWork
from ...models import POSITIONS, ROLE_LADDERS, Candidate, Role
from ...scoring import (
    DEFAULT_WEIGHTS,
    GPA_FLOOR,
    GPA_NEUTRAL,
    SCORING_VERSION,
    current_or_last_employment,
    is_ongoing_role,
)
from ...search import ROLE_PRESETS, Sort
from ...services.listing import research_summary
from ..access import NarrowingDep
from ..deps import StoreDep, require_candidate
from ..schemas import CandidateLines

router = APIRouter()

#: The most ids one employment request may name: a page of candidates, with room to spare.
MOST_IDS = 500


class PositionView(BaseModel):
    """One position a shortlist can be for, as the profiles file defines it."""

    role: Role
    label: str
    ladder: str = Field(description="The ladder's own label, e.g. Engineering or Science.")
    rule: str = Field(description="What a shortlist for this position applies and how it ranks, in words.")
    sort: Sort
    research: bool = Field(description="Whether this ladder reads the published record.")
    show_employer: bool = Field(description="Whether a card at this position names where the candidate works.")
    featured_first: bool = Field(
        description="Whether this position's shortlist reads featured candidates first: its own setting, and "
        "false whenever the Featured label is turned off."
    )
    h_index_bar: int | None = None
    publications_bar: int | None = None


class FieldView(BaseModel):
    """One field of work a shortlist can leave out, as the classifier names it."""

    field: FieldOfWork
    label: str
    meaning: str = Field(description="What the classifier was asked, which is what the field means.")


class ScoringView(BaseModel):
    """The scale behind every score: each component's maximum, and how a grade becomes points."""

    version: int = Field(description="The scoring rules' version; stored scores from an older one are recomputed.")
    education: dict[str, float] = Field(description="Each education component's maximum, out of 100 in all.")
    experience: dict[str, float] = Field(description="Each experience component's maximum, out of 100 in all.")
    gpa_floor: float = Field(description="A grade at or below this fraction of its scale scores nothing.")
    gpa_neutral: float = Field(description="The grade score, out of 100, used when a CV states no grade.")


class EmploymentView(BaseModel):
    """Where a candidate works, or last worked, for the line under their name."""

    candidate_id: str
    employer: str
    ongoing: bool = Field(description="True for a role still held on the date the record was scored.")


@router.get("/positions", tags=["views"], summary="The positions a shortlist can be for, with their rules")
def positions() -> list[PositionView]:
    """Every position in the profiles file's order: ladder by ladder, lowest rung first."""
    views = []
    for role, position in POSITIONS.items():
        rule = ROLE_PRESETS[role].describe()
        ladder = ROLE_LADDERS[role]
        views.append(
            PositionView(
                role=role,
                label=position.label,
                ladder=ladder.label,
                rule=rule[:1].upper() + rule[1:] + ".",
                sort=position.sort,
                research=ladder.research,
                show_employer=position.show_employer,
                featured_first=ROLE_PRESETS[role].featured_first,
                h_index_bar=position.h_index_bar,
                publications_bar=position.publications_bar,
            )
        )
    return views


@router.get("/fields-of-work", tags=["views"], summary="The fields of work, with their labels and meanings")
def fields_of_work() -> list[FieldView]:
    """Every field in the classifier's order, so a client names them as the library does."""
    return [FieldView(field=one, label=FIELD_LABELS[one], meaning=FIELD_MEANINGS[one]) for one in FieldOfWork]


@router.get("/scoring", tags=["views"], summary="The scale behind the scores")
def scoring() -> ScoringView:
    """The weights the scorer runs with, as points, so a breakdown can show each part out of its maximum."""
    weights = DEFAULT_WEIGHTS
    points = lambda share: round(share * 100, 2)  # noqa: E731 - one line, used six times
    return ScoringView(
        version=SCORING_VERSION,
        education={
            "institution": points(weights.institution),
            "gpa": points(weights.gpa),
            "degree_level": points(weights.degree_level),
        },
        experience={
            "years": points(weights.years),
            "seniority": points(weights.seniority),
            "continuity": points(weights.continuity),
        },
        gpa_floor=GPA_FLOOR,
        gpa_neutral=GPA_NEUTRAL,
    )


def shows_employment(candidate: Candidate) -> bool:
    """Whether where this candidate works belongs on their card.

    Unless every position they fit says otherwise (`show_employer`): at Research Assistant level
    the question is what someone studied. A candidate no ladder admits is shown with it.
    """
    if not candidate.fits_roles:
        return True
    return any(POSITIONS[role].show_employer for role in candidate.fits_roles)


def employment_of(candidate: Candidate) -> EmploymentView | None:
    """The role the card names, or None when it names none. Internships never stand in."""
    if not shows_employment(candidate):
        return None
    role = current_or_last_employment(candidate.cv, today=candidate.scored_as_of)
    if role is None or not role.employer:
        return None
    return EmploymentView(
        candidate_id=candidate.id,
        employer=role.employer,
        ongoing=is_ongoing_role(role, today=candidate.scored_as_of),
    )


@router.get("/employment", tags=["views"], summary="Where each candidate works now, or last worked")
def employment(
    store: StoreDep,
    narrowing: NarrowingDep,
    ids: Annotated[list[str], Query(alias="id", description="Candidate ids; repeatable.", max_length=MOST_IDS)],
) -> list[EmploymentView]:
    """One entry per id that has an employer worth showing; ids unknown or with none are omitted.

    A batch rather than a field on the record: "current" is a judgement about dates against the
    day the record was scored, made by the scorer's own rule, and a page of cards asks once.
    """
    found = []
    for candidate_id in dict.fromkeys(ids):
        if narrowing.hides(candidate_id):
            continue
        candidate = store.get(candidate_id)
        if candidate is not None and (view := employment_of(candidate)) is not None:
            found.append(view)
    return found


@router.get(
    "/candidates/{candidate_id}/lines", tags=["views"], summary="Lines about a candidate, worded by the library"
)
def candidate_lines(candidate_id: str, store: StoreDep) -> CandidateLines:
    """What the detail view says in words beyond the record: for now, the research rung's summary
    (`services.listing.research_summary`), so the bars and the rung are the library's, not a copy."""
    return CandidateLines(research_summary=research_summary(require_candidate(store, candidate_id)))
