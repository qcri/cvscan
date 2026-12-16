from __future__ import annotations

from datetime import date
from typing import ClassVar

import pytest

from cvscan.employers import load_table as load_employers
from cvscan.models import (
    POSITIONS,
    DegreeLevel,
    Discipline,
    ExtractedCV,
    Role,
    ScoreBreakdown,
    Sector,
    Seniority,
    UniversityMatch,
    highest_degree,
)
from cvscan.rankings import load_table as load_rankings
from cvscan.scoring import (
    FEATURED_RANK,
    GPA_NEUTRAL,
    RANK_UNMATCHED,
    Scorer,
    Weights,
    ai_years,
    best_world_rank,
    breakdown_lines,
    current_or_last_employment,
    education_is_in_field,
    education_score,
    experience_is_academic_only,
    experience_score,
    experience_years,
    featured_reasons,
    fitted_roles,
    gpa_fraction,
    is_ongoing_role,
    leadership_years,
    needs_an_index,
    net_years_of_experience,
    rank_score,
    representative_gpa,
    research_profile,
    science_years,
)

from .conftest import TODAY, engineering_role, make_cv, make_education, make_role, science_role


class TestYearsOfExperience:
    """End dates on a CV are inclusive: "to March 2020" means March was worked. So
    2016-01 to 2018-01 is 25 months, and a single-month role is one month, not zero."""

    def test_sums_sequential_roles(self):
        cv = make_cv(experience=[make_role(start="2016-01", end="2018-01"), make_role(start="2020-01", end="2022-01")])
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(50 / 12, abs=0.01)

    def test_a_single_month_role_counts_as_a_month(self):
        cv = make_cv(experience=[make_role(start="2020-03", end="2020-03")])
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(1 / 12, abs=0.01)

    def test_a_full_calendar_year_counts_as_twelve_months(self):
        cv = make_cv(experience=[make_role(start="2020-01", end="2020-12")])
        assert net_years_of_experience(cv, today=TODAY) == 1.0

    def test_counts_overlapping_roles_once(self):
        cv = make_cv(experience=[make_role(start="2020-01", end="2024-01"), make_role(start="2021-01", end="2023-01")])
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(49 / 12, abs=0.01)

    def test_current_role_runs_to_today(self):
        cv = make_cv(experience=[make_role(start="2024-01", end=None, is_current=True)])
        assert net_years_of_experience(cv, today=date(2026, 1, 1)) == pytest.approx(25 / 12, abs=0.01)

    def test_present_literal_is_understood(self):
        cv = make_cv(experience=[make_role(start="2024-01", end="present")])
        assert net_years_of_experience(cv, today=date(2026, 1, 1)) == pytest.approx(25 / 12, abs=0.01)

    def test_an_explicit_end_date_beats_a_contradictory_current_flag(self):
        """Both set is a contradiction; the conservative reading avoids inflating experience."""
        contradictory = make_cv(experience=[make_role(start="2020-01", end="2021-01", is_current=True)])
        ongoing = make_cv(experience=[make_role(start="2020-01", end=None, is_current=True)])
        assert net_years_of_experience(contradictory, today=TODAY) == pytest.approx(13 / 12, abs=0.01)
        assert net_years_of_experience(ongoing, today=TODAY) > net_years_of_experience(contradictory, today=TODAY)

    def test_an_end_before_the_start_contributes_nothing(self):
        cv = make_cv(experience=[make_role(start="2020-01", end="2018-01")])
        assert net_years_of_experience(cv, today=TODAY) == 0.0

    def test_year_only_dates_span_whole_years(self):
        cv = make_cv(experience=[make_role(start="2020", end="2021")])
        assert net_years_of_experience(cv, today=TODAY) == 2.0

    def test_internships_count_at_half_weight(self):
        cv = make_cv(experience=[make_role(start="2020-01", end="2022-01", is_internship=True)])
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(25 / 24, abs=0.01)

    def test_falls_back_to_a_stated_total_when_no_dates_parse(self):
        cv = make_cv(experience=[make_role(start=None, end=None)], stated_years_experience=7.5)
        assert net_years_of_experience(cv, today=TODAY) == 7.5

    def test_no_experience_is_zero(self):
        assert net_years_of_experience(ExtractedCV(), today=TODAY) == 0.0


class TestFutureDates:
    """CVs carry contract terms and expected end dates, which are not experience yet."""

    def test_months_that_have_not_happened_are_not_experience(self):
        """Counted to this month, inclusive, not to the 2027 the CV states."""
        cv = make_cv(education=[], experience=[make_role(start="2024-01", end="2027-12")])
        assert experience_years(cv, today=date(2026, 1, 1)).gross == pytest.approx(25 / 12, abs=0.01)
        ended = make_cv(education=[], experience=[make_role(start="2024-01", end="2025-12")])
        assert experience_years(ended, today=date(2026, 1, 1)).gross == 2.0

    def test_a_role_running_past_today_still_counts_as_current(self):
        """Otherwise a candidate with a stated contract end is penalised for being unemployed."""
        cv = make_cv(education=[], experience=[make_role(start="2024-01", end="2027-12")])
        notes = " ".join(experience_score(cv, today=date(2026, 1, 1)).notes)
        assert "No current role" not in notes

    def test_a_role_that_has_not_started_is_not_being_held(self):
        """An agreed start in the future is not a role held today, whatever the end says."""
        future = make_role(start="2027-01", end="2027-12")
        assert is_ongoing_role(future, today=date(2026, 1, 1)) is False
        assert is_ongoing_role(make_role(start="2027-01", is_current=True), today=date(2026, 1, 1)) is False

    def test_a_future_role_does_not_suppress_the_no_current_role_penalty(self):
        cv = make_cv(
            education=[],
            experience=[make_role(start="2020-01", end="2021-12"), make_role(start="2027-01", end="2027-12")],
        )
        notes = " ".join(experience_score(cv, today=date(2026, 1, 1)).notes)
        assert "No current role" in notes

    def test_a_role_that_has_really_ended_is_not_current(self):
        cv = make_cv(education=[], experience=[make_role(start="2018-01", end="2019-12")])
        notes = " ".join(experience_score(cv, today=date(2026, 1, 1)).notes)
        assert "No current role" in notes


def _scored(cv) -> ScoreBreakdown:
    """Education scored the way the scorer does it, with institutions resolved."""
    scorer = Scorer(today=TODAY)
    return education_score(cv, scorer.match_institutions(cv))


class TestComputingRequirement:
    """At least one qualifying degree has to be computing-related; a CV with none scores zero."""

    def _cv(self, *disciplines, level=DegreeLevel.bachelors):
        return make_cv(
            education=[
                make_education(institution="MIT", degree_level=level, field_of_study="Something", discipline=d)
                for d in disciplines
            ]
        )

    def test_a_computing_degree_scores_normally(self):
        assert _scored(self._cv(Discipline.computing)).total > 0

    def test_a_degree_in_another_field_scores_zero(self):
        breakdown = _scored(self._cv(Discipline.business))
        assert breakdown.total == 0.0
        assert set(breakdown.components.values()) == {0.0}
        assert "Out of field" in " ".join(breakdown.notes)

    def test_one_computing_degree_carries_a_cv_that_also_studied_something_else(self):
        """A second subject is a second subject, not a disqualification."""
        breakdown = _scored(self._cv(Discipline.computing, Discipline.humanities))
        assert breakdown.total > 0
        assert "Out of field" not in " ".join(breakdown.notes)
        # Still named, because a reviewer wants to see what else they studied.
        assert "Also holds a degree outside computing" in " ".join(breakdown.notes)

    def test_mathematics_counts_as_computing_related(self):
        assert _scored(self._cv(Discipline.mathematics)).total > 0

    def test_fields_further_away_still_do_not_count(self):
        for discipline in (Discipline.engineering, Discipline.science, Discipline.business):
            assert _scored(self._cv(discipline)).total == 0.0, discipline

    def test_an_unclassified_degree_is_not_held_against_anyone(self):
        """Extractions predating the classification, and CVs that do not say what was studied."""
        breakdown = _scored(self._cv(None))
        assert breakdown.total > 0
        assert "was not checked" in " ".join(breakdown.notes)

    def test_an_award_below_a_degree_in_another_field_does_not_disqualify(self):
        """Only degrees that could drive the score are held to the requirement: a business short
        course is not a claim about what the candidate studied."""
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.bachelors, discipline=Discipline.computing),
                make_education(degree_level=DegreeLevel.diploma, discipline=Discipline.business),
            ]
        )
        assert education_is_in_field(cv) is True
        assert _scored(cv).total > 0

    def test_the_flag_travels_on_the_candidate(self):
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=self._cv(Discipline.humanities))
        assert candidate.education_in_field is False
        assert candidate.education_score.total == 0.0

    def test_a_candidate_with_one_computing_degree_is_in_field(self):
        candidate = Scorer(today=TODAY).build(
            candidate_id="c", source_path="c.pdf", cv=self._cv(Discipline.business, Discipline.computing)
        )
        assert candidate.education_in_field is True
        assert candidate.education_score.total > 0


