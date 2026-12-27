"""Hiring workflow, step 3a: stages at work -- evaluations, the reveal, decisions, discussion.

What these pin, above all, is independence: before a stage reveals, nothing anyone else wrote
reaches an evaluator, in any byte of any response; a reveal happens only by the stage's rule, and
once; and what was submitted before the reveal stays exactly as it was.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest

from cvscan.workflow.stages import StageFile, tally

from .test_workflow import SERVICE, World, _isolate, store  # noqa: F401  (fixtures)

PANEL = """
name: Panel
stages:
  - name: Review
    form:
      - {id: merit, type: scale, label: Merit, scale: 5}
      - {id: notes, type: text, label: Notes}
    decision: {rule: vote}
"""

AS_SUBMITTED = PANEL.replace("decision: {rule: vote}", "chair_access: as_submitted")
AFTER_OWN = PANEL.replace("decision: {rule: vote}", "chair_access: after_own_submission")
QUORUM = PANEL.replace("decision: {rule: vote}", "reveal: quorum_or_close\n    quorum: 2")
DEADLINE = PANEL.replace("decision: {rule: vote}", "reveal: deadline")
SEALED = PANEL.replace("decision: {rule: vote}", "reveal: sealed")

TWO = """
name: Two rounds
stages:
  - name: Screen
    form: [{id: merit, type: scale, label: Merit, scale: 5}]
  - name: Interview
    form: [{id: merit, type: scale, label: Merit, scale: 5}]
    earlier_stages: {earlier}
"""

SECRET = "zebra-quartz-secret"


@pytest.fixture
def world(store) -> World:  # noqa: F811
    return World(store)


def declare(world: World, case_id: str, *names: str) -> None:
    for name in names:
        answer = world.as_(name).put(f"/cases/{case_id}/declaration", json={"conflict": False})
        assert answer.status_code == 200 or answer.json()["detail"] == "Already declared.", answer.text


def setup(
    world: World,
    source: str = PANEL,
    *,
    evaluators: tuple[str, ...] = ("maya", "omar"),
    chair: str | None = "lina",
    observer: str | None = None,
    open_it: bool = True,
    deadline: str | None = None,
) -> str:
    case_id = world.case(world.template(source))
    for name in evaluators:
        assert world.assign(case_id, name, "evaluator").status_code == 201
    if chair:
        assert world.assign(case_id, chair, "chair").status_code == 201
    if observer:
        assert world.assign(case_id, observer, "observer").status_code == 201
    declare(world, case_id, *{*evaluators, *([chair] if chair else []), *([observer] if observer else [])})
    if open_it:
        opened = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={"deadline": deadline})
        assert opened.status_code == 200, opened.text
    return case_id


def write(world: World, case_id: str, who: str, merit: int = 4, notes: str = "fine", rec: str | None = "yes", idx=0):
    saved = world.as_(who).put(
        f"/cases/{case_id}/stages/{idx}/evaluation",
        json={"answers": {"merit": merit, "notes": notes}, "recommendation": rec},
    )
    assert saved.status_code == 200, saved.text
    return saved.json()


def draft_of(world: World, case_id: str, who: str, idx=0) -> dict:
    """What the evaluator's form holds: their draft, as the page shows it."""
    mine = stage(world, case_id, who, idx).json()["mine"]
    draft = next((one for one in reversed(mine) if one["state"] == "draft"), None)
    return {"answers": draft["answers"], "recommendation": draft["recommendation"]} if draft else {"answers": {}}


def submit(world: World, case_id: str, who: str, idx=0):
    """Submit what is on the form -- the client sends the answers it confirmed."""
    done = world.as_(who).post(
        f"/cases/{case_id}/stages/{idx}/evaluation/submit", json=draft_of(world, case_id, who, idx)
    )
    assert done.status_code == 200, done.text
    return done.json()


def decide(world: World, case_id: str, who: str, outcome: str, rationale: str, idx=0):
    """Decide as the page would: with the basis the decider read."""
    basis = stage(world, case_id, who, idx).json().get("decision_basis") or "none"
    return world.as_(who).post(
        f"/cases/{case_id}/stages/{idx}/decision", json={"outcome": outcome, "rationale": rationale, "basis": basis}
    )


def stage(world: World, case_id: str, who: str, idx=0):
    return world.as_(who).get(f"/cases/{case_id}/stages/{idx}")


def events(world: World, case_id: str) -> list[dict]:
    return world.as_("staff").get(f"/cases/{case_id}/events").json()


class TestOpening:
    def test_a_stage_needs_evaluators_and_its_decider(self, world):
        case_id = setup(world, evaluators=(), chair=None, open_it=False)
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert refused.status_code == 409 and "evaluator" in refused.json()["detail"]
        world.assign(case_id, "maya", "evaluator")
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert refused.status_code == 409 and "chair" in refused.json()["detail"]

    def test_only_coordinators_open(self, world):
        case_id = setup(world, open_it=False)
        assert world.as_("maya").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 403
        assert world.as_("lina").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 403

    def test_a_deadline_stage_needs_a_future_deadline(self, world):
        case_id = setup(world, DEADLINE, open_it=False)
        assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 409
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={"deadline": past}).status_code == 409

    def test_the_quorum_must_be_reachable(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya",), open_it=False)
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert refused.status_code == 409 and "quorum" in refused.json()["detail"]

    def test_stages_run_in_order(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "decision_only")))
        world.assign(case_id, "maya", "evaluator", stage=1)
        world.assign(case_id, "lina", "chair", stage=1)
        declare(world, case_id, "maya", "lina")
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/1/open", json={})
        assert refused.status_code == 409 and "Earlier stages" in refused.json()["detail"]

    def test_opening_fixes_the_roster(self, world):
        case_id = setup(world)
        refused = world.assign(case_id, "staff2", "evaluator")
        assert refused.status_code == 409 and "roster is fixed" in refused.json()["detail"]
        work = stage(world, case_id, "staff").json()
        assert work["state"] == "evaluating" and work["roster_size"] == 2
        assert [one["kind"] for one in events(world, case_id)][-1] == "stage.opened"


