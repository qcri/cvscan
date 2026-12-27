"""Hiring workflow, step 4b: units.

What matters most: with units on, a scoped staff member's CV database is their units' records, and
a candidate outside it is absent -- not found, not counted, not hinted at. Units off, nothing
changes.
"""

from __future__ import annotations

from typing import ClassVar

import pytest

from cvscan.accounts import CLI, AccountRole, Actor, hash_password
from cvscan.scoring import Scorer
from cvscan.store import Store, UnitRefused
from cvscan.workflow.units import EVERYTHING, INSTALL_WIDE, Reach, RecordHow

from .conftest import TODAY, make_cv
from .test_workflow import PASSWORD, World

ADMIN = Actor("cli")


def _candidate(store: Store, cid: str, name: str, email: str | None = None) -> None:
    store.upsert(
        Scorer(today=TODAY).build(
            candidate_id=cid, source_path=f"/cvs/{cid}.pdf", cv=make_cv(full_name=name, email=email), raw_text="cv"
        )
    )


@pytest.fixture
def store(tmp_path) -> Store:
    store = Store(tmp_path / "units.db")
    _candidate(store, "cand1", "Amina Rahman")
    _candidate(store, "cand2", "Bilal Haddad")
    _candidate(store, "cand3", "Chen Wei")
    return store


@pytest.fixture
def world(store) -> World:
    return World(store)


def _units_on(world: World) -> tuple[str, str]:
    """Units on, with Physics holding cand1 and cand2 and Chemistry holding cand3; staff2 is
    granted Physics only (staff, present when units went on, keeps everything)."""
    store = world.store
    assert store.turn_units_on(actor=CLI) == 2  # staff and staff2
    physics = store.create_unit("Physics", actor=CLI).id
    chemistry = store.create_unit("Chemistry", actor=CLI).id
    store.add_record("cand1", physics, RecordHow.MANUAL, actor=CLI)
    store.add_record("cand2", physics, RecordHow.MANUAL, actor=CLI)
    store.add_record("cand3", chemistry, RecordHow.MANUAL, actor=CLI)
    store.set_everything(world.ids["staff2"], False, actor=CLI)
    store.grant(physics, world.ids["staff2"], actor=CLI)
    return physics, chemistry


class TestReach:
    def test_everything_adds_no_condition(self):
        assert EVERYTHING.candidates_sql() == ("", [])
        assert EVERYTHING.seen is None and EVERYTHING.editable is None

    def test_no_units_is_nothing(self):
        assert Reach(frozenset()).candidates_sql() == ("0", [])

    def test_scoped_staff_read_the_institutions_annotations_but_change_only_their_units(self):
        reach = Reach(frozenset({"u1"}))
        assert reach.seen == {"u1", INSTALL_WIDE}
        assert reach.editable == {"u1"}


class TestSwitch:
    def test_units_start_off_and_change_nothing(self, world):
        assert not world.store.units_on()
        staff2 = world.store.user(world.ids["staff2"])
        assert world.store.reach_for(staff2) is EVERYTHING
        listed = world.as_("staff2").get("/candidates").json()
        assert listed["total"] == 3

    def test_no_unit_is_made_before_units_are_on(self, world):
        with pytest.raises(UnitRefused):
            world.store.create_unit("Physics", actor=CLI)

    def test_turning_on_keeps_the_staff_of_the_moment_on_everything_and_is_one_way(self, world):
        store = world.store
        assert store.turn_units_on(actor=CLI) == 2
        assert store.user(world.ids["staff"]).all_units
        assert store.turn_units_on(actor=CLI) == 0
        # Someone made staff afterwards starts with nothing.
        later = store.add_user("new@example.org", "New", AccountRole.STAFF, hash_password(PASSWORD), actor=CLI)
        assert store.reach_for(later) == Reach(frozenset())
        actions = [event.action for event in store.unit_events()]
        assert "units.on" in actions and actions.count("grant.everything") == 2