class TestCurrentOrLastEmployment:
    """Where someone works, or last worked -- the fact the overview shows beside the university."""

    def _cv(self, *roles):
        return make_cv(experience=list(roles))

    def test_a_role_still_held_wins_over_a_finished_one(self):
        current = make_role(employer="Cruise", start="2024-01", end=None, is_current=True)
        past = make_role(employer="Acme", start="2020-01", end="2023-12")
        found = current_or_last_employment(self._cv(past, current), today=TODAY)
        assert found.employer == "Cruise"

    def test_the_latest_finished_role_wins_when_none_is_current(self):
        older = make_role(employer="First Job", start="2015-01", end="2018-12")
        newer = make_role(employer="Second Job", start="2019-01", end="2023-06")
        found = current_or_last_employment(self._cv(older, newer), today=TODAY)
        assert found.employer == "Second Job"

    def test_an_internship_is_never_the_answer(self):
        """ "Where do they work" is a question about a career, not about a summer."""
        internship = make_role(employer="Google", start="2025-06", end="2025-09", is_internship=True)
        job = make_role(employer="Acme", start="2020-01", end="2023-12")
        assert current_or_last_employment(self._cv(internship, job), today=TODAY).employer == "Acme"

    def test_an_internship_only_cv_has_no_employment_to_show(self):
        internship = make_role(employer="Google", start="2025-06", end="2025-09", is_internship=True)
        assert current_or_last_employment(self._cv(internship), today=TODAY) is None

    def test_no_experience_at_all_has_none(self):
        assert current_or_last_employment(make_cv(experience=[]), today=TODAY) is None

    def test_undated_roles_fall_back_to_the_order_the_cv_lists_them(self):
        """CVs are written newest first, and that convention beats having no answer."""
        first = make_role(employer="Most Recent", start=None, end=None)
        second = make_role(employer="Older", start=None, end=None)
        found = current_or_last_employment(self._cv(first, second), today=TODAY)
        assert found.employer == "Most Recent"

    def test_a_current_role_with_no_dates_still_wins(self):
        current = make_role(employer="Where They Are", start=None, end=None, is_current=True)
        past = make_role(employer="Where They Were", start="2019-01", end="2023-01")
        found = current_or_last_employment(self._cv(past, current), today=TODAY)
        assert found.employer == "Where They Are"


class TestAcademicOnlyExperience:
    """A career spent entirely inside a university does not earn credit for its degrees."""

    def _cv(self, *sectors, discipline=Discipline.computing):
        return make_cv(
            education=[make_education(institution="MIT", discipline=discipline)],
            experience=[
                make_role(employer="Somewhere", title=f"Role {i}", sector=sector, start="2018-01", end="2024-12")
                for i, sector in enumerate(sectors)
            ],
        )

    def test_only_academic_roles_zero_the_education_score(self):
        breakdown = _scored(self._cv(Sector.academia, Sector.academia))
        assert breakdown.total == 0.0
        assert set(breakdown.components.values()) == {0.0}
        assert "Academic only" in " ".join(breakdown.notes)

    def test_one_industry_role_is_enough_to_keep_the_score(self):
        assert _scored(self._cv(Sector.academia, Sector.industry)).total > 0

    def test_a_government_role_is_not_academic_either(self):
        """The rule is about a career spent only in universities, not about not being at a company."""
        assert _scored(self._cv(Sector.academia, Sector.government)).total > 0

    def test_unclassified_roles_do_not_fire_the_gate(self):
        """A record extracted before roles carried a sector must not be zeroed by an upgrade."""
        assert _scored(self._cv(None, None)).total > 0

    def test_one_unplaced_role_beside_academic_ones_leaves_the_score_alone(self):
        """The unplaced role is exactly where the evidence against an academic career would be.

        A postdoc the model placed and a company role it could not place is not a proven academic
        career, and the same benefit of the doubt an unclassified degree gets applies here.
        """
        assert _scored(self._cv(Sector.academia, None)).total > 0
        assert not experience_is_academic_only(self._cv(Sector.academia, None))

    def test_a_cv_with_no_experience_at_all_is_not_academic_only(self):
        """A fresh graduate has no career to judge; the gate needs evidence, not an absence."""
        cv = make_cv(education=[make_education(institution="MIT", discipline=Discipline.computing)], experience=[])
        assert _scored(cv).total > 0

    def test_the_flag_travels_on_the_candidate(self):
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=self._cv(Sector.academia))
        assert candidate.academic_experience_only is True
        assert candidate.education_score.total == 0.0
        assert candidate.featured is False

    def test_experience_itself_is_untouched(self):
        """This gates *education*; the years worked are still years worked."""
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=self._cv(Sector.academia))
        assert candidate.experience_score.total > 0
        assert candidate.years_experience > 0


class TestOneReferenceDate:
    """Every derived answer on a record is relative to the same day, and the extraction that
    produced it is kept exactly as read."""

    def test_a_role_running_past_the_reference_date_is_employment(self):
        cv = make_cv(education=[], experience=[make_role(start="2024-01", end="2027-12")])
        candidate = Scorer(today=date(2026, 1, 1)).build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert candidate.currently_employed is True
        assert candidate.scored_as_of == date(2026, 1, 1)
        assert "No current role" not in " ".join(candidate.experience_score.notes)

    def test_a_finished_role_is_not_employment(self):
        cv = make_cv(education=[], experience=[make_role(start="2018-01", end="2019-12")])
        candidate = Scorer(today=date(2026, 1, 1)).build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert candidate.currently_employed is False

    def test_the_extraction_is_stored_exactly_as_read(self):
        """A rescore against a later date needs what the CV said, not an answer about an
        earlier one: a job starting next month is not held now, but it will be."""
        cv = make_cv(education=[], experience=[make_role(start="2026-09", end=None, is_current=True)])
        early = Scorer(today=date(2026, 8, 1)).build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert early.currently_employed is False
        assert early.cv.experience[0].is_current is True  # untouched

        later = Scorer(today=date(2026, 10, 1)).build(
            candidate_id="c", source_path="c.pdf", cv=early.cv, ingested_at=early.ingested_at
        )
        assert later.currently_employed is True  # the signal survived to be re-read

    def test_one_date_is_used_for_every_derivation(self, monkeypatch):
        """Sampled per call, a build crossing midnight could measure one day and stamp another."""
        cv = make_cv(education=[], experience=[make_role(start="2020-01", end="2021-12")])
        candidate = Scorer().build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert candidate.scored_as_of == date.today()