class TestBlindness:
    def test_a_draft_is_its_authors_alone(self, world):
        case_id = setup(world, AS_SUBMITTED, observer=None)
        write(world, case_id, "maya", notes=SECRET)
        for who in ("omar", "lina", "staff", "admin"):
            assert SECRET not in stage(world, case_id, who).text, who
        assert SECRET in stage(world, case_id, "maya").text

    def test_before_the_reveal_no_byte_of_one_evaluation_reaches_another_evaluator(self, world):
        case_id = setup(world)
        write(world, case_id, "maya", merit=5, notes=SECRET, rec="strong yes")
        submit(world, case_id, "maya")
        surfaces = [
            f"/cases/{case_id}",
            f"/cases/{case_id}/stages/0",
            f"/cases/{case_id}/candidate",
            "/cases",
            "/assignments/mine",
        ]
        for who in ("omar", "lina", "staff", "admin"):
            for url in surfaces:
                body = world.as_(who).get(url).text
                assert SECRET not in body and "strong yes" not in body.replace('"strong yes",', ""), (who, url)
        assert SECRET not in world.client.get(f"/cases/{case_id}/stages/0", headers=SERVICE).text

    def test_noninterference_what_omar_sees_does_not_depend_on_what_maya_wrote(self, world):
        """Vary Maya's evaluation; Omar's view of the stage must not change except permitted status."""

        def omar_view(case_id: str) -> dict:
            body = stage(world, case_id, "omar").json()
            for key in ("case_id", "case_title", "opened_at", "deadline"):
                body.pop(key, None)
            for line in body["roster"]:
                line.pop("assignment_id")
                line["submitted_at"] = bool(line["submitted_at"])
            return body

        first = setup(world)
        write(world, first, "maya", merit=1, notes="weak", rec="strong no")
        submit(world, first, "maya")
        second = setup(world)
        write(world, second, "maya", merit=5, notes=SECRET, rec="strong yes")
        submit(world, second, "maya")
        assert omar_view(first) == omar_view(second)

    def test_status_is_shared_content_is_not(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        work = stage(world, case_id, "omar").json()
        assert work["submitted"] == 1
        assert {
            one["user_name"]: bool(one["submitted_at"]) for one in work["roster"] if one["role"] == "evaluator"
        } == {
            "Maya": True,
            "Omar": False,
        }
        assert work["evaluations"] == [] and work["tally"] is None


class TestSubmitting:
    def test_a_submission_must_be_complete(self, world):
        case_id = setup(world)
        world.as_("maya").put(f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"notes": "x"}})
        refused = world.as_("maya").post(
            f"/cases/{case_id}/stages/0/evaluation/submit", json=draft_of(world, case_id, "maya")
        )
        assert refused.status_code == 422
        assert any("Merit" in one for one in refused.json()["detail"])
        assert any("Recommendation" in one for one in refused.json()["detail"])

    def test_answers_must_fit_the_form(self, world):
        case_id = setup(world)
        bad = world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 9, "other": 1}, "recommendation": "no"}
        )
        assert bad.status_code == 422
        assert len(bad.json()["detail"]) == 2

    def test_a_submitted_evaluation_never_changes(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        again = world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 1}, "recommendation": "no"}
        )
        assert again.status_code == 409

    def test_only_the_stages_evaluators_write(self, world):
        case_id = setup(world)
        for who in ("lina", "staff", "admin"):
            denied = world.as_(who).put(f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 3}})
            assert denied.status_code == 403, who

    def test_nothing_is_written_before_the_stage_opens(self, world):
        case_id = setup(world, open_it=False)
        denied = world.as_("maya").put(f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 3}})
        assert denied.status_code == 403


