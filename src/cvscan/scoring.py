"""Derived metrics: years of experience, education score, experience score.

Design notes:

* Scores are 0-100 and are a weighted sum of named components, so every number a
  reviewer sees can be traced back to a component and a CV field.
* Missing CV data resolves to a documented **neutral** default rather than zero, and
  every substitution is recorded in `ScoreBreakdown.notes`. A CV that omits GPA should
  not rank below one that reports a bad GPA.
* Institution rank enters through coarse bands, so approximate ranks are good enough.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from . import profiles
from .employers import EmployerTable
from .employers import load_table as load_employers
from .models import (
    DEGREE_ORDER,
    POSITIONS,
    ROLE_LABELS,
    SENIORITY_ORDER,
    Candidate,
    DegreeLevel,
    Discipline,
    Education,
    ExperienceItem,
    ExtractedCV,
    IntegrityFlag,
    Role,
    ScoreBreakdown,
    Sector,
    Seniority,
    UniversityMatch,
    best_h_index,
    highest_degree,
    holds_doctorate,
    is_ongoing,
    year_month,
)
from .profiles import FEATURED_MORE_THAN_MONTHS, PROFILES, Featured, Measures
from .profiles import FEATURED_RANK as FEATURED_RANK
from .scholar.models import ScholarRecord

#: (inclusive rank ceiling, score). Rank precision beyond the band edge is irrelevant.
RANK_BANDS: tuple[tuple[int, float], ...] = (
    (5, 100.0),
    (10, 98.0),
    (25, 95.0),
    (50, 90.0),
    (100, 85.0),
    (200, 78.0),
    (300, 71.0),
    (500, 63.0),
    (800, 55.0),
    (1200, 48.0),
)
#: Ranked below the last band.
RANK_BEYOND_BANDS = 44.0
#: Institution absent from the ranking table. Even the bundled table holds only about 3,000 of
#: the world's ~25,000 institutions, so "unmatched" overwhelmingly means "not listed here" rather
#: than "poor". It must therefore sit ABOVE `RANK_BEYOND_BANDS`: scoring an unlisted institution
#: below one known to rank 5000th would penalize candidates for the table's coverage.
#: The value is what a real institution ranked around 1000 would score.
RANK_UNMATCHED = 50.0

DEGREE_SCORES: dict[DegreeLevel, float] = {
    DegreeLevel.doctorate: 100.0,
    DegreeLevel.masters: 85.0,
    DegreeLevel.bachelors: 70.0,
    DegreeLevel.associate: 50.0,
    DegreeLevel.diploma: 40.0,
    DegreeLevel.secondary: 25.0,
    DegreeLevel.other: 20.0,
}

SENIORITY_SCORES: dict[Seniority, float] = {
    Seniority.executive: 100.0,
    Seniority.director: 95.0,
    Seniority.manager: 88.0,
    Seniority.lead: 85.0,
    Seniority.senior: 78.0,
    Seniority.mid: 60.0,
    Seniority.junior: 42.0,
    Seniority.intern: 25.0,
    Seniority.unknown: 50.0,
}

#: A grade at or below this fraction of the scale scores 0; 1.0 scores 100.
GPA_FLOOR = 0.60
#: Stand-in when the CV reports no grade anywhere.
GPA_NEUTRAL = 55.0
#: Stand-in when no role carries parseable dates.
CONTINUITY_NEUTRAL = 60.0
#: Years of experience at which the years component reaches ~63% of its ceiling.
YEARS_TAU = 6.5
#: Internship months count at this weight toward years of experience.
INTERNSHIP_WEIGHT = 0.5
#: Bumped whenever a change here makes stored scores stale -- a new weight, a changed curve, or a
#: rule like the study discount below. A store records the version it was written with, so rows
#: from an older build are recomputed rather than ranked against rows from a newer one.
SCORING_VERSION = 29

#: What a month of work counts for when the candidate was studying at the same time. Working
#: through a degree is real, but it is not a year of full-time practice, so the reported figure
#: is *net* experience: overlapping months at a tenth, the rest in full.
STUDY_OVERLAP_CREDIT = 0.1
#: The Featured label's rule is set in the profiles file (`featured`; see `profiles.Featured`). By
#: default a degree from an institution ranked `FEATURED_RANK` or better, or a long enough role at an
#: employer in the bundled top-employer table, earns it. It changes no score: featured CVs are read
#: first, and 60 is where "world top tier" stops being arguable.
#: The h-index and publication count expected at each rung are set per position in the profiles
#: file (`h_index_bar`, `publications_bar`; see `profiles`). A rung with an h-index bar is judged on
#: how its published work was received: there the index is the *only* route to the Featured label
#: and a requirement for it -- no index from the CV or from the candidate's ORCID means no featured
#: CV, however the rest of it reads (see `featured_reasons`). The publication bar is shown beside the
#: count and decides nothing: volume is what a CV says about itself, and a long list of papers
#: nobody cites is not a strong record.


def h_index_bar(roles: list[Role]) -> tuple[Role, int] | None:
    """The lowest h-index bar among these positions, with the position that sets it.

    The lowest, because Featured is a reading order rather than a verdict: a candidate who clears
    the bar of any position they are a candidate for is worth reading first for that one.
    """
    bars = [(role, bar) for role in roles if (bar := POSITIONS[role].h_index_bar) is not None]
    return min(bars, key=lambda pair: pair[1]) if bars else None


def needs_an_index(candidate: Candidate) -> bool:
    """Whether a lookup could still change this candidate's Featured label.

    True for a position with an h-index bar while the index in force has not reached it -- with
    no index at all, or with one the CV states below the bar, since a register that has caught up
    with a paper the CV predates would settle it. The one statement of when it is worth asking, so
    ingest, a rescore and a backfill all ask about the same candidates.

    False for positions without one: nothing there is decided by an index, so asking would be a request made
    for nothing.
    """
    if (bar := h_index_bar(candidate.fits_roles)) is None:
        return False
    reached = candidate.effective_h_index
    return reached is None or reached < bar[1]


#: Months at a top employer before the label is earned, by default (`employer_more_than_months` in
#: the profiles file), counting that employer's non-internship roles together so a promotion does
#: not read as two short stints. Strictly more than a year: an internship or a few months says
#: someone passed an interview, while staying says the work held up. Internships never count,
#: however long -- that is what makes them internships.
FEATURED_MIN_MONTHS = FEATURED_MORE_THAN_MONTHS
#: Lowest degree level whose institution and grade may drive the education score.
MINIMUM_SCORING_DEGREE_INDEX = DEGREE_ORDER.index(DegreeLevel.associate)


@dataclass(frozen=True, slots=True)
class Weights:
    """Component weights. Each group must sum to 1.0."""

    institution: float = 0.45
    gpa: float = 0.35
    degree_level: float = 0.20

    years: float = 0.55
    seniority: float = 0.25
    continuity: float = 0.20

    def __post_init__(self) -> None:
        for group, total in (
            ("education", self.institution + self.gpa + self.degree_level),
            ("experience", self.years + self.seniority + self.continuity),
        ):
            if abs(total - 1.0) > 1e-9:
                raise ValueError(f"{group} weights must sum to 1.0, got {total}")


DEFAULT_WEIGHTS = Weights()


# --------------------------------------------------------------------------- dates


@dataclass(frozen=True, slots=True)
class MonthSpan:
    """Half-open span of whole months since year 0, used for merging role date ranges."""

    start: int
    end: int


def _to_months(value: str | None, *, today: date, default_month: int) -> int | None:
    """A date field as a month count, or None if it is not a date at all.

    What counts as a date, and what counts as "still running", are defined with the schema in
    `models`; the arithmetic and the meaning of "today" belong here.
    """
    if is_ongoing(value):
        return today.year * 12 + today.month
    parsed = year_month(value, default_month=default_month)
    return None if parsed is None else parsed[0] * 12 + parsed[1]


def _merged_months(spans: list[MonthSpan]) -> int:
    """Total months covered by `spans`, counting overlap once."""
    total = 0
    end_of_run = -1
    for span in sorted(spans, key=lambda s: s.start):
        start = max(span.start, end_of_run)
        if span.end > start:
            total += span.end - start
        end_of_run = max(end_of_run, span.end)
    return total


def _education_spans(cv: ExtractedCV, *, today: date) -> list[MonthSpan]:
    """Month spans covered by study, from the year-granularity dates CVs give for degrees."""
    spans: list[MonthSpan] = []
    for edu in cv.education:
        # Degrees only. These spans are *subtracted* from professional experience, so a postdoc
        # listed in an education section is discounted from the career it actually is -- the same
        # entry that was lending the host university's ranking to the score, costing the candidate
        # twice from one mislabelled line.
        if edu.start_year is None or not edu.conferred_degree:
            continue
        end_year = today.year if edu.in_progress and edu.end_year is None else edu.end_year
        if end_year is None or end_year < edu.start_year:
            continue
        # January of the start year through December of the end year, exclusive end.
        spans.append(MonthSpan(edu.start_year * 12 + 1, end_year * 12 + 13))
    return spans


def _overlap_months(spans: list[MonthSpan], others: list[MonthSpan]) -> int:
    """Months covered by both sets, each counted once.

    By inclusion-exclusion over the merged totals, so overlapping spans within either set do
    not inflate the answer.
    """
    return _merged_months(spans) + _merged_months(others) - _merged_months(spans + others)


def _spans(cv: ExtractedCV, *, today: date, internships: bool) -> list[MonthSpan]:
    """Month spans for the matching roles. Roles whose dates cannot be used are dropped;
    `undatable_roles` reports how many, so the caller can say so rather than silently
    understating someone's experience."""
    spans: list[MonthSpan] = []
    for role in cv.experience:
        if role.is_internship is not internships:
            continue
        span = _role_span(role, today=today)
        if span is not None:
            spans.append(span)
    return spans


