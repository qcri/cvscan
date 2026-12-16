"""The extraction schema's own rules: what counts as data, and how a source is labelled."""

from __future__ import annotations

from datetime import date

from cvscan.models import (
    ROLE_BANDS,
    ExperienceItem,
    ExtractedCV,
    Role,
    basename,
    source_label,
    year_month,
)
from cvscan.profiles import PROFILES, Measures
from cvscan.scoring import is_ongoing_role


class TestBlankStrings:
    """A model asked for a field it cannot find sometimes answers with an empty string."""

    def test_a_blank_name_is_absent_not_empty(self):
        """Otherwise the candidate lists under a blank name and sorts ahead of every real one."""
        assert ExtractedCV.model_validate({"full_name": ""}).full_name is None
        assert ExtractedCV.model_validate({"full_name": "   "}).full_name is None

    def test_surrounding_whitespace_is_trimmed(self):
        assert ExtractedCV.model_validate({"full_name": " Amina Rahman\n"}).full_name == "Amina Rahman"

    def test_blank_list_entries_are_dropped(self):
        """A blank skill would otherwise become a filterable facet of its own."""
        assert ExtractedCV.model_validate({"skills": ["Python", "", "  ", "SQL"]}).skills == ["Python", "SQL"]

    def test_real_values_are_untouched(self):
        cv = ExtractedCV.model_validate({"full_name": "Chen Wei", "skills": ["C++"], "email": "c@example.com"})
        assert (cv.full_name, cv.skills, cv.email) == ("Chen Wei", ["C++"], "c@example.com")


class TestSourceLabel:
    """What a reviewer sees in place of a name, when the CV has none."""

    def test_an_upload_marker_is_stripped(self):
        assert source_label("upload:resume.pdf") == "resume.pdf"

    def test_directories_are_stripped(self):
        assert source_label("/cvs/2026/resume.pdf") == "resume.pdf"

    def test_windows_separators_are_stripped_too(self):
        assert source_label(r"C:\cvs\2026\resume.pdf") == "resume.pdf"

    def test_a_bare_filename_is_left_alone(self):
        assert source_label("resume.pdf") == "resume.pdf"


class TestRoleDatesAreLeftAsStated:
    """The model records what the CV said. Whether a role is held *today* needs a reference
    date, so `scoring.is_ongoing_role` answers it and `Scorer.build` stores that answer."""

    def _role(self, **overrides) -> ExperienceItem:
        fields = {"employer": "Acme", "seniority": "mid", "start": "2022-01"} | overrides
        return ExperienceItem.model_validate(fields)

    def test_a_contradiction_survives_validation_untouched(self):
        role = self._role(end="2024-03", is_current=True)
        assert (role.end, role.is_current) == ("2024-03", True)

    def test_the_date_settles_it_when_asked_as_of_a_day(self):
        role = self._role(end="2024-03", is_current=True)
        assert is_ongoing_role(role, today=date(2026, 1, 1)) is False

    def test_a_role_ending_this_month_is_still_being_worked(self):
        """End months are inclusive on a CV, here as in the duration arithmetic."""
        assert is_ongoing_role(self._role(end="2026-01"), today=date(2026, 1, 1)) is True
        assert is_ongoing_role(self._role(end="2026-01"), today=date(2026, 1, 31)) is True
        assert is_ongoing_role(self._role(end="2025-12"), today=date(2026, 1, 1)) is False

    def test_a_bare_end_year_runs_to_december(self):
        assert is_ongoing_role(self._role(end="2026"), today=date(2026, 1, 1)) is True
        assert is_ongoing_role(self._role(end="2025"), today=date(2026, 1, 1)) is False

    def test_an_ongoing_marker_is_current_whatever_the_flag_says(self):
        for marker in ("present", "Current", "ongoing", "to date"):
            role = self._role(end=marker, is_current=False)
            assert is_ongoing_role(role, today=date(2026, 1, 1)) is True, marker

    def test_no_end_date_falls_back_to_the_flag(self):
        for stated in (True, False):
            assert is_ongoing_role(self._role(is_current=stated), today=date(2026, 1, 1)) is stated

    def test_an_unparseable_end_falls_back_to_the_flag(self):
        for end in ("last summer", "2024-present", "2024-03 to present"):
            assert is_ongoing_role(self._role(end=end, is_current=True), today=date(2026, 1, 1)) is True