class TestReveal:
    def test_the_last_submission_reveals_and_the_log_says_so(self, world):
        case_id = setup(world)
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        write(world, case_id, "omar")
        after = submit(world, case_id, "omar")
        assert after["state"] == "revealed" and after["revealed_how"] == "all_submitted"
        assert SECRET in stage(world, case_id, "omar").text
        revealed = [one for one in events(world, case_id) if one["kind"] == "stage.revealed"]
        assert len(revealed) == 1 and revealed[0]["actor_kind"] == "system"
        assert revealed[0]["detail"] == {"stage": 0, "how": "all_submitted", "submitted": 2, "roster": 2}

    def test_quorum_close_below_quorum_is_early_and_needs_a_reason(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "staff2"))
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={})
        assert refused.status_code == 409 and "reason" in refused.json()["detail"]
        closed = world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "two no-shows"})
        work = closed.json()
        assert work["revealed_how"] == "closed_early" and work["revealed_submitted"] == 1 and work["roster_size"] == 3

    def test_quorum_close_at_quorum_is_normal(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "staff2"))
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        work = stage(world, case_id, "staff").json()
        assert work["allowed"]["close"] == "closed"
        closed = world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={}).json()
        assert closed["revealed_how"] == "closed" and closed["state"] == "revealed"

    def test_nothing_to_reveal_cannot_be_closed(self, world):
        case_id = setup(world)
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "x"})
        assert refused.status_code == 409

    def test_a_deadline_reveals_lazily_and_a_late_writer_stays_blind(self, world):
        soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        case_id = setup(world, DEADLINE, deadline=soon)
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        write(world, case_id, "omar", notes="unfinished")
        with world.store.connect() as conn:
            conn.execute(
                "UPDATE case_stages SET deadline = ? WHERE case_id = ?",
                ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), case_id),
            )
        work = stage(world, case_id, "omar").json()
        assert work["state"] == "revealed" and work["revealed_how"] == "deadline"
        # His draft is still his, and he reads nobody else's until he submits it.
        assert [one["state"] for one in work["mine"]] == ["draft"]
        assert work["blind_until_submitted"] is True and work["reads_evaluations"] is False
        assert SECRET not in json.dumps(work)
        write(world, case_id, "omar", notes="late")
        late = submit(world, case_id, "omar")
        assert late["blind_until_submitted"] is False and SECRET in json.dumps(late["evaluations"])
        omar = next(one for one in late["evaluations"] if one["user_name"] == "Omar")
        assert omar["current"]["after_reveal"] is True and omar["current"]["version"] == 1

    def test_reveal_happens_once_even_when_the_last_two_race(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        write(world, case_id, "omar")
        ids = world.ids
        errors: list[Exception] = []

        def go(who: str) -> None:
            try:
                world.store.submit_evaluation(
                    case_id,
                    0,
                    user_id=ids[who],
                    answers={"merit": 4, "notes": "fine"},
                    recommendation="yes",
                    actor=_actor(ids[who]),
                )
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=go, args=(who,)) for who in ("maya", "omar")]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        assert not errors
        assert sum(one["kind"] == "stage.revealed" for one in events(world, case_id)) == 1


def _actor(user_id: str):
    from cvscan.accounts import Actor

    return Actor("user", user_id)


class TestChairModes:
    def test_status_only_chair_reads_nothing_before_the_reveal(self, world):
        case_id = setup(world)
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        work = stage(world, case_id, "lina").json()
        assert work["evaluations"] == [] and SECRET not in json.dumps(work)

    def test_as_submitted_chair_reads_early_and_each_new_read_is_logged(self, world):
        case_id = setup(world, AS_SUBMITTED, evaluators=("maya", "omar", "staff2"))
        # Nothing submitted: nothing read early, and nothing logged.
        assert stage(world, case_id, "lina").json()["read_early"] is False
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        for _ in range(2):
            work = stage(world, case_id, "lina").json()
            assert work["read_early"] is True and SECRET in json.dumps(work["evaluations"])
        write(world, case_id, "omar")
        submit(world, case_id, "omar")
        stage(world, case_id, "lina")
        reads = [one for one in events(world, case_id) if one["kind"] == "evaluations.read_early"]
        # A reload reads nothing new; a read after another submission does.
        assert [one["detail"] for one in reads] == [{"stage": 0, "count": 1}, {"stage": 0, "count": 2}]

    def test_after_own_submission_chair_reads_once_they_have_submitted(self, world):
        case_id = setup(world, AFTER_OWN, evaluators=("maya", "omar", "lina"))
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        assert SECRET not in stage(world, case_id, "lina").text
        write(world, case_id, "lina")
        after = submit(world, case_id, "lina")
        assert after["read_early"] is True and SECRET in json.dumps(after["evaluations"])
        # Their own evaluation is then fixed until the reveal.
        assert world.as_("lina").post(f"/cases/{case_id}/stages/0/evaluation/amend").status_code == 403

    def test_after_own_submission_treats_a_chair_who_does_not_evaluate_as_status_only(self, world):
        case_id = setup(world, AFTER_OWN)
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        assert SECRET not in stage(world, case_id, "lina").text


class TestSealed:
    def test_evaluators_never_read_each_other_the_decider_and_observers_do(self, world):
        case_id = setup(world, SEALED, observer="staff2")
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        write(world, case_id, "omar")
        closed = submit(world, case_id, "omar")
        assert closed["state"] == "revealed" and SECRET not in json.dumps(closed)
        assert SECRET in stage(world, case_id, "lina").text  # the chair decides
        assert SECRET in stage(world, case_id, "staff2").text  # observer
        assert [one["kind"] for one in events(world, case_id)].count("stage.closed") == 1
        decide(world, case_id, "lina", "advance", SECRET)
        decided = stage(world, case_id, "omar").json()
        assert decided["decisions"][0]["outcome"] == "advance" and decided["decisions"][0]["rationale"] is None
        assert world.as_("omar").post(f"/cases/{case_id}/stages/0/evaluation/amend").status_code == 403