def _role_span(role: ExperienceItem, *, today: date) -> MonthSpan | None:
    """The months a role covers, as a half-open span.

    The end month is inclusive on a CV ("to March 2020" means March was worked), so the
    exclusive span end is one month later. Without that, a one-month role would measure
    zero and every duration would be short by a month.
    """
    start = _to_months(role.start, today=today, default_month=1)
    if start is None:
        return None
    # `ExperienceItem` has already cleared `is_current` on any role with a real end date, so
    # the two cannot contradict each other here; `end: "present"` arrives unparseable and falls
    # through to the current-role branch below.
    end = _to_months(role.end, today=today, default_month=12)
    if end is None:
        if not role.is_current:
            # A finished role with no usable end date carries no duration information.
            return None
        end = today.year * 12 + today.month
    # A contract that runs to 2027 is not 2027 minus today of experience already earned: months
    # that have not happened yet are not experience, whoever wrote the date.
    end = min(end, today.year * 12 + today.month)
    if end < start:
        # The CV contradicts itself; keep the role listed but contribute no duration.
        return None
    return MonthSpan(start, end + 1)


def is_ongoing_role(role: ExperienceItem, *, today: date) -> bool:
    """Whether the candidate holds this role as of `today`.

    The one answer to that question in this codebase: the score, the `current_role_only` filter,
    the stored index and every "present" label go through here, so they cannot disagree. Dates
    decide when the CV gives usable ones, and `is_current` only speaks when they do not --
    extractions do set a real end date and `is_current: true` on the same role, and a date that
    has passed is the more specific statement.
    """
    now = today.year * 12 + today.month
    start = year_month(role.start, default_month=1)
    if start is not None and start[0] * 12 + start[1] > now:
        return False  # an agreed start that has not arrived is not a role being held
    if is_ongoing(role.end):
        return True  # "present"
    end = year_month(role.end, default_month=12)
    if end is not None:
        # `>=`, because an end month is inclusive on a CV, as it is in `_role_span`: a role
        # ending this month is still being worked this month.
        return end[0] * 12 + end[1] >= now
    return role.is_current


