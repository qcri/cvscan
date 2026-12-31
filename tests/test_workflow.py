"""Hiring workflow, step 2: templates, cases, assignments and conflicts of interest.

The tests that matter most pin who sees what: a member sees only their own cases, nothing but the
candidate's name and the rules until they declare, and a conflict shuts anyone out -- admins too.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cvscan.accounts import CLI, AccountRole, hash_password
from cvscan.api import app, get_settings, get_store
from cvscan.api.routes import accounts as accounts_routes
from cvscan.scoring import Scorer
from cvscan.store import Store
from cvscan.workflow.templates import STARTERS, TemplateProblem, parse_template, starter_source

from .conftest import TODAY, make_cv

PASSWORD = "correct-horse-battery"
WEB = {"X-Cvscan-Via": "web"}
TOKEN = "t0ken-for-scripts"
SERVICE = {"Authorization": f"Bearer {TOKEN}", "X-Cvscan-Via": "service"}

TWO_STAGES = """
name: Two
stages:
  - name: Screen
    form: [{id: a, type: text, label: A}]
  - name: Interview
    form: [{id: b, type: text, label: B}]
"""

ONE_STAGE = """
name: Panel
stages:
  - name: Review
    form:
      - {id: merit, type: scale, label: Merit, scale: 5}
    chair_access: as_submitted
"""


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    monkeypatch.delenv("CVSCAN_API_TOKEN", raising=False)
    get_settings.cache_clear()
    accounts_routes.throttle = accounts_routes.Throttle()
    yield
    get_settings.cache_clear()
    app.dependency_overrides.clear()


@pytest.fixture
def store(tmp_path) -> Store:
    store = Store(tmp_path / "workflow.db")
    candidate = Scorer(today=TODAY).build(
        candidate_id="cand1", source_path="/cvs/cand1.pdf", cv=make_cv(full_name="Amina Rahman"), raw_text="cv"
    )
    store.upsert(candidate)
    return store


class World:
    """An install with accounts: an admin, two staff and three members, each signed in."""

    def __init__(self, store: Store) -> None:
        settings = get_settings()
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path, api_token=TOKEN)
        self.client = TestClient(app)
        self.store = store
        self.ids: dict[str, str] = {}
        self.headers: dict[str, dict[str, str]] = {}
        for name, role in [
            ("admin", AccountRole.ADMIN),
            ("staff", AccountRole.STAFF),
            ("staff2", AccountRole.STAFF),
            ("maya", AccountRole.MEMBER),
            ("omar", AccountRole.MEMBER),
            ("lina", AccountRole.MEMBER),
            ("sami", AccountRole.MEMBER),
        ]:
            email = f"{name}@example.org"
            self.ids[name] = store.add_user(email, name.title(), role, hash_password(PASSWORD), actor=CLI).id
            response = self.client.post("/auth/signin", json={"email": email, "password": PASSWORD}, headers=WEB)
            self.headers[name] = {**WEB, "X-Cvscan-Session": response.json()["token"]}

    def as_(self, name: str):
        headers = self.headers[name]
        client = self.client

        class _As:
            def get(self, url, **kw):
                return client.get(url, headers=headers, **kw)

            def post(self, url, **kw):
                return client.post(url, headers=headers, **kw)

            def put(self, url, **kw):
                return client.put(url, headers=headers, **kw)

            def patch(self, url, **kw):
                return client.patch(url, headers=headers, **kw)

            def delete(self, url, **kw):
                return client.delete(url, headers=headers, **kw)

        return _As()

    def template(self, source: str = ONE_STAGE) -> str:
        made = self.as_("admin").post("/templates", json={"source": source})
        assert made.status_code == 201, made.text
        template_id = made.json()["id"]
        assert self.as_("admin").post(f"/templates/{template_id}/publish", json={"source": source}).status_code == 201
        return template_id

    def version(self, template_id: str) -> str:
        """The template's latest published version."""
        found = next(one for one in self.as_("admin").get("/templates").json() if one["id"] == template_id)
        return found["versions"][0]["id"]

    def case(self, template_id: str | None = None, by: str = "staff") -> str:
        version = self.version(template_id or self.template())
        body = {"candidate_id": "cand1", "template_version_id": version, "no_conflict": True}
        opened = self.as_(by).post("/cases", json=body)
        assert opened.status_code == 201, opened.text
        return opened.json()["id"]

    def assign(self, case_id: str, who: str, role: str, stage: int | None = 0, by: str = "staff"):
        return self.as_(by).post(
            f"/cases/{case_id}/assignments", json={"user_id": self.ids[who], "role": role, "stage_idx": stage}
        )