class TestAmendments:
    def _revealed(self, world) -> str:
        case_id = setup(world)
        write(world, case_id, "maya", merit=2, rec="no")
        submit(world, case_id, "maya")
        write(world, case_id, "omar", merit=5, rec="strong yes")
        submit(world, case_id, "omar")
        return case_id

    def test_an_amendment_is_a_new_version_and_the_original_stays(self, world):
        case_id = self._revealed(world)
        started = world.as_("maya").post(f"/cases/{case_id}/stages/0/evaluation/amend").json()
        assert [one["state"] for one in started["mine"]] == ["submitted", "draft"]
        write(world, case_id, "maya", merit=4, rec="yes")
        submit(world, case_id, "maya")
        maya = next(one for one in stage(world, case_id, "omar").json()["evaluations"] if one["user_name"] == "Maya")
        assert maya["amended"] is True
        assert [one["answers"]["merit"] for one in maya["versions"]] == [2, 4]
        assert maya["versions"][1]["after_reveal"] is True
        assert "evaluation.amended" in [one["kind"] for one in events(world, case_id)]

    def test_no_amendment_before_the_reveal(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        assert world.as_("maya").post(f"/cases/{case_id}/stages/0/evaluation/amend").status_code == 403

    def test_an_amendment_in_progress_can_be_discarded(self, world):
        case_id = self._revealed(world)
        world.as_("maya").post(f"/cases/{case_id}/stages/0/evaluation/amend")
        discarded = world.as_("maya").delete(f"/cases/{case_id}/stages/0/evaluation").json()
        assert [one["state"] for one in discarded["mine"]] == ["submitted"]

    def test_the_tally_counts_current_and_original(self, world):
        case_id = self._revealed(world)
        world.as_("maya").post(f"/cases/{case_id}/stages/0/evaluation/amend")
        write(world, case_id, "maya", merit=5, rec="strong yes")
        submit(world, case_id, "maya")
        counted = stage(world, case_id, "lina").json()["tally"]
        assert counted["current"]["strong yes"] == 2 and counted["original"]["no"] == 1
        assert counted["leading"] == "strong yes" and counted["carries"] is True
        assert stage(world, case_id, "maya").json()["tally"] is None  # not the decider


class TestDecision:
    def _revealed(self, world, source=PANEL) -> str:
        case_id = setup(world, source)
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        return case_id

    def test_the_decider_records_an_outcome_with_a_rationale(self, world):
        case_id = self._revealed(world)
        assert decide(world, case_id, "maya", "advance", "r").status_code == 403
        assert decide(world, case_id, "staff", "advance", "r").status_code == 403
        assert decide(world, case_id, "lina", "advance", "  ").status_code == 422
        assert decide(world, case_id, "lina", "hire", "r").status_code == 409
        done = decide(world, case_id, "lina", "advance", "Strong panel.").json()
        assert done["state"] == "decided" and done["decisions"][0]["rationale"] == "Strong panel."
        assert done["decisions"][0]["evaluations_counted"] == 2
        assert decide(world, case_id, "lina", "reject", "r").status_code == 403

    def test_reopening_needs_a_reason_and_keeps_the_old_decision(self, world):
        case_id = self._revealed(world)
        decide(world, case_id, "lina", "hold", "r")
        url = f"/cases/{case_id}/stages/0/reopen"
        assert world.as_("staff").post(url, json={"reason": " "}).status_code == 422
        reopened = world.as_("staff").post(url, json={"reason": "New reference letter"}).json()
        assert reopened["state"] == "revealed" and reopened["round"] == 2
        assert reopened["decisions"][0]["superseded_at"] is not None
        assert reopened["reopen_reason"] == "New reference letter"
        # Submitted evaluations stay as they were.
        assert all(not one["amended"] for one in reopened["evaluations"])

    def test_a_decision_is_not_recorded_before_the_reveal(self, world):
        case_id = setup(world)
        assert decide(world, case_id, "lina", "advance", "r").status_code == 403


class TestDiscussion:
    def test_discussion_opens_at_the_reveal_and_closes_at_the_decision(self, world):
        case_id = setup(world, observer="staff2")
        url = f"/cases/{case_id}/stages/0/comments"
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        assert world.as_("maya").post(url, json={"body": "early"}).status_code == 403
        write(world, case_id, "omar")
        submit(world, case_id, "omar")
        posted = world.as_("maya").post(url, json={"body": SECRET})
        assert posted.status_code == 201 and posted.json()["comments"][0]["body"] == SECRET
        assert world.as_("staff2").post(url, json={"body": "observer"}).status_code == 403
        assert SECRET in stage(world, case_id, "staff2").text
        logged = next(one for one in events(world, case_id) if one["kind"] == "comment.posted")
        assert SECRET not in json.dumps(logged)
        decide(world, case_id, "lina", "advance", "r")
        assert world.as_("maya").post(url, json={"body": "late"}).status_code == 403


class TestPeopleAfterStart:
    def test_a_recusal_blocks_the_reveal_until_replaced(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        world.as_("omar").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        work = stage(world, case_id, "staff").json()
        assert work["state"] == "evaluating" and work["needs_intervention"]
        omar = next(one for one in work["departed"] if one["user_name"] == "Omar")
        refused = world.as_("staff").post(
            f"/cases/{case_id}/assignments",
            json={
                "user_id": world.ids["staff2"],
                "role": "evaluator",
                "stage_idx": 0,
                "replaces": omar["assignment_id"],
            },
        )
        assert refused.status_code == 409 and "why" in refused.json()["detail"]
        replaced = world.as_("staff").post(
            f"/cases/{case_id}/assignments",
            json={
                "user_id": world.ids["staff2"],
                "role": "evaluator",
                "stage_idx": 0,
                "replaces": omar["assignment_id"],
                "reason": "Conflict of interest",
            },
        )
        assert replaced.status_code == 201, replaced.text
        declare(world, case_id, "staff2")
        write(world, case_id, "staff2")
        assert submit(world, case_id, "staff2")["state"] == "revealed"
        assert "assignment.replaced" in [one["kind"] for one in events(world, case_id)]

    def test_a_conflicted_evaluators_submission_is_never_shown(self, world):
        case_id = setup(world, evaluators=("maya", "omar", "staff2"))
        write(world, case_id, "omar", notes=SECRET)
        submit(world, case_id, "omar")
        world.as_("omar").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        for who in ("maya", "staff2"):
            write(world, case_id, who)
            submit(world, case_id, who)
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "one recused"})
        for who in ("maya", "lina", "staff"):
            assert SECRET not in stage(world, case_id, who).text, who

    def test_a_no_show_can_be_removed_with_a_reason_a_submitter_cannot(self, world):
        case_id = setup(world)
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        work = stage(world, case_id, "staff").json()
        by_name = {one["user_name"]: one["assignment_id"] for one in work["roster"]}
        assert world.as_("staff").delete(f"/assignments/{by_name['Omar']}").status_code == 409
        assert world.as_("staff").delete(f"/assignments/{by_name['Maya']}", params={"reason": "x"}).status_code == 409
        assert (
            world.as_("staff").delete(f"/assignments/{by_name['Omar']}", params={"reason": "No-show"}).status_code
            == 200
        )
        after = stage(world, case_id, "staff").json()
        assert after["state"] == "evaluating" and after["needs_intervention"]