class TestNetExperience:
    """Months worked while enrolled count at a tenth: a job held through a degree is real, but
    it is not a year of full-time practice. Degrees are year-granular on a CV, so a degree
    covers January of its start year through December of its end year."""

    def _studied(self, start: int, end: int, **overrides):
        return make_education(start_year=start, end_year=end, **overrides)

    def test_work_clear_of_study_counts_in_full(self):
        cv = make_cv(
            education=[self._studied(2014, 2017)],
            experience=[make_role(start="2018-01", end="2019-12")],
        )
        assert net_years_of_experience(cv, today=TODAY) == 2.0
        assert experience_years(cv, today=TODAY).gross == 2.0

    def test_work_entirely_during_study_counts_at_a_tenth(self):
        cv = make_cv(
            education=[self._studied(2018, 2019)],
            experience=[make_role(start="2018-01", end="2019-12")],
        )
        assert experience_years(cv, today=TODAY).gross == 2.0
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(0.2, abs=0.01)

    def test_only_the_overlapping_part_is_discounted(self):
        """Two years of study-time work and two clear years: 0.2 + 2.0."""
        cv = make_cv(
            education=[self._studied(2018, 2019)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        assert experience_years(cv, today=TODAY).gross == 4.0
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(2.2, abs=0.01)

    def test_two_degrees_both_discount(self):
        cv = make_cv(
            education=[self._studied(2016, 2017), self._studied(2020, 2021)],
            experience=[make_role(start="2016-01", end="2021-12")],
        )
        assert experience_years(cv, today=TODAY).gross == 6.0
        # Four years enrolled at 10%, two years clear.
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(2.4, abs=0.01)

    def test_overlapping_degrees_are_not_counted_twice(self):
        """The discount is per month of work, however many degrees cover that month."""
        cv = make_cv(
            education=[self._studied(2018, 2020), self._studied(2019, 2021)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(0.4, abs=0.01)

    def test_overlapping_roles_during_study_are_not_counted_twice(self):
        cv = make_cv(
            education=[self._studied(2018, 2019)],
            experience=[make_role(start="2018-01", end="2019-12"), make_role(start="2018-06", end="2019-06")],
        )
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(0.2, abs=0.01)

    def test_an_internship_during_study_is_discounted_by_both(self):
        """Half for being an internship, a tenth again for being during a degree."""
        cv = make_cv(
            education=[self._studied(2018, 2019)],
            experience=[make_role(start="2018-01", end="2019-12", is_internship=True)],
        )
        assert net_years_of_experience(cv, today=TODAY) == pytest.approx(0.1, abs=0.01)

    def test_a_degree_with_no_start_year_cannot_discount_anything(self):
        """Year-granular dates are all a CV gives; without a start there is no span to overlap."""
        cv = make_cv(
            education=[make_education(start_year=None, end_year=2019)],
            experience=[make_role(start="2018-01", end="2019-12")],
        )
        assert net_years_of_experience(cv, today=TODAY) == 2.0

    def test_a_degree_in_progress_discounts_up_to_today(self):
        cv = make_cv(
            education=[make_education(start_year=2024, end_year=None, in_progress=True)],
            experience=[make_role(start="2024-01", end="2025-12")],
        )
        assert net_years_of_experience(cv, today=date(2026, 1, 1)) == pytest.approx(0.2, abs=0.01)

    def test_a_stated_total_is_not_discounted(self):
        """No dates to compare against study, so there is nothing to call an overlap."""
        cv = make_cv(
            education=[self._studied(2018, 2019)],
            experience=[],
            stated_years_experience=5.0,
        )
        assert net_years_of_experience(cv, today=TODAY) == 5.0

    def test_a_job_and_an_internship_in_one_month_are_one_month(self):
        """Weighted separately and added, the same month counted 1.5 times."""
        cv = make_cv(
            education=[],
            experience=[
                make_role(start="2020-01", end="2020-12"),
                make_role(start="2020-01", end="2020-12", is_internship=True),
            ],
        )
        assert experience_years(cv, today=TODAY).gross == 1.0

    def test_an_internship_outside_a_job_still_counts_at_half(self):
        cv = make_cv(
            education=[],
            experience=[
                make_role(start="2020-01", end="2020-12"),
                make_role(start="2021-01", end="2021-12", is_internship=True),
            ],
        )
        assert experience_years(cv, today=TODAY).gross == 1.5

    def test_the_overlap_reported_is_the_overlap_not_the_discount(self):
        """`gross - net` is what the discount removed, which is a different number."""
        cv = make_cv(
            education=[make_education(start_year=2018, end_year=2019)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        measured = experience_years(cv, today=TODAY)
        assert (measured.gross, measured.overlapping, measured.net) == (4.0, 2.0, 2.2)


class TestNetExperienceDrivesTheScore:
    """The experience score must rank on net experience, not on gross."""

    def test_study_overlap_lowers_the_score(self):
        clear = make_cv(
            education=[make_education(start_year=2014, end_year=2017)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        overlapped = make_cv(
            education=[make_education(start_year=2018, end_year=2021)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        assert experience_score(overlapped, today=TODAY).total < experience_score(clear, today=TODAY).total

    def test_the_discount_is_explained_in_the_breakdown(self):
        cv = make_cv(
            education=[make_education(start_year=2018, end_year=2019)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        notes = " ".join(experience_score(cv, today=TODAY).notes)
        # Two of the four years ran alongside the degree; the note states the overlap itself,
        # not the amount the discount removed.
        assert "2.0 of 4.0 years ran alongside a degree" in notes
        assert "10%" in notes
        assert "net experience is 2.2 years" in notes

    def test_no_overlap_says_nothing_about_it(self):
        cv = make_cv(
            education=[make_education(start_year=2014, end_year=2017)],
            experience=[make_role(start="2018-01", end="2021-12")],
        )
        assert not any("overlap" in note for note in experience_score(cv, today=TODAY).notes)


class TestGpa:
    def test_prefers_value_over_scale(self):
        assert gpa_fraction(make_education(gpa_value=8.6, gpa_scale=10.0, gpa_fraction=0.5)) == pytest.approx(0.86)

    def test_uses_the_model_supplied_fraction_when_there_is_no_numeric_grade(self):
        edu = make_education(gpa_value=None, gpa_scale=None, gpa_fraction=0.9, gpa_raw="First Class Honours")
        assert gpa_fraction(edu) == 0.9

    def test_clamps_out_of_range_values(self):
        assert gpa_fraction(make_education(gpa_value=110.0, gpa_scale=100.0)) == 1.0
        assert gpa_fraction(make_education(gpa_value=-1.0, gpa_scale=4.0)) == 0.0

    def test_absent_grade_is_none(self):
        assert gpa_fraction(make_education(gpa_value=None, gpa_scale=None, gpa_fraction=None)) is None

    def test_representative_gpa_prefers_the_highest_degree(self):
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.doctorate, gpa_value=3.2, gpa_scale=4.0),
                make_education(degree_level=DegreeLevel.bachelors, gpa_value=4.0, gpa_scale=4.0),
            ]
        )
        fraction, _ = representative_gpa(cv)
        assert fraction == pytest.approx(0.8)

    def test_representative_gpa_falls_back_to_the_best_available(self):
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.doctorate, gpa_value=None, gpa_scale=None, gpa_fraction=None),
                make_education(degree_level=DegreeLevel.bachelors, gpa_value=3.6, gpa_scale=4.0),
            ]
        )
        fraction, source = representative_gpa(cv)
        assert fraction == pytest.approx(0.9)
        assert source


class TestRankScore:
    @pytest.mark.parametrize(("rank", "expected"), [(1, 100.0), (5, 100.0), (6, 98.0), (100, 85.0), (2000, 44.0)])
    def test_bands(self, rank, expected):
        assert rank_score(rank) == expected

    def test_unmatched_institution_gets_the_neutral_value(self):
        assert rank_score(None) == RANK_UNMATCHED

    def test_better_rank_never_scores_lower(self):
        scores = [rank_score(r) for r in (1, 10, 50, 200, 700, 5000)]
        assert scores == sorted(scores, reverse=True)


class TestEducationScore:
    def test_highest_degree_wins_over_list_order(self):
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.bachelors),
                make_education(degree_level=DegreeLevel.doctorate),
            ]
        )
        assert highest_degree(cv.education).degree_level is DegreeLevel.doctorate

    def test_components_are_weighted_contributions_that_sum_to_the_total(self):
        cv = make_cv()
        match = UniversityMatch(query="mit", matched_name="MIT", world_rank=1, confidence=1.0)
        result = education_score(cv, [match])
        assert result.total == pytest.approx(sum(result.components.values()), abs=0.01)
        assert set(result.components) == {"institution", "gpa", "degree_level"}

    def test_top_institution_beats_unranked_all_else_equal(self):
        cv = make_cv()
        ranked = UniversityMatch(query="q", matched_name="MIT", world_rank=1, confidence=1.0)
        assert education_score(cv, [ranked]).total > education_score(cv, [UniversityMatch(query="q")]).total

    def test_higher_gpa_scores_higher(self):
        low = make_cv(education=[make_education(gpa_value=3.0, gpa_scale=4.0)])
        high = make_cv(education=[make_education(gpa_value=4.0, gpa_scale=4.0)])
        match = [UniversityMatch(query="q", matched_name="MIT", world_rank=1, confidence=1.0)]
        assert education_score(high, match).total > education_score(low, match).total

    def test_missing_gpa_uses_the_neutral_default_and_says_so(self):
        cv = make_cv(education=[make_education(gpa_value=None, gpa_scale=None, gpa_fraction=None, gpa_raw=None)])
        result = education_score(cv, [UniversityMatch(query="q")])
        assert result.components["gpa"] == pytest.approx(GPA_NEUTRAL * Weights().gpa, abs=0.01)
        assert any("neutral GPA" in note for note in result.notes)

    def test_missing_gpa_beats_a_poor_gpa(self):
        """Omitting a grade must not be punished harder than reporting a bad one."""
        match = [UniversityMatch(query="q", matched_name="MIT", world_rank=1, confidence=1.0)]
        silent = make_cv(education=[make_education(gpa_value=None, gpa_scale=None, gpa_fraction=None)])
        poor = make_cv(education=[make_education(gpa_value=2.0, gpa_scale=4.0)])
        assert education_score(silent, match).total > education_score(poor, match).total

    def test_unmatched_institution_is_noted(self):
        result = education_score(make_cv(), [UniversityMatch(query="q")])
        assert any("ranking table" in note for note in result.notes)

    def test_empty_cv_scores_without_crashing(self):
        result = education_score(ExtractedCV(), [])
        assert 0 <= result.total <= 100
        assert any("No education" in note for note in result.notes)


class TestExperienceScore:
    def test_more_years_scores_higher(self):
        junior = make_cv(experience=[make_role(start="2024-01", end="2025-01")])
        senior = make_cv(experience=[make_role(start="2012-01", end="2025-01")])
        assert experience_score(senior, today=TODAY).total > experience_score(junior, today=TODAY).total

    def test_years_component_saturates(self):
        ten = make_cv(experience=[make_role(start="2015-01", end="2025-01")])
        thirty = make_cv(experience=[make_role(start="1995-01", end="2025-01")])
        gain = experience_score(thirty, today=TODAY).total - experience_score(ten, today=TODAY).total
        assert 0 < gain < 15

    def test_seniority_lifts_the_score(self):
        junior = make_cv(experience=[make_role(seniority=Seniority.junior)])
        director = make_cv(experience=[make_role(seniority=Seniority.director)])
        assert experience_score(director, today=TODAY).total > experience_score(junior, today=TODAY).total

    def test_current_role_beats_a_finished_one(self):
        current = make_cv(experience=[make_role(start="2020-01", end=None, is_current=True)])
        # Ended before TODAY, not in the same month: an end month is inclusive, so a role
        # ending in January is still being worked on the first of January.
        past = make_cv(experience=[make_role(start="2020-01", end="2025-06")])
        assert experience_score(current, today=TODAY).total > experience_score(past, today=TODAY).total

    def test_long_gaps_are_penalized_and_explained(self):
        cv = make_cv(
            experience=[
                make_role(start="2010-01", end="2015-01"),
                make_role(start="2020-01", end=None, is_current=True),
            ]
        )
        result = experience_score(cv, today=TODAY)
        assert any("unaccounted for" in note for note in result.notes)

    def test_time_spent_studying_is_not_an_employment_gap(self):
        """A PhD between an internship and the first job is not unemployment."""
        gap = [
            make_role(start="2015-06", end="2015-09", is_internship=True),
            make_role(start="2020-01", end=None, is_current=True),
        ]
        without_study = make_cv(education=[make_education(start_year=None, end_year=None)], experience=gap)
        with_study = make_cv(
            education=[make_education(degree_level=DegreeLevel.doctorate, start_year=2016, end_year=2019)],
            experience=gap,
        )
        assert any("unaccounted for" in n for n in experience_score(without_study, today=TODAY).notes)
        studied = experience_score(with_study, today=TODAY)
        assert not any("unaccounted for" in n for n in studied.notes)
        assert studied.total > experience_score(without_study, today=TODAY).total

    def test_a_degree_finished_long_before_the_first_job_does_not_cover_a_later_gap(self):
        """Clipping matters: a 2005 degree must not excuse a 2015 gap."""
        cv = make_cv(
            education=[make_education(start_year=2001, end_year=2005)],
            experience=[
                make_role(start="2010-01", end="2012-01"),
                make_role(start="2020-01", end=None, is_current=True),
            ],
        )
        assert any("unaccounted for" in n for n in experience_score(cv, today=TODAY).notes)

    def test_study_shrinks_a_gap_even_when_it_does_not_erase_it(self):
        roles = [
            make_role(start="2010-01", end="2015-01"),
            make_role(start="2022-01", end=None, is_current=True),
        ]
        undated = make_cv(education=[make_education(start_year=None, end_year=None)], experience=roles)
        partly = make_cv(education=[make_education(start_year=2016, end_year=2017)], experience=roles)

        def gap_months(cv):
            note = next(n for n in experience_score(cv, today=TODAY).notes if "unaccounted for" in n)
            return int(note.split()[0])

        assert gap_months(partly) == gap_months(undated) - 24  # the two studied years

    def test_study_that_closes_a_gap_improves_the_score(self):
        roles = [
            make_role(start="2010-01", end="2015-01"),
            make_role(start="2017-02", end=None, is_current=True),
        ]
        undated = make_cv(education=[make_education(start_year=None, end_year=None)], experience=roles)
        studied = make_cv(education=[make_education(start_year=2016, end_year=2016)], experience=roles)
        assert any("unaccounted for" in n for n in experience_score(undated, today=TODAY).notes)
        result = experience_score(studied, today=TODAY)
        assert not any("unaccounted for" in n for n in result.notes)
        assert result.total > experience_score(undated, today=TODAY).total

    def test_undated_roles_use_the_neutral_continuity_default(self):
        cv = make_cv(experience=[make_role(start=None, end=None)])
        result = experience_score(cv, today=TODAY)
        assert any("neutral continuity" in note for note in result.notes)

    def test_empty_cv_scores_without_crashing(self):
        result = experience_score(ExtractedCV(), today=TODAY)
        assert 0 <= result.total <= 100


class TestScoringOnlyCountsQualifyingDegrees:
    def test_a_short_certificate_does_not_lend_an_elite_rank(self):
        """A one-week course at MIT must not carry MIT's rank into the score."""
        cv = make_cv(
            education=[
                make_education(institution="Nowhere Institute", degree_level=DegreeLevel.bachelors),
                make_education(institution="MIT", degree_level=DegreeLevel.other, degree="Certificate"),
            ]
        )
        matches = [
            UniversityMatch(query="nowhere"),
            UniversityMatch(query="mit", matched_name="MIT", world_rank=1, confidence=1.0),
        ]
        assert best_world_rank(cv, matches) is None

    def test_an_elite_earlier_degree_still_counts(self):
        cv = make_cv(
            education=[
                make_education(institution="Nowhere Institute", degree_level=DegreeLevel.masters),
                make_education(institution="MIT", degree_level=DegreeLevel.bachelors),
            ]
        )
        matches = [
            UniversityMatch(query="nowhere"),
            UniversityMatch(query="mit", matched_name="MIT", world_rank=1, confidence=1.0),
        ]
        assert best_world_rank(cv, matches) == 1

    def test_gpa_does_not_cherry_pick_from_a_lower_degree(self):
        """A strong bachelor's grade cannot stand in for a missing master's grade."""
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.masters, gpa_value=3.0, gpa_scale=4.0),
                make_education(degree_level=DegreeLevel.bachelors, gpa_value=4.0, gpa_scale=4.0),
            ]
        )
        fraction, _ = representative_gpa(cv)
        assert fraction == pytest.approx(0.75)

    def test_gpa_walks_down_to_the_next_degree_that_reports_one(self):
        cv = make_cv(
            education=[
                make_education(degree_level=DegreeLevel.doctorate, gpa_value=None, gpa_scale=None, gpa_fraction=None),
                make_education(degree_level=DegreeLevel.masters, gpa_value=3.6, gpa_scale=4.0),
            ]
        )
        fraction, _ = representative_gpa(cv)
        assert fraction == pytest.approx(0.9)