def current_or_last_employment(cv: ExtractedCV, *, today: date | None = None) -> ExperienceItem | None:
    """The role the candidate holds now, or the most recent one they held.

    Internships are left out: "where do they work" is a question about a career, and a summer at a
    company is not the answer to it. A role still running wins over any finished one, and among
    finished roles the latest end date wins. When no role carries usable dates, the first
    non-internship on the CV stands in -- CVs are written newest first, and that convention is
    better than no answer.
    """
    reference = today or date.today()
    roles = [role for role in cv.experience if not role.is_internship]
    if not roles:
        return None
    ongoing = [role for role in roles if is_ongoing_role(role, today=reference)]
    dated = [(span.end, role) for role in (ongoing or roles) if (span := _role_span(role, today=reference))]
    if dated:
        return max(dated, key=lambda pair: pair[0])[1]
    return (ongoing or roles)[0]


def undatable_roles(cv: ExtractedCV, *, today: date) -> int:
    """Roles whose dates could not be turned into a usable span."""
    return sum(1 for role in cv.experience if _role_span(role, today=today) is None)


@dataclass(frozen=True, slots=True)
class ExperienceYears:
    """Years of experience, before and after the discount for time spent studying."""

    #: Every month worked, counted once, internship months at `INTERNSHIP_WEIGHT`.
    gross: float
    #: The part of `gross` that ran alongside a degree, and so counts at `STUDY_OVERLAP_CREDIT`.
    overlapping: float
    #: What the candidate is credited with: `gross` with `overlapping` discounted.
    net: float


def experience_years(cv: ExtractedCV, *, today: date | None = None) -> ExperienceYears:
    """Measure experience once, in the three forms the score and its explanation need.

    A month is counted once however many roles cover it, at full weight if any real job covers
    it and at `INTERNSHIP_WEIGHT` if only an internship does -- so a job and an internship held
    in the same month are one month, not one and a half. Months that ran alongside a degree keep
    only `STUDY_OVERLAP_CREDIT` of their weight: working through a degree is real, but it is not
    a year of full-time practice.

    Falls back to a total the CV states explicitly when no role has usable dates. That number
    carries no dates, so there is nothing to compare against study and nothing to discount.
    """
    today = today or date.today()
    jobs = _spans(cv, today=today, internships=False)
    internships = _spans(cv, today=today, internships=True)
    worked = jobs + internships
    studied = _education_spans(cv, today=today)

    job_months = _merged_months(jobs)
    # Months an internship covers that no real job also covers, so neither is counted twice.
    internship_months = _merged_months(worked) - job_months
    if job_months == 0 and internship_months == 0:
        stated = max(cv.stated_years_experience or 0.0, 0.0)
        return ExperienceYears(gross=stated, overlapping=0.0, net=stated)

    job_studied = _overlap_months(jobs, studied)
    # Same subtraction, on the study-time slice: (worked ∩ study) splits into the part the jobs
    # cover and the part only the internships cover.
    internship_studied = _overlap_months(worked, studied) - job_studied

    gross = job_months + INTERNSHIP_WEIGHT * internship_months
    overlapping = job_studied + INTERNSHIP_WEIGHT * internship_studied
    net = gross - (1.0 - STUDY_OVERLAP_CREDIT) * overlapping
    return ExperienceYears(
        gross=round(gross / 12.0, 2),
        overlapping=round(overlapping / 12.0, 2),
        net=round(net / 12.0, 2),
    )