@pytest.fixture
def world(store) -> World:
    return World(store)


class TestTemplates:
    def test_every_starter_validates(self):
        for name in STARTERS:
            assert parse_template(starter_source(name)).stages

    def test_yes_and_no_stay_words(self):
        doc = parse_template(
            "name: T\nstages: [{name: A, form: [{id: a, type: scale, label: L, scale: 2, anchors: {1: no, 2: yes}}],"
            " recommendation: [yes, no]}]"
        )
        assert doc.stages[0].recommendation == ["yes", "no"]
        assert doc.stages[0].form[0].anchors == {1: "no", 2: "yes"}

    def test_problems_name_the_stage_and_field(self):
        with pytest.raises(TemplateProblem) as caught:
            parse_template(
                "name: T\nstages: [{name: Interview, form: "
                "[{id: talk, type: scale, label: L, scale: 3, anchors: {9: x}}]}]"
            )
        assert caught.value.problems == [
            'stage 1 ("Interview"), field 1 ("talk"): anchors [9] are not points of a 1-3 scale'
        ]

    def test_rules_that_contradict_are_refused(self):
        with pytest.raises(TemplateProblem, match="needs a quorum"):
            parse_template(
                "name: T\nstages: [{name: A, form: [{id: a, type: text, label: L}], reveal: quorum_or_close}]"
            )
        with pytest.raises(TemplateProblem, match="Not valid YAML"):
            parse_template("name: [")

    def test_contradictory_reveal_rules_are_refused(self):
        stage = "name: T\nstages: [{name: A, form: [{id: a, type: text, label: L}], reveal: sealed, %s}]"
        with pytest.raises(TemplateProblem, match="consensus"):
            parse_template(stage % "decision: {rule: consensus}")
        with pytest.raises(TemplateProblem, match="after_own_submission"):
            parse_template(stage % "chair_access: after_own_submission")

    def test_a_key_given_twice_is_refused(self):
        with pytest.raises(TemplateProblem, match="'reveal' is given twice"):
            parse_template(
                "name: T\nstages:\n  - name: A\n    form: [{id: a, type: text, label: L}]\n"
                "    reveal: sealed\n    reveal: all_submitted\n"
            )

    def test_admins_write_and_publish_staff_only_read(self, world):
        template_id = world.template()
        assert world.as_("staff").get("/templates").json()[0]["latest"] == 1
        assert world.as_("staff").post("/templates", json={"source": ONE_STAGE}).status_code == 403
        assert world.as_("staff").get(f"/templates/{template_id}").status_code == 403
        assert world.as_("maya").get("/templates").status_code == 403

    def test_publishing_refuses_an_invalid_template_with_reasons(self, world):
        template_id = world.template()
        bad = world.as_("admin").post(f"/templates/{template_id}/publish", json={"source": "name: X\nstages: []"})
        assert bad.status_code == 422
        assert "stages" in bad.json()["detail"][0]

    def test_a_case_keeps_its_version(self, world):
        template_id = world.template()
        case_id = world.case(template_id)
        changed = ONE_STAGE.replace("name: Review", "name: Renamed")
        world.as_("admin").post(f"/templates/{template_id}/publish", json={"source": changed})
        case = world.as_("staff").get(f"/cases/{case_id}").json()
        assert case["template_number"] == 1 and case["stages"][0]["name"] == "Review"
        assert world.as_("staff").get("/templates").json()[0]["latest"] == 2