class TestStoreRules:
    def test_unit_names_are_unique_whatever_the_case(self, world):
        world.store.turn_units_on(actor=CLI)
        world.store.create_unit("Physics", actor=CLI)
        with pytest.raises(UnitRefused, match="already"):
            world.store.create_unit("  physics ", actor=CLI)

    def test_only_staff_are_granted(self, world):
        physics, _ = _units_on(world)
        with pytest.raises(UnitRefused, match="Only staff"):
            world.store.grant(physics, world.ids["maya"], actor=CLI)
        with pytest.raises(UnitRefused, match="Only staff"):
            world.store.grant(physics, world.ids["admin"], actor=CLI)

    def test_an_archived_unit_takes_nothing_new_and_its_grants_stop(self, world):
        physics, _ = _units_on(world)
        world.store.archive_unit(physics, actor=CLI)
        with pytest.raises(UnitRefused, match="archived"):
            world.store.add_record("cand3", physics, RecordHow.MANUAL, actor=CLI)
        with pytest.raises(UnitRefused, match="archived"):
            world.store.grant(physics, world.ids["staff"], actor=CLI)
        assert world.store.reach_for(world.store.user(world.ids["staff2"])) == Reach(frozenset())

    def test_a_record_is_archived_not_deleted_and_comes_back(self, world):
        physics, _ = _units_on(world)
        world.store.archive_record("cand1", physics, actor=CLI)
        assert world.store.records_of("cand1", None) == []
        assert [r.archived_at is not None for r in world.store.records_of("cand1", None, archived=True)] == [True]
        assert world.store.add_record("cand1", physics, RecordHow.MANUAL, actor=CLI)
        assert len(world.store.records_of("cand1", None)) == 1

    def test_a_record_with_an_open_case_cannot_be_archived(self, world):
        physics, _ = _units_on(world)
        case_id = world.case()
        with world.store.connect() as conn:
            conn.execute("UPDATE cases SET unit_id = ? WHERE id = ?", (physics, case_id))
        with pytest.raises(UnitRefused, match="open case"):
            world.store.archive_record("cand1", physics, actor=CLI)
        with pytest.raises(UnitRefused, match="open case"):
            world.store.archive_unit(physics, actor=CLI)

    def test_another_units_record_is_never_listed(self, world):
        physics, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        assert [r.unit_name for r in world.store.records_of("cand1", frozenset({physics}))] == ["Physics"]
        assert {r.unit_name for r in world.store.records_of("cand1", None)} == {"Physics", "Chemistry"}


class TestScopeAtTheApi:
    def test_scoped_staff_list_and_search_only_their_units(self, world):
        _units_on(world)
        listed = world.as_("staff2").get("/candidates").json()
        assert {one["id"] for one in listed["items"]} == {"cand1", "cand2"}
        assert listed["total"] == 2
        assert world.as_("staff").get("/candidates").json()["total"] == 3
        assert world.as_("admin").get("/candidates").json()["total"] == 3

    def test_a_candidate_outside_ones_units_is_not_found(self, world):
        _units_on(world)
        for path in ["/candidates/cand3", "/candidates/cand3/tags", "/candidates/cand3/similar"]:
            response = world.as_("staff2").get(path)
            assert response.status_code == 404, path
            assert response.json()["detail"] == "No such candidate."
        # The same answer as an id that does not exist.
        assert world.as_("staff2").get("/candidates/nope").status_code == 404

    def test_out_of_reach_is_not_counted_as_hidden_and_turns_the_assistant_off(self, world):
        _units_on(world)
        me = world.as_("staff2").get("/me/narrowing").json()
        assert me == {"hidden": 0, "assistant": False}
        listed = world.as_("staff2").get("/candidates").json()
        assert listed["hidden_for_you"] == 0
        assert world.as_("staff").get("/me/narrowing").json()["assistant"] is True

    def test_facets_count_only_ones_units(self, world):
        _units_on(world)
        assert world.as_("staff2").get("/facets").json()["total"] == 2
        assert world.as_("staff").get("/facets").json()["total"] == 3

    def test_staff_with_no_units_have_an_empty_cv_database(self, world):
        _units_on(world)
        world.store.revoke(world.store.grants(world.ids["staff2"])[0], world.ids["staff2"], actor=CLI)
        assert world.as_("staff2").get("/candidates").json()["total"] == 0
        assert world.as_("staff2").get("/facets").json()["total"] == 0

    def test_exports_follow_the_same_scope(self, world):
        _units_on(world)
        rows = world.as_("staff2").get("/table").json()["rows"]
        assert len(rows) == 2