class TestFairnessProperties:
    def test_an_unlisted_institution_outscores_a_very_poorly_ranked_one(self):
        """Coverage gaps in the ranking table must not be charged to the candidate."""
        assert rank_score(None) > rank_score(5000)

    def test_an_in_progress_degree_is_not_treated_as_an_employment_gap(self):
        studying = make_cv(
            education=[make_education(in_progress=True, end_year=TODAY.year + 1)],
            experience=[make_role(start="2022-01", end="2023-01")],
        )
        idle = make_cv(
            education=[make_education(in_progress=False, end_year=TODAY.year + 1)],
            experience=[make_role(start="2022-01", end="2023-01")],
        )
        assert experience_score(studying, today=TODAY).total > experience_score(idle, today=TODAY).total

    def test_a_stale_in_progress_degree_earns_no_waiver(self):
        """ "Expected 2018" on a CV read in 2026 is a stale line, not evidence of study."""
        stale = make_cv(
            education=[make_education(in_progress=True, end_year=TODAY.year - 8)],
            experience=[make_role(start="2022-01", end="2023-01")],
        )
        notes = experience_score(stale, today=TODAY).notes
        assert any("No current role" in note for note in notes)

    def test_an_out_of_range_month_is_treated_as_undatable_not_clamped(self):
        """Clamping 2024-13 to December would invent a date the CV does not contain."""
        cv = make_cv(experience=[make_role(start="2024-13", end="2025-01")])
        assert net_years_of_experience(cv, today=TODAY) == 0.0
        assert any("unusable dates" in note for note in experience_score(cv, today=TODAY).notes)

    def test_the_rank_source_is_named_in_the_breakdown(self):
        match = UniversityMatch(query="q", matched_name="MIT", world_rank=1, confidence=1.0)
        notes = education_score(make_cv(), [match]).notes
        assert any("taken from MIT" in note for note in notes)

    def test_roles_with_unusable_dates_are_reported_not_silently_dropped(self):
        cv = make_cv(
            experience=[
                make_role(start="2020-01", end="2022-01"),
                make_role(start=None, end=None, employer="Undated Co"),
            ]
        )
        notes = experience_score(cv, today=TODAY).notes
        assert any("unusable dates" in note for note in notes)