class TestDeleting:
    """A template no case followed goes entirely; one that cases follow keeps its versions for them."""

    def test_a_template_no_case_followed_goes_entirely(self, world, store):
        template_id = world.template()
        gone = world.as_("admin").delete(f"/templates/{template_id}")
        assert gone.status_code == 200, gone.text
        assert gone.json() == {"removed": True, "cases": 0}
        assert world.as_("admin").get(f"/templates/{template_id}").status_code == 404
        assert world.as_("admin").get("/templates").json() == []
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM templates").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM template_versions").fetchone()[0] == 0

    def test_a_draft_never_published_can_be_deleted(self, world):
        made = world.as_("admin").post("/templates", json={"source": "name: [unfinished"}).json()
        assert world.as_("admin").delete(f"/templates/{made['id']}").json() == {"removed": True, "cases": 0}

    def test_the_detail_counts_the_cases_that_follow_it(self, world):
        template_id = world.template()
        assert world.as_("admin").get(f"/templates/{template_id}").json()["cases"] == 0
        world.case(template_id)
        detail = world.as_("admin").get(f"/templates/{template_id}").json()
        assert (detail["cases"], detail["open_cases"]) == (1, 1)

    def test_one_that_cases_follow_leaves_the_list_and_its_cases_keep_it(self, world, store):
        template_id = world.template()
        version = world.version(template_id)
        case_id = world.case(template_id)
        gone = world.as_("admin").delete(f"/templates/{template_id}")
        assert gone.json() == {"removed": False, "cases": 1}
        # Gone for admins and staff alike...
        assert world.as_("admin").get("/templates").json() == []
        assert world.as_("staff").get("/templates").json() == []
        assert world.as_("admin").get(f"/templates/{template_id}").status_code == 404
        # ...while the case still reads its stages and rules from the version it started with.
        case = world.as_("staff").get(f"/cases/{case_id}").json()
        assert case["template_number"] == 1 and case["stages"][0]["name"] == "Review"
        assert world.as_("staff").get(f"/template-versions/{version}").status_code == 200
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM template_versions").fetchone()[0] == 1

    def test_versions_no_case_followed_go_with_it(self, world, store):
        template_id = world.template()
        first = world.version(template_id)
        world.case(template_id)
        world.as_("admin").post(f"/templates/{template_id}/publish", json={"source": ONE_STAGE.replace("Panel", "P2")})
        world.as_("admin").delete(f"/templates/{template_id}")
        with store.connect() as conn:
            kept = [row[0] for row in conn.execute("SELECT id FROM template_versions")]
        assert kept == [first]

    def test_no_new_case_and_no_edit_after_deleting(self, world):
        template_id = world.template()
        version = world.version(template_id)
        world.case(template_id)
        world.as_("admin").delete(f"/templates/{template_id}")
        body = {"candidate_id": "cand1", "template_version_id": version, "no_conflict": True}
        refused = world.as_("staff").post("/cases", json=body)
        assert refused.status_code == 409 and "deleted" in refused.json()["detail"]
        assert world.as_("admin").put(f"/templates/{template_id}", json={"source": ONE_STAGE}).status_code == 404
        assert (
            world.as_("admin").post(f"/templates/{template_id}/publish", json={"source": ONE_STAGE}).status_code == 404
        )
        assert world.as_("admin").delete(f"/templates/{template_id}").status_code == 404

    def test_the_store_refuses_a_case_on_a_deleted_template(self, world, store):
        """The check sits in the case's own transaction, so a deletion a moment earlier still holds."""
        from cvscan.accounts import Actor
        from cvscan.store import TemplateGone

        template_id = world.template()
        version = world.version(template_id)
        found = store.template_version(version)
        assert found is not None
        store.delete_template(template_id)
        with pytest.raises(TemplateGone):
            store.open_case(
                candidate_id="cand1",
                candidate_name="Amina Rahman",
                title="t",
                position_ref=None,
                version_id=version,
                doc=found[1],
                coordinator_id=world.ids["staff"],
                actor=Actor("user", world.ids["staff"]),
            )

    def test_only_admins_delete(self, world):
        template_id = world.template()
        assert world.as_("staff").delete(f"/templates/{template_id}").status_code == 403
        assert world.as_("maya").delete(f"/templates/{template_id}").status_code == 403
        assert world.as_("admin").get(f"/templates/{template_id}").status_code == 200


