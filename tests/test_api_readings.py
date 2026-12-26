"""The lines a reader is shown, worked out server-side: why an interview answer was set aside, what an
interview would be based on, a dossier's reading, and the candidates an answer names."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvscan.api import app, get_settings, get_store
from cvscan.interview import Coverage, Exchange, Interview, Mark
from cvscan.research import ClaimCheck, Dossier, PublicationRecord, Verdict
from cvscan.scoring import Scorer
from cvscan.services.interviews import why_set_aside
from cvscan.store import Store

from .conftest import TODAY, make_cv


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    store = Store(tmp_path / "readings.db")
    store.upsert(
        Scorer(today=TODAY).build(candidate_id="ada", source_path="/cvs/ada.pdf", cv=make_cv(full_name="Ada Lovelace"))
    )
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        test_client.store = store  # type: ignore[attr-defined]
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def exchange(**overrides) -> Exchange:
    fields = {"number": 1, "ask": "What did you build?", "withdrawn_text": "I built a compiler."}
    return Exchange(**(fields | overrides))


class TestWhySetAside:
    def test_an_invention_the_grader_caught_is_said_as_such(self):
        reason = why_set_aside(exchange(beyond_its_sources="a compiler nobody mentions", withdrawn=True))
        assert reason.startswith("The grader checked this and found a claim the evidence does not support")

    def test_no_source_named_is_missing_provenance_not_absent_evidence(self):
        assert why_set_aside(exchange(withdrawn=True)).startswith("No source was named for this")

    def test_nothing_answered_from_nothing(self):
        reason = why_set_aside(exchange(covered=Coverage.not_in_the_record))
        assert reason.startswith("Nothing in this text is supported by the record")

    def test_the_record_answered_nothing(self):
        reason = why_set_aside(exchange(covered=Coverage.not_in_the_record, sources=["CV"]))
        assert reason.startswith("The record answered nothing here")

    def test_otherwise_it_was_not_checked(self):
        assert why_set_aside(exchange(covered=Coverage.partly)).startswith("Nothing checked this against its sources")

    def test_every_reason_says_the_candidate_did_not_say_it(self):
        assert why_set_aside(exchange()).endswith("It was written in the candidate's voice and they did not say it.")

    def test_nothing_folded_needs_no_reason(self):
        assert why_set_aside(exchange(withdrawn_text="")) == ""


def test_the_interview_carries_its_reasons(client):
    client.store.remember_interview(
        "ada",
        Interview(
            candidate_id="ada",
            exchanges=[
                exchange(number=1, withdrawn=True),
                Exchange(number=2, ask="Why?", answer="Because.", mark=Mark.strong),
            ],
        ),
    )
    body = client.get("/candidates/ada/interview").json()
    assert set(body["set_aside"]) == {"1"}
    assert body["set_aside"]["1"].startswith("No source was named")


def test_the_basis_says_there_is_no_research_before_a_run(client):
    body = client.get("/candidates/ada/interview/basis").json()
    assert body["research_version"] is None
    assert body["told"]
    assert body["warning"] == ""
    client.store.remember_research("ada", Dossier(candidate_id="ada", researched_as="Ada Lovelace"))
    body = client.get("/candidates/ada/interview/basis").json()
    assert body["research_version"] == 1
    assert body["told"] == ""


def test_a_dossier_reads_with_its_claims_in_words(client):
    record = PublicationRecord(
        claims=[ClaimCheck(title="On engines", outcome="probably", year=1843)], found_by="claims"
    )
    client.store.remember_research(
        "ada",
        Dossier(candidate_id="ada", researched_as="Ada Lovelace", identity=Verdict.corroborated, publications=record),
    )
    reading = client.get("/candidates/ada/research").json()["reading"]
    assert reading["different_name"] == ""
    assert reading["publications"]["claims"][0]["said"] == "confirmed — published under another form of their name"
    assert reading["publications"]["claims"][0]["tone"] == "good"
    assert reading["publications"]["shown_as"] == "published work"
    assert reading["counted"]


def test_a_dossier_about_an_earlier_name_says_so(client):
    client.store.remember_research("ada", Dossier(candidate_id="ada", researched_as="Grace Hopper"))
    reading = client.get("/candidates/ada/research").json()["reading"]
    assert "researched as “Grace Hopper”" in reading["different_name"]
    assert reading["no_publications"]


def test_a_read_conversation_links_the_candidates_its_answers_name(client):
    session = client.store.start_chat(["ada"], "About Ada", owner_id=None)
    client.store.add_chat_message(session.id, "user", "Who is strongest?")
    client.store.add_chat_message(session.id, "assistant", "Ada Lovelace, by some way.")
    messages = client.get(f"/chats/{session.id}").json()["messages"]
    assert messages[0]["mentions"] == []
    assert messages[1]["mentions"] == ["ada"]