class TestBreakdownLines:
    def test_first_line_is_the_components_then_the_notes(self):
        cv = make_cv(education=[make_education(gpa_value=None, gpa_scale=None, gpa_fraction=None)])
        breakdown = education_score(cv, [UniversityMatch(query="q")])
        lines = breakdown_lines("education", breakdown)
        assert lines[0].startswith("education: institution ")
        assert lines[1:] == breakdown.notes


class TestWeights:
    def test_defaults_are_normalized(self):
        weights = Weights()
        assert weights.institution + weights.gpa + weights.degree_level == pytest.approx(1.0)
        assert weights.years + weights.seniority + weights.continuity == pytest.approx(1.0)

    def test_rejects_weights_that_do_not_sum_to_one(self):
        with pytest.raises(ValueError, match="education weights"):
            Weights(institution=0.9, gpa=0.9, degree_level=0.9)

    def test_custom_weights_shift_the_result(self):
        cv = make_cv()
        match = [UniversityMatch(query="q", matched_name="MIT", world_rank=1, confidence=1.0)]
        gpa_heavy = Weights(institution=0.1, gpa=0.8, degree_level=0.1)
        assert education_score(cv, match, gpa_heavy).total != education_score(cv, match).total


class TestScienceLadder:
    """The research positions: a doctorate is the entry ticket, and the rungs are what the years
    were spent *on* -- artificial intelligence, and leading."""

    def _cv(self, *, level=DegreeLevel.doctorate, discipline=Discipline.computing, roles=None, **kw):
        return make_cv(
            education=[make_education(institution="MIT", degree_level=level, discipline=discipline)],
            experience=[make_role(employer="A Lab", sector=Sector.academia, start="2018-01", end="2024-12")]
            if roles is None
            else roles,
            **kw,
        )

    def _years_of_ai(self, years, **kw):
        """One role of exactly `years` years, ending the month before TODAY."""
        fields = {
            "employer": "A Lab",
            "sector": Sector.academia,
            "seniority": Seniority.mid,
            "ai_work": True,
            # TODAY is the first of January 2026, and a CV's end month is inclusive.
            "start": f"{2026 - int(years)}-01",
            "end": "2025-12",
        }
        return make_role(**(fields | kw))

    def test_a_doctorate_alone_is_a_scientist(self):
        """The first rung is what a fresh doctorate is for: no AI years are required to reach it."""
        assert science_role(self._cv(), today=TODAY) is Role.scientist

    def test_over_seven_years_of_ai_is_a_senior_scientist(self):
        assert science_role(self._cv(roles=[self._years_of_ai(8)]), today=TODAY) is Role.senior_scientist

    def test_seven_years_exactly_is_not(self):
        """ "More than seven": a candidate on the boundary keeps the rung below it."""
        cv = self._cv(roles=[self._years_of_ai(7)])
        assert ai_years(cv, today=TODAY) == 7.0
        assert science_role(cv, today=TODAY) is Role.scientist

    def test_a_principal_needs_the_ai_years_and_the_leading_years(self):
        cv = self._cv(roles=[self._years_of_ai(11, leads=True)])
        assert ai_years(cv, today=TODAY) > 10.0
        assert leadership_years(cv, today=TODAY) > 5.0
        assert science_role(cv, today=TODAY) is Role.principal_scientist

    def test_the_ai_years_without_the_leading_years_stop_at_senior(self):
        """A Principal Scientist is a research lead, so the two conditions are both required."""
        cv = self._cv(roles=[self._years_of_ai(11, leads=False)])
        assert leadership_years(cv, today=TODAY) == 0.0
        assert science_role(cv, today=TODAY) is Role.senior_scientist

    def test_the_leading_years_without_the_ai_years_do_not_reach_it_either(self):
        cv = self._cv(roles=[self._years_of_ai(11, leads=True, ai_work=False)])
        assert leadership_years(cv, today=TODAY) > 5.0
        assert science_role(cv, today=TODAY) is Role.scientist

    def test_five_years_of_leading_exactly_is_not_more_than_five(self):
        cv = self._cv(roles=[self._years_of_ai(11, leads=False), self._years_of_ai(5, leads=True)])
        assert leadership_years(cv, today=TODAY) == 5.0
        assert science_role(cv, today=TODAY) is Role.senior_scientist

    def test_a_long_career_in_other_parts_of_computing_is_still_a_scientist(self):
        """The rung is about the subject of the work, not its length: twenty years of systems
        engineering with a computing doctorate is the ladder's first rung, not its last."""
        cv = self._cv(roles=[self._years_of_ai(20, ai_work=False)])
        assert ai_years(cv, today=TODAY) == 0.0
        assert science_role(cv, today=TODAY) is Role.scientist

    def test_work_nobody_could_place_does_not_count_as_ai(self):
        """`ai_work` is null when the CV does not say enough to tell, and an unproven claim is not
        eight years of machine learning."""
        cv = self._cv(roles=[self._years_of_ai(20, ai_work=None)])
        assert ai_years(cv, today=TODAY) == 0.0
        assert science_role(cv, today=TODAY) is Role.scientist

    def test_the_role_itself_says_whether_it_was_a_leading_one(self):
        """Asked of the extraction, not inferred from the title: a professor supervising six
        doctoral students leads a research group whatever the seniority ladder makes of the word
        "Professor", and a "Lead Engineer" with nobody to lead does not."""
        professor = self._cv(roles=[self._years_of_ai(6, seniority=Seniority.senior, leads=True)])
        assert leadership_years(professor, today=TODAY) > 5.0
        titled = self._cv(roles=[self._years_of_ai(6, seniority=Seniority.lead, leads=False)])
        assert leadership_years(titled, today=TODAY) == 0.0

    def test_a_role_that_does_not_say_is_not_leading(self):
        """The rung asks for evidence of five years of it; an unread role is not evidence."""
        cv = self._cv(roles=[self._years_of_ai(11, seniority=Seniority.senior, leads=None)])
        assert leadership_years(cv, today=TODAY) == 0.0
        assert science_role(cv, today=TODAY) is Role.senior_scientist

    @pytest.mark.parametrize(
        "seniority",
        [Seniority.unknown, Seniority.mid, Seniority.senior, Seniority.lead, Seniority.manager, Seniority.executive],
    )
    def test_the_seniority_of_the_title_does_not_answer_it(self, seniority):
        """One rule, not two. A seniority fallback for roles the flag does not settle would let a CV
        draw leadership years from whichever of the two rules was kinder to each role -- and it
        would buy nothing, since a record too old to carry this flag carries no `ai_work` either
        and already sits on the first rung."""
        cv = self._cv(roles=[self._years_of_ai(6, seniority=seniority, leads=None)])
        assert leadership_years(cv, today=TODAY) == 0.0

    def test_two_ai_roles_in_the_same_months_are_not_two_careers(self):
        """A month is one month however many roles cover it -- the same rule gross experience uses,
        so "AI years" and "years of experience" can be compared."""
        cv = self._cv(roles=[self._years_of_ai(8), self._years_of_ai(8, employer="Another Lab")])
        assert ai_years(cv, today=TODAY) == pytest.approx(8.0, abs=0.1)

    def test_an_ai_internship_counts_at_half(self):
        """The same weight experience gives one: an internship is real, and it is not a career."""
        cv = self._cv(roles=[self._years_of_ai(4, is_internship=True)])
        assert ai_years(cv, today=TODAY) == pytest.approx(2.0, abs=0.1)

    def test_without_a_doctorate_the_ladder_does_not_apply(self):
        """Not "Scientist at level zero" -- the positions are simply not open."""
        assert science_role(self._cv(level=DegreeLevel.masters, roles=[self._years_of_ai(11)]), today=TODAY) is None

    def test_a_doctorate_in_another_field_does_not_open_it(self):
        assert science_role(self._cv(discipline=Discipline.science), today=TODAY) is None
        assert science_role(self._cv(discipline=Discipline.humanities), today=TODAY) is None

    def test_mathematics_counts_as_the_field(self):
        """A maths PhD doing machine learning is a research scientist by any reading."""
        cv = self._cv(discipline=Discipline.mathematics, roles=[self._years_of_ai(8)])
        assert science_role(cv, today=TODAY) is Role.senior_scientist

    def test_a_doctorate_still_in_progress_does_not_open_it(self):
        """Nineteen CVs in one real corpus of three hundred list a doctorate in progress -- one of
        them starting in 2026 -- and reading those as doctorates tagged every one of them Scientist
        and hid them from every engineering shortlist. A Scientist post is for someone who has the
        degree."""
        cv = self._cv(roles=[self._years_of_ai(11, leads=True)])
        cv.education[0].in_progress = True
        assert science_role(cv, today=TODAY) is None

    def test_and_leaves_them_on_the_engineering_ladder_where_they_belong(self):
        cv = self._cv(roles=[self._years_of_ai(11, leads=True)])
        cv.education[0].in_progress = True
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert candidate.research_role is None
        assert engineering_role(candidate) is Role.senior_software_engineer
        assert candidate.fits_roles == [Role.senior_software_engineer]

    def test_an_unclassified_doctorate_does_not_open_it(self):
        """The gate needs the field established, not merely unrefuted."""
        assert science_role(self._cv(discipline=None), today=TODAY) is None

    def test_the_figures_behind_the_rung_are_measured_once_and_carried_with_it(self):
        """A reviewer questioning a rung is asking about these two numbers, so they travel with it
        rather than being recomputed by whoever displays the tag."""
        profile = research_profile(self._cv(roles=[self._years_of_ai(11, leads=True)]), today=TODAY)
        assert profile.roles == [Role.principal_scientist]
        assert profile.ai_years > 10.0
        assert profile.leadership_years > 5.0
        assert profile.years == profile.ai_years

    def test_an_academic_career_no_longer_zeroes_a_doctors_education(self):
        """The gate that zeroes an all-academic career must not fire on the very candidates the
        research ladder exists for."""
        cv = self._cv()
        assert experience_is_academic_only(cv) is False
        assert _scored(cv).total > 0

    def test_a_researcher_with_no_industry_role_is_told_so_rather_than_marked_down(self):
        notes = " ".join(_scored(self._cv()).notes)
        assert "which the science ladder prefers" in notes
        assert "Academic only" not in notes

    def test_industry_experience_removes_the_note(self):
        cv = self._cv()
        cv.experience.append(make_role(employer="Google", sector=Sector.industry, start="2025-01", end="2025-12"))
        assert "science ladder prefers" not in " ".join(_scored(cv).notes)

    def test_the_ladder_counts_doctoral_years_in_full(self):
        """Net experience discounts study time to a tenth, which is right for a taught degree and
        wrong for a doctorate: those years *are* the research career. Thirteen years in labs must
        not read as four."""
        cv = make_cv(
            education=[
                make_education(
                    institution="MIT",
                    degree_level=DegreeLevel.doctorate,
                    discipline=Discipline.computing,
                    start_year=2012,
                    end_year=2024,
                )
            ],
            experience=[
                make_role(
                    employer="A Lab",
                    sector=Sector.academia,
                    leads=True,
                    ai_work=True,
                    start="2012-01",
                    end="2024-12",
                )
            ],
        )
        assert net_years_of_experience(cv, today=TODAY) < 3.0  # almost all of it ran alongside the PhD
        assert science_years(cv, today=TODAY) > 12.0
        assert ai_years(cv, today=TODAY) > 12.0
        assert science_role(cv, today=TODAY) is Role.principal_scientist

    def test_the_engineering_ladder_keeps_the_discount(self):
        """The two ladders read the same CV differently, and that is the point."""
        cv = make_cv(
            education=[make_education(start_year=2012, end_year=2024)],
            experience=[make_role(employer="Acme", start="2012-01", end="2024-12")],
        )
        assert fitted_roles(cv, today=TODAY) == [Role.research_assistant]

    def test_the_flag_travels_on_the_candidate(self):
        cv = self._cv(roles=[self._years_of_ai(8, leads=True)])
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=cv)
        assert candidate.research_role is Role.senior_scientist
        assert candidate.research_years >= candidate.years_experience
        # The numbers the rung was chosen on travel with it, for a surface that has to explain it.
        assert candidate.ai_years > 7.0
        assert candidate.leadership_years > 7.0
        # The doctorate closes the engineering ladder, so the research rung is the only position.
        assert engineering_role(candidate) is None
        assert candidate.fits_roles == [Role.senior_scientist]

    def test_a_candidate_without_a_doctorate_carries_only_the_engineering_rung(self):
        candidate = Scorer(today=TODAY).build(
            candidate_id="c", source_path="c.pdf", cv=self._cv(level=DegreeLevel.masters)
        )
        assert candidate.research_role is None
        assert engineering_role(candidate) is not None
        assert candidate.fits_roles == [engineering_role(candidate)]

    def test_a_doctorate_outside_the_field_leaves_a_candidate_on_neither_ladder(self):
        """Not an engineer this process would hire, and not a scientist either -- so no position,
        rather than a position they would never be offered."""
        candidate = Scorer(today=TODAY).build(
            candidate_id="c", source_path="c.pdf", cv=self._cv(discipline=Discipline.engineering)
        )
        assert engineering_role(candidate) is None
        assert candidate.research_role is None
        assert candidate.fits_roles == []