class TestDeletingACase:
    """An admin deletes a case outright: everything under it goes, the account history says why."""

    TABLES = (
        "assignments",
        "case_declarations",
        "case_events",
        "case_stages",
        "evaluations",
        "stage_comments",
        "stage_decisions",
        "stage_evidence",
        "stage_evidence_documents",
    )

    def _delete(self, world, case_id, who="admin", reason="duplicate"):
        return world.as_(who).post(f"/cases/{case_id}/delete", json={"reason": reason})

    def test_an_admin_deletes_a_case_and_everything_under_it(self, world, store):
        case_id = world.case()
        assert world.assign(case_id, "maya", "evaluator").status_code == 201
        gone = self._delete(world, case_id)
        assert gone.status_code == 200, gone.text
        assert gone.json() == {"deleted": True}
        assert world.as_("admin").get(f"/cases/{case_id}").status_code == 404
        assert world.as_("staff").get("/cases").json() == []
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0
            for table in self.TABLES:
                left = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE case_id = ?", (case_id,)).fetchone()[0]
                assert left == 0, table
        # The candidate stays.
        assert store.get("cand1") is not None

    def test_the_account_history_keeps_who_why_and_which_template_not_the_candidate(self, world):
        case_id = world.case()
        self._delete(world, case_id, reason="test")
        event = next(one for one in world.as_("admin").get("/account-events").json() if one["action"] == "case.deleted")
        assert event["actor_id"] == world.ids["admin"]
        detail = event["detail"]
        assert detail["case_id"] == case_id
        assert (detail["template"], detail["state"], detail["reason"]) == ("Panel", "open", "test")
        assert "Amina" not in json.dumps(event)

    def test_only_admins_delete(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        for who in ("staff", "maya"):
            assert self._delete(world, case_id, who=who).status_code == 403
        assert world.as_("staff").get(f"/cases/{case_id}").status_code == 200

    def test_the_reason_is_one_of_the_fixed_ones_and_an_unknown_case_is_404(self, world):
        case_id = world.case()
        assert self._delete(world, case_id, reason="").status_code == 422
        # Free text is refused: it could name the candidate in a history no erasure reaches.
        assert self._delete(world, case_id, reason="Duplicate for Amina Rahman").status_code == 422
        assert self._delete(world, "no-such-case").status_code == 404
        assert world.as_("staff").get(f"/cases/{case_id}").status_code == 200

    def test_a_hold_on_the_case_or_its_candidate_refuses_it(self, world, store):
        held = world.case()
        store.place_hold("case", held, reason="Appeal", actor=CLI)
        assert self._delete(world, held).status_code == 409
        assert world.as_("staff").get(f"/cases/{held}").status_code == 200
        # A hold on one case does not cover another case about the same candidate...
        other = world.case()
        assert self._delete(world, other).status_code == 200
        # ...but a hold on the candidate covers every case about them.
        third = world.case()
        store.place_hold("candidate", "cand1", reason="Complaint", actor=CLI)
        assert self._delete(world, third).status_code == 409

    def test_what_its_evaluators_were_shown_is_kept_without_the_case(self, world, store):
        case_id = world.case()
        staff2 = world.ids["staff2"]
        with store.connect() as conn:
            rows = [
                (staff2, "cand1", "evaluations", "case", case_id, 0, "2026-01-02T00:00:00+00:00"),
                (staff2, "cand1", "evaluations", "case", case_id, 1, "2026-01-01T00:00:00+00:00"),
                (staff2, "cand1", "evaluations", "case", "", -1, "2026-01-03T00:00:00+00:00"),
            ]
            conn.executemany(
                "INSERT INTO exposures (user_id, candidate_id, kind, source, case_id, stage_idx, first_at) "
                "VALUES (?,?,?,?,?,?,?)",
                rows,
            )
        assert self._delete(world, case_id).status_code == 200
        with store.connect() as conn:
            kept = conn.execute(
                "SELECT case_id, stage_idx, first_at FROM exposures WHERE user_id = ? AND kind = 'evaluations'",
                (staff2,),
            ).fetchall()
        # One exposure, detached from the case, as early as the earliest it stood for.
        assert [tuple(row) for row in kept] == [("", -1, "2026-01-01T00:00:00+00:00")]


class TestOpening:
    def test_staff_open_a_case_and_coordinate_it(self, world):
        case_id = world.case()
        case = world.as_("staff").get(f"/cases/{case_id}").json()
        assert case["manages"] and case["sight"] == "manager"
        assert case["candidate_name"] == "Amina Rahman"
        assert [(one["role"], one["user_id"]) for one in case["assignments"]] == [("coordinator", world.ids["staff"])]

    def test_members_and_scripts_cannot_open_cases(self, world):
        body = {"candidate_id": "cand1", "template_version_id": world.version(world.template()), "no_conflict": True}
        assert world.as_("maya").post("/cases", json=body).status_code == 403
        assert world.client.post("/cases", json=body, headers=SERVICE).status_code == 400

    def test_opening_a_case_needs_the_openers_declaration(self, world):
        body = {"candidate_id": "cand1", "template_version_id": world.version(world.template())}
        assert world.as_("staff").post("/cases", json=body).status_code == 422
        case_id = world.case()
        declared = world.as_("staff").get(f"/cases/{case_id}").json()["declarations"]
        assert [(one["user_id"], one["conflict"]) for one in declared] == [(world.ids["staff"], False)]

    def test_a_round_can_keep_an_earlier_version(self, world):
        template_id = world.template()
        first = world.version(template_id)
        world.as_("admin").post(
            f"/templates/{template_id}/publish", json={"source": ONE_STAGE.replace("Panel", "Panel 2027")}
        )
        body = {"candidate_id": "cand1", "template_version_id": first, "no_conflict": True}
        case = world.as_("staff").post("/cases", json=body).json()
        # The name it was published under, not the template's name now.
        assert (case["template_number"], case["template_name"]) == (1, "Panel")


class TestAssignmentRules:
    def test_a_chair_who_reads_as_submitted_cannot_evaluate(self, world):
        case_id = world.case()
        assert world.assign(case_id, "maya", "chair").status_code == 201
        refused = world.assign(case_id, "maya", "evaluator")
        assert refused.status_code == 409 and "cannot also evaluate" in refused.json()["detail"]

    def test_one_chair_per_stage(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "chair")
        assert world.assign(case_id, "omar", "chair").status_code == 409

    def test_an_evaluator_is_not_also_an_observer(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        assert world.assign(case_id, "maya", "observer").status_code == 409

    def test_a_coordinator_must_be_staff(self, world):
        case_id = world.case()
        assert world.assign(case_id, "maya", "coordinator", stage=None).status_code == 409
        assert world.assign(case_id, "staff2", "coordinator", stage=None).status_code == 201
        # A coordinator added later declares before managing anything.
        assert world.as_("staff2").get(f"/cases/{case_id}").json()["sight"] == "declare_first"

    def test_a_stage_must_exist(self, world):
        case_id = world.case()
        assert world.assign(case_id, "maya", "evaluator", stage=3).status_code == 409

    def test_only_coordinators_and_admins_manage(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        assert world.assign(case_id, "omar", "evaluator", by="staff2").status_code == 403
        assert world.assign(case_id, "omar", "evaluator", by="admin").status_code == 201

    def test_the_last_coordinator_stays(self, world):
        case_id = world.case()
        coordinator = world.as_("staff").get(f"/cases/{case_id}").json()["assignments"][0]["id"]
        assert world.as_("staff").delete(f"/assignments/{coordinator}").status_code == 409

    def test_a_closed_case_is_frozen(self, world):
        case_id = world.case()
        assert world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "withdrawn"}).status_code == 200
        assert world.assign(case_id, "maya", "evaluator").status_code == 409
        assert world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "hired"}).status_code == 409

    def test_a_conflict_found_after_closing_is_still_recorded(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": False})
        world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "hired"})
        assert world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": True}).status_code == 200
        assert world.as_("maya").get(f"/cases/{case_id}").status_code == 404

    def test_a_coordinator_recording_their_own_conflict_leaves(self, world):
        case_id = world.case()
        response = world.as_("staff").post(f"/cases/{case_id}/conflicts", json={"user_id": world.ids["staff"]})
        assert response.status_code == 201 and response.json()["sight"] == "none"
        assert world.as_("admin").get(f"/cases/{case_id}").json()["needs_coordinator"]

    def test_a_published_version_reads_back_under_later_rules(self, world, store):
        """A rule added after publication never makes an existing case unreadable."""
        case_id = world.case()
        with store.connect() as conn:
            doc = conn.execute("SELECT doc FROM template_versions").fetchone()["doc"]
            stage = '"reveal":"all_submitted"'
            assert stage in doc
            # As if published before consensus + sealed was refused.
            doc = doc.replace(stage, '"reveal":"sealed"').replace('"rule":"single"', '"rule":"consensus"')
            conn.execute("UPDATE template_versions SET doc = ?", (doc,))
        assert world.as_("staff").get(f"/cases/{case_id}").status_code == 200
        assert world.as_("staff").get("/cases").status_code == 200

    def test_an_outcome_must_be_the_templates(self, world):
        case_id = world.case()
        assert world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "maybe"}).status_code == 422