class TestTagsBelongToUnits:
    def test_a_units_tags_are_its_own(self, world):
        _physics, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        world.store.add_tags("cand1", ["shortlist"], unit=chemistry)
        world.store.add_tags("cand1", ["legacy"], unit=INSTALL_WIDE)
        added = world.as_("staff2").post("/candidates/cand1/tags", json={"tags": ["strong"]})
        assert added.status_code == 200, added.text
        # Physics sees its own tag and the institution's, never Chemistry's.
        assert sorted(added.json()["tags"]) == ["legacy", "strong"]
        assert sorted(world.store.tags_for("cand1")) == ["legacy", "shortlist", "strong"]
        tags = {one["tag"]: one["candidates"] for one in world.as_("staff2").get("/tags").json()}
        assert "shortlist" not in tags and tags.get("strong") == 1

    def test_scoped_staff_cannot_remove_the_institutions_or_another_units_tag(self, world):
        _, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        world.store.add_tags("cand1", ["legacy"], unit=INSTALL_WIDE)
        world.store.add_tags("cand1", ["legacy"], unit=chemistry)
        left = world.as_("staff2").delete("/candidates/cand1/tags/legacy").json()["tags"]
        assert left == ["legacy"]
        assert world.store.tags_for("cand1") == ["legacy"]
        with world.store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM tags WHERE candidate_id = 'cand1'").fetchone()[0] == 2

    def test_a_unit_named_by_the_client_is_checked(self, world):
        _, chemistry = _units_on(world)
        refused = world.as_("staff2").post("/candidates/cand1/tags", json={"tags": ["x"], "unit_id": chemistry})
        assert refused.status_code == 403

    def test_tag_filters_read_only_ones_units_tags(self, world):
        _physics, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        world.store.add_tags("cand1", ["secret"], unit=chemistry)
        found = world.as_("staff2").get("/candidates", params={"tag": "secret"}).json()
        assert found["total"] == 0
        untagged = world.as_("staff2").get("/candidates", params={"untagged_only": True}).json()
        assert {one["id"] for one in untagged["items"]} == {"cand1", "cand2"}
        assert world.as_("staff").get("/candidates", params={"tag": "secret"}).json()["total"] == 1

    def test_installwide_staff_tag_installwide(self, world):
        _units_on(world)
        assert world.as_("staff").post("/candidates/cand3/tags", json={"tags": ["x"]}).status_code == 200
        with world.store.connect() as conn:
            assert conn.execute("SELECT unit_id FROM tags WHERE candidate_id = 'cand3'").fetchone()[0] == ""


class TestIngestByUnit:
    @pytest.fixture
    def uploading(self, world, tmp_path):
        from cvscan.api import app, get_extractor

        from .test_api import StubExtractor, write_pdf

        app.dependency_overrides[get_extractor] = lambda: StubExtractor()

        def upload(who: str, name: str, **params):
            pdf = tmp_path / f"{name}.pdf"
            if not pdf.exists():  # the same bytes each time: a PDF is identified by its content
                write_pdf(pdf, name)
            return world.as_(who).post(
                "/ingest", files={"files": (f"{name}.pdf", pdf.read_bytes(), "application/pdf")}, params=params
            )

        return upload

    def test_a_scoped_upload_files_under_their_only_unit(self, world, uploading):
        physics, _ = _units_on(world)
        body = uploading("staff2", "Dana Diaz").json()
        cid = body["files"][0]["candidate_id"]
        assert [r.unit_id for r in world.store.records_of(cid, None)] == [physics]
        assert body["files"][0]["education_score"] is not None
        assert world.as_("staff2").get(f"/candidates/{cid}").status_code == 200

    def test_with_several_units_the_uploader_says_which(self, world, uploading):
        _physics, chemistry = _units_on(world)
        world.store.grant(chemistry, world.ids["staff2"], actor=CLI)
        refused = uploading("staff2", "Eli Evans")
        assert refused.status_code == 422 and "Chemistry, Physics" in refused.json()["detail"]
        assert uploading("staff2", "Eli Evans", unit_id=chemistry).status_code == 201

    def test_nobody_uploads_into_a_unit_not_theirs(self, world, uploading):
        _, chemistry = _units_on(world)
        assert uploading("staff2", "Fay Fox", unit_id=chemistry).status_code == 403

    def test_resending_a_known_cv_makes_it_the_units_too(self, world, uploading):
        physics, chemistry = _units_on(world)
        first = uploading("staff", "Gus Green", unit_id=chemistry).json()
        cid = first["files"][0]["candidate_id"]
        assert world.as_("staff2").get(f"/candidates/{cid}").status_code == 404
        again = uploading("staff2", "Gus Green").json()
        assert again["files"][0]["status"] == "unchanged"
        assert {r.unit_id for r in world.store.records_of(cid, None)} == {physics, chemistry}
        assert world.as_("staff2").get(f"/candidates/{cid}").status_code == 200

    def test_installwide_uploads_file_under_no_unit_unless_asked(self, world, uploading):
        physics, _ = _units_on(world)
        loose = uploading("staff", "Hana Hill").json()["files"][0]["candidate_id"]
        assert world.store.records_of(loose, None) == []
        filed = uploading("admin", "Ivo Ilic", unit_id=physics).json()["files"][0]["candidate_id"]
        assert [r.unit_id for r in world.store.records_of(filed, None)] == [physics]

    def test_units_off_refuse_a_unit(self, world, uploading):
        assert uploading("staff", "Jo Jones", unit_id="x").status_code == 409