class TestHIndexFeatured:
    """On the research ladder the h-index is the only way onto the Featured list, and a requirement
    for it: judged against the candidate's own rung, and absent means not featured."""

    #: The role that lands a candidate on each rung, over one span of years. Written as what the
    #: rule reads -- was the work AI, was it a leading post -- so a test can name the rung whose bar
    #: it is testing instead of encoding the rule a second time in dates.
    ROLE_FOR_RUNG: ClassVar[dict[Role, dict]] = {
        Role.scientist: {"ai_work": False, "leads": False},
        Role.senior_scientist: {"ai_work": True, "leads": False},
        Role.principal_scientist: {"ai_work": True, "leads": True},
    }

    def _cv(self, h_index, *, rung=Role.senior_scientist):
        return make_cv(
            h_index=h_index,
            education=[
                make_education(
                    institution="Nowhere Institute",
                    institution_country=None,
                    degree_level=DegreeLevel.doctorate,
                    discipline=Discipline.computing,
                )
            ],
            experience=[
                make_role(
                    employer="A Lab",
                    sector=Sector.academia,
                    start="2015-01",
                    end="2025-12",
                    **self.ROLE_FOR_RUNG[rung],
                )
            ],
        )

    @pytest.mark.parametrize("rung", list(ROLE_FOR_RUNG))
    def test_the_fixture_lands_on_the_rung_it_names(self, rung):
        """Otherwise every bar below is being read against the wrong rung, and silently."""
        assert science_role(self._cv(None, rung=rung), today=TODAY) is rung

    def _reasons(self, cv, scorer):
        return featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY)

    def test_reaching_your_own_bar_earns_the_label(self, scorer):
        """Eleven years of AI work with no leading post is a Senior Scientist, and that bar is 20."""
        assert self._reasons(self._cv(20), scorer) == ["h-index 20 (Senior Scientist bar: 20)"]

    def test_falling_short_of_it_does_not(self):
        assert POSITIONS[Role.senior_scientist].h_index_bar == 20
        assert self._reasons(self._cv(19), Scorer(today=TODAY)) == []

    def test_the_bar_rises_with_the_rung(self, scorer):
        """The same h-index that features a Scientist is thin for a Principal."""
        junior = self._cv(12, rung=Role.scientist)
        senior = self._cv(12)
        assert self._reasons(junior, scorer) == ["h-index 12 (Scientist bar: 10)"]
        assert self._reasons(senior, scorer) == []

    def test_a_candidate_off_the_science_ladder_is_not_judged_on_it(self):
        """An h-index on an engineer's CV is not nothing, but it is not this ladder's bar."""
        cv = make_cv(
            h_index=40,
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme", sector=Sector.industry, start="2018-01", end="2024-12")],
        )
        assert self._reasons(cv, Scorer(today=TODAY)) == []

    def test_no_h_index_on_the_cv_is_not_a_zero(self, scorer):
        assert self._reasons(self._cv(None), scorer) == []

    def test_a_publication_count_is_not_a_route_to_the_label(self, scorer):
        """Volume is what a CV says about itself. The index is the one measure of how the work was
        received, so a research post that cannot see it is not looking at a featured candidate."""
        cv = self._cv(None)
        cv.publications_count = 80  # three times the bar for this rung
        assert self._reasons(cv, scorer) == []

    def test_nor_alongside_an_h_index_that_falls_short(self, scorer):
        cv = self._cv(19)  # the Senior Scientist bar is 20
        cv.publications_count = 80
        assert self._reasons(cv, scorer) == []

    def test_a_top_tier_doctorate_does_not_feature_a_scientist_on_its_own(self, scorer):
        """The rule is the h-index, not the institution: a #1 PhD with no index is not featured."""
        cv = self._cv(None)
        cv.education[0].institution = "MIT"
        cv.education[0].institution_country = None
        assert scorer.match_institutions(cv)[0].world_rank == 2
        assert self._reasons(cv, scorer) == []

    def test_and_is_named_beside_the_index_once_the_bar_is_cleared(self, scorer):
        """Still why a reviewer reads this one first -- it just cannot earn the label alone."""
        cv = self._cv(21)
        cv.education[0].institution = "MIT"
        cv.education[0].institution_country = None
        assert self._reasons(cv, scorer) == [
            "h-index 21 (Senior Scientist bar: 20)",
            "Massachusetts Institute of Technology (#2)",
        ]

    def test_a_register_that_has_caught_up_with_the_cv_is_what_counts(self, scorer):
        """An h-index only grows. A CV written two years ago understates a number the register has
        since passed the bar with, and the label should not turn on which document is older."""
        from cvscan.scholar import ScholarRecord

        record = ScholarRecord(
            orcid="0000-0001-8657-1282", name="A", h_index=22, works=60, citations=900, affiliation=None
        )
        cv = self._cv(15)  # their own figure, below the Senior Scientist bar of 20
        reasons = featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY, scholar=record)
        assert reasons == ["h-index 22 via OpenAlex (Senior Scientist bar: 20)"]

    def test_and_a_register_lagging_behind_the_cv_is_not(self, scorer):
        from cvscan.scholar import ScholarRecord

        record = ScholarRecord(orcid="0000-0001-8657-1282", name="A", h_index=3, works=6, citations=9, affiliation=None)
        cv = self._cv(21)
        reasons = featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY, scholar=record)
        assert reasons == ["h-index 21 (Senior Scientist bar: 20)"]

    def test_a_looked_up_index_clears_the_bar_and_says_where_it_came_from(self, scorer):
        """Nine of three hundred CVs state one, so the ORCID lookup is how most of them are read."""
        from cvscan.scholar import ScholarRecord

        record = ScholarRecord(
            orcid="0000-0001-8657-1282", name="A", h_index=24, works=60, citations=900, affiliation=None
        )
        cv = self._cv(None)
        reasons = featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY, scholar=record)
        assert reasons == ["h-index 24 via OpenAlex (Senior Scientist bar: 20)"]

    def test_the_gate_does_not_touch_the_engineering_ladder(self, scorer):
        """It is a rule about research posts. An engineer is featured on their institution and their
        employers, and no h-index is asked of them."""
        cv = make_cv(
            education=[make_education(institution="MIT")],
            experience=[make_role(employer="Google", sector=Sector.industry, start="2018-01", end="2024-12")],
        )
        assert cv.h_index is None
        assert self._reasons(cv, scorer) == [
            "Massachusetts Institute of Technology (#2)",
            "Google (7.0 yrs)",
        ]

    def test_publications_alone_do_not_feature_someone_off_the_ladder(self, scorer):
        """A long list on an engineer's CV is not this ladder's bar."""
        cv = make_cv(
            publications_count=80,
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme", sector=Sector.industry, start="2018-01", end="2024-12")],
        )
        assert self._reasons(cv, scorer) == []