def _years_of(cv: ExtractedCV, matching: Callable[[ExperienceItem], bool], *, today: date) -> float:
    """Years covered by the roles `matching` accepts, counted the way gross experience is counted.

    A month is one month however many of those roles cover it, and a month only an internship
    covers counts at `INTERNSHIP_WEIGHT` -- the same arithmetic as `experience_years`, restricted
    to a subset of the roles, so "years of AI work" and "years of experience" are the same kind of
    number and can be compared against each other. No study discount, for the reason
    `science_years` gives: these figures are read on the research ladder.
    """
    jobs: list[MonthSpan] = []
    internships: list[MonthSpan] = []
    for role in cv.experience:
        if not matching(role):
            continue
        if (span := _role_span(role, today=today)) is not None:
            (internships if role.is_internship else jobs).append(span)
    job_months = _merged_months(jobs)
    # Months an internship covers that no real role also covers, so neither is counted twice.
    internship_months = _merged_months(jobs + internships) - job_months
    return round((job_months + INTERNSHIP_WEIGHT * internship_months) / 12.0, 2)


def ai_years(cv: ExtractedCV, *, today: date | None = None) -> float:
    """Years of work whose subject was artificial intelligence.

    What the research rungs above the first one are decided on. The flag is set per role by the
    extraction, because "was this AI work?" is a reading of the role's own words -- a title saying
    "Research Scientist" and a summary about protein folding with a transformer is AI work, and
    "Software Engineer, ML platform" may or may not be -- and a keyword list would answer it
    confidently and wrongly. A role the document does not settle counts as not AI: the ladder asks
    for evidence of ten years of it, and an unread role is not evidence.
    """
    return _years_of(cv, lambda role: role.ai_work is True, today=today or date.today())


def leadership_years(cv: ExtractedCV, *, today: date | None = None) -> float:
    """Years spent in a leading role, whatever the subject.

    The second half of what a Principal Scientist is: the rung is a research lead, so ten years of
    AI on its own does not reach it.
    """
    return _years_of(cv, is_leadership_role, today=today or date.today())


def is_leadership_role(role: ExperienceItem) -> bool:
    """Whether this role was a leading one -- people or a research group reporting to the holder.

    Asked of the extraction per role rather than inferred from the seniority ladder, because the
    ladder is a reading of a *title* and the titles on these CVs do not line up with it: a
    Professor holding a chair and supervising six doctoral students leads a research group while
    the ladder may place the title below `lead`, and "Lead Engineer" can be an individual
    contributor. The gate this feeds -- more than five years leading, for a Principal Scientist --
    is decided at exactly those boundaries.

    A role the document does not settle counts as not leading, the same benefit of the doubt
    `ai_years` gives: the rung asks for evidence of five years of it, and an unread role is not
    evidence. That includes a record extracted before the flag existed -- deliberately, rather than
    falling back to the seniority ladder for those: two rules answering one question would let a CV
    take leadership years from whichever rule was kinder to each role, and a record too old to carry
    this flag is too old to carry `ai_work` either, which already places it on the first rung.
    """
    return role.leads is True


def net_years_of_experience(cv: ExtractedCV, *, today: date | None = None) -> float:
    """Net years of experience -- the figure the score, the sort and the filters all use."""
    return experience_years(cv, today=today).net


# -------------------------------------------------------------------------- education


def gpa_fraction(edu: Education) -> float | None:
    """Grade as a 0-1 fraction of its scale, from whichever fields the CV supplied."""
    if edu.gpa_value is not None and edu.gpa_scale and edu.gpa_scale > 0:
        return min(max(edu.gpa_value / edu.gpa_scale, 0.0), 1.0)
    if edu.gpa_fraction is not None:
        return min(max(edu.gpa_fraction, 0.0), 1.0)
    return None


def best_world_rank(cv: ExtractedCV, matches: list[UniversityMatch]) -> int | None:
    """Best rank among the institutions of qualifying degrees, or None if none resolved.

    Best-of rather than highest-degree-only: an elite bachelor's is real signal even when
    the later degree is from elsewhere. Restricting to qualifying degrees is what stops a
    short certificate from carrying an institution's rank into the score.
    """
    qualifying = set(id(e) for e in qualifying_education(cv))
    ranks = [
        match.world_rank
        for edu, match in zip(cv.education, matches, strict=False)
        if id(edu) in qualifying and match.world_rank is not None
    ]
    return min(ranks) if ranks else None


def top_employer_tenure(cv: ExtractedCV, employers: EmployerTable, *, today: date) -> dict[str, int]:
    """Months of real employment per matched top employer, longest-serving name kept once.

    Internships are left out entirely and the rest of one employer's roles are merged, so two
    overlapping titles at one company are one tenure and a promotion is not two short stints. A
    role whose dates cannot be read carries no duration and so contributes nothing -- the same
    treatment the experience score gives it.
    """
    spans: dict[str, list[MonthSpan]] = {}
    for role in cv.experience:
        if role.is_internship:
            continue
        name = employers.match(role.employer or "")
        span = _role_span(role, today=today)
        if name is not None and span is not None:
            spans.setdefault(name, []).append(span)
    return {name: _merged_months(found) for name, found in spans.items()}