class TestCasesByUnit:
    def _open(self, world, who: str, candidate: str = "cand1", **extra):
        version = world.version(world.template())
        body = {"candidate_id": candidate, "template_version_id": version, "no_conflict": True, **extra}
        return world.as_(who).post("/cases", json=body)

    def test_a_scoped_case_is_for_the_unit_holding_the_candidate(self, world):
        physics, _ = _units_on(world)
        opened = self._open(world, "staff2")
        assert opened.status_code == 201, opened.text
        assert world.store.case_record(opened.json()["id"]).case.unit_id == physics

    def test_installwide_cases_stay_unitless_unless_a_unit_is_named(self, world):
        physics, chemistry = _units_on(world)
        assert world.store.case_record(self._open(world, "staff").json()["id"]).case.unit_id is None
        assert self._open(world, "staff", unit_id=chemistry).status_code == 422  # no record of cand1
        named = self._open(world, "staff", unit_id=physics)
        assert world.store.case_record(named.json()["id"]).case.unit_id == physics

    def test_a_units_staff_see_its_cases_and_not_others(self, world):
        physics, chemistry = _units_on(world)
        ours = self._open(world, "staff", unit_id=physics).json()["id"]
        loose = self._open(world, "staff").json()["id"]
        theirs = self._open(world, "staff", candidate="cand3", unit_id=chemistry).json()["id"]
        seen = {one["id"] for one in world.as_("staff2").get("/cases").json()}
        assert ours in seen and loose not in seen and theirs not in seen
        assert world.as_("staff2").get(f"/cases/{theirs}").status_code == 404
        assert world.as_("staff2").get(f"/cases/{ours}").status_code == 200

    def test_an_archived_unit_gets_no_case(self, world):
        physics, _ = _units_on(world)
        world.store.archive_unit(physics, actor=CLI)
        assert self._open(world, "staff", unit_id=physics).status_code == 422


class TestUnitsApi:
    def test_admin_turns_units_on_and_keeps_them(self, world):
        admin = world.as_("admin")
        assert admin.get("/units/status").json() == {"on": False, "everything": True}
        assert admin.post("/units", json={"name": "Physics"}).status_code == 409  # off
        assert admin.post("/units/on").json()["on"] is True
        made = admin.post("/units", json={"name": "Physics"})
        assert made.status_code == 201
        unit_id = made.json()["id"]
        assert admin.patch(f"/units/{unit_id}", json={"name": "Physics Dept"}).json()["name"] == "Physics Dept"
        assert [one["name"] for one in admin.get("/units").json()] == ["Physics Dept"]
        assert world.as_("staff").post("/units", json={"name": "X"}).status_code == 403

    def test_scoped_staff_list_only_their_units(self, world):
        physics, _ = _units_on(world)
        assert [one["id"] for one in world.as_("staff2").get("/units").json()] == [physics]
        assert len(world.as_("staff").get("/units").json()) == 2

    def test_grants_are_admins_and_only_for_staff(self, world):
        _, chemistry = _units_on(world)
        assert world.as_("staff").put(f"/units/{chemistry}/grants/{world.ids['staff2']}").status_code == 403
        assert world.as_("admin").put(f"/units/{chemistry}/grants/{world.ids['maya']}").status_code == 409
        assert world.as_("admin").put(f"/units/{chemistry}/grants/{world.ids['staff2']}").status_code == 200
        assert world.as_("staff2").get("/candidates").json()["total"] == 3

    def test_a_unit_outside_ones_reach_is_not_found(self, world):
        _, chemistry = _units_on(world)
        assert world.as_("staff2").get(f"/units/{chemistry}/people").status_code == 404
        refused = world.as_("staff2").post(f"/units/{chemistry}/members", json={"email": "maya@example.org"})
        assert refused.status_code == 404

    def test_staff_add_an_existing_account_by_exact_email(self, world):
        physics, _ = _units_on(world)
        added = world.as_("staff2").post(f"/units/{physics}/members", json={"email": "Maya@Example.org"})
        assert added.status_code == 201, added.text
        people = {one["name"]: one for one in world.as_("staff2").get(f"/units/{physics}/people").json()}
        assert people["Maya"]["member"] and people["Staff2"]["granted"]
        missing = world.as_("staff2").post(f"/units/{physics}/members", json={"email": "nobody@example.org"})
        assert missing.status_code == 404


