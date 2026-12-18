"""The table, its CSV, the employer and research lines, and the chat groups (`services.listing`).

Ported from the former UI's own tests when it was removed: the rules are the same, now asserted on
the plain rows every client gets instead of on a dataframe.
"""

from __future__ import annotations

import csv
import io

from cvscan.models import DegreeLevel, Discipline, Role, Sector
from cvscan.scoring import Scorer
from cvscan.services.listing import (
    EVERYONE_GROUP,
    FEATURED_GROUP,
    NO_POSITION_GROUP,
    TABLE_COLUMNS,
    candidate_groups,
    employer_column,
    research_summary,
    shown_employment,
    table_row,
    table_rows,
    to_csv,
)

from .conftest import TODAY, engineering_role, make_cv, make_education, make_role


def _built(candidate_id: str = "c", source_path: str = "/cvs/c.pdf", **cv):
    return Scorer(today=TODAY).build(candidate_id=candidate_id, source_path=source_path, cv=make_cv(**cv))


class TestTheTable:
    def test_every_row_carries_every_column_in_order(self):
        assert tuple(table_row(_built())) == TABLE_COLUMNS

    def test_an_unranked_institution_leaves_the_cell_empty(self):
        """A column of the word "None" is noise; the cell should simply be empty."""
        ranked = _built("r")
        unranked = _built("u", education=[make_education(institution="Nowhere Institute")])
        rows = table_rows([ranked, unranked])
        assert isinstance(rows[0]["world_rank"], int)
        assert rows[1]["world_rank"] is None
        assert to_csv(rows).splitlines()[2].split(",")[3] == ""

    def test_each_row_carries_its_own_tags(self):
        rows = table_rows([_built("a"), _built("b")], {"a": ["shortlist", "phone screen"]})
        assert [row["tags"] for row in rows] == ["shortlist, phone screen", ""]

    def test_the_featured_column_lists_the_reasons(self):
        candidate = _built(
            education=[make_education(institution="MIT", institution_country="United States")],
            experience=[make_role(employer="Google")],
        )
        assert table_row(candidate)["featured"] == "Massachusetts Institute of Technology (#2), Google (5.1 yrs)"

    def test_a_profile_from_a_search_names_the_search_where_a_filename_would_go(self):
        sourced = _built(source_path="sourced:Layla Haddad", full_name="Layla Haddad")
        assert sourced.from_search
        assert table_row(sourced)["source"] == "web search — no CV"

    def test_a_cv_names_its_file(self):
        assert table_row(_built(source_path="/cvs/amina.pdf"))["source"] == "amina.pdf"

    def test_the_csv_is_the_table_with_a_header(self):
        rows = table_rows([_built("a", full_name='Amina "Al" Rahman, PhD', skills=["Python", "SQL"])])
        read = list(csv.DictReader(io.StringIO(to_csv(rows))))
        assert tuple(read[0]) == TABLE_COLUMNS
        assert read[0]["name"] == 'Amina "Al" Rahman, PhD'
        assert read[0]["skills"] == "Python, SQL"


class TestEmployment:
    """From Software Engineer up, where someone works belongs beside where they studied."""

    def _candidate(self, *, years: tuple[str, str | None], employer: str = "Cruise", **role):
        start, end = years
        return _built(
            education=[make_education(institution="MIT")],
            experience=[make_role(employer=employer, start=start, end=end, **role)],
        )

    def test_an_engineer_shows_where_they_work(self):
        candidate = self._candidate(years=("2018-01", None), is_current=True)
        assert shown_employment(candidate) == ("Cruise", True)
        assert employer_column(candidate) == "Cruise"

    def test_a_finished_role_is_marked_as_the_last_one(self):
        candidate = self._candidate(years=("2015-01", "2021-12"))
        assert shown_employment(candidate) == ("Cruise", False)
        assert employer_column(candidate) == "Cruise (last)"

    def test_a_research_assistant_does_not(self):
        """At that level the reviewer is asking what someone studied, not where they work."""
        candidate = self._candidate(years=("2024-01", "2025-06"))
        assert engineering_role(candidate) is Role.research_assistant
        assert shown_employment(candidate) is None
        assert table_row(candidate)["employer"] == ""

    def test_an_internship_is_not_shown_as_employment(self):
        candidate = self._candidate(years=("2016-01", "2024-12"), employer="Google", is_internship=True)
        assert shown_employment(candidate) is None