class TestWhoSeesWhat:
    def test_a_member_sees_only_their_own_cases(self, world):
        case_id = world.case()
        assert world.as_("maya").get(f"/cases/{case_id}").status_code == 404
        assert world.as_("maya").get("/cases").json() == []

    def test_before_declaring_only_the_name_and_the_rules(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        world.assign(case_id, "omar", "evaluator")
        seen = world.as_("maya").get(f"/cases/{case_id}").json()
        assert seen["sight"] == "declare_first" and seen["must_declare"]
        assert seen["candidate_id"] is None
        assert {one["user_id"] for one in seen["assignments"]} == {world.ids["maya"]}
        assert seen["stages"][0]["rules"]["chair_access"] == "as_submitted"
        mine = world.as_("maya").get("/assignments/mine").json()
        assert len(mine) == 1 and mine[0]["must_declare"]

    def test_after_declaring_no_conflict_they_see_who_is_assigned(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        world.assign(case_id, "omar", "evaluator")
        declared = world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": False})
        assert declared.status_code == 200
        seen = world.as_("maya").get(f"/cases/{case_id}").json()
        assert seen["sight"] == "participant" and not seen["manages"]
        assert {one["user_id"] for one in seen["assignments"]} >= {world.ids["maya"], world.ids["omar"]}
        assert seen["declarations"] == []

    def test_a_declared_conflict_takes_them_out_for_good(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        body = {"conflict": True, "note": "She was my doctoral student."}
        assert world.as_("maya").put(f"/cases/{case_id}/declaration", json=body).status_code == 200
        assert world.as_("maya").get(f"/cases/{case_id}").status_code == 404
        assert world.as_("maya").get("/cases").json() == []
        assert world.as_("maya").get("/assignments/mine").json() == []
        assert world.assign(case_id, "maya", "observer").status_code == 409
        manager = world.as_("staff").get(f"/cases/{case_id}").json()
        maya = next(one for one in manager["declarations"] if one["user_id"] == world.ids["maya"])
        assert maya["note"] == "She was my doctoral student."
        assert manager["assignments"][-1]["remove_reason"] == "conflict of interest"

    def test_a_conflict_shuts_out_admins_too(self, world):
        case_id = world.case()
        world.assign(case_id, "admin", "evaluator")
        world.as_("admin").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        assert world.as_("admin").get(f"/cases/{case_id}").status_code == 404
        assert world.assign(case_id, "omar", "evaluator", by="admin").status_code == 404

    def test_a_coordinator_can_enter_a_conflict_in_advance(self, world):
        case_id = world.case()
        entered = world.as_("staff").post(
            f"/cases/{case_id}/conflicts", json={"user_id": world.ids["lina"], "note": "Co-author."}
        )
        assert entered.status_code == 201
        assert world.assign(case_id, "lina", "evaluator").status_code == 409

    def test_declaring_comes_before_any_role(self, world):
        """An admin who is also an evaluator manages nothing until they declare."""
        case_id = world.case()
        world.assign(case_id, "admin", "evaluator")
        seen = world.as_("admin").get(f"/cases/{case_id}").json()
        assert seen["sight"] == "declare_first" and not seen["manages"]
        assert world.assign(case_id, "omar", "evaluator", by="admin").status_code == 403
        world.as_("admin").put(f"/cases/{case_id}/declaration", json={"conflict": False})
        assert world.assign(case_id, "omar", "evaluator", by="admin").status_code == 201

    def test_even_the_only_coordinator_can_recuse(self, world):
        """A conflict is always recordable; the case then waits for an admin to appoint someone."""
        case_id = world.case()
        assert world.as_("staff").put(f"/cases/{case_id}/declaration", json={"conflict": True}).status_code == 200
        assert world.as_("staff").get(f"/cases/{case_id}").status_code == 404
        seen = world.as_("admin").get(f"/cases/{case_id}").json()
        assert seen["needs_coordinator"] and seen["manages"]
        assert world.assign(case_id, "staff2", "coordinator", stage=None, by="admin").status_code == 201

    def test_anyone_who_sees_a_case_can_recuse(self, world):
        case_id = world.case()
        assert world.as_("staff2").put(f"/cases/{case_id}/declaration", json={"conflict": False}).status_code == 403
        assert world.as_("staff2").put(f"/cases/{case_id}/declaration", json={"conflict": True}).status_code == 200
        assert world.as_("staff2").get(f"/cases/{case_id}").status_code == 404
        names = [one["user_name"] for one in world.as_("staff").get(f"/cases/{case_id}").json()["declarations"]]
        assert "Staff2" in names

    def test_participants_see_their_own_stages_people(self, world):
        case_id = world.case(world.template(TWO_STAGES))
        world.assign(case_id, "maya", "evaluator", stage=0)
        world.assign(case_id, "omar", "evaluator", stage=1)
        world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": False})
        seen = {one["user_id"] for one in world.as_("maya").get(f"/cases/{case_id}").json()["assignments"]}
        assert seen == {world.ids["maya"], world.ids["staff"]}
        staff2 = {one["role"] for one in world.as_("staff2").get(f"/cases/{case_id}").json()["assignments"]}
        assert staff2 == {"coordinator"}

    def test_a_conflict_note_never_reaches_another_evaluator(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        world.assign(case_id, "omar", "evaluator")
        world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": True, "note": "SECRET-NOTE-123"})
        world.as_("omar").put(f"/cases/{case_id}/declaration", json={"conflict": False})
        for url in (f"/cases/{case_id}", "/cases", "/assignments/mine"):
            assert "SECRET-NOTE-123" not in world.as_("omar").get(url).text
        assert world.as_("omar").get(f"/cases/{case_id}/events").status_code == 403

    def test_staff_see_cases_but_do_not_manage_others(self, world):
        case_id = world.case()
        assert world.as_("staff2").get(f"/cases/{case_id}").json()["sight"] == "participant"
        assert world.as_("staff2").post(f"/cases/{case_id}/close", json={"outcome": "withdrawn"}).status_code == 403


class TestLog:
    def test_every_change_is_logged_without_free_text(self, world):
        case_id = world.case()
        world.assign(case_id, "maya", "evaluator")
        world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": True, "note": "private reason"})
        world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "withdrawn", "reason": "role cancelled"})
        events = world.as_("staff").get(f"/cases/{case_id}/events").json()
        kinds = [one["kind"] for one in events]
        assert kinds == [
            "case.opened",
            "assignment.added",
            "declared.no_conflict",
            "assignment.added",
            "conflict.declared",
            "case.closed",
        ]
        assert "private reason" not in str(events) and "role cancelled" not in str(events)
        assert events[4]["actor_id"] == world.ids["maya"]
        assert events[4]["subject_name"] == "Maya"