class TestEarlierStages:
    def _first_decided(self, world, earlier: str) -> str:
        case_id = world.case(world.template(TWO.replace("{earlier}", earlier)))
        world.assign(case_id, "maya", "evaluator", stage=0)
        world.assign(case_id, "lina", "chair", stage=0)
        world.assign(case_id, "omar", "evaluator", stage=1)
        world.assign(case_id, "lina", "chair", stage=1)
        declare(world, case_id, "maya", "lina", "omar")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 5}, "recommendation": "yes"}
        )
        submit(world, case_id, "maya")
        decide(world, case_id, "lina", "advance", SECRET)
        return case_id

    def test_decision_only_shows_the_decision_not_the_evaluations(self, world):
        case_id = self._first_decided(world, "decision_only")
        work = stage(world, case_id, "omar").json()
        assert work["decisions"][0]["outcome"] == "advance" and work["evaluations"] == []

    def test_nothing_hides_the_earlier_stage_entirely(self, world):
        case_id = self._first_decided(world, "nothing")
        assert stage(world, case_id, "omar").status_code == 404

    def test_full_shows_the_earlier_stage_once_decided(self, world):
        case_id = self._first_decided(world, "full")
        work = stage(world, case_id, "omar").json()
        assert len(work["evaluations"]) == 1

    def test_a_coordinator_who_evaluates_later_is_limited_too(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "nothing")))
        world.assign(case_id, "maya", "evaluator", stage=0)
        world.assign(case_id, "lina", "chair", stage=0)
        world.assign(case_id, "staff", "evaluator", stage=1)
        declare(world, case_id, "maya", "lina")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 5}, "recommendation": "yes"}
        )
        submit(world, case_id, "maya")
        work = stage(world, case_id, "staff").json()
        assert work["evaluations"] == [] and work["state"] == "revealed"
        assert work["allowed"]["reopen"] is False  # managing stays; reading does not


class TestWhoReads:
    def test_an_admin_who_is_not_on_the_case_manages_but_reads_nothing(self, world):
        case_id = setup(world)
        for who in ("maya", "omar"):
            write(world, case_id, who, notes=SECRET)
            submit(world, case_id, who)
        assert SECRET not in stage(world, case_id, "admin").text
        assert SECRET not in world.client.get(f"/cases/{case_id}/stages/0", headers=SERVICE).text
        assert SECRET in stage(world, case_id, "staff").text  # the case's coordinator

    def test_an_undeclared_evaluator_sees_no_stage(self, world):
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "maya", "evaluator")
        assert stage(world, case_id, "maya").status_code == 403

    def test_someone_outside_the_case_gets_not_found(self, world):
        case_id = setup(world)
        assert stage(world, case_id, "staff2").status_code == 404


class TestPacket:
    def test_the_assessment_waits_for_the_reveal(self, world):
        case_id = setup(world)
        packet = world.as_("maya").get(f"/cases/{case_id}/candidate").json()
        assert packet["name"] == "Amina Rahman" and packet["assessment"] is None and packet["assessment_note"]
        assert "education_score" not in json.dumps(packet)
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").json()["assessment"] is not None

    def test_the_extractions_own_opinions_wait_too(self, world):
        from cvscan.scoring import Scorer

        from .conftest import TODAY, make_cv

        cv = make_cv(
            full_name="Amina Rahman",
            analysis="OPINION-paragraph",
            interview_questions=["OPINION-question"],
            addressed_to_screener=["OPINION-flag"],
        )
        world.store.upsert(
            Scorer(today=TODAY).build(candidate_id="cand1", source_path="/cvs/cand1.pdf", cv=cv, raw_text="cv")
        )
        case_id = setup(world)
        assert "OPINION" not in world.as_("maya").get(f"/cases/{case_id}/candidate").text
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").text.count("OPINION") == 3

    def test_a_coordinator_who_evaluates_follows_the_evaluators_rule(self, world):
        case_id = setup(world, evaluators=("maya", "staff"))
        assert world.as_("staff").get(f"/cases/{case_id}/candidate").json()["assessment"] is None

    def test_the_packet_needs_a_declaration_and_a_part_in_the_case(self, world):
        case_id = world.case(world.template(PANEL))
        world.assign(case_id, "maya", "evaluator")
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").status_code == 403
        assert world.as_("omar").get(f"/cases/{case_id}/candidate").status_code == 404


