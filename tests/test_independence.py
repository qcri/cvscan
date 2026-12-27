"""Hiring workflow, step 3b: the CV database narrowed for people in cases, the exposures ledger and
"not independent", and the evidence each stage opened with.

The test that matters most is the sweep: every corpus route, called by a staff member who evaluates
a candidate blind, answers without any byte of that candidate. A route added later without a thought
for this fails it.
"""

from __future__ import annotations

import hashlib
import re

import pytest

from cvscan.api.access import Access, access_for
from cvscan.models import SuppliedDocument
from cvscan.scoring import Scorer

from .conftest import TODAY, make_cv
from .test_accounts import _routes
from .test_stages import PANEL, TWO, declare, setup, stage, submit, write
from .test_workflow import World, _isolate, store  # noqa: F401  (fixtures)

#: In the hidden candidate's name, CV text and assessment; in nothing else the store holds.
MARK = "Quixotelmark"


@pytest.fixture
def world(store) -> World:  # noqa: F811
    store.upsert(
        Scorer(today=TODAY).build(
            candidate_id="cand1",
            source_path="/cvs/cand1.pdf",
            cv=make_cv(full_name=f"Amina {MARK}", analysis=f"{MARK} opinion", email="amina@example.org"),
            raw_text=f"{MARK} cv text",
        )
    )
    store.upsert(
        Scorer(today=TODAY).build(
            candidate_id="cand2",
            source_path="/cvs/cand2.pdf",
            cv=make_cv(full_name="Basil Other", email="basil@example.org"),
            raw_text="other cv text",
        )
    )
    # Amina again, under the updated CV she sent later: a second record, the same email.
    store.upsert(
        Scorer(today=TODAY).build(
            candidate_id="cand3",
            source_path="/cvs/cand3.pdf",
            cv=make_cv(full_name="Amina Q.", email="Amina@Example.org "),
            raw_text="updated cv text",
        )
    )
    return World(store)


def staff2_evaluates(world: World, source: str = PANEL) -> str:
    """A case where staff2 -- who has the whole CV database -- evaluates cand1, blind."""
    case_id = world.case(world.template(source))
    for name in ("maya", "staff2"):
        assert world.assign(case_id, name, "evaluator").status_code == 201
    assert world.assign(case_id, "lina", "chair").status_code == 201
    declare(world, case_id, "maya", "staff2", "lina")
    opened = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
    assert opened.status_code == 200, opened.text
    return case_id


def _concrete(path: str) -> str:
    """A route template with every parameter filled: the hidden candidate where one is named."""
    path = path.replace("{candidate_id}", "cand1")
    return re.sub(r"\{[^}]+\}", "x", path)