class TestCandidateRecords:
    def test_a_candidate_shows_only_the_viewers_units(self, world):
        _physics, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        mine = world.as_("staff2").get("/candidates/cand1/units").json()
        assert [one["unit_name"] for one in mine["records"]] == ["Physics"]
        assert mine["records"][0]["yours"] is True
        assert [one["name"] for one in mine["refer_to"]] == ["Chemistry"]
        everyone = world.as_("staff").get("/candidates/cand1/units").json()
        assert {one["unit_name"] for one in everyone["records"]} == {"Physics", "Chemistry"}

    def test_a_referral_makes_the_other_units_record_and_says_nothing_of_it(self, world):
        _, chemistry = _units_on(world)
        referred = world.as_("staff2").post("/candidates/cand2/units", json={"unit_id": chemistry, "how": "referral"})
        assert referred.status_code == 201 and referred.json()["added"] is None
        assert {r.unit_id for r in world.store.records_of("cand2", frozenset({chemistry}))} == {chemistry}
        refused = world.as_("staff2").post("/candidates/cand2/units", json={"unit_id": chemistry, "how": "manual"})
        assert refused.status_code == 403

    def test_scoped_staff_archive_their_units_record_only(self, world):
        physics, chemistry = _units_on(world)
        world.store.add_record("cand1", chemistry, RecordHow.REFERRAL, actor=CLI)
        assert world.as_("staff2").post(f"/candidates/cand1/units/{chemistry}/archive").status_code == 404
        assert world.as_("staff2").post(f"/candidates/cand1/units/{physics}/archive").status_code == 200
        # Archived: out of their CV database, and the candidate is now not found for them.
        assert world.as_("staff2").get("/candidates/cand1").status_code == 404


class TestPeopleByUnit:
    def test_scoped_staff_see_their_units_people_and_find_others_by_exact_email(self, world):
        physics, _ = _units_on(world)
        world.store.affiliate(physics, world.ids["maya"], actor=CLI)
        names = {one["name"] for one in world.as_("staff2").get("/users").json()}
        assert names == {"Staff2", "Maya"}
        found = world.as_("staff2").get("/users", params={"email": "omar@example.org"}).json()
        assert [one["name"] for one in found] == ["Omar"]
        assert len(world.as_("staff").get("/users").json()) == 7

    def test_a_scoped_invite_joins_the_unit(self, world):
        physics, _ = _units_on(world)
        made = world.as_("staff2").post("/invites", json={"email": "new@example.org"})
        assert made.status_code == 201, made.text
        assert made.json()["unit_id"] == physics
        accepted = world.client.post(
            f"/invites/{made.json()['token']}/accept", json={"name": "New Person", "password": PASSWORD}
        )
        assert accepted.status_code == 200, accepted.text
        user = world.store.user_by_email("new@example.org")[0]
        assert world.store.affiliations(user.id) == [physics]

    def test_scoped_staff_see_and_withdraw_only_their_units_invites(self, world):
        _physics, chemistry = _units_on(world)
        theirs = world.as_("admin").post("/invites", json={"email": "c@example.org", "unit_id": chemistry}).json()
        ours = world.as_("staff2").post("/invites", json={"email": "p@example.org"}).json()
        listed = {one["id"] for one in world.as_("staff2").get("/invites").json()}
        assert listed == {ours["id"]}
        assert world.as_("staff2").delete(f"/invites/{theirs['id']}").status_code == 404
        assert world.as_("staff2").delete(f"/invites/{ours['id']}").status_code == 200

    def test_an_archived_unit_takes_no_invites(self, world):
        physics, _ = _units_on(world)
        world.store.archive_unit(physics, actor=CLI)
        refused = world.as_("admin").post("/invites", json={"email": "z@example.org", "unit_id": physics})
        assert refused.status_code == 422