def featured_reasons(
    cv: ExtractedCV,
    matches: list[UniversityMatch],
    employers: EmployerTable,
    *,
    today: date | None = None,
    scholar: ScholarRecord | None = None,
    profile: ResearchProfile | None = None,
    rule: Featured | None = None,
) -> list[str]:
    """Why this CV is featured, in the order a reviewer would want to read it.

    `rule` is the profiles file's `featured` block, the one in force when not given. Turned off, no
    CV is featured; a route set to null is skipped, and the rest are read as below.

    Institutions come from the same qualifying-degree set the score uses, so a weekend certificate
    from a top-60 university does not feature a candidate. Employers are matched on every role,
    internships included: an internship at one of these is still a signal that someone passed
    their bar. Each reason names what matched, so the label can be questioned rather than trusted.

    A CV whose education scores zero is never featured, for either reason it can be: the label
    exists to move a CV to the top of a shortlist, and neither a candidate who did not study the
    field nor one who has never worked outside a university belongs there on the strength of where
    they studied.

    **Where a position sets an h-index bar, the h-index decides it.** A candidate at such a rung is
    featured only if their h-index is known and has reached the bar for their own rung -- not on where the
    doctorate was taken, not on a publication count, and not at all when no h-index can be had from
    the CV or from their ORCID. Published volume is what a CV states about itself; the index is the
    one measure of the work's reception, so a research post that cannot see it is not looking at a
    featured candidate. The other reasons are still listed once that bar is cleared, because they
    are still why a reviewer reads this one first.
    """
    rule = rule or profiles.FEATURED
    if not rule.enabled or not education_is_in_field(cv) or experience_is_academic_only(cv):
        return []
    today = today or date.today()
    # Measured here only when the caller has not measured it already: the scorer places every
    # candidate on the research ladder anyway, and walking all their dates twice for one label is
    # work nobody asked for.
    reasons: list[str] = []
    roles = (profile or research_profile(cv, today=today)).roles
    if (barred := h_index_bar(roles)) is not None:
        # Against their own rung, not a single number for everyone: an h-index of 12 is strong for
        # someone three years past a doctorate and thin for a Principal, and the bar says which.
        rung, bar = barred
        h_index, from_register = best_h_index(cv.h_index, scholar.h_index if scholar else None)
        if h_index is not None and h_index >= bar:
            origin = f" via {scholar.source}" if from_register and scholar else ""
            reasons.append(f"h-index {h_index}{origin} ({ROLE_LABELS[rung]} bar: {bar})")
        elif all(POSITIONS[role].h_index_bar is not None for role in roles):
            # A requirement only where every position they fit sets one. A candidate who also fits
            # a position without a bar is read first for that one on the ordinary grounds below.
            return []
    if (top := rule.institution_rank) is not None:
        qualifying = {id(e) for e in qualifying_education(cv)}
        for edu, match in zip(cv.education, matches, strict=False):
            rank = match.world_rank
            if id(edu) in qualifying and rank is not None and rank <= top and match.matched_name:
                reasons.append(f"{match.matched_name} (#{rank})")
    if (least := rule.employer_more_than_months) is not None:
        for name, months in top_employer_tenure(cv, employers, today=today).items():
            if months > least:
                # The tenure is named too: it is the half of this reason a reviewer would otherwise
                # have to go and check, and it is what separates a job from an internship.
                reasons.append(f"{name} ({months / 12:.1f} yrs)")
    # De-duplicated on the way out: two degrees from one university are one reason to feature it.
    return list(dict.fromkeys(reasons))


def rank_score(world_rank: int | None) -> float:
    if world_rank is None:
        return RANK_UNMATCHED
    for ceiling, score in RANK_BANDS:
        if world_rank <= ceiling:
            return score
    return RANK_BEYOND_BANDS


def qualifying_education(cv: ExtractedCV) -> list[Education]:
    """Education entries that may drive the score, highest degree first.

    Short awards below a full degree are excluded: a two-week certificate from an elite
    institution should not lend that institution's rank to the candidate's score.
    """
    qualifying = [
        e
        for e in cv.education
        # A postdoc is not a degree, and the institution of a degree is what lends its ranking to
        # the score. One real CV listed a Stanford postdoc in its education section and was scored
        # as though Stanford had awarded it a doctorate, ahead of the university that actually did.
        if e.conferred_degree and DEGREE_ORDER.index(e.degree_level) >= MINIMUM_SCORING_DEGREE_INDEX
    ]
    return sorted(qualifying, key=lambda e: DEGREE_ORDER.index(e.degree_level), reverse=True)


def representative_gpa(cv: ExtractedCV) -> tuple[float | None, str | None]:
    """The grade the score uses: from the highest degree that reports one.

    Walking down from the highest degree rather than taking the best grade anywhere keeps
    the figure defensible -- a strong grade from an earlier, easier programme cannot stand
    in for a missing grade on the terminal degree.
    """
    for edu in qualifying_education(cv):
        if (fraction := gpa_fraction(edu)) is not None:
            return fraction, edu.institution
    return None, None


#: Discipline families that satisfy the education requirement: computing, plus mathematics, which
#: is close enough to the work to count. Software engineering, AI, data science, information
#: systems, cybersecurity and computer engineering all classify as `computing`.
IN_FIELD_DISCIPLINES = frozenset({Discipline.computing, Discipline.mathematics})


def in_field_degrees(cv: ExtractedCV) -> list[Education]:
    """Qualifying degrees in a computing-related field.

    One is enough: a candidate with a computing bachelor's and an economics master's studied
    computing, and the second degree does not undo the first. Degrees below a full one are not
    counted -- a short certificate is not a claim about what someone studied -- and a degree the
    extraction could not classify counts for nobody either way.
    """
    return [edu for edu in qualifying_education(cv) if edu.discipline in IN_FIELD_DISCIPLINES]