class TestTheCorpusNarrowed:
    def test_a_blind_evaluator_is_refused_the_sheet_with_the_reason(self, world):
        case_id = staff2_evaluates(world)
        refused = world.as_("staff2").get("/candidates/cand1")
        assert refused.status_code == 403
        detail = refused.json()["detail"]
        assert detail["why"] == "evaluating" and detail["case_id"] == case_id
        assert MARK not in refused.text

    def test_lists_leave_them_out_and_say_how_many(self, world):
        staff2_evaluates(world)
        body = world.as_("staff2").get("/candidates").json()
        assert [one["id"] for one in body["items"]] == ["cand2"]
        # Her updated CV too: the same person under a second record.
        assert body["total"] == 1 and body["hidden_for_you"] == 2
        # The coordinator, who does not evaluate, is not narrowed.
        assert world.as_("staff").get("/candidates").json()["total"] == 3

    def test_every_corpus_route_keeps_the_candidate_out(self, world):
        staff2_evaluates(world)
        swept = 0
        for method, path in _routes():
            if method != "GET" or access_for(method, path) is not Access.STAFF:
                continue
            answer = world.as_("staff2").get(_concrete(path))
            swept += 1
            assert MARK not in answer.text, f"GET {path} leaked the hidden candidate"
            if "{candidate_id}" in path:
                assert answer.status_code == 403, f"GET {path} answered {answer.status_code}"
        assert swept > 20
        # And the sweep would have caught it: the same routes show the candidate to the coordinator.
        assert MARK in world.as_("staff").get("/candidates/cand1").text

    def test_a_revised_cv_made_mid_request_is_hidden_before_the_reply(self, world):
        from cvscan.api.access import Principal
        from cvscan.api.routes.ingest import _after

        staff2_evaluates(world)
        principal = Principal(user=world.store.user(world.ids["staff2"]))
        before = world.store.narrowing_for(world.ids["staff2"])
        world.store.upsert(
            Scorer(today=TODAY).build(
                candidate_id="cand4", source_path="/cvs/cand4.pdf", cv=make_cv(email="amina@example.org"), raw_text="v3"
            )
        )
        assert before.hides("cand4") is None
        assert _after(world.store, principal, before).hides("cand4") is not None

    def test_the_same_persons_other_record_is_hidden_for_the_same_reason(self, world):
        case_id = staff2_evaluates(world)
        refused = world.as_("staff2").get("/candidates/cand3")
        assert refused.status_code == 403
        assert refused.json()["detail"]["why"] == "evaluating" and refused.json()["detail"]["case_id"] == case_id
        assert world.as_("staff2").get("/candidates/cand2").status_code == 200

    def test_a_hidden_candidate_is_not_somebodys_duplicate(self, world):
        staff2_evaluates(world)
        assert world.as_("staff").get("/duplicates").json() != []
        assert world.as_("staff2").get("/duplicates").json() == []

    def test_it_comes_back_once_the_rule_allows_the_assessment(self, world):
        case_id = staff2_evaluates(world)
        for name in ("maya", "staff2"):
            write(world, case_id, name)
            submit(world, case_id, name)
        assert world.as_("staff2").get("/candidates/cand1").status_code == 200
        assert world.as_("staff2").get("/candidates").json()["hidden_for_you"] == 0

    def test_a_conflict_hides_them_for_good(self, world):
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "staff2", "evaluator")
        assert world.as_("staff2").put(f"/cases/{case_id}/declaration", json={"conflict": True}).status_code == 200
        assert world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "withdrawn"}).status_code == 200
        refused = world.as_("staff2").get("/candidates/cand1")
        assert refused.status_code == 403 and refused.json()["detail"]["why"] == "conflict"
        assert refused.json()["detail"]["case_id"] is None

    def test_an_owed_declaration_hides_them_until_made(self, world):
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "staff2", "observer")
        assert world.as_("staff2").get("/candidates/cand1").json()["detail"]["why"] == "declare"
        declare(world, case_id, "staff2")
        assert world.as_("staff2").get("/candidates/cand1").status_code == 200

    def test_the_assistant_is_off_while_narrowed(self, world):
        staff2_evaluates(world)
        refused = world.as_("staff2").post("/chats", json={"candidate_ids": ["cand2"]})
        assert refused.status_code == 403 and refused.json()["detail"]["why"] == "chat"
        assert world.as_("staff2").get("/chat-groups").status_code == 403
        assert world.as_("staff2").get("/chats").status_code == 200
        assert world.as_("staff").post("/chats", json={"candidate_ids": ["cand2"]}).status_code == 201

    def test_me_says_what_is_kept_from_me_in_counts(self, world):
        assert world.as_("staff2").get("/me/narrowing").json() == {"hidden": 0, "assistant": True}
        staff2_evaluates(world)
        assert world.as_("staff2").get("/me/narrowing").json() == {"hidden": 2, "assistant": False}
        assert world.as_("maya").get("/me/narrowing").json() == {"hidden": 0, "assistant": True}

    def test_no_new_case_about_them(self, world):
        staff2_evaluates(world)
        version = world.version(world.template(PANEL))
        body = {"candidate_id": "cand1", "template_version_id": version, "no_conflict": True}
        assert world.as_("staff2").post("/cases", json=body).status_code == 403

    def test_the_service_is_never_narrowed(self, world):
        from .test_workflow import SERVICE

        staff2_evaluates(world)
        assert world.client.get("/candidates/cand1", headers=SERVICE).status_code == 200


def roster_line(world: World, case_id: str, who: str, idx: int = 0, by: str = "staff") -> dict:
    lines = stage(world, case_id, by, idx).json()["roster"]
    return next(one for one in lines if one["user_id"] == world.ids[who])