class TestInbox:
    def test_the_inbox_says_where_each_evaluation_stands(self, world):
        case_id = setup(world)
        mine = {one["role"]: one for one in world.as_("maya").get("/assignments/mine").json()}
        assert mine["evaluator"]["mine"] == "to_do" and mine["evaluator"]["stage_state"] == "evaluating"
        write(world, case_id, "maya")
        assert world.as_("maya").get("/assignments/mine").json()[0]["mine"] == "draft"
        submit(world, case_id, "maya")
        assert world.as_("maya").get("/assignments/mine").json()[0]["mine"] == "submitted"


class TestTallyRule:
    """A tally is a count for the decider, never a decision: these pin how it counts."""

    def _file(self, world, at_least: int | None, recommendations: list[str]) -> StageFile:
        rule = f"{{rule: vote, at_least: {at_least}}}" if at_least else "{rule: vote}"
        names = ("maya", "omar", "staff2", "lina")[: len(recommendations)]
        case_id = setup(world, PANEL.replace("{rule: vote}", rule), evaluators=names, chair="admin")
        for who, rec in zip(names, recommendations, strict=True):
            write(world, case_id, who, rec=rec)
            submit(world, case_id, who)
        return world.store.stage_file(case_id, 0)

    def test_a_simple_majority_is_more_than_half(self, world):
        counted = tally(self._file(world, None, ["yes", "yes", "no"]))
        assert (counted.leading, counted.needed, counted.carries) == ("yes", 2, True)

    def test_a_tie_has_no_leader(self, world):
        counted = tally(self._file(world, None, ["yes", "no"]))
        assert counted.leading is None and counted.carries is False

    def test_at_least_sets_the_bar(self, world):
        counted = tally(self._file(world, 3, ["yes", "yes", "no"]))
        assert (counted.leading, counted.needed, counted.carries) == ("yes", 3, False)

    def test_every_option_is_counted_even_at_zero(self, world):
        counted = tally(self._file(world, None, ["strong yes"]))
        assert counted.current == {"strong yes": 1, "yes": 0, "no": 0, "strong no": 0}


# From the step-3a conceptual review (gpt-6.3-astra, gemini-4-carbon)

COORDINATOR_DECIDES = PANEL.replace("decision: {rule: vote}", "decision: {rule: vote, decider: coordinator}")
SEALED_BY_COORDINATOR = PANEL.replace(
    "decision: {rule: vote}", "reveal: sealed\n    decision: {rule: vote, decider: coordinator}"
)
AFTER_SUBMISSION_AI = QUORUM.replace("quorum: 2", "quorum: 2\n    ai_visibility: after_submission")
NEVER_AI = PANEL.replace("decision: {rule: vote}", "ai_visibility: never")
SCREEN_THEN_INTERVIEW = """
name: Screen then interview
stages:
  - name: Screen
    form: [{id: merit, type: scale, label: Merit, scale: 5}]
    decision: {decider: coordinator}
  - name: Interview
    form: [{id: merit, type: scale, label: Merit, scale: 5}]
    earlier_stages: decision_only
"""


def replace_(world: World, case_id: str, gone: str, by: str, reason: str | None = "Unavailable"):
    return world.as_("staff").post(
        f"/cases/{case_id}/assignments",
        json={"user_id": world.ids[by], "role": "evaluator", "stage_idx": 0, "replaces": gone, "reason": reason},
    )


def assignment_of(world: World, case_id: str, who: str) -> str:
    work = stage(world, case_id, "staff").json()
    lines = work["roster"] + work["departed"]
    return next(one["assignment_id"] for one in lines if one["user_name"] == who.title())


class TestRosterSeats:
    def test_a_place_is_refilled_from_its_latest_holder_only(self, world):
        case_id = setup(world)
        omar = assignment_of(world, case_id, "omar")
        world.as_("staff").delete(f"/assignments/{omar}", params={"reason": "No-show"})
        assert replace_(world, case_id, omar, "staff2").status_code == 201
        world.as_("staff2").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        # Omar's place was filled by staff2; it is staff2's departure that leaves it open now.
        again = replace_(world, case_id, omar, "sami")
        assert again.status_code == 409 and "already been replaced" in again.json()["detail"]
        assert replace_(world, case_id, assignment_of(world, case_id, "staff2"), "sami").status_code == 201
        assert stage(world, case_id, "staff").json()["needs_intervention"] == []

    def test_someone_removed_before_opening_held_no_place(self, world):
        case_id = setup(world, evaluators=("maya", "omar", "sami"), open_it=False)
        sami = assignment_of(world, case_id, "sami")
        assert world.as_("staff").delete(f"/assignments/{sami}").status_code == 200
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        refused = replace_(world, case_id, sami, "staff2")
        assert refused.status_code == 409 and "when it opened" in refused.json()["detail"]

    def test_a_replacement_never_had_a_part_in_the_stage(self, world):
        case_id = setup(world, observer="staff2")
        observer = assignment_of(world, case_id, "staff2")
        world.as_("staff").delete(f"/assignments/{observer}", params={"reason": "Moved on"})
        omar = assignment_of(world, case_id, "omar")
        world.as_("staff").delete(f"/assignments/{omar}", params={"reason": "No-show"})
        refused = replace_(world, case_id, omar, "staff2")
        assert refused.status_code == 409 and "has a part" in refused.json()["detail"]

    def test_the_replacement_reason_is_kept_apart_from_the_departure_reason(self, world):
        case_id = setup(world)
        omar = assignment_of(world, case_id, "omar")
        world.as_("staff").delete(f"/assignments/{omar}", params={"reason": "No-show"})
        replace_(world, case_id, omar, "staff2", reason="Same field, no ties to the candidate")
        line = next(one for one in stage(world, case_id, "staff").json()["departed"] if one["user_name"] == "Omar")
        assert line["reason"] == "No-show" and line["replace_reason"] == "Same field, no ties to the candidate"
        assert "no ties" not in json.dumps(events(world, case_id))