class TestTheResearchRecord:
    """The published record has to be visible, not only implied by a Featured badge."""

    def _candidate(self, *, level=DegreeLevel.doctorate, h_index=None, publications=None, **role):
        # Thirteen years of AI work in a leading post: the Principal Scientist rung, whose bars are
        # the highest, so a summary read against the wrong rung shows up rather than passing.
        fields = {
            "employer": "A Lab",
            "sector": Sector.academia,
            "leads": True,
            "ai_work": True,
            "start": "2012-01",
            "end": "2024-12",
        }
        return _built(
            h_index=h_index,
            publications_count=publications,
            education=[make_education(institution="MIT", degree_level=level, discipline=Discipline.computing)],
            experience=[make_role(**(fields | role))],
        )

    def test_the_summary_states_the_record_against_the_bar_for_the_rung(self):
        """The gap is the useful part, and a missed bar says nothing on the badge."""
        summary = research_summary(self._candidate(h_index=18, publications=40))
        assert summary.startswith("Principal Scientist — ")
        assert "h-index 18 (bar 30)" in summary
        assert "40 publications (bar 50)" in summary

    def test_it_says_why_the_rung_before_reading_the_bars(self):
        summary = research_summary(self._candidate(h_index=18))
        assert summary.startswith("Principal Scientist — 13.0 yrs of AI work, 13.0 leading · ")

    def test_it_says_when_a_cv_states_neither(self):
        assert "states neither" in research_summary(self._candidate())

    def test_there_is_no_research_line_off_the_ladder(self):
        assert research_summary(self._candidate(level=DegreeLevel.masters, h_index=9)) == ""

    def test_the_table_carries_both_figures(self):
        row = table_row(self._candidate(h_index=18, publications=40))
        assert (row["h_index"], row["publications"]) == (18, 40)

    def test_the_table_carries_the_years_a_rung_was_decided_on(self):
        row = table_row(self._candidate())
        assert (row["ai_years"], row["leadership_years"]) == (13.0, 13.0)

    def test_those_columns_are_blank_off_the_research_ladder(self):
        """Nothing on the engineering ladder turns on them."""
        row = table_row(self._candidate(level=DegreeLevel.masters))
        assert (row["ai_years"], row["leadership_years"]) == (None, None)


class TestYearsNoRoleWasJudgedFor:
    """A CV read before roles carried `ai_work` and `leads` stores 0 for both, for want of an answer.
    Every surface says so rather than showing the 0 as if it were a finding."""

    def _unjudged(self, **role):
        fields = {"employer": "A Lab", "sector": Sector.industry, "start": "2012-01", "end": "2024-12"}
        return _built(
            education=[
                make_education(institution="MIT", degree_level=DegreeLevel.doctorate, discipline=Discipline.computing)
            ],
            experience=[make_role(**(fields | role))],
        )

    def test_the_record_says_whether_either_was_judged(self):
        candidate = self._unjudged()
        assert (candidate.ai_work_assessed, candidate.leading_assessed) == (False, False)
        judged = self._unjudged(ai_work=False, leads=True)
        assert (judged.ai_work_assessed, judged.leading_assessed) == (True, True)

    def test_a_cv_with_no_roles_has_nothing_unjudged(self):
        """No roles is no years, which is simply true."""
        candidate = _built(experience=[])
        assert (candidate.ai_work_assessed, candidate.leading_assessed) == (True, True)

    def test_one_judged_role_is_enough_to_show_the_figure(self):
        candidate = _built(experience=[make_role(ai_work=True), make_role(start="2010-01", end="2018-12")])
        assert candidate.ai_work_assessed and not candidate.leading_assessed

    def test_the_summary_and_the_table_say_not_assessed(self):
        candidate = self._unjudged()
        assert candidate.research_role is not None
        assert " — AI work not assessed, leading not assessed" in research_summary(candidate)
        row = table_row(candidate)
        assert (row["ai_years"], row["leadership_years"]) == ("not assessed", "not assessed")
        assert "not assessed,not assessed" in to_csv([row])

    def test_the_stored_figures_and_the_rung_are_unchanged(self):
        """Display only: what ranks and filters is still the 0."""
        candidate = self._unjudged()
        assert (candidate.ai_years, candidate.leadership_years) == (0.0, 0.0)


class TestChatGroups:
    """Who a new conversation can be about, a group at a time."""

    def test_nobody_offered_means_no_groups(self):
        assert candidate_groups([]) == {}

    def test_everyone_comes_first_then_positions_then_the_cross_cutting_groups(self):
        engineer = _built(
            "e",
            education=[make_education(institution="MIT", institution_country="United States")],
            experience=[make_role(employer="Google", start="2016-01", end="2025-12")],
        )
        # A doctorate outside computing and mathematics: no ladder takes it.
        nowhere = _built(
            "n",
            education=[make_education(degree_level=DegreeLevel.doctorate, discipline=Discipline.other)],
        )
        assert engineer.fits_roles and engineer.featured and not nowhere.fits_roles
        groups = candidate_groups([engineer, nowhere])
        names = list(groups)
        assert names[0] == EVERYONE_GROUP and groups[EVERYONE_GROUP] == ["e", "n"]
        assert names[-2:] == [FEATURED_GROUP, NO_POSITION_GROUP]
        assert groups[FEATURED_GROUP] == ["e"]
        assert groups[NO_POSITION_GROUP] == ["n"]
        # Only positions somebody holds, each with somebody in it.
        assert all(groups[name] for name in names)

    def test_no_position_may_be_labelled_like_a_group(self):
        """A position named "Featured" would be read as the group of that name."""
        from cvscan.profiles import RESERVED_LABELS

        assert {EVERYONE_GROUP, FEATURED_GROUP, NO_POSITION_GROUP} == {"Everyone", "Featured", "No open position"}
        assert {one.casefold() for one in (EVERYONE_GROUP, FEATURED_GROUP, NO_POSITION_GROUP)} == RESERVED_LABELS