class TestNotIndependent:
    def test_opening_the_sheet_before_evaluating_is_noted(self, world):
        assert world.as_("staff2").get("/candidates/cand1").status_code == 200
        case_id = staff2_evaluates(world)
        notes = roster_line(world, case_id, "staff2")["independence"]
        assert [(one["kind"], one["source"], one["before_case"]) for one in notes] == [("assessment", "sheet", True)]
        assert notes[0]["text"].startswith("Opened cvscan's assessment")
        assert roster_line(world, case_id, "maya")["independence"] == []

    def test_seeing_scores_in_the_list_is_noted_too(self, world):
        world.as_("staff2").get("/candidates")
        case_id = staff2_evaluates(world)
        assert [one["source"] for one in roster_line(world, case_id, "staff2")["independence"]] == ["list"]

    def test_a_stage_that_always_shows_the_assessment_is_not_affected(self, world):
        world.as_("staff2").get("/candidates/cand1")
        case_id = staff2_evaluates(world, PANEL.replace("decision: {rule: vote}", "ai_visibility: always"))
        assert roster_line(world, case_id, "staff2")["independence"] == []

    def test_what_is_seen_after_submitting_does_not_count(self, world):
        case_id = setup(world)
        for name in ("maya", "omar"):
            write(world, case_id, name)
            submit(world, case_id, name)
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").json()["assessment"] is not None
        assert roster_line(world, case_id, "maya")["independence"] == []

    def test_an_earlier_stages_observer_evaluating_later_is_labelled(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "decision_only")))
        for name, role in [("maya", "evaluator"), ("omar", "evaluator"), ("lina", "observer"), ("sami", "chair")]:
            assert world.assign(case_id, name, role, stage=0).status_code == 201
        declare(world, case_id, "maya", "omar", "lina", "sami")
        assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 200
        for name in ("maya", "omar"):
            world.as_(name).put(
                f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 3}, "recommendation": "yes"}
            )
            submit(world, case_id, name)
        assert stage(world, case_id, "lina").json()["evaluations"], "the observer reads the revealed stage"
        preview = world.as_("staff").get(
            f"/cases/{case_id}/stages/1/independence", params={"user_id": world.ids["lina"]}
        )
        assert preview.status_code == 200
        assert [one["text"] for one in preview.json()] == ["Read the evaluations of stage “Screen”"]
        assert world.assign(case_id, "lina", "evaluator", stage=1).status_code == 201
        notes = roster_line(world, case_id, "lina", idx=1)["independence"]
        assert [one["kind"] for one in notes] == ["evaluations"]

    def test_an_earlier_stage_shown_in_full_is_not_withheld(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "full")))
        for name, role in [("maya", "evaluator"), ("omar", "evaluator"), ("lina", "observer"), ("sami", "chair")]:
            world.assign(case_id, name, role, stage=0)
        declare(world, case_id, "maya", "omar", "lina", "sami")
        assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 200
        for name in ("maya", "omar"):
            world.as_(name).put(
                f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 3}, "recommendation": "yes"}
            )
            submit(world, case_id, name)
        stage(world, case_id, "lina")
        assert (
            world.as_("staff")
            .get(f"/cases/{case_id}/stages/1/independence", params={"user_id": world.ids["lina"]})
            .json()
            == []
        )

    def test_another_cases_evaluations_count_even_where_earlier_stages_are_shown_in_full(self, world):
        # Lina reads a committee's evaluations of Amina for one post...
        first = world.case(world.template(TWO.replace("{earlier}", "decision_only")))
        for name, role in [("maya", "evaluator"), ("omar", "evaluator"), ("lina", "observer"), ("sami", "chair")]:
            world.assign(first, name, role, stage=0)
        declare(world, first, "maya", "omar", "lina", "sami")
        world.as_("staff").post(f"/cases/{first}/stages/0/open", json={})
        for name in ("maya", "omar"):
            world.as_(name).put(
                f"/cases/{first}/stages/0/evaluation", json={"answers": {"merit": 3}, "recommendation": "yes"}
            )
            submit(world, first, name)
        assert stage(world, first, "lina").json()["evaluations"]
        # ...then is asked to evaluate her for another, whose stages share earlier work in full.
        second = world.case(world.template(TWO.replace("{earlier}", "full")))
        preview = world.as_("staff").get(
            f"/cases/{second}/stages/1/independence", params={"user_id": world.ids["lina"]}
        )
        assert [one["kind"] for one in preview.json()] == ["evaluations"]

    def test_scores_seen_while_uploading_are_noted(self, world):
        from pathlib import Path

        from cvscan.api.access import Principal
        from cvscan.api.routes.ingest import _ingest_response
        from cvscan.pipeline import IngestResult

        principal = Principal(user=world.store.user(world.ids["staff2"]))
        result = IngestResult(path=Path("/x/cand1.pdf"), candidate=world.store.get("cand1"))
        _ingest_response([result], world.store, principal=principal)
        case_id = staff2_evaluates(world)
        assert [one["source"] for one in roster_line(world, case_id, "staff2")["independence"]] == ["upload"]

    def test_the_assistant_naming_a_candidate_in_an_answer_is_noted(self, world):
        from cvscan.api.access import Principal
        from cvscan.api.routes import chat as chat_routes
        from cvscan.chat import Answer

        principal = Principal(user=world.store.user(world.ids["staff2"]))
        session = world.store.start_chat(["cand2"], "About Basil", owner_id=world.ids["staff2"])
        # A conversation about Basil, whose answer brings in Amina from the rest of the database.
        reply = Answer(text=f"Basil Other is solid; Amina {MARK} scores higher.", finish_reason="completed")
        chat_routes._answered(world.store, principal, session.id, reply)
        case_id = staff2_evaluates(world)
        assert [one["source"] for one in roster_line(world, case_id, "staff2")["independence"]] == ["chat"]

    def test_reading_the_persons_other_cv_counts(self, world):
        assert world.as_("staff2").get("/candidates/cand3").status_code == 200
        case_id = staff2_evaluates(world)
        notes = roster_line(world, case_id, "staff2")["independence"]
        assert [one["source"] for one in notes] == ["sheet"]
        assert notes[0]["text"].endswith("under another CV of theirs")

    def test_a_streamed_answer_is_noted_as_it_names_people_even_if_it_fails(self, world):
        from cvscan.api.access import Principal
        from cvscan.api.routes import chat as chat_routes

        principal = Principal(user=world.store.user(world.ids["staff2"]))
        session = world.store.start_chat(["cand2"], "About Basil", owner_id=world.ids["staff2"])
        witness = chat_routes._Witness(world.store, principal, session.id)
        # Fed as each piece is delivered (`_drain` calls back after handing it on).
        witness.shown("Compared with Amina Quixo")
        witness.shown("telmark, Basil is")  # a name split across two pieces; no answer ever comes
        seen = {one.candidate_id for one in world.store.exposures_about("cand1", [world.ids["staff2"]])}
        assert seen == {"cand1"}
        assert world.store.exposures_about("cand2", [world.ids["staff2"]]), "the conversation's own candidate"

    def test_a_coordinator_who_read_the_packet_then_evaluates_is_labelled(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "decision_only")))
        assert world.as_("staff").get(f"/cases/{case_id}/candidate").json()["assessment"] is not None
        notes = world.as_("staff").get(
            f"/cases/{case_id}/stages/1/independence", params={"user_id": world.ids["staff"]}
        )
        assert [one["source"] for one in notes.json()] == ["case"]

    def test_only_coordinators_preview(self, world):
        case_id = setup(world)
        asked = world.as_("maya").get(f"/cases/{case_id}/stages/0/independence", params={"user_id": world.ids["omar"]})
        assert asked.status_code == 403