class TestLateAndReplacedAfterTheReveal:
    def test_a_replacement_after_the_reveal_writes_blind(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "sami"))
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "Panel meets today"})
        world.as_("omar").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        assert replace_(world, case_id, assignment_of(world, case_id, "omar"), "staff2").status_code == 201
        declare(world, case_id, "staff2")
        work = stage(world, case_id, "staff2").json()
        assert work["blind_until_submitted"] is True and SECRET not in json.dumps(work)
        write(world, case_id, "staff2")
        assert SECRET in json.dumps(submit(world, case_id, "staff2")["evaluations"])

    def test_a_stage_with_nothing_counted_after_the_reveal_needs_intervention(self, world):
        soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        case_id = setup(world, DEADLINE, deadline=soon)
        with world.store.connect() as conn:
            conn.execute(
                "UPDATE case_stages SET deadline = ? WHERE case_id = ?",
                ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), case_id),
            )
        work = stage(world, case_id, "staff").json()
        assert work["state"] == "revealed" and any("No evaluation counts" in one for one in work["needs_intervention"])


class TestWhoCanDecide:
    def test_a_decider_barred_by_a_later_stage_is_caught_before_opening(self, world):
        case_id = world.case(world.template(SCREEN_THEN_INTERVIEW))
        world.assign(case_id, "maya", "evaluator", stage=0)
        world.assign(case_id, "staff", "evaluator", stage=1)
        declare(world, case_id, "maya")
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert refused.status_code == 409 and "later stage" in refused.json()["detail"]
        world.assign(case_id, "staff2", "coordinator", stage=None)
        declare(world, case_id, "staff2")
        assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={}).status_code == 200
        world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 5}, "recommendation": "yes"}
        )
        submit(world, case_id, "maya")
        assert stage(world, case_id, "staff").json()["allowed"]["decide"] is False
        assert decide(world, case_id, "staff2", "advance", "Clear yes").status_code == 200

    def test_a_sealed_stages_chair_who_decides_does_not_evaluate(self, world):
        case_id = setup(world, SEALED, open_it=False)
        refused = world.assign(case_id, "lina", "evaluator")
        assert refused.status_code == 409 and "sealed" in refused.json()["detail"]

    def test_a_coordinator_who_evaluates_a_sealed_stage_does_not_decide_it(self, world):
        case_id = setup(world, SEALED_BY_COORDINATOR, evaluators=("maya", "staff"), chair=None, open_it=False)
        refused = world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        assert refused.status_code == 409 and "sealed" in refused.json()["detail"]

    def test_a_decision_on_evidence_that_changed_is_refused(self, world):
        case_id = setup(world)
        for who in ("maya", "omar"):
            write(world, case_id, who, rec="yes")
            submit(world, case_id, who)
        read = stage(world, case_id, "lina").json()["decision_basis"]
        world.as_("maya").post(f"/cases/{case_id}/stages/0/evaluation/amend")
        write(world, case_id, "maya", rec="no")
        submit(world, case_id, "maya")
        stale = world.as_("lina").post(
            f"/cases/{case_id}/stages/0/decision", json={"outcome": "advance", "rationale": "Both yes", "basis": read}
        )
        assert stale.status_code == 412
        assert decide(world, case_id, "lina", "hold", "Split after amendment").status_code == 200

    def test_each_reopening_keeps_its_own_reason(self, world):
        case_id = setup(world)
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        for reason in ("New letter", "Second letter"):
            decide(world, case_id, "lina", "hold", "r")
            world.as_("staff").post(f"/cases/{case_id}/stages/0/reopen", json={"reason": reason})
        reasons = [one["reopen_reason"] for one in stage(world, case_id, "staff").json()["decisions"]]
        assert reasons == ["New letter", "Second letter"]


class TestWhatIsSubmitted:
    def test_the_submission_is_what_was_confirmed_not_the_last_autosave(self, world):
        case_id = setup(world)
        write(world, case_id, "maya", merit=2, rec="no")
        done = (
            world.as_("maya")
            .post(
                f"/cases/{case_id}/stages/0/evaluation/submit",
                json={"answers": {"merit": 5, "notes": "final"}, "recommendation": "yes"},
            )
            .json()
        )
        mine = done["mine"][-1]
        assert mine["state"] == "submitted" and mine["answers"]["merit"] == 5 and mine["recommendation"] == "yes"

    def test_submitting_without_a_saved_draft_works(self, world):
        case_id = setup(world)
        done = world.as_("maya").post(
            f"/cases/{case_id}/stages/0/evaluation/submit",
            json={"answers": {"merit": 3, "notes": "x"}, "recommendation": "no"},
        )
        assert done.status_code == 200 and done.json()["mine"][-1]["version"] == 1