class TestBasename:
    def test_a_windows_path_from_a_client_is_reduced_to_its_filename(self):
        assert basename(r"C:\Users\alice\resume.pdf") == "resume.pdf"

    def test_a_posix_path_is_reduced_too(self):
        assert basename("/home/alice/resume.pdf") == "resume.pdf"

    def test_a_bare_name_is_unchanged(self):
        assert basename("resume.pdf") == "resume.pdf"


class TestYearMonth:
    """One parser, shared by the scoring arithmetic and the is-it-current rule."""

    def test_a_full_date(self):
        assert year_month("2024-03", default_month=12) == (2024, 3)

    def test_a_bare_year_takes_the_default_month(self):
        assert year_month("2024", default_month=1) == (2024, 1)
        assert year_month("2024", default_month=12) == (2024, 12)

    def test_a_month_outside_the_year_is_refused(self):
        """Clamping would invent a date; refusing lets the role be reported as undatable."""
        assert year_month("2024-13", default_month=12) is None
        assert year_month("2024-00", default_month=12) is None

    def test_a_day_is_accepted_and_ignored(self):
        assert year_month("2024-03-15", default_month=12) == (2024, 3)

    def test_prose_and_markers_are_not_dates(self):
        for value in (None, "", "last summer", "present", "ongoing"):
            assert year_month(value, default_month=12) is None

    def test_a_date_glued_to_a_marker_is_not_a_date(self):
        """Prefix-parsing would read these as December 2024 and end an ongoing role."""
        for value in ("2024-present", "2024-03 to present", "2024-ongoing", "since-2024"):
            assert year_month(value, default_month=12) is None

    def test_a_two_digit_year_is_not_a_date(self):
        """`24-03` as year 24 would place the role two millennia ago."""
        assert year_month("24-03", default_month=12) is None


def _engineering_rung(years: float) -> Role:
    """The engineering position this many net years reach, as the shipped profiles place it."""
    (placed,) = PROFILES.place(
        Measures(years=years, ai_years=0, leadership_years=0, holds_doctorate=False, doctorate_in_field=False)
    )
    return Role(placed)


class TestRoleLadders:
    """The shipped profiles: two ladders, each ordered lowest first."""

    def _ladder(self, ladder_id: str) -> tuple[Role, ...]:
        (ladder,) = [one for one in PROFILES.ladders if one.id == ladder_id]
        return tuple(Role(position.id) for position in ladder.positions)

    def test_the_engineering_ladder_runs_from_research_assistant_to_principal(self):
        assert self._ladder("engineering") == (
            Role.research_assistant,
            Role.software_engineer,
            Role.senior_software_engineer,
            Role.principal_software_engineer,
        )

    def test_the_science_ladder_starts_at_scientist(self):
        """A doctorate is the entry ticket, so there is no junior rung below it."""
        assert self._ladder("science") == (Role.scientist, Role.senior_scientist, Role.principal_scientist)

    def test_every_position_is_on_exactly_one_ladder(self):
        placed = [role for ladder in ("engineering", "science") for role in self._ladder(ladder)]
        assert sorted(placed) == sorted(Role)

    def test_the_engineering_ladder_covers_every_span_of_years(self):
        for years in (0.0, 4.0, 4.5, 9.9, 12.0, 15.0, 40.0):
            assert _engineering_rung(years) in self._ladder("engineering")

    def test_the_boundary_years_belong_to_the_band_below(self):
        """Each band's upper bound is inclusive, so a candidate on it keeps the lower position."""
        assert _engineering_rung(4.0) is Role.research_assistant
        assert _engineering_rung(4.5) is Role.software_engineer
        assert _engineering_rung(10.0) is Role.software_engineer
        assert _engineering_rung(13.0) is Role.senior_software_engineer

    def test_the_bands_are_the_ones_shortlists_have_always_used(self):
        assert {
            Role.research_assistant: (None, 4.0),
            Role.software_engineer: (4.0, 10.0),
            Role.senior_software_engineer: (10.0, 15.0),
            Role.principal_software_engineer: (15.0, None),
        } == ROLE_BANDS

    def test_the_research_rungs_are_not_a_span_of_years(self):
        """Which is why they have no band: AI and leading years decide them instead.

        A research rung asks how much of the work was AI and how much of it was leading, so no
        number of years on its own answers it -- and a band here would be a second answer that
        could disagree with the one actually applied.
        """
        for rung in self._ladder("science"):
            assert rung not in ROLE_BANDS
        for level in self._ladder("engineering"):
            assert level in ROLE_BANDS