class TestPositionsAndTemplatesByUnit:
    POSITION: ClassVar[dict] = {"position": {"label": "Lab lead", "more_than": {"years": 3}}}

    def test_a_units_positions_are_its_own(self, world):
        physics, chemistry = _units_on(world)
        made = world.as_("staff2").post("/saved-positions", json=self.POSITION)
        assert made.status_code == 201, made.text
        assert made.json()["unit_id"] == physics
        # Chemistry may use the same label; Physics never sees Chemistry's.
        world.store.grant(chemistry, world.ids["staff"], actor=CLI)
        other = world.as_("staff").post("/saved-positions", json={**self.POSITION, "unit_id": chemistry})
        assert other.status_code == 201, other.text
        listed = [one["unit_id"] for one in world.as_("staff2").get("/saved-positions").json()]
        assert listed == [physics]
        assert world.as_("staff2").get(f"/saved-positions/{other.json()['id']}").status_code == 404
        assert world.as_("staff2").delete(f"/saved-positions/{other.json()['id']}").status_code == 404

    def test_a_unit_label_may_not_shadow_an_installwide_one(self, world):
        _units_on(world)
        assert world.as_("staff").post("/saved-positions", json=self.POSITION).status_code == 201
        assert world.as_("staff2").post("/saved-positions", json=self.POSITION).status_code == 409

    def test_templates_are_shared_or_one_units(self, world):
        _physics, chemistry = _units_on(world)
        from .test_workflow import ONE_STAGE

        made = world.as_("admin").post("/templates", json={"source": ONE_STAGE, "unit_id": chemistry})
        assert made.status_code == 201
        template_id = made.json()["id"]
        world.as_("admin").post(f"/templates/{template_id}/publish", json={"source": ONE_STAGE})
        shared = world.template()
        seen = {one["id"] for one in world.as_("staff2").get("/templates").json()}
        assert shared in seen and template_id not in seen
        version = world.version(template_id)
        body = {"candidate_id": "cand1", "template_version_id": version, "no_conflict": True}
        # Another unit's template is not there for Physics staff: missing, as an unknown id is.
        assert world.as_("staff2").post("/cases", json=body).status_code == 404
        assert world.as_("staff2").get(f"/template-versions/{version}").status_code == 404
        assert world.as_("staff").get(f"/template-versions/{version}").status_code == 200


class TestWholeDatabaseWork:
    def test_scoped_staff_cannot_run_or_count_work_over_the_whole_database(self, world):
        _units_on(world)
        for method, path in [("get", "/embeddings"), ("post", "/rescore"), ("post", "/scholar/lookup")]:
            response = getattr(world.as_("staff2"), method)(path)
            assert response.status_code == 403, path
        assert world.as_("staff").post("/rescore").status_code == 200

    def test_the_assistant_says_why_it_is_off_for_scoped_staff(self, world):
        _units_on(world)
        refused = world.as_("staff2").post("/chats", json={})
        assert refused.status_code == 403
        assert "whole CV database" in refused.json()["detail"]["message"]


class TestCli:
    def test_units_are_set_up_and_the_old_corpus_filed_from_the_command_line(self, world):
        from typer.testing import CliRunner

        from cvscan.cli import app as cli

        runner = CliRunner()
        db = ["--db", str(world.store.path)]

        def run(*args: str) -> str:
            result = runner.invoke(cli, [*args, *db])
            assert result.exit_code == 0, result.output
            return result.output

        assert "Units are off" in runner.invoke(cli, ["units", "list", *db]).output
        assert "2 staff member(s) keep" in run("units", "on", "--yes")
        run("units", "create", "Physics")
        run("units", "grant", "physics", "staff2@example.org")
        run("units", "everything", "staff2@example.org", "--off")
        assert "3 new record(s)" in run("units", "file", "Physics", "--unfiled")
        assert "0 new record(s)" in run("units", "file", "Physics", "--unfiled")
        assert world.store.reach_for(world.store.user(world.ids["staff2"])).units is not None
        assert world.as_("staff2").get("/candidates").json()["total"] == 3
        listing = run("units", "list")
        assert "Physics" in listing
        assert "record.added" in run("units", "history", "Physics")
        refused = runner.invoke(cli, ["units", "grant", "Physics", "maya@example.org", *db])
        assert refused.exit_code == 1 and "Only staff" in refused.output