class TestWhoIsWorthLookingUp:
    """`needs_an_index` decides who ingest, a rescore and a backfill all ask OpenAlex about."""

    def _candidate(self, *, h_index=None, scholar_h_index=None, doctorate=True):
        cv = make_cv(
            h_index=h_index,
            education=[
                make_education(
                    institution="MIT",
                    degree_level=DegreeLevel.doctorate if doctorate else DegreeLevel.masters,
                    discipline=Discipline.computing,
                )
            ],
            experience=[make_role(employer="A Lab", ai_work=True, start="2018-01", end="2025-12")],
        )
        candidate = Scorer(today=TODAY).build(candidate_id="c", source_path="c.pdf", cv=cv)
        return candidate.model_copy(update={"scholar_h_index": scholar_h_index})

    def test_a_research_candidate_with_no_index_is_worth_asking_about(self):
        assert needs_an_index(self._candidate())

    def test_so_is_one_whose_own_figure_falls_short_of_their_bar(self):
        """A register that has indexed a paper the CV predates would settle it, so it is asked."""
        assert POSITIONS[Role.senior_scientist].h_index_bar == 20
        assert needs_an_index(self._candidate(h_index=15))

    def test_one_already_over_the_bar_is_not(self):
        assert not needs_an_index(self._candidate(h_index=21))

    def test_nor_is_one_a_lookup_has_already_answered_for(self):
        assert not needs_an_index(self._candidate(scholar_h_index=21))

    def test_and_nobody_off_the_research_ladder_is(self):
        """Nothing there is decided by an index, so asking would be a request made for nothing."""
        assert not needs_an_index(self._candidate(doctorate=False))


