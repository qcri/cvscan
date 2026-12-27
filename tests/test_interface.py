"""Hiring workflow, step 4: what the interface reads -- the cases list's stages, and someone's parts
in other open cases about the same candidate, shown before assigning them."""

from __future__ import annotations

from .test_independence import staff2_evaluates, world  # noqa: F401  (fixture)
from .test_stages import PANEL, declare, submit, write
from .test_workflow import _isolate, store  # noqa: F401  (fixtures)


class TestTheCasesList:
    def test_each_case_carries_its_stages_and_where_they_stand(self, world):  # noqa: F811
        case_id = staff2_evaluates(world)
        listed = world.as_("staff").get("/cases", params={"candidate_id": "cand1"}).json()
        assert [one["id"] for one in listed] == [case_id]
        assert [(one["idx"], one["state"]) for one in listed[0]["stages"]] == [(0, "evaluating")]
        assert world.as_("staff").get("/cases", params={"candidate_id": "cand2"}).json() == []


class TestOtherCases:
    def test_a_part_in_another_open_case_about_the_person_is_said(self, world):  # noqa: F811
        evaluating = staff2_evaluates(world)
        second = world.case(world.template(PANEL))
        found = world.as_("staff").get(f"/cases/{second}/other-cases", params={"user_id": world.ids["staff2"]})
        assert found.status_code == 200
        assert [(one["id"], one["parts"]) for one in found.json()["cases"]] == [(evaluating, ["Evaluator in Review"])]
        assert found.json()["unseen"] == 0
        # Nobody else has a part elsewhere.
        assert (
            world.as_("staff")
            .get(f"/cases/{second}/other-cases", params={"user_id": world.ids["omar"]})
            .json()["cases"]
            == []
        )

    def test_a_closed_case_is_not_counted(self, world):  # noqa: F811
        evaluating = staff2_evaluates(world)
        assert world.as_("staff").post(f"/cases/{evaluating}/close", json={"outcome": "withdrawn"}).status_code == 200
        second = world.case(world.template(PANEL))
        assert (
            world.as_("staff")
            .get(f"/cases/{second}/other-cases", params={"user_id": world.ids["staff2"]})
            .json()["cases"]
            == []
        )

    def test_only_coordinators_ask(self, world):  # noqa: F811
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "maya", "evaluator")
        declare(world, case_id, "maya")
        asked = world.as_("maya").get(f"/cases/{case_id}/other-cases", params={"user_id": world.ids["omar"]})
        assert asked.status_code == 403


class TestWhichCase:
    def test_the_position_names_a_case_in_the_list_and_the_inbox(self, world):  # noqa: F811
        version = world.version(world.template(PANEL))
        body = {
            "candidate_id": "cand1",
            "template_version_id": version,
            "no_conflict": True,
            "position_ref": "Research Scientist, NLP",
        }
        opened = world.as_("staff").post("/cases", json=body)
        assert opened.status_code == 201, opened.text
        case_id = opened.json()["id"]
        listed = world.as_("staff").get("/cases").json()
        assert [one["position_ref"] for one in listed if one["id"] == case_id] == ["Research Scientist, NLP"]
        world.assign(case_id, "maya", "evaluator")
        mine = world.as_("maya").get("/assignments/mine").json()
        assert [one["position_ref"] for one in mine if one["case_id"] == case_id] == ["Research Scientist, NLP"]

    def test_a_case_the_asker_cannot_see_is_counted_not_named(self, world):  # noqa: F811
        evaluating = staff2_evaluates(world)
        second = world.case(world.template(PANEL), by="admin")
        recorded = world.as_("staff").post(f"/cases/{evaluating}/conflicts", json={"user_id": world.ids["admin"]})
        assert recorded.status_code == 201, recorded.text
        found = world.as_("admin").get(f"/cases/{second}/other-cases", params={"user_id": world.ids["staff2"]})
        assert found.status_code == 200, found.text
        assert found.json() == {"cases": [], "unseen": 1}


class TestTheProcessTab:
    def test_cases_opened_on_another_record_of_the_person_are_listed(self, world):  # noqa: F811
        case_id = world.case()
        # cand3 shares cand1's email: the same person under a newer CV.
        listed = world.as_("staff").get("/cases", params={"candidate_id": "cand3"}).json()
        assert [(one["id"], one["candidate_id"]) for one in listed] == [(case_id, "cand1")]


class TestTheInbox:
    def test_a_chair_is_asked_for_the_decision_once_the_stage_reveals(self, world):  # noqa: F811
        case_id = staff2_evaluates(world)

        def chairs():
            mine = world.as_("lina").get("/assignments/mine").json()
            return [one["mine"] for one in mine if one["case_id"] == case_id and one["role"] == "chair"]

        assert chairs() == [None]
        for name in ("maya", "staff2"):
            write(world, case_id, name)
            submit(world, case_id, name)
        assert chairs() == ["to_decide"]