def out_of_field_degrees(cv: ExtractedCV) -> list[Education]:
    """Qualifying degrees classified as something other than a computing-related field.

    Reported in the breakdown of a CV that has *no* computing-related degree, to name what it has
    instead. On a CV that has one, these are simply the candidate's other subjects.
    """
    return [
        edu
        for edu in qualifying_education(cv)
        if edu.discipline is not None and edu.discipline not in IN_FIELD_DISCIPLINES
    ]


def doctorate_in_field(cv: ExtractedCV) -> Education | None:
    """The candidate's computing-related doctorate, if they have one.

    The entry ticket for the science ladder: a Scientist post is for someone who *has done* a
    doctorate in the field, so neither someone without one nor someone part-way through one is a
    candidate for those positions. Mathematics counts
    alongside computing, the same as it does for the education requirement -- a maths PhD doing
    machine learning is a research scientist by any reading.
    """
    for education in qualifying_education(cv):
        if (
            education.degree_level is DegreeLevel.doctorate
            and not education.in_progress
            and education.discipline in IN_FIELD_DISCIPLINES
        ):
            return education
    return None


def science_years(cv: ExtractedCV, *, today: date | None = None) -> float:
    """The years the science ladder counts: every month worked, without the study discount.

    Net experience discounts months that ran alongside a degree to a tenth, because working through
    a taught degree is not a year of full-time practice. A doctorate is the opposite case: those
    years *are* the research career, and discounting them put a candidate with fifty-eight
    publications and thirteen years in labs at the bottom rung of a ladder built for him. So the
    engineering ladder keeps the discount and this one does not.
    """
    return experience_years(cv, today=today).gross


@dataclass(frozen=True, slots=True)
class ResearchProfile:
    """What the research ladder reads off a CV, measured once.

    The rung is not a band of total experience the way an engineering level is. It asks two
    narrower questions -- how many of those years were spent on artificial intelligence, and how
    many were spent leading -- so the numbers behind the answer are carried alongside it: a
    shortlist has to be able to say *why* someone came out a Senior Scientist rather than a
    Principal, and "9.2 AI yrs" is that explanation.
    """

    #: Every month worked, without the study discount. See `science_years`.
    years: float
    #: Of those, the years whose work was itself artificial intelligence.
    ai_years: float
    #: The years spent in a leading role, at any subject.
    leadership_years: float
    #: The position reached on each ladder that admits the candidate, in the profiles file's order.
    roles: list[Role]


def research_profile(cv: ExtractedCV, *, today: date | None = None) -> ResearchProfile:
    """Where the ladders in the profiles file place this candidate, and the years that put them there.

    Each ladder is climbed as far as the candidate's measures go: net years, AI years, years
    leading, and whether they hold a doctorate (any subject, for a ladder closed to one) or a
    computing one (for a ladder that requires it). See `profiles.Profiles.place`.

    Measured once and returned together, so a caller that needs the rungs and the figures behind
    them -- the scorer, the shortlist, the interviewer -- walks the dates a single time.
    """
    today = today or date.today()
    profile = ResearchProfile(
        years=science_years(cv, today=today),
        ai_years=ai_years(cv, today=today),
        leadership_years=leadership_years(cv, today=today),
        roles=[],
    )
    measures = Measures(
        years=net_years_of_experience(cv, today=today),
        ai_years=profile.ai_years,
        leadership_years=profile.leadership_years,
        holds_doctorate=holds_doctorate(cv.education),
        doctorate_in_field=doctorate_in_field(cv) is not None,
    )
    return replace(profile, roles=[Role(one) for one in PROFILES.place(measures)])


def fitted_roles(cv: ExtractedCV, *, today: date | None = None) -> list[Role]:
    """The positions this candidate is a candidate for, one per ladder that admits them.

    For callers that want the rungs and nothing else; `research_profile` is what to ask when the
    years behind them are also going to be shown.
    """
    return research_profile(cv, today=today).roles


def experience_is_academic_only(cv: ExtractedCV) -> bool:
    """Whether every role on the CV is academic.

    The job being hired for is engineering, so a career spent entirely inside a university is not
    evidence for it, however good the degrees are -- which is why this gates the education score
    the same way the computing requirement does.

    *Every* role, not every role that happens to be classified. A CV listing a postdoc the model
    placed in academia and a role at a company it could not place has not been shown to be an
    academic career, and the unplaced role is exactly where the evidence against that would be. So
    one unclassified role is enough to leave the score alone -- the same benefit of the doubt an
    unclassified degree gets from the computing requirement -- as is one government or industry
    role among the teaching posts. A record extracted before roles carried a sector has nothing
    classified at all and is never zeroed by this.
    """
    if not cv.experience or doctorate_in_field(cv) is not None:
        # A computing doctorate makes an academic career the *expected* shape rather than a gap:
        # these are the candidates the Scientist ladder exists for, and zeroing their education
        # would hide exactly the people a research post is looking for. That the ladder prefers
        # some industry exposure is said in the breakdown instead of scored here.
        return False
    return all(role.sector is Sector.academia for role in cv.experience)


def education_is_in_field(cv: ExtractedCV) -> bool:
    """Whether any qualifying degree is in a computing-related field.

    "Any", not "all": the requirement is that the candidate be educated in computing, and a second
    degree in another subject is a second subject rather than a disqualification. A CV whose
    degrees could not be classified at all is not held against the candidate -- there is nothing
    to hold -- so it passes and the breakdown says the requirement went unchecked.
    """
    return bool(in_field_degrees(cv)) or not out_of_field_degrees(cv)


