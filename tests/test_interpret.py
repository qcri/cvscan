"""A reviewer's sentence, turned into filters they can see and correct.

The translation is a model's judgement. These are the properties that decide whether the result is
trustworthy rather than merely impressive: that it never filters in a way a reviewer could not have
filtered by hand, and that it says out loud which part of the request it could not express.
"""

from __future__ import annotations

from pathlib import Path

from cvscan.focus import FieldOfWork
from cvscan.interpret import Request, as_query, interpret, vocabulary
from cvscan.models import DegreeLevel, Role
from cvscan.scoring import Scorer
from cvscan.search import SearchQuery, SkillsMatch, for_role, for_roles
from cvscan.store import Store

from .conftest import TODAY, make_cv


def a_store(tmp_path: Path) -> Store:
    store = Store(tmp_path / "x.db")
    store.upsert(
        Scorer(today=TODAY).build(
            candidate_id="a1", source_path="/cvs/a.pdf", cv=make_cv(skills=["PyTorch", "Kubernetes"])
        )
    )
    return store


class TestWhatTheModelIsGiven:
    def test_it_is_shown_the_vocabulary_that_exists(self, tmp_path: Path):
        """So "LLM experience" lands on a skill some candidate actually has, rather than one that
        matches nobody and quietly empties the page."""
        said = vocabulary(a_store(tmp_path).facets())
        assert "PyTorch" in said
        assert "<skills>" in said and "<employers>" in said

    def test_the_request_and_the_vocabulary_are_kept_apart(self, tmp_path: Path):
        """The sentence is an instruction; the vocabulary is data out of a database of CVs, and a
        CV is written by the person being judged."""
        seen: list[str] = []
        interpret(
            "senior engineers",
            facets=a_store(tmp_path).facets(),
            reader=lambda p: seen.append(p) or Request(reading="x"),
        )
        assert "<request>" in seen[0] and "<vocabulary>" in seen[0]


class TestTurningASentenceIntoFilters:
    def test_a_named_position_sets_that_rung(self, tmp_path: Path):
        """ "Senior software engineer" is a rung cvscan knows, carrying its own experience band --
        better than the model guessing at years."""
        read = Request(reading="Senior software engineers.", positions=[Role.senior_software_engineer])
        query, _ = as_query(read)
        assert query.years_min is not None and query.years_max is not None
        assert query.exclude_doctorate is True

    def test_two_rungs_are_both_searched(self):
        """ "A software or senior software engineer" is two rungs, and somebody fitting either one
        is an answer to it. One band cannot say that; an OR over the rungs can."""
        read = Request(
            reading="Software engineers at either rung.",
            positions=[Role.software_engineer, Role.senior_software_engineer],
        )
        query, _ = as_query(read)
        assert query.positions == [Role.software_engineer, Role.senior_software_engineer]
        # No single band is claimed, because no single band would be true of both.
        assert (query.years_min, query.years_max) == (None, None)

    def test_rungs_from_both_ladders_can_be_asked_for_together(self):
        """A union of bands could not express this: the science rungs carry no band at all."""
        read = Request(reading="Either.", positions=[Role.principal_software_engineer, Role.scientist])
        query, _ = as_query(read)
        assert query.positions == [Role.principal_software_engineer, Role.scientist]
        assert query.exclude_doctorate is False, "a scientist holds one; the engineer rung must not veto it"

    def test_skills_are_applied_with_the_match_the_sentence_implies(self):
        read = Request(reading="Both skills.", skills=["PyTorch", "CUDA"], skills_all=True)
        assert as_query(read)[0].skills_match is SkillsMatch.all
        loose = Request(reading="Either skill.", skills=["PyTorch", "CUDA"])
        assert as_query(loose)[0].skills_match is SkillsMatch.any

    def test_a_negation_becomes_an_exclusion(self):
        read = Request(reading="No telecom.", exclude_fields=[FieldOfWork.networking])
        assert as_query(read)[0].exclude_fields == [FieldOfWork.networking]

    def test_filters_the_sentence_did_not_name_are_left_alone(self):
        """A filter nobody asked for narrows the list for a reason the reviewer cannot see."""
        read = Request(reading="Just a doctorate.", degree_levels=[DegreeLevel.doctorate])
        query, _ = as_query(read)
        assert query.skills == [] and query.institutions == [] and query.employer is None
        assert query.years_min is None

    def test_it_narrows_what_the_reviewer_already_had(self):
        """Typing a sentence should not silently discard the tag they set before typing it."""
        already = SearchQuery(tags=["shortlist"])
        query, _ = as_query(Request(reading="With PyTorch.", skills=["PyTorch"]), already)
        assert query.tags == ["shortlist"]
        assert query.skills == ["PyTorch"]