class TestFilingTheOldCorpus:
    def test_admins_file_every_unfiled_candidate_into_a_unit(self, world):
        world.store.turn_units_on(actor=CLI)
        physics = world.store.create_unit("Physics", actor=CLI).id
        assert world.as_("admin").get("/units/unfiled").json()["unfiled"] == 3
        filed = world.as_("admin").post(f"/units/{physics}/file-unfiled").json()
        assert filed == {"added": 3, "unfiled": 0}
        assert world.as_("staff").post(f"/units/{physics}/file-unfiled").status_code == 403


class TestReviewFixes:
    """Defects the code review found: each test fails on the code before its fix."""

    def test_a_bad_unit_name_is_refused_as_such(self, world):
        world.store.turn_units_on(actor=CLI)
        with pytest.raises(UnitRefused, match="name"):
            world.store.create_unit("   ", actor=CLI)
        with pytest.raises(UnitRefused, match="80"):
            world.store.create_unit("x" * 81, actor=CLI)
        assert world.as_("admin").post("/units", json={"name": "   "}).status_code == 422
        assert world.as_("admin").post("/units", json={"name": "x" * 81}).status_code == 422

    def test_filing_the_unfiled_leaves_a_candidate_archived_on_purpose(self, world):
        physics, chemistry = _units_on(world)
        store = world.store
        store.archive_record("cand3", chemistry, actor=CLI)
        _candidate(store, "cand4", "Dana Noor")
        assert store.unfiled() == {"cand4"}
        assert store.file_unfiled(physics, actor=CLI) == 1
        assert store.records_of("cand3", None) == []

    def test_filing_into_an_archived_unit_is_refused_even_with_nothing_to_file(self, world):
        physics, _ = _units_on(world)
        world.store.archive_unit(physics, actor=CLI)
        assert world.store.unfiled() == frozenset()
        refused = world.as_("admin").post(f"/units/{physics}/file-unfiled")
        assert refused.status_code == 409

    def test_several_records_are_filed_all_or_none(self, world):
        physics, chemistry = _units_on(world)
        store = world.store
        _candidate(store, "cand4", "Dana Noor")
        with pytest.raises(UnitRefused, match="No such candidate"):
            store.add_records(["cand4", "nobody"], chemistry, RecordHow.UPLOAD, actor=CLI)
        assert "cand4" in store.unfiled()
        store.archive_unit(physics, actor=CLI)
        with pytest.raises(UnitRefused, match="archived"):
            store.add_records(["cand4"], physics, RecordHow.UPLOAD, actor=CLI)

    def test_renaming_records_the_name_it_replaced(self, world):
        physics, _ = _units_on(world)
        world.store.rename_unit(physics, "Applied Physics", actor=CLI)
        world.store.rename_unit(physics, "Physical Sciences", actor=CLI)
        renames = [e for e in world.store.unit_events() if e.action == "unit.renamed"]
        befores = sorted(str(e.detail["before"]) for e in renames)
        assert befores == ["Applied Physics", "Physics"]

    def test_one_document_sent_twice_is_listed_whole_and_from_the_copy_still_there(self, world, tmp_path):
        from cvscan.models import SuppliedDocument

        physics, chemistry = _units_on(world)
        here = tmp_path / "b" / "letter.pdf"
        here.parent.mkdir()
        here.write_bytes(b"%PDF-1.4 the letter")
        size = here.stat().st_size
        gone = SuppliedDocument(
            digest="d" * 64, filename="reference.pdf", source_path=str(tmp_path / "a" / "reference.pdf"), bytes=size
        )
        kept = SuppliedDocument(digest="d" * 64, filename="letter.pdf", source_path=str(here), bytes=size)
        world.store.remember_document("cand1", gone, physics)
        world.store.remember_document("cand1", kept, chemistry)
        (listed,) = world.store.documents_for("cand1")
        assert (listed.filename, listed.source_path) == ("letter.pdf", str(here))

    def test_an_install_wide_label_and_a_units_cannot_both_be_written(self, world):
        from cvscan.profiles import CustomPosition, SavedPosition
        from cvscan.store.positions import LabelTaken

        physics, _ = _units_on(world)
        position = CustomPosition.model_validate({"label": "Research lead", "more_than": {"years": 3}})
        world.store.add_saved_position(SavedPosition(id="lead-a", position=position, unit_id=physics))
        # Straight to the store, as a second save racing the first would arrive.
        with pytest.raises(LabelTaken):
            world.store.add_saved_position(SavedPosition(id="lead-b", position=position, unit_id=""))

    def test_two_units_positions_of_one_label_both_reach_the_chat(self, world):
        from cvscan.profiles import CustomPosition, SavedPosition
        from cvscan.services.positions import saved_groups

        physics, chemistry = _units_on(world)
        position = CustomPosition.model_validate({"label": "Lab lead"})
        world.store.add_saved_position(SavedPosition(id="lab-a", position=position, unit_id=physics))
        world.store.add_saved_position(SavedPosition(id="lab-b", position=position, unit_id=chemistry))
        groups = saved_groups(world.store)
        assert set(groups) == {"Lab lead (Physics)", "Lab lead (Chemistry)"}

    def test_a_record_brought_back_says_how_and_when_it_came_now(self, world):
        physics, _ = _units_on(world)
        store = world.store
        store.archive_record("cand1", physics, actor=CLI)
        store.add_record("cand1", physics, RecordHow.UPLOAD, actor=CLI, position_ref="pos-x")
        (record,) = store.records_of("cand1", frozenset({physics}))
        assert (record.how, record.position_ref) == ("upload", "pos-x")

    def test_an_edit_of_a_position_outside_reach_is_not_found_before_any_label_clash(self, world):
        from cvscan.profiles import CustomPosition, SavedPosition

        physics, chemistry = _units_on(world)
        store = world.store
        lead = CustomPosition.model_validate({"label": "Lab lead"})
        store.add_saved_position(SavedPosition(id="lab-c", position=lead, unit_id=chemistry))
        store.add_saved_position(SavedPosition(id="lab-p", position=lead, unit_id=physics))
        # Physics editing Chemistry's position, with a label Physics already uses: not there.
        assert not store.update_saved_position(SavedPosition(id="lab-c", position=lead), frozenset({physics}))

    def test_staff_switched_off_do_not_keep_every_unit(self, world):
        store = world.store
        store.update_user(world.ids["staff2"], active=False, actor=CLI)
        assert store.turn_units_on(actor=CLI) == 1
        assert not store.user(world.ids["staff2"]).all_units

    def test_records_of_a_missing_candidate_are_not_found(self, world):
        physics, _ = _units_on(world)
        admin = world.as_("admin")
        assert admin.post("/candidates/nobody/units", json={"unit_id": physics, "how": "manual"}).status_code == 404
        assert admin.post(f"/candidates/nobody/units/{physics}/archive").status_code == 404

    def test_a_units_position_id_says_nothing_of_other_units(self, world):
        from cvscan.profiles import CustomPosition
        from cvscan.services.positions import save_position

        physics, chemistry = _units_on(world)
        position = CustomPosition.model_validate({"label": "Quantum chair"})
        first = save_position(world.store, position, unit=physics)
        second = save_position(world.store, position, unit=chemistry)
        assert first.id != "quantum-chair" and not second.id.endswith("-2")

    def test_a_position_is_not_saved_into_a_unit_archived_meanwhile(self, world):
        from cvscan.profiles import CustomPosition, SavedPosition
        from cvscan.store import UnitGone

        physics, _ = _units_on(world)
        world.store.archive_unit(physics, actor=CLI)
        position = CustomPosition.model_validate({"label": "Lab lead"})
        with pytest.raises(UnitGone):
            world.store.add_saved_position(SavedPosition(id="lab-a", position=position, unit_id=physics))

    def test_a_link_outside_your_units_is_missing_not_forbidden(self, world):
        _physics, chemistry = _units_on(world)
        made = (
            world.as_("admin")
            .post("/invites", json={"email": "x@example.org", "role": "staff", "unit_id": chemistry})
            .json()
        )
        assert world.as_("staff2").delete(f"/invites/{made['id']}").status_code == 404