def _no_education_credit(notes: list[str]) -> ScoreBreakdown:
    """A zeroed education score, for a CV that failed one of the gates on it."""
    return ScoreBreakdown(total=0.0, components={"institution": 0.0, "gpa": 0.0, "degree_level": 0.0}, notes=notes)


def education_score(
    cv: ExtractedCV,
    matches: list[UniversityMatch],
    weights: Weights = DEFAULT_WEIGHTS,
) -> ScoreBreakdown:
    notes: list[str] = []

    if not education_is_in_field(cv):
        # Scored zero rather than scaled down: the requirement is a gate, not a preference, and a
        # zero that still explains itself is easier to act on than a middling number.
        named = ", ".join(
            f"{edu.field_of_study or edu.degree or edu.degree_level.value}" for edu in out_of_field_degrees(cv)
        )
        notes.append(
            f"Out of field: no degree is in computing or mathematics, and this CV has {named}. Education scores zero."
        )
        return _no_education_credit(notes)
    if experience_is_academic_only(cv):
        # The second gate on the same score: degrees earn their weight here as preparation for the
        # work, and a career spent entirely inside a university has not shown that preparation
        # applied. The roles are named, so the judgment can be checked at a glance.
        held = ", ".join(sorted({role.title or role.employer for role in cv.experience if role.title or role.employer}))
        notes.append(
            f"Academic only: every role on the CV is inside a university or academic institute "
            f"({held}), with no industry experience. Education scores zero."
        )
        return _no_education_credit(notes)
    if cv.education and all(edu.discipline is None for edu in qualifying_education(cv)):
        notes.append("No degree's field was classified, so the computing requirement was not checked.")
    elif doctorate_in_field(cv) is not None and not any(role.sector is Sector.industry for role in cv.experience):
        # A preference, not a gate: the science ladder wants published research *and* some sense of
        # how it lands in a product, so a reviewer should see when the second half is missing.
        notes.append("No industry role on the CV, which the science ladder prefers alongside the research.")
    elif others := out_of_field_degrees(cv):
        # Named, but not held against the candidate: one computing degree met the requirement, and
        # a reviewer still wants to see what else they studied.
        subjects = ", ".join(f"{edu.field_of_study or edu.degree or edu.degree_level.value}" for edu in others)
        notes.append(f"Also holds a degree outside computing: {subjects}.")

    best_rank = best_world_rank(cv, matches)
    if cv.education and best_rank is None:
        notes.append("No institution matched the ranking table; used the unranked default.")
    elif best_rank is not None:
        source = next(
            (m.matched_name for m in matches if m.world_rank == best_rank),
            None,
        )
        notes.append(f"Institution rank {best_rank} taken from {source}.")
    institution = rank_score(best_rank)

    fraction, gpa_source = representative_gpa(cv)
    if fraction is None:
        gpa = GPA_NEUTRAL
        notes.append("CV reports no grade; used the neutral GPA default.")
    else:
        gpa = min(max((fraction - GPA_FLOOR) / (1.0 - GPA_FLOOR), 0.0), 1.0) * 100.0
        if gpa_source:
            notes.append(f"Grade taken from {gpa_source} ({fraction:.0%} of scale).")

    top = highest_degree(cv.education)
    if top is None:
        notes.append("No education listed.")
        degree = DEGREE_SCORES[DegreeLevel.other]
    else:
        degree = DEGREE_SCORES[top.degree_level]

    components = {
        "institution": round(institution * weights.institution, 2),
        "gpa": round(gpa * weights.gpa, 2),
        "degree_level": round(degree * weights.degree_level, 2),
    }
    return ScoreBreakdown(total=round(sum(components.values()), 2), components=components, notes=notes)


# ------------------------------------------------------------------------- experience


def _is_currently_studying(edu: Education, *, today: date) -> bool:
    """An in-progress degree only counts as current if its expected end has not passed.

    A CV that still says "expected 2024" in 2026 is stale, not evidence of study.
    """
    return edu.in_progress and (edu.end_year is None or edu.end_year >= today.year)


def _continuity_score(cv: ExtractedCV, *, today: date, notes: list[str]) -> float:
    spans = _spans(cv, today=today, internships=False) + _spans(cv, today=today, internships=True)
    if not spans:
        notes.append("No role has parseable dates; used the neutral continuity default.")
        return CONTINUITY_NEUTRAL

    score = 100.0
    studying = any(_is_currently_studying(edu, today=today) for edu in cv.education)
    if not any(is_ongoing_role(role, today=today) for role in cv.experience) and not studying:
        score -= 20.0
        notes.append("No current role listed (-20 continuity).")
    elif studying:
        notes.append("A degree is in progress, so no penalty for having no current role.")

    # The latest end need not belong to the latest-starting role (a long role can enclose
    # a shorter later one), so take the maximum rather than the last element.
    first, last = min(span.start for span in spans), max(span.end for span in spans)
    elapsed = last - first
    # Time spent studying is not an employment gap. Education spans are clipped to the
    # working window so a degree finished long before the first job cannot extend it.
    study_spans = [
        MonthSpan(max(span.start, first), min(span.end, last))
        for span in _education_spans(cv, today=today)
        if span.end > first and span.start < last
    ]
    gap_months = max(elapsed - _merged_months(spans + study_spans), 0)
    if gap_months > 12:
        penalty = min((gap_months - 12) * 1.5, 30.0)
        score -= penalty
        notes.append(f"{gap_months} months unaccounted for between roles (-{penalty:.0f} continuity).")
    return max(score, 0.0)