class TestSayingWhatItCouldNotDo:
    def test_an_unexpressable_clause_comes_back_named(self):
        """ "Good companies" is not a field cvscan has. Inventing `employer = "Google"` would answer
        a question nobody asked, with a list that looks right."""
        read = Request(
            reading="Software engineers, ranked by experience.",
            positions=[Role.software_engineer],
            could_not=["'good companies' — cvscan has no measure of an employer's quality"],
        )
        assert read.could_not
        assert "good companies" in read.could_not[0]

    def test_a_reading_that_cannot_be_had_leaves_the_filters_alone(self, tmp_path: Path):
        """The reviewer is told the sentence could not be read, and keeps what they had."""

        def reader(prompt: str) -> Request:
            raise RuntimeError("the endpoint is down")

        assert interpret("anything", facets=a_store(tmp_path).facets(), reader=reader) is None


class TestWhatItHadToSetAside:
    """`SearchQuery` holds one skills list, one employer and one job title. A sentence naming a
    different one cannot be merged with what the reviewer had, and replacing it can let in people
    the earlier filter kept out -- so the replacement is reported rather than done quietly."""

    def test_a_different_skill_replaces_rather_than_widening(self):
        """Union would be worse than replacement: with "any of" matching, Python plus Rust admits
        people with Rust and no Python -- a wider list in answer to a request for more."""
        base = SearchQuery(skills=["Python"])
        query, conflicts = as_query(Request(reading="x", skills=["Rust"]), base)
        assert query.skills == ["Rust"]
        assert any("Python" in one and "Rust" in one for one in conflicts)

    def test_a_different_employer_is_named_not_merged(self):
        base = SearchQuery(employer="Google")
        query, conflicts = as_query(Request(reading="x", employer="Microsoft"), base)
        assert query.employer == "Microsoft"
        assert any("Google" in one for one in conflicts)

    def test_exclusions_still_union_because_they_can_only_narrow(self):
        from cvscan.focus import FieldOfWork

        base = SearchQuery(exclude_fields=[FieldOfWork.networking])
        query, conflicts = as_query(Request(reading="x", exclude_fields=[FieldOfWork.it_support]), base)
        assert query.exclude_fields == [FieldOfWork.networking, FieldOfWork.it_support]
        assert conflicts == []

    def test_a_rung_cannot_lower_a_floor_the_reviewer_set(self):
        """Naming a junior position after asking for twelve years must not admit five-year people."""
        base = SearchQuery(years_min=12)
        query, _ = as_query(Request(reading="x", positions=[Role.software_engineer]), base)
        assert query.years_min == 12

    def test_refusing_the_rescue_is_not_undone_by_a_request_that_allows_it(self):
        """ "No telecom at all" must survive a later sentence that merely did not object."""
        base = SearchQuery(keep_also_ai=False)
        query, _ = as_query(Request(reading="x", keep_also_ai=True), base)
        assert query.keep_also_ai is False

    def test_nothing_is_reported_when_there_was_nothing_to_set_aside(self):
        query, conflicts = as_query(Request(reading="x", skills=["Rust"]), SearchQuery())
        assert query.skills == ["Rust"]
        assert conflicts == []


class TestARungDoesNotUndoTheRequestAroundIt:
    """A position replaces the experience band, which is right -- it is a statement about which
    level is being hired for. What it must not do is replace the band *the same sentence asked
    for*, which is what reading the bounds before the request was merged in made it do."""

    def test_a_floor_the_sentence_named_survives_the_rung_it_named(self):
        """ "a software engineer with at least ten years" came back as the rung's four."""
        query, _ = as_query(Request(reading="x", positions=[Role.software_engineer], years_min=10.0))
        assert query.years_min == 10.0

    def test_it_survives_several_rungs_too(self):
        """Several rungs clear the band entirely and filter in SQL, so there was nothing left to
        intersect with and the sentence's own floor was simply gone."""
        query, _ = as_query(
            Request(
                reading="x",
                positions=[Role.software_engineer, Role.senior_software_engineer],
                years_min=10.0,
            )
        )
        assert query.years_min == 10.0

    def test_a_floor_above_the_bands_includes_the_number_asked_for(self):
        """A band starts *above* its lower number; "at least ten years" means ten. Restoring the
        number but keeping the band's exclusivity dropped everybody with exactly what was asked.
        The software-engineer band opens above four, so ten is strictly higher and is its own."""
        query, _ = as_query(Request(reading="x", positions=[Role.software_engineer], years_min=10.0))
        assert (query.years_min, query.years_min_exclusive) == (10.0, False)

    def test_the_same_number_from_both_takes_the_tighter_reading(self):
        """The senior band opens *above* ten, so "a senior engineer with at least ten years" is
        people past ten, not people at it. Two readings of one number intersect to the stricter."""
        query, _ = as_query(Request(reading="x", positions=[Role.senior_software_engineer], years_min=10.0))
        assert (query.years_min, query.years_min_exclusive) == (10.0, True)

    def test_a_rung_on_its_own_still_carries_its_whole_band(self):
        """The fix must not cost the thing the band is for."""
        query, _ = as_query(Request(reading="x", positions=[Role.software_engineer]))
        assert (query.years_min, query.years_min_exclusive, query.years_max) == (4.0, True, 10.0)

    def test_a_ceiling_the_reviewer_set_is_not_raised_by_a_rung(self):
        query, _ = as_query(Request(reading="x", positions=[Role.software_engineer]), SearchQuery(years_max=6.0))
        assert query.years_max == 6.0

    def test_a_doctorate_requirement_a_rung_overrules_is_reported(self):
        """It can admit people the reviewer's filter kept out, which is the one thing this is not
        allowed to do quietly."""
        query, conflicts = as_query(
            Request(reading="x", positions=[Role.software_engineer]),
            SearchQuery(doctorate_only=True),
        )
        assert not query.doctorate_only
        assert any("doctorate" in one for one in conflicts)

    def test_a_rung_that_overrules_nothing_reports_nothing(self):
        _, conflicts = as_query(Request(reading="x", positions=[Role.software_engineer]), SearchQuery())
        assert conflicts == []