class TestFeatured:
    """The Featured label: a top-tier institution, a top-tier employer, or neither."""

    def _reasons(self, cv, scorer) -> list[str]:
        return featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY)

    def test_a_top_tier_institution_features_a_candidate_and_names_its_rank(self, scorer):
        cv = make_cv(education=[make_education(institution="MIT")], experience=[make_role(employer="Acme")])
        assert self._reasons(cv, scorer) == ["Massachusetts Institute of Technology (#2)"]

    def test_an_institution_outside_the_top_tier_does_not(self, scorer):
        """Well ranked is not top tier; the cutoff has to bite somewhere."""
        table = load_rankings()
        outside = next(u for u in table.universities if u.world_rank > FEATURED_RANK)
        cv = make_cv(
            education=[make_education(institution=outside.name, institution_country=outside.country)],
            experience=[make_role(employer="Acme")],
        )
        assert self._reasons(cv, scorer) == []

    def test_an_unranked_institution_does_not(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme")],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_short_course_at_a_top_institution_does_not_feature_a_candidate(self, scorer):
        """The same gate the score uses: a certificate does not carry an institution's rank."""
        cv = make_cv(
            education=[make_education(institution="MIT", degree_level=DegreeLevel.diploma, degree="Summer course")],
            experience=[make_role(employer="Acme")],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_top_employer_features_a_candidate_who_stayed(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Google LLC", start="2020-01", end="2023-12")],
        )
        assert self._reasons(cv, scorer) == ["Google (4.0 yrs)"]

    def test_an_internship_does_not_qualify_however_long(self, scorer):
        """Passing an interview is not the signal; the work holding up over time is."""
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Meta", is_internship=True, start="2020-01", end="2023-12")],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_stint_of_a_year_or_less_does_not_qualify(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Google", start="2023-01", end="2023-12")],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_promotion_is_one_tenure_rather_than_two_short_stints(self, scorer):
        """Two rows at one company, eight months each, is sixteen months of employment."""
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[
                make_role(employer="Google", title="Software Engineer", start="2022-01", end="2022-08"),
                make_role(employer="Google Research", title="Senior SWE", start="2022-09", end="2023-04"),
            ],
        )
        assert self._reasons(cv, scorer) == ["Google (1.3 yrs)"]

    def test_an_internship_does_not_pad_a_short_stint_into_qualifying(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[
                make_role(employer="Google", is_internship=True, start="2021-01", end="2021-12"),
                make_role(employer="Google", start="2022-01", end="2022-06"),
            ],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_role_with_unreadable_dates_carries_no_tenure(self, scorer):
        """The same treatment the experience score gives it: no dates, no duration."""
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Google", start=None, end=None, is_current=False)],
        )
        assert self._reasons(cv, scorer) == []

    def test_a_current_role_is_measured_to_the_scoring_date(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Google", start="2024-01", end=None, is_current=True)],
        )
        # 25 months: January 2024 to January 2026, the reference month being worked too.
        assert self._reasons(cv, scorer) == ["Google (2.1 yrs)"]

    def test_both_kinds_are_listed_with_the_institution_first(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Stanford University", institution_country="United States")],
            experience=[make_role(employer="Amazon Web Services", start="2019-01", end="2024-01")],
        )
        reasons = self._reasons(cv, scorer)
        assert reasons[0].startswith("Stanford University (#")
        assert reasons[1:] == ["Amazon (5.1 yrs)"]

    def test_one_employer_named_twice_is_one_reason(self, scorer):
        """Two roles at Google are one reason to feature the CV, not two."""
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[
                make_role(employer="Google", start="2018-01", end="2020-12"),
                make_role(employer="Google Research", start="2021-01", end="2023-12"),
            ],
        )
        assert self._reasons(cv, scorer) == ["Google (6.0 yrs)"]

    def test_an_ordinary_cv_is_not_featured(self, scorer):
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme")],
        )
        candidate = scorer.build(candidate_id="abc", source_path="cv.pdf", cv=cv)
        assert candidate.featured_for == []
        assert candidate.featured is False

    def test_the_scorer_records_the_reasons_on_the_candidate(self, scorer):
        candidate = scorer.build(candidate_id="abc", source_path="cv.pdf", cv=make_cv())
        assert candidate.featured is True
        assert candidate.featured_for == ["Massachusetts Institute of Technology (#2)"]


class TestScorer:
    def test_build_resolves_rankings_and_fills_derived_fields(self, scorer):
        candidate = scorer.build(candidate_id="abc", source_path="cv.pdf", cv=make_cv(), raw_text="body")
        assert candidate.best_world_rank == 2  # MIT
        assert candidate.best_degree_level is DegreeLevel.bachelors
        assert candidate.years_experience > 0
        assert candidate.education_score.total > 0
        assert candidate.university_matches[0].matched_name == "Massachusetts Institute of Technology"

    def test_matches_stay_aligned_with_education_entries(self, scorer):
        cv = make_cv(
            education=[
                make_education(institution="Nowhere Institute", institution_country=None),
                make_education(institution="University of Oxford", institution_country="United Kingdom"),
            ]
        )
        candidate = scorer.build(candidate_id="abc", source_path="cv.pdf", cv=cv)
        assert len(candidate.university_matches) == 2
        assert not candidate.university_matches[0].matched
        assert candidate.university_matches[1].world_rank == 5


class TestAPostdocIsNotADegree:
    """One real CV listed a Stanford postdoc in its education section. It was scored as though
    Stanford had awarded a doctorate -- ahead of the university that actually did -- and the same
    entry was subtracted from the candidate's professional experience as though it were study.
    One mislabelled line, costing them in both directions at once."""

    def _cv(self, **parts):
        from cvscan.models import Education

        awarded = Education(
            institution="University of British Columbia",
            degree="PhD in Computer Science",
            degree_level=DegreeLevel.doctorate,
            field_of_study="Computer Science",
            start_year=2012,
            end_year=2017,
        )
        postdoc = Education(
            institution="Stanford University",
            degree="Postdoctoral scholar",
            degree_level=DegreeLevel.doctorate,
            field_of_study="Computer Science",
            start_year=2017,
            end_year=2018,
            conferred_degree=False,
        )
        return make_cv(education=[postdoc, awarded], **parts)

    def test_it_does_not_lend_its_institution_to_the_score(self):
        from cvscan.scoring import qualifying_education

        kept = qualifying_education(self._cv())
        assert [one.institution for one in kept] == ["University of British Columbia"]

    def test_it_is_not_the_candidates_highest_qualification(self):
        from cvscan.models import highest_degree

        top = highest_degree(self._cv().education)
        assert top is not None and top.degree == "PhD in Computer Science"

    def test_it_is_not_the_doctorate_that_opens_the_research_ladder(self):
        """A candidate whose only doctorate-level entry is a postdoc has not been awarded one."""
        from cvscan.models import Education, holds_doctorate

        only_postdoc = [
            Education(
                institution="Stanford University",
                degree="Postdoctoral scholar",
                degree_level=DegreeLevel.doctorate,
                conferred_degree=False,
            )
        ]
        assert holds_doctorate(only_postdoc) is False
        assert holds_doctorate(self._cv().education) is True

    def test_it_is_not_subtracted_from_professional_experience(self):
        """These spans are deducted from a career. A postdoc is that career, not time away from it."""
        from cvscan.scoring import _education_spans

        spans = _education_spans(self._cv(), today=date(2026, 1, 1))
        assert len(spans) == 1, "the postdoc was counted as study and taken off their experience"

    def test_a_real_degree_is_untouched(self):
        from cvscan.models import Education
        from cvscan.scoring import qualifying_education

        ordinary = make_cv(
            education=[
                Education(
                    institution="MIT",
                    degree="MSc",
                    degree_level=DegreeLevel.masters,
                    start_year=2010,
                    end_year=2012,
                )
            ]
        )
        assert [one.institution for one in qualifying_education(ordinary)] == ["MIT"]