def experience_score(
    cv: ExtractedCV,
    weights: Weights = DEFAULT_WEIGHTS,
    *,
    today: date | None = None,
) -> ScoreBreakdown:
    today = today or date.today()
    notes: list[str] = []

    measured = experience_years(cv, today=today)
    years_component = 100.0 * (1.0 - math.exp(-measured.net / YEARS_TAU))
    if measured.overlapping:
        notes.append(
            f"{measured.overlapping:.1f} of {measured.gross:.1f} years ran alongside a degree and "
            f"count at {STUDY_OVERLAP_CREDIT:.0%}; net experience is {measured.net:.1f} years."
        )

    seniorities = [role.seniority for role in cv.experience]
    if not seniorities:
        notes.append("No experience listed.")
        seniority = SENIORITY_SCORES[Seniority.unknown]
    else:
        best = max(seniorities, key=lambda s: SENIORITY_ORDER.index(s))
        seniority = SENIORITY_SCORES[best]
        if best is Seniority.unknown:
            notes.append("Seniority could not be inferred from titles; used the neutral default.")

    continuity = _continuity_score(cv, today=today, notes=notes)

    if dropped := undatable_roles(cv, today=today):
        notes.append(
            f"{dropped} of {len(cv.experience)} role(s) had unusable dates and are excluded from years of experience."
        )

    components = {
        "years": round(years_component * weights.years, 2),
        "seniority": round(seniority * weights.seniority, 2),
        "continuity": round(continuity * weights.continuity, 2),
    }
    return ScoreBreakdown(total=round(sum(components.values()), 2), components=components, notes=notes)


def breakdown_lines(label: str, breakdown: ScoreBreakdown) -> list[str]:
    """Human-readable explanation of one score, shared by the CLI and the UI."""
    parts = ", ".join(f"{name.replace('_', ' ')} {value:.1f}" for name, value in breakdown.components.items())
    return [f"{label}: {parts}", *breakdown.notes]


# ---------------------------------------------------------------------------- assembly


@dataclass(slots=True)
class Scorer:
    """Turns an extracted CV into a fully derived `Candidate`."""

    weights: Weights = DEFAULT_WEIGHTS
    today: date | None = None
    rankings_path: str | None = field(default=None)
    employers_path: str | None = field(default=None)
    #: The Featured rule; the profiles file's when not given.
    featured: Featured | None = field(default=None)

    def match_institutions(self, cv: ExtractedCV) -> list[UniversityMatch]:
        from .rankings import load_table

        table = load_table(self.rankings_path)
        return [table.lookup(e.institution, e.institution_country) for e in cv.education]

    def build(
        self,
        *,
        candidate_id: str,
        scholar: ScholarRecord | None = None,
        source_path: str,
        cv: ExtractedCV,
        raw_text: str = "",
        source_pages: int = 0,
        extraction_model: str | None = None,
        ingested_at: datetime | None = None,
        integrity_flags: list[IntegrityFlag] | None = None,
    ) -> Candidate:
        # Read once. Sampled per call, a build that crosses midnight could measure years against
        # one day and stamp another, which is the split `scored_as_of` exists to remove.
        reference = self.today or date.today()
        matches = self.match_institutions(cv)
        research = research_profile(cv, today=reference)
        top = highest_degree(cv.education)
        scored_gpa, _ = representative_gpa(cv)
        return Candidate(
            id=candidate_id,
            source_path=source_path,
            source_pages=source_pages,
            extraction_model=extraction_model,
            cv=cv,
            raw_text=raw_text,
            university_matches=matches,
            years_experience=net_years_of_experience(cv, today=reference),
            best_degree_level=top.degree_level if top else DegreeLevel.other,
            best_world_rank=best_world_rank(cv, matches),
            representative_gpa=scored_gpa,
            education_score=education_score(cv, matches, self.weights),
            education_in_field=education_is_in_field(cv),
            academic_experience_only=experience_is_academic_only(cv),
            fits_roles=research.roles,
            research_years=research.years,
            ai_years=research.ai_years,
            leadership_years=research.leadership_years,
            featured_for=featured_reasons(
                cv,
                matches,
                load_employers(self.employers_path, rule=self.featured),
                today=reference,
                scholar=scholar,
                profile=research,
                rule=self.featured,
            ),
            scholar_h_index=scholar.h_index if scholar else None,
            scholar_source=scholar.source if scholar else None,
            experience_score=experience_score(cv, self.weights, today=reference),
            scored_as_of=reference,
            currently_employed=any(is_ongoing_role(role, today=reference) for role in cv.experience),
            # Found when the PDF was read, not derived here: carried, never scored.
            integrity_flags=list(integrity_flags or []),
            # Carried rather than restamped when the caller has one: rescoring is not a new
            # ingestion, and `ingested_at` is provenance a client may be sorting on.
            **({"ingested_at": ingested_at} if ingested_at is not None else {}),
        )
