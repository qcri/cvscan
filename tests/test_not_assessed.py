"""The CVs a position left out only because they were never assessed for AI work or leading.

A CV read before roles carried `ai_work` and `leads` stores 0 years of both, so a position asking for
more than some number of either leaves it out without having judged it. `SearchQuery.not_assessed_left_out`
lists exactly those, for a note under the shortlist. It is informational: the shortlist itself, its
order and every score stay as they are, which the last class checks.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cvscan.api import app, get_settings, get_store
from cvscan.models import DegreeLevel, Discipline, Role, Sector
from cvscan.profiles import CustomPosition, Thresholds
from cvscan.scoring import Scorer
from cvscan.search import SearchQuery, SkillsMatch, for_custom, for_role, for_roles, reads_unassessed_years
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_education, make_role

DOCTORATE = make_education(
    degree_level=DegreeLevel.doctorate, degree="PhD Computer Science", discipline=Discipline.computing
)
MASTERS = make_education(
    degree_level=DegreeLevel.masters, degree="MSc Computer Science", discipline=Discipline.computing
)


def _role(start: str = "2012-01", end: str = "2025-12", **flags):
    return make_role(employer="Northwind", sector=Sector.industry, start=start, end=end, **flags)


#: Who is in the store, by id: (highest degree, roles).
PEOPLE = {
    # Never assessed: every role's flags are unset, so 0 AI years and 0 leading years are stored.
    "unjudged": (DOCTORATE, [_role()]),
    "unjudged-masters": (MASTERS, [_role()]),
    "unjudged-short": (DOCTORATE, [_role(start="2025-01")]),
    # Assessed and found not to be AI work or leading: left out on the evidence, not for want of it.
    "judged-no": (DOCTORATE, [_role(ai_work=False, leads=False)]),
    # One role judged is enough to count as assessed.
    "partly-judged": (DOCTORATE, [_role(ai_work=False, leads=False), _role(start="2008-01", end="2011-12")]),
    # Over seven years of AI work and none leading: a Senior Scientist.
    "senior": (DOCTORATE, [_role(ai_work=True, leads=False)]),
    # Over ten years of AI work and over five leading: a Principal Scientist.
    "principal": (DOCTORATE, [_role(start="2010-01", ai_work=True, leads=True)]),
}


@pytest.fixture
def store(tmp_path) -> Store:
    store = Store(tmp_path / "people.db", scorer=Scorer(today=TODAY))
    scorer = Scorer(today=TODAY)
    for candidate_id, (degree, roles) in PEOPLE.items():
        cv = make_cv(full_name=candidate_id, education=[degree], experience=roles)
        store.upsert(scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv))
    return store


def ids(store: Store, query: SearchQuery) -> set[str]:
    return {one.id for one in store.search(query)}


def left_out(store: Store, query: SearchQuery) -> set[str]:
    found = ids(store, replace(query, not_assessed_left_out=True))
    assert store.count_matching(replace(query, not_assessed_left_out=True)) == len(found)
    return found


class TestTheFixture:
    def test_the_people_are_placed_as_their_names_say(self, store):
        placed = {one.id: one.fits_roles for one in store.search(SearchQuery())}
        assert placed["unjudged"] == [Role("scientist")]
        assert placed["senior"] == [Role("senior-scientist")]
        assert placed["principal"] == [Role("principal-scientist")]
        assert not store.get("unjudged").ai_work_assessed
        assert store.get("partly-judged").ai_work_assessed


class TestOwnPositions:
    """A saved, custom or drafted position: its rule is read off the stored measures."""

    def test_those_an_ai_threshold_left_out_unassessed(self, store):
        query = for_custom(SearchQuery(), CustomPosition(label="AI", more_than=Thresholds(ai_years=3)))
        assert ids(store, query) == {"senior", "principal"}
        assert left_out(store, query) == {"unjudged", "unjudged-masters", "unjudged-short"}

    def test_a_threshold_they_miss_on_the_evidence_still_counts(self, store):
        """Too few years of experience is a reason of its own: assessing AI work would not change it."""
        rule = CustomPosition(label="AI", more_than=Thresholds(years=5, ai_years=3))
        assert left_out(store, for_custom(SearchQuery(), rule)) == {"unjudged", "unjudged-masters"}

    def test_and_so_does_the_doctorate_rule(self, store):
        rule = CustomPosition(label="AI", doctorate="required", more_than=Thresholds(ai_years=3))
        assert left_out(store, for_custom(SearchQuery(), rule)) == {"unjudged", "unjudged-short"}

    def test_a_leading_threshold(self, store):
        """`senior` was assessed as not leading: left out on the evidence, so not listed."""
        rule = CustomPosition(label="Lead", more_than=Thresholds(leadership_years=2))
        assert ids(store, for_custom(SearchQuery(), rule)) == {"principal"}
        assert left_out(store, for_custom(SearchQuery(), rule)) == {"unjudged", "unjudged-masters", "unjudged-short"}

    def test_a_rule_with_no_ai_or_leading_threshold_leaves_nobody_out_this_way(self, store):
        rule = CustomPosition(label="Years", more_than=Thresholds(years=4))
        assert not reads_unassessed_years(for_custom(SearchQuery(), rule))
        assert left_out(store, for_custom(SearchQuery(), rule)) == set()

    def test_other_filters_still_narrow(self, store):
        query = for_custom(SearchQuery(q="unjudged"), CustomPosition(label="AI", more_than=Thresholds(ai_years=3)))
        assert left_out(store, replace(query, degree_levels=[DegreeLevel.masters])) == {"unjudged-masters"}


class TestProfilePositions:
    """A rung of the profiles file is decided by the stored placement; the note reads its rule."""

    def test_a_rung_on_ai_years(self, store):
        query = for_role(SearchQuery(), Role("senior-scientist"))
        assert reads_unassessed_years(query)
        assert ids(store, query) == {"senior"}
        # The principal meets this rung's threshold and sits on the one above: not left out by it.
        assert left_out(store, query) == {"unjudged", "unjudged-short"}

    def test_a_rung_on_ai_and_leading_years(self, store):
        """`senior` misses the leading threshold, and was assessed for it."""
        query = for_role(SearchQuery(), Role("principal-scientist"))
        assert left_out(store, query) == {"unjudged", "unjudged-short"}

    def test_several_rungs(self, store):
        query = for_roles(SearchQuery(), [Role("senior-scientist"), Role("principal-scientist")])
        assert ids(store, query) == {"senior", "principal"}
        assert left_out(store, query) == {"unjudged", "unjudged-short"}

    def test_two_rungs_of_one_ladder_that_must_both_fit_leave_nobody_out_this_way(self, store):
        """Nobody holds two rungs of a ladder, so assessing them would not put anyone on this list."""
        query = for_roles(SearchQuery(), [Role("scientist"), Role("senior-scientist")])
        query = replace(query, positions_match=SkillsMatch.all)
        assert ids(store, query) == set()
        assert left_out(store, query) == set()

    def test_a_rung_on_years_alone_and_no_position_leave_nobody_out_this_way(self, store):
        for query in (for_role(SearchQuery(), Role("senior-software-engineer")), SearchQuery()):
            assert not reads_unassessed_years(query)
            assert left_out(store, query) == set()

    def test_the_lowest_rung_has_no_threshold(self, store):
        assert left_out(store, for_role(SearchQuery(), Role("scientist"))) == set()


class TestTheApi:
    @pytest.fixture
    def client(self, store, tmp_path, monkeypatch):
        monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
        get_settings.cache_clear()
        settings = get_settings()
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path)
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()
        get_settings.cache_clear()

    def test_it_lists_and_counts_them_for_each_kind_of_position(self, client, store):
        rule = CustomPosition(label="AI", more_than=Thresholds(ai_years=3)).model_dump_json()
        for params in ({"position": "senior-scientist"}, {"custom_position": rule}):
            listed = client.get("/candidates", params={**params, "not_assessed_left_out": True}).json()
            names = {one["id"] for one in listed["items"]}
            assert names and listed["total"] == len(names)
            assert all(not one["ai_work_assessed"] for one in listed["items"])
            counted = client.get("/candidates", params={**params, "not_assessed_left_out": True, "limit": 0})
            assert counted.json()["total"] == len(names)

    def test_the_shortlist_is_what_it_was(self, client):
        rule = json.dumps({"label": "AI", "more_than": {"ai_years": 3}})
        shortlist = client.get("/candidates", params={"custom_position": rule}).json()
        assert {one["id"] for one in shortlist["items"]} == {"senior", "principal"}
