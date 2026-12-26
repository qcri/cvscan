"""The presentation routes a web client reads: positions with their rules, and employment lines."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvscan.api import app, get_settings, get_store
from cvscan.models import POSITIONS, ROLE_LABELS, Role
from cvscan.scoring import Scorer
from cvscan.search import ROLE_PRESETS
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_role


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    store = Store(tmp_path / "views.db")
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        test_client.store = store  # type: ignore[attr-defined]
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def seed(client: TestClient, candidate_id: str, **overrides) -> None:
    candidate = Scorer(today=TODAY).build(
        candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=make_cv(**overrides)
    )
    client.store.upsert(candidate)  # type: ignore[attr-defined]


class TestPositions:
    def test_every_position_is_listed_in_the_files_order_with_its_rule(self, client):
        response = client.get("/positions")
        assert response.status_code == 200
        body = response.json()
        assert [one["role"] for one in body] == [role.value for role in POSITIONS]
        first = body[0]
        role = Role(first["role"])
        assert first["label"] == ROLE_LABELS[role]
        # The position's own description, capitalised and closed.
        rule = ROLE_PRESETS[role].describe()
        assert first["rule"] == rule[:1].upper() + rule[1:] + "."

    def test_research_rungs_carry_their_bars(self, client):
        body = {one["role"]: one for one in client.get("/positions").json()}
        for role, position in POSITIONS.items():
            assert body[role.value]["h_index_bar"] == position.h_index_bar
            assert body[role.value]["show_employer"] == position.show_employer


class TestEmployment:
    def test_a_role_still_held_is_ongoing(self, client):
        seed(client, candidate_id="now", experience=[make_role(employer="Globex", start="2014-01", end="present")])
        assert client.get("/employment", params={"id": "now"}).json() == [
            {"candidate_id": "now", "employer": "Globex", "ongoing": True}
        ]

    def test_a_finished_role_is_the_last_one_and_not_ongoing(self, client):
        seed(
            client,
            candidate_id="past",
            experience=[make_role(employer="Initech", start="2012-01", end="2021-06")],
        )
        [view] = client.get("/employment", params={"id": "past"}).json()
        assert view["employer"] == "Initech"
        assert view["ongoing"] is False

    def test_a_position_that_hides_the_employer_hides_it(self, client):
        # Two and a half years fits only Research Assistant, whose cards name what was studied.
        seed(client, candidate_id="ra", experience=[make_role(employer="Initech", start="2019-01", end="2021-06")])
        assert client.get("/employment", params={"id": "ra"}).json() == []

    def test_internships_never_stand_in_and_unknown_ids_are_omitted(self, client):
        seed(
            client,
            candidate_id="intern",
            experience=[make_role(employer="BigCo", is_internship=True)],
        )
        response = client.get("/employment", params=[("id", "intern"), ("id", "nobody")])
        assert response.status_code == 200
        assert response.json() == []

    def test_ids_are_required(self, client):
        assert client.get("/employment").status_code == 422

    def test_a_cv_with_no_roles_has_no_line(self, client):
        seed(client, candidate_id="fresh", experience=[])
        assert client.get("/employment", params={"id": "fresh"}).json() == []
        assert make_cv().experience  # the factory's default does have one; this record does not


class TestFieldsOfWork:
    def test_every_field_with_the_librarys_label(self, client):
        from cvscan.focus import FIELD_LABELS, FieldOfWork

        body = client.get("/fields-of-work").json()
        assert [one["field"] for one in body] == [one.value for one in FieldOfWork]
        assert body[0]["label"] == FIELD_LABELS[FieldOfWork(body[0]["field"])]
        assert all(one["meaning"] for one in body)


class TestScoring:
    def test_each_part_out_of_its_maximum_and_the_maxima_make_100(self, client):
        from cvscan.scoring import GPA_FLOOR, Scorer

        body = client.get("/scoring").json()
        assert sum(body["education"].values()) == pytest.approx(100)
        assert sum(body["experience"].values()) == pytest.approx(100)
        assert body["gpa_floor"] == GPA_FLOOR
        # The parts a scored record carries are the parts given a maximum here.
        candidate = Scorer(today=TODAY).build(candidate_id="x", source_path="/x.pdf", cv=make_cv())
        assert set(candidate.education_score.components) == set(body["education"])
        assert set(candidate.experience_score.components) == set(body["experience"])


class TestWhatTheWebAppAsksFor:
    """Routes a client reads so it shows the library's words rather than a copy of them."""

    def test_lines_are_the_librarys_research_summary(self, client):
        from cvscan.services.listing import research_summary

        seed(client, "a")
        body = client.get("/candidates/a/lines").json()
        assert body == {"research_summary": research_summary(client.store.get("a"))}  # type: ignore[attr-defined]
        assert client.get("/candidates/nobody/lines").status_code == 404

    def test_chat_groups_are_the_librarys_groups_over_the_store(self, client):
        from cvscan.services.listing import EVERYONE_GROUP, candidate_groups

        assert client.get("/chat-groups").json() == []
        seed(client, "a")
        seed(client, "b")
        body = client.get("/chat-groups").json()
        expected = candidate_groups(list(client.store.iter_candidates()))  # type: ignore[attr-defined]
        assert {one["name"]: one["ids"] for one in body} == expected
        assert body[0]["name"] == EVERYONE_GROUP
        assert sorted(body[0]["ids"]) == ["a", "b"]

    def test_a_candidates_own_conversations_are_listed_by_about(self, client):
        seed(client, "a")
        seed(client, "b")
        store = client.store  # type: ignore[attr-defined]
        alone = store.start_chat(["a"], "About a", owner_id=None)
        store.start_chat(["a", "b"], "Both", owner_id=None)
        assert [one["id"] for one in client.get("/chats", params={"about": "a"}).json()] == [alone.id]
        assert client.get("/chats", params={"about": "b"}).json() == []
        # Without `about`, everything, as before.
        assert len(client.get("/chats").json()) == 2

    def test_the_interview_is_off_on_a_sidecar_only_deployment(self, client, monkeypatch):
        assert client.get("/capabilities").json()["interview"]["ready"] is (get_settings().backend.value != "sidecar")
        monkeypatch.setenv("CVSCAN_BACKEND", "sidecar")
        get_settings.cache_clear()
        body = client.get("/capabilities").json()["interview"]
        assert body["ready"] is False
        assert "sidecar" in body["detail"]