class TestEvidence:
    def _attach(self, world: World, tmp_path, name: str = "letter.pdf", body: bytes = b"%PDF-1.4 letter") -> str:
        path = tmp_path / name
        path.write_bytes(body)
        digest = hashlib.sha256(body).hexdigest()
        world.store.remember_document(
            "cand1", SuppliedDocument(digest=digest, filename=name, source_path=str(path), bytes=len(body))
        )
        return digest

    def test_evaluators_read_the_record_as_the_stage_opened(self, world):
        case_id = setup(world)
        world.store.upsert(
            Scorer(today=TODAY).build(
                candidate_id="cand1",
                source_path="/cvs/cand1.pdf",
                cv=make_cv(full_name="Renamed Later"),
                raw_text="new",
            )
        )
        packet = world.as_("maya").get(f"/cases/{case_id}/candidate").json()
        assert packet["name"] == f"Amina {MARK}"
        assert packet["evidence"]["stage_name"] == "Review" and packet["evidence"]["changed_since"] is True
        # The coordinator reads the record as it is now, and can ask for the stage's evidence.
        now = world.as_("staff").get(f"/cases/{case_id}/candidate").json()
        assert now["name"] == "Renamed Later" and now["evidence"] is None
        assert [one["idx"] for one in now["evidence_stages"]] == [0]
        asked = world.as_("staff").get(f"/cases/{case_id}/candidate", params={"stage": 0}).json()
        assert asked["name"] == f"Amina {MARK}"

    def test_a_document_detached_mid_stage_stays_readable(self, world, tmp_path):
        digest = self._attach(world, tmp_path)
        case_id = setup(world)
        assert world.store.forget_document("cand1", digest)
        (tmp_path / "letter.pdf").unlink()
        packet = world.as_("maya").get(f"/cases/{case_id}/candidate").json()
        assert [(one["filename"], one["present"]) for one in packet["documents"]] == [("letter.pdf", True)]
        served = world.as_("maya").get(f"/cases/{case_id}/candidate/documents/{digest}")
        assert served.status_code == 200 and served.content == b"%PDF-1.4 letter"

    def test_a_document_attached_mid_stage_is_not_in_the_stages_evidence(self, world, tmp_path):
        case_id = setup(world)
        digest = self._attach(world, tmp_path, "late.pdf", b"%PDF-1.4 late")
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").json()["documents"] == []
        assert world.as_("maya").get(f"/cases/{case_id}/candidate/documents/{digest}").status_code == 404

    def test_a_stage_open_before_the_upgrade_gets_evidence_said_to_be_from_then(self, world):
        from cvscan.store import Store

        case_id = setup(world)
        with world.store.connect() as conn:
            conn.execute("DELETE FROM stage_evidence WHERE case_id = ?", (case_id,))
        Store(world.store.path)  # opening the store is the upgrade
        packet = world.as_("maya").get(f"/cases/{case_id}/candidate").json()
        assert packet["evidence"]["at_upgrade"] is True and packet["evidence"]["stage_idx"] == 0

    def test_a_stage_not_open_yet_shows_the_open_ones_evidence_not_the_live_record(self, world, tmp_path):
        case_id = world.case(world.template(TWO.replace("{earlier}", "full")))
        for name, role in [("maya", "evaluator"), ("omar", "evaluator"), ("sami", "chair")]:
            world.assign(case_id, name, role, stage=0)
        world.assign(case_id, "maya", "evaluator", stage=1)
        declare(world, case_id, "maya", "omar", "sami")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        self._attach(world, tmp_path, "late.pdf", b"%PDF-1.4 late")
        packet = world.as_("maya").get(f"/cases/{case_id}/candidate", params={"stage": 1}).json()
        assert packet["evidence"]["stage_idx"] == 0 and packet["documents"] == []
        # The coordinator asking for the same stage reads the record as it is now.
        now = world.as_("staff").get(f"/cases/{case_id}/candidate", params={"stage": 1}).json()
        assert now["evidence"] is None and [one["filename"] for one in now["documents"]] == ["late.pdf"]

    def test_nothing_to_read_before_any_of_ones_stages_opens(self, world):
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "maya", "evaluator")
        declare(world, case_id, "maya")
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").status_code == 409
        assert world.as_("staff").get(f"/cases/{case_id}/candidate").status_code == 200

    def test_someone_off_the_stage_cannot_ask_for_its_evidence(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "nothing")))
        world.assign(case_id, "maya", "evaluator", stage=0)
        world.assign(case_id, "omar", "evaluator", stage=1)
        declare(world, case_id, "maya", "omar")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert world.as_("omar").get(f"/cases/{case_id}/candidate", params={"stage": 0}).status_code == 404


def test_a_stream_reports_a_piece_as_it_is_handed_on_even_if_the_reader_then_leaves():
    import queue
    import threading

    from cvscan.api.routes import chat as chat_routes

    events: queue.Queue = queue.Queue()
    events.put(("text", {"text": "Amina"}))
    events.put(("text", {"text": "never sent"}))
    events.put(None)
    heard: list[str] = []
    frames = chat_routes._drain(events, threading.Thread(), lambda name, payload: heard.append(payload["text"]))
    assert heard == []
    next(frames)  # the first frame goes out, and the reader hangs up
    frames.close()
    assert heard == ["Amina"]
