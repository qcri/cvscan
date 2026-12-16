"""Several positions and field exclusions on GET /candidates, and POST /interpret's reading."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvscan.api import app, get_settings, get_store
from cvscan.api.routes.words import get_reader
from cvscan.focus import FieldOfWork, Focus
from cvscan.interpret import Request
from cvscan.models import Role
from cvscan.scoring import Scorer
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_role

#: Started in these years, with nothing else different, each lands on one engineering rung.
STARTS = {
    "junior": "2023-01",  # research assistant
    "mid": "2019-01",  # software engineer
    "senior": "2014-01",  # senior software engineer
    "principal": "2005-01",  # principal software engineer
}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    store = Store(tmp_path / "words.db")
    for candidate_id, start in STARTS.items():
        store.upsert(
            Scorer(today=TODAY).build(
                candidate_id=candidate_id,
                source_path=f"/cvs/{candidate_id}.pdf",
                cv=make_cv(experience=[make_role(employer="Globex", start=start, end="present")]),
            )
        )
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        test_client.store = store  # type: ignore[attr-defined]
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def ids(response) -> set[str]:
    assert response.status_code == 200, response.text
    return {one["id"] for one in response.json()["items"]}


class TestSeveralPositions:
    def test_the_rungs_join_as_any_by_default(self, client):
        found = client.get("/candidates", params={"position": ["software-engineer", "principal-software-engineer"]})
        assert ids(found) == {"mid", "principal"}
        assert found.json()["total"] == 2

    def test_all_of_them_needs_every_rung(self, client):
        params = {"position": ["software-engineer", "principal-software-engineer"], "positions_match": "all"}
        assert ids(client.get("/candidates", params=params)) == set()

    def test_one_position_is_the_same_shortlist_as_role(self, client):
        for role in Role:
            by_role = ids(client.get("/candidates", params={"role": role.value}))
            assert ids(client.get("/candidates", params={"position": role.value})) == by_role

    def test_role_and_position_together_are_both_rungs(self, client):
        params = {"role": "senior-software-engineer", "position": "research-assistant"}
        assert ids(client.get("/candidates", params=params)) == {"senior", "junior"}

    def test_a_tighter_years_bound_sent_alongside_is_kept(self, client):
        # `role` replaces the years filters; `position` keeps the tighter of the two, so asking for
        # at least 20 years within the band of two rungs leaves only the principal.
        params = {"position": ["senior-software-engineer", "principal-software-engineer"], "years_min": 20}
        assert ids(client.get("/candidates", params=params)) == {"principal"}
        assert ids(client.get("/candidates", params={"role": "principal-software-engineer", "years_min": 1})) == {
            "principal"
        }

    def test_the_old_parameters_are_unchanged(self, client):
        schema = client.get("/openapi.json").json()
        params = {one["name"] for one in schema["paths"]["/candidates"]["get"]["parameters"]}
        assert {"role", "sort", "limit", "offset", "q", "tag", "tags_match", "in_field_only"} <= params
        assert ids(client.get("/candidates")) == set(STARTS)


class TestFieldExclusion:
    def test_an_excluded_field_drops_only_those_judged_in_it(self, client):
        client.store.remember_focus("mid", Focus(field=FieldOfWork.networking, because="RF planning."))
        client.store.remember_focus("senior", Focus(field=FieldOfWork.ai, because="Trains models."))
        found = client.get("/candidates", params={"exclude_field": ["networking", "it_support"]})
        # The unjudged stay: not classified is not excluded.
        assert ids(found) == {"junior", "senior", "principal"}

    def test_someone_who_also_did_machine_learning_is_kept_unless_asked(self, client):
        client.store.remember_focus("mid", Focus(field=FieldOfWork.networking, because="RF.", also_ai=True))
        assert "mid" in ids(client.get("/candidates", params={"exclude_field": "networking"}))
        params = {"exclude_field": "networking", "keep_also_ai": False}
        assert "mid" not in ids(client.get("/candidates", params=params))


def reads_as(request: Request):
    app.dependency_overrides[get_reader] = lambda: lambda prompt: request


class TestInterpret:
    def test_the_reading_comes_back_as_filters_without_touching_the_list(self, client):
        reads_as(Request(reading="Senior engineers with Python", positions=[Role.senior_software_engineer]))
        response = client.post("/interpret", json={"words": "senior engineers who know python"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["reading"] == "Senior engineers with Python"
        assert body["filters"]["position"] == ["senior-software-engineer"]
        assert body["conflicts"] == []

    def test_the_current_filters_are_narrowed_not_replaced(self, client):
        reads_as(Request(reading="at least five years", years_min=5, skills=["Python"]))
        current = {"years_min": 10, "tag": ["shortlist"], "position": ["principal-software-engineer"]}
        body = client.post("/interpret", json={"words": "five years, python", "current": current}).json()
        assert body["filters"]["years_min"] == 10  # the tighter floor
        assert body["filters"]["tag"] == ["shortlist"]
        assert body["filters"]["skill"] == ["Python"]
        # The sentence named no position, so the one already chosen stands.
        assert body["filters"]["position"] == ["principal-software-engineer"]

    def test_replacing_positions_already_chosen_is_named(self, client):
        reads_as(Request(reading="a research assistant", positions=[Role.research_assistant]))
        current = {"position": ["software-engineer", "senior-software-engineer"]}
        body = client.post("/interpret", json={"words": "a research assistant", "current": current}).json()
        assert body["filters"]["position"] == ["research-assistant"]
        assert any("positions already set" in one for one in body["conflicts"])

    def test_invented_values_are_dropped_and_said(self, client):
        reads_as(Request(reading="Haskell people", skills=["Haskell"]))
        body = client.post("/interpret", json={"words": "haskell"}).json()
        assert body["filters"]["skill"] == []
        assert any("Haskell" in one for one in body["could_not"])

    def test_the_filters_can_be_sent_to_candidates_as_they_are(self, client):
        reads_as(
            Request(reading="mid or principal", positions=[Role.software_engineer, Role.principal_software_engineer])
        )
        filters = client.post("/interpret", json={"words": "mid or principal"}).json()["filters"]
        params = {key: value for key, value in filters.items() if value not in (None, [], "")}
        assert ids(client.get("/candidates", params=params)) == {"mid", "principal"}

    def test_a_model_that_does_not_answer_is_a_502_and_changes_nothing(self, client):
        def broken(prompt):
            raise TimeoutError("no answer")

        app.dependency_overrides[get_reader] = lambda: broken
        response = client.post("/interpret", json={"words": "anyone"})
        assert response.status_code == 502
        assert "Nothing was changed" in response.json()["detail"]

    def test_a_deployment_with_no_model_says_so(self, client, monkeypatch):
        monkeypatch.setenv("CVSCAN_BACKEND", "sidecar")
        get_settings.cache_clear()
        response = client.post("/interpret", json={"words": "anyone"})
        assert response.status_code == 409
        assert "sidecar" in response.json()["detail"]