class TestEarlyReadsAndAssessment:
    def test_a_chair_who_read_only_their_own_evaluation_read_nobody_early(self, world):
        case_id = setup(world, AFTER_OWN, evaluators=("maya", "omar", "lina"))
        write(world, case_id, "lina")
        submit(world, case_id, "lina")
        assert stage(world, case_id, "lina").json()["read_early"] is False
        assert not [one for one in events(world, case_id) if one["kind"] == "evaluations.read_early"]

    def test_after_submission_waits_for_a_late_writers_own_submission(self, world):
        case_id = setup(world, AFTER_SUBMISSION_AI, evaluators=("maya", "omar"))
        write(world, case_id, "maya")
        submit(world, case_id, "maya")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "Panel meets today"})
        assert world.as_("omar").get(f"/cases/{case_id}/candidate").json()["assessment"] is None
        write(world, case_id, "omar")
        submit(world, case_id, "omar")
        assert world.as_("omar").get(f"/cases/{case_id}/candidate").json()["assessment"] is not None

    def test_never_holds_while_the_case_is_open(self, world):
        case_id = setup(world, NEVER_AI)
        for who in ("maya", "omar"):
            write(world, case_id, who)
            submit(world, case_id, who)
        decide(world, case_id, "lina", "advance", "r")
        assert world.as_("maya").get(f"/cases/{case_id}/candidate").json()["assessment"] is None

    def test_the_packet_is_for_the_cases_people_only(self, world):
        case_id = setup(world)
        for who in ("staff2", "admin"):
            assert world.as_(who).get(f"/cases/{case_id}/candidate").status_code == 404, who
        assert world.as_("staff").get(f"/cases/{case_id}/candidate").status_code == 200


# From gpt-6.1-sol round 1


class TestAfterADecision:
    def test_a_coordinator_never_replaces_an_evaluator(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "sami"))
        world.assign(case_id, "staff2", "coordinator", stage=None)
        declare(world, case_id, "staff2")
        omar = assignment_of(world, case_id, "omar")
        world.as_("staff").delete(f"/assignments/{omar}", params={"reason": "No-show"})
        refused = replace_(world, case_id, omar, "staff2")
        assert refused.status_code == 409 and "coordinates" in refused.json()["detail"]

    def test_who_did_not_submit_before_the_decision_cannot_add_one_after_a_reopening(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "sami"))
        write(world, case_id, "maya", notes=SECRET)
        submit(world, case_id, "maya")
        write(world, case_id, "omar")
        submit(world, case_id, "omar")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={})
        decide(world, case_id, "lina", "advance", f"Maya wrote {SECRET}")
        assert SECRET in stage(world, case_id, "sami").text  # decided: open to read
        world.as_("staff").post(f"/cases/{case_id}/stages/0/reopen", json={"reason": "New letter"})
        work = stage(world, case_id, "sami").json()
        assert work["allowed"]["evaluate"] is False and work["blind_until_submitted"] is False
        refused = world.as_("sami").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 3}, "recommendation": "no"}
        )
        assert refused.status_code == 403

    def test_a_replacement_after_a_reopening_reads_only_the_outcome_until_they_submit(self, world):
        case_id = setup(world, QUORUM, evaluators=("maya", "omar", "sami"))
        for who in ("maya", "omar"):
            write(world, case_id, who, notes=SECRET)
            submit(world, case_id, who)
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={})
        decide(world, case_id, "lina", "advance", f"Both wrote {SECRET}")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/reopen", json={"reason": "Sami recused"})
        world.as_("sami").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        assert replace_(world, case_id, assignment_of(world, case_id, "sami"), "staff2").status_code == 201
        declare(world, case_id, "staff2")
        work = stage(world, case_id, "staff2").json()
        assert work["blind_until_submitted"] is True and SECRET not in json.dumps(work)
        assert work["decisions"][0]["outcome"] == "advance" and work["decisions"][0]["rationale"] is None
        write(world, case_id, "staff2")
        assert SECRET in json.dumps(submit(world, case_id, "staff2"))

    def test_someone_from_a_later_stage_never_replaces_an_evaluator(self, world):
        case_id = world.case(world.template(TWO.replace("{earlier}", "full")))
        for who in ("maya", "omar"):
            world.assign(case_id, who, "evaluator", stage=0)
        world.assign(case_id, "lina", "chair", stage=0)
        world.assign(case_id, "sami", "evaluator", stage=1)
        declare(world, case_id, "maya", "omar", "lina", "sami")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={})
        world.as_("maya").put(
            f"/cases/{case_id}/stages/0/evaluation", json={"answers": {"merit": 5}, "recommendation": "yes"}
        )
        submit(world, case_id, "maya")
        world.as_("staff").post(f"/cases/{case_id}/stages/0/close", json={"reason": "Omar away"})
        decide(world, case_id, "lina", "advance", "r")
        assert len(stage(world, case_id, "sami").json()["evaluations"]) == 1  # read it, as `full` allows
        world.as_("staff").post(f"/cases/{case_id}/stages/0/reopen", json={"reason": "Omar recused"})
        world.as_("omar").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        refused = replace_(world, case_id, assignment_of(world, case_id, "omar"), "sami")
        assert refused.status_code == 409 and "later one" in refused.json()["detail"]