class TestPickingOneRungAfterSeveral:
    def test_the_several_rung_predicate_goes(self):
        """It is ANDed with the new band, and two answers to "which position" intersect to nobody."""
        several = for_roles(SearchQuery(), [Role.software_engineer, Role.senior_software_engineer])
        assert for_role(several, Role.principal_software_engineer).positions == []

    def test_a_request_naming_one_rung_replaces_several_already_set(self):
        several = for_roles(SearchQuery(), [Role.software_engineer, Role.senior_software_engineer])
        query, _ = as_query(Request(reading="x", positions=[Role.principal_software_engineer]), several)
        assert query.positions == []
        assert query.years_min == 15.0, "the band of the rung actually asked for"


class TestLooseningIsReportedLikeAnyOtherSetAside:
    def test_dropping_all_of_them_for_any_of_them_is_named(self):
        """Two skills under "all" and the same two under "any" are a different filter. The lists
        match, so nothing else here notices, and the result admits people the reviewer excluded."""
        base = SearchQuery(skills=["Python", "Rust"], skills_match=SkillsMatch.all)
        query, conflicts = as_query(Request(reading="x", skills=["Python", "Rust"], skills_all=False), base)
        assert query.skills_match is SkillsMatch.any
        assert any("any of them" in one for one in conflicts)

    def test_tightening_to_all_of_them_is_not(self):
        base = SearchQuery(skills=["Python", "Rust"], skills_match=SkillsMatch.any)
        _, conflicts = as_query(Request(reading="x", skills=["Python", "Rust"], skills_all=True), base)
        assert conflicts == []

    def test_a_first_request_with_no_skills_set_says_nothing(self):
        """The mode defaults to `all` on an empty query, where there is nothing to loosen."""
        _, conflicts = as_query(Request(reading="x", skills=["Rust"]), SearchQuery())
        assert conflicts == []


class TestABoundAndItsInclusivityMoveTogether:
    def test_a_request_floor_does_not_inherit_the_old_bounds_exclusivity(self):
        """ "More than four years" already applied, plus a request for "at least ten", came out as
        *more than* ten -- dropping exactly the people the sentence asked for."""
        base = SearchQuery(years_min=4.0, years_min_exclusive=True)
        query, _ = as_query(Request(reading="x", years_min=10.0), base)
        assert (query.years_min, query.years_min_exclusive) == (10.0, False)

    def test_an_exclusive_base_floor_that_is_higher_keeps_being_exclusive(self):
        base = SearchQuery(years_min=8.0, years_min_exclusive=True)
        query, _ = as_query(Request(reading="x", years_min=2.0), base)
        assert (query.years_min, query.years_min_exclusive) == (8.0, True)

    def test_the_same_floor_from_both_stays_exclusive(self):
        base = SearchQuery(years_min=5.0, years_min_exclusive=True)
        query, _ = as_query(Request(reading="x", years_min=5.0), base)
        assert (query.years_min, query.years_min_exclusive) == (5.0, True)


class TestSwappingOneSetOfRungsForAnother:
    def test_it_is_reported_like_every_other_replacement(self):
        """Rungs already joined are their own filter, and no generic field shows them moving, so
        without this a request admitted a whole band in silence."""
        base = for_roles(SearchQuery(), [Role.senior_software_engineer, Role.principal_software_engineer])
        query, conflicts = as_query(
            Request(reading="x", positions=[Role.software_engineer, Role.senior_software_engineer]), base
        )
        assert query.positions == [Role.software_engineer, Role.senior_software_engineer]
        assert any("positions already set" in one for one in conflicts)

    def test_asking_for_the_same_rungs_again_reports_nothing(self):
        rungs = [Role.software_engineer, Role.senior_software_engineer]
        base = for_roles(SearchQuery(), rungs)
        _, conflicts = as_query(Request(reading="x", positions=rungs), base)
        assert conflicts == []
