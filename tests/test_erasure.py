"""Step 5a: legal holds and erasure on request (docs/erasure.md).

What matters most: after an erasure, the person is nowhere -- not in any table, any JSON value, the
full-text index or any file the store manages -- except where the contract says (a minimised case's
structured answers and dates); somebody else sharing a document is untouched; nothing is deleted
under a legal hold; and an erasure survives a crash or a restored database.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from cvscan.accounts import CLI
from cvscan.models import SuppliedDocument
from cvscan.scoring import Scorer
from cvscan.store import Store
from cvscan.store.disposition import CASE_COLUMNS, CASE_ROWS, CORPUS_ROWS, NOT_CANDIDATE_DATA
from cvscan.store.erasure import ErasureRefused, PlanChanged
from cvscan.store.hold_check import OnHold
from cvscan.store.holds import HoldRefused
from cvscan.store.suppression import Suppressed

from .conftest import TODAY, make_cv
from .test_stages import PANEL, decide, declare, submit, write
from .test_workflow import World, _isolate  # noqa: F401  (fixture)

NAME = "Zelda Quixote-Marwick"
EMAIL = "zelda.canary@example.net"
PHONE = "+44 7700 900123"
SENTENCE = "the-canary-sentence-pomegranate"
CANARIES = (NAME, EMAIL, PHONE, SENTENCE, "0000-0002-1825-0097")


def _pdf(tmp_path: Path, name: str, body: bytes) -> tuple[Path, str]:
    path = tmp_path / name
    path.write_bytes(b"%PDF-1.4\n" + body)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def store(tmp_path, monkeypatch) -> Store:
    monkeypatch.setenv("CVSCAN_ERASURE_JOURNAL", str(tmp_path / "journal"))
    store = Store(tmp_path / "erase.db")
    cv_path, zelda = _pdf(tmp_path, "zelda.pdf", SENTENCE.encode())
    _, other = _pdf(tmp_path, "other.pdf", b"someone else")
    build = Scorer(today=TODAY).build
    store.upsert(
        build(
            candidate_id=zelda,
            source_path=str(cv_path),
            cv=make_cv(full_name=NAME, email=EMAIL, phone=PHONE),
            raw_text=f"{NAME} {SENTENCE}",
        )
    )
    store.upsert(
        build(candidate_id=other, source_path="/cvs/other.pdf", cv=make_cv(full_name="Amina Rahman"), raw_text="cv")
    )
    store.keep_original(zelda, cv_path)
    store.zelda, store.other = zelda, other  # type: ignore[attr-defined]
    return store


@pytest.fixture
def world(store) -> World:
    return World(store)


def _full_case(world: World) -> str:
    """A decided, closed case about Zelda with text everywhere a person can write it."""
    store = world.store
    zelda = store.zelda  # type: ignore[attr-defined]
    template = world.template(PANEL)
    version = world.version(template)
    opened = world.as_("staff").post(
        "/cases", json={"candidate_id": zelda, "template_version_id": version, "no_conflict": True}
    )
    assert opened.status_code == 201, opened.text
    case_id = opened.json()["id"]
    for name in ("maya", "omar"):
        assert world.assign(case_id, name, "evaluator").status_code == 201
    assert world.assign(case_id, "lina", "chair").status_code == 201
    declare(world, case_id, "maya", "omar", "lina")
    assert world.as_("staff").post(f"/cases/{case_id}/stages/0/open", json={"deadline": None}).status_code == 200
    write(world, case_id, "maya", merit=4, notes=f"{NAME} wrote {SENTENCE}")
    submit(world, case_id, "maya")
    write(world, case_id, "omar", merit=2, notes=f"call {PHONE}")
    submit(world, case_id, "omar")
    comment = world.as_("lina").post(f"/cases/{case_id}/stages/0/comments", json={"body": f"About {NAME}"})
    assert comment.status_code in (200, 201), comment.text
    assert decide(world, case_id, "lina", "advance", f"{NAME} is strong; {SENTENCE}").status_code == 200
    closed = world.as_("staff").post(f"/cases/{case_id}/close", json={"outcome": "hired", "reason": f"{EMAIL}"})
    assert closed.status_code == 200, closed.text
    return case_id


def _corpus_extras(store: Store, tmp_path: Path) -> str:
    """Everything else the CV database holds about Zelda, and a document she shares with Amina."""
    zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
    shared_path, shared = _pdf(tmp_path, "reference.pdf", b"a reference letter for two people")
    kept = store.keep_document(shared, shared_path)
    assert kept is not None
    for owner in (zelda, other):
        document = SuppliedDocument(
            digest=shared,
            filename="reference.pdf",
            source_path=str(kept),
            bytes=kept.stat().st_size,
            found_at="2026-01-01T00:00:00+00:00",
        )
        store.remember_document(owner, document)
    store.add_tags(zelda, [f"{NAME} shortlist"])
    with store.connect() as conn:
        now = "2026-01-01T00:00:00+00:00"
        conn.execute("INSERT INTO research VALUES (?, 1, ?, ?)", (zelda, json.dumps({"x": SENTENCE}), now))
        conn.execute("INSERT INTO interviews VALUES (?, 1, ?, ?)", (zelda, json.dumps({"x": NAME}), now))
        conn.execute(
            "INSERT INTO focus (candidate_id, field, because, decided_at) VALUES (?, 'ai', ?, ?)",
            (zelda, SENTENCE, now),
        )
        conn.execute(
            "INSERT INTO scholar (candidate_id, orcid, name, h_index, works, citations, source, looked_up_at) "
            "VALUES (?, ?, ?, 3, 4, 5, 'orcid', ?)",
            (zelda, "0000-0002-1825-0097", NAME, now),
        )
        conn.execute(
            "INSERT INTO embeddings VALUES (?, 'm', ?, 1, ?, ?)", (zelda, hashlib.sha256(b"t").hexdigest(), b"\0", now)
        )
        conn.execute("INSERT INTO skipped VALUES (?, 'not a CV', ?, ?)", (zelda, f"/inbox/{NAME}.pdf", now))
    store.record_exposures(store.user_by_email("staff@example.org")[0].id, [zelda], _kind(), _source())
    chat = store.start_chat([zelda], f"About {NAME}", owner_id=None)
    store.add_chat_message(chat.id, "user", f"Tell me about {NAME}")
    store.chat_workspace(chat.id).mkdir(parents=True)
    (store.chat_workspace(chat.id) / "record.json").write_text(SENTENCE)
    return shared


def _kind():
    from cvscan.workflow.independence import ExposureKind

    return ExposureKind.ASSESSMENT


def _source():
    from cvscan.workflow.independence import ExposureSource

    return ExposureSource.SHEET


def _everything(store: Store) -> str:
    """Every value of every row of every table, as text: what a canary must not be found in."""
    dump = []
    with sqlite3.connect(store.path) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            for row in conn.execute(f'SELECT * FROM "{table}"'):
                dump.append(" ".join(str(value) for value in row))
    return "\n".join(dump)


def _erase(store: Store, candidate_ids=(), case_ids=(), **kw):
    plan = store.erasure_plan(candidate_ids, case_ids)
    return store.erase(candidate_ids=candidate_ids, case_ids=case_ids, fingerprint=plan.fingerprint, actor=CLI, **kw)


class TestContract:
    def test_every_table_and_column_is_classified(self, store):
        with store.connect() as conn:
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL")
                if not row["name"].startswith(("candidates_fts_", "sqlite_"))
            }
            groups = [set(CORPUS_ROWS), set(CASE_ROWS), set(CASE_COLUMNS), set(NOT_CANDIDATE_DATA)]
            classified = set().union(*groups)
            assert tables == classified, f"unclassified: {tables - classified}; stale: {classified - tables}"
            assert sum(len(group) for group in groups) == len(classified), "a table is in two groups"
            for table, columns in CASE_COLUMNS.items():
                actual = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                assert actual == set(columns), f"{table}: unclassified {actual - set(columns)}"


class TestCanaries:
    def test_the_person_is_nowhere_after_erasure_and_the_other_person_is_untouched(self, world, tmp_path):
        store = world.store
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        case_id = _full_case(world)
        shared = _corpus_extras(store, tmp_path)
        before = _everything(store)
        assert all(canary in before for canary in CANARIES)
        amina = store.get(other)

        done = _erase(store, [zelda], request_ref="REQ-1")
        assert done.candidates == 1 and done.cases == 1 and done.conversations == 1

        after = _everything(store)
        for canary in CANARIES:
            assert canary not in after, canary
        assert zelda not in after  # the PDF digest: not even as a reference
        # The full-text index answers nothing for her.
        with store.connect() as conn:
            assert (
                conn.execute("SELECT COUNT(*) FROM candidates_fts WHERE candidates_fts MATCH 'Quixote'").fetchone()[0]
                == 0
            )
        # Managed files: her CV copy and her conversation's files are gone; the shared reference stays.
        assert not store.original_path(zelda).exists()
        assert store.kept_document_path(shared).exists()
        assert not any(store.chat_root.rglob("record.json")) if store.chat_root.exists() else True
        # Amina is exactly as she was.
        assert store.get(other) == amina
        assert [one.digest for one in store.documents_for(other)] == [shared]
        # The case remains, minimised.
        record = store.case_record(case_id)
        assert record is not None and record.case.minimised and record.case.minimised_how == "request"
        assert record.case.candidate_id == "" and record.case.candidate_name == ""

    def test_a_minimised_case_keeps_its_structured_answers_and_says_what_went(self, world, tmp_path):
        store = world.store
        case_id = _full_case(world)
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        detail = world.as_("staff").get(f"/cases/{case_id}").json()
        assert detail["minimised"] == "request" and detail["candidate_id"] is None
        assert detail["outcomes"] == []
        view = world.as_("lina").get(f"/cases/{case_id}/stages/0").json()
        answers = sorted(one["current"]["answers"].get("merit") for one in view["evaluations"])
        assert answers == [2, 4]
        assert all("notes" not in one["current"]["answers"] for one in view["evaluations"])
        assert view["decisions"][0]["rationale"] == "Removed on request."
        assert view["comments"] == []
        # Nothing changes a minimised case.
        refused = world.as_("maya").put(f"/cases/{case_id}/declaration", json={"conflict": True})
        assert refused.status_code in (403, 409), refused.text


class TestHolds:
    def test_a_hold_refuses_every_delete_until_released(self, world, tmp_path):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        shared = _corpus_extras(store, tmp_path)
        hold = store.place_hold("candidate", zelda, reason="Complaint 17", actor=CLI)
        assert world.as_("staff").delete(f"/candidates/{zelda}").status_code == 409
        with pytest.raises(OnHold):
            store.forget_document(zelda, shared)
        with pytest.raises(OnHold):
            store.forget_research(zelda, 1)
        with pytest.raises(ErasureRefused):
            _erase(store, [zelda])
        store.release_hold(hold.id, reason="Settled", actor=CLI)
        assert world.as_("staff").delete(f"/candidates/{zelda}").status_code in (200, 204)

    def test_a_hold_preserves_the_record_as_it_was(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        hold = store.place_hold("candidate", zelda, reason="Complaint", actor=CLI)
        with store.connect() as conn:
            preserved = conn.execute("SELECT record FROM hold_evidence WHERE hold_id = ?", (hold.id,)).fetchone()
        assert NAME in preserved["record"]
        # The CV is kept as a document copy under its own digest, beyond the reach of a re-ingest.
        assert store.kept_document_path(zelda).is_file()
        store.release_hold(hold.id, reason="Done", actor=CLI)
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM hold_evidence").fetchone()[0] == 0

    def test_a_case_hold_covers_the_case_and_its_candidate(self, world):
        store = world.store
        case_id = _full_case(world)
        store.place_hold("case", case_id, reason="Appeal", actor=CLI)
        with pytest.raises(OnHold):
            store.delete(store.zelda)  # type: ignore[attr-defined]
        assert store.erasure_plan([], [case_id]).holds

    def test_holds_need_a_reason_and_a_subject(self, store):
        with pytest.raises(HoldRefused):
            store.place_hold("candidate", store.zelda, reason="  ", actor=CLI)  # type: ignore[attr-defined]
        with pytest.raises(HoldRefused):
            store.place_hold("candidate", "nobody", reason="x", actor=CLI)

    def test_only_admins_see_or_place_holds(self, world):
        assert world.as_("staff").get("/holds").status_code == 403
        made = world.as_("admin").post(
            "/holds", json={"kind": "candidate", "subject_id": world.store.zelda, "reason": "Complaint"}
        )
        assert made.status_code == 201, made.text
        assert world.as_("admin").get("/holds?active=true").json()[0]["subject"] == NAME


class TestErasureRules:
    def test_a_changed_plan_is_refused_with_the_new_one(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        plan = store.erasure_plan([zelda])
        store.add_tags(zelda, ["late"])
        with pytest.raises(PlanChanged) as raised:
            store.erase(candidate_ids=[zelda], fingerprint=plan.fingerprint, actor=CLI)
        assert raised.value.plan.fingerprint != plan.fingerprint
        assert store.get(zelda) is not None

    def test_same_email_is_a_suggestion_never_included(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.upsert(
            Scorer(today=TODAY).build(
                candidate_id="older",
                source_path="/cvs/older.pdf",
                cv=make_cv(full_name=NAME, email=EMAIL),
                raw_text="cv",
            )
        )
        plan = store.erasure_plan([zelda])
        suggested = [one for one in plan.records if not one.chosen]
        assert [one.id for one in suggested] == ["older"] and "Same email" in suggested[0].reason
        _erase(store, [zelda])
        assert store.get("older") is not None

    def test_open_cases_are_ended_with_no_hiring_outcome(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        version = world.version(world.template(PANEL))
        case_id = (
            world.as_("staff")
            .post("/cases", json={"candidate_id": zelda, "template_version_id": version, "no_conflict": True})
            .json()["id"]
        )
        with pytest.raises(ErasureRefused, match="ended first"):
            _erase(store, [zelda])
        _erase(store, [zelda], end_cases=[case_id])
        record = store.case_record(case_id)
        assert record.case.state == "closed" and record.case.outcome is None and record.case.minimised
        assert "case.ended" in [one["kind"] for one in store.case_events(case_id)]

    def test_an_admin_hidden_from_a_record_is_stopped_not_shown_less(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        version = world.version(world.template(PANEL))
        case_id = (
            world.as_("staff")
            .post("/cases", json={"candidate_id": zelda, "template_version_id": version, "no_conflict": True})
            .json()["id"]
        )
        conflict = world.as_("staff").post(
            f"/cases/{case_id}/conflicts", json={"user_id": world.ids["admin"], "note": "related"}
        )
        assert conflict.status_code == 201, conflict.text
        answer = world.as_("admin").post("/erasures/plan", json={"candidate_ids": [zelda]})
        assert answer.status_code == 403 and "hidden from your account" in answer.json()["detail"]
        # Nor may they see, place or release a hold on what is hidden from them.
        store.place_hold("candidate", zelda, reason="Complaint", actor=CLI)
        assert world.as_("admin").get("/holds").json() == []
        refused = world.as_("admin").post("/holds", json={"kind": "candidate", "subject_id": zelda, "reason": "x"})
        assert refused.status_code == 403
        hold_id = store.holds(active=True)[0].id
        release = world.as_("admin").post(f"/holds/{hold_id}/release", json={"reason": "x"})
        assert release.status_code == 403
        assert store.hold(hold_id).active  # type: ignore[union-attr]

    def test_incidental_mentions_are_reported_and_deleted_only_when_ticked(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        elsewhere = store.start_chat([], "Shortlist", owner_id=None)
        store.add_chat_message(elsewhere.id, "assistant", f"Consider {NAME.upper()} ({EMAIL})")
        plan = store.erasure_plan([zelda])
        hit = next(one for one in plan.incidental if one.kind == "conversation")
        assert hit.id == elsewhere.id and hit.count == 2
        _erase(store, [zelda])
        assert store.chat_session(elsewhere.id) is not None  # reported, not changed
        # A name shared with someone else is not looked for: it would report their records as hers.
        assert store.erasure_plan([store.other]).incidental == []  # type: ignore[attr-defined]

    def test_the_api_runs_plan_then_erase(self, world):
        zelda = world.store.zelda  # type: ignore[attr-defined]
        plan = world.as_("admin").post("/erasures/plan", json={"candidate_ids": [zelda]})
        assert plan.status_code == 200, plan.text
        stale = world.as_("admin").post("/erasures", json={"candidate_ids": [zelda], "fingerprint": "nope"})
        assert stale.status_code == 412 and stale.json()["fingerprint"] == plan.json()["fingerprint"]
        done = world.as_("admin").post(
            "/erasures", json={"candidate_ids": [zelda], "fingerprint": plan.json()["fingerprint"], "request_ref": "R9"}
        )
        assert done.status_code == 201, done.text
        listed = world.as_("admin").get("/erasures").json()
        assert listed[0]["request_ref"] == "R9" and listed[0]["candidate_count"] == 1
        assert world.as_("staff").post("/erasures/plan", json={"candidate_ids": [zelda]}).status_code == 403


class TestDurability:
    def test_a_crash_before_the_commit_is_finished_by_reapply(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        plan = store.erasure_plan([zelda])

        class PowerCut(BaseException):
            """The process dies: no handler runs, nothing more is written."""

        def crash(*_a, **_k):
            raise PowerCut

        store._apply = crash  # type: ignore[method-assign]
        with pytest.raises(PowerCut):
            store.erase(candidate_ids=[zelda], fingerprint=plan.fingerprint, actor=CLI)
        del store._apply
        assert store.get(zelda) is not None  # rolled back
        assert [one.done for one in store.journal.intents()] == [False]
        store.reapply_erasures(actor=CLI)
        assert store.get(zelda) is None
        assert [one.done for one in store.journal.intents()] == [True]

    def test_a_failed_erasure_is_rolled_back_and_never_finished_behind_the_admins_back(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        plan = store.erasure_plan([zelda])

        def broken(*_a, **_k):
            raise RuntimeError("disk I/O error")

        store._apply = broken  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            store.erase(candidate_ids=[zelda], fingerprint=plan.fingerprint, actor=CLI)
        del store._apply
        assert store.journal.intents() == []
        assert store.reapply_erasures(actor=CLI) == []
        assert store.get(zelda) is not None

    def test_a_restored_database_is_erased_again_and_rescans_do_not_bring_her_back(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        candidate = store.get(zelda)
        backup = tmp_path / "backup.db"
        with closing(sqlite3.connect(store.path)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
        _erase(store, [zelda])
        # A folder scan meets her PDF again: refused; an upload by staff is a new application.
        with pytest.raises(Suppressed):
            store.upsert(candidate, refuse_erased=True)
        # The database is restored from last night, under a fresh path; the journal, kept apart, is not.
        restored_path = tmp_path / "restored.db"
        shutil.copyfile(backup, restored_path)
        restored = Store(restored_path)
        assert restored.get(zelda) is not None
        assert len(restored.reapply_erasures(actor=CLI)) == 1
        assert restored.get(zelda) is None
        assert restored.is_suppressed(zelda)
        with pytest.raises(Suppressed):
            restored.upsert(candidate, refuse_erased=True)
        restored.upsert(candidate)  # deliberate: not refused
        # Restarted: the next replay knows the erasure is applied and leaves the new application be.
        restarted = Store(restored_path)
        assert restarted.reapply_erasures(actor=CLI) == []
        assert restarted.get(zelda) is not None

    def test_the_journal_names_no_one(self, store):
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        text = store.journal.log.read_text()
        assert store.zelda not in text and NAME not in text  # type: ignore[attr-defined]
        assert oct(store.journal.directory.stat().st_mode & 0o777) == oct(0o700)

    def test_slow_work_started_before_a_removal_writes_nothing(self, store):
        from cvscan.research.models import Dossier

        other = store.other  # type: ignore[attr-defined]
        started = store.removal_generation()
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        dossier = Dossier(candidate_id=other, researched_as="Amina Rahman")
        assert store.remember_research(other, dossier, started=started) is None
        assert store.remember_research(other, dossier, started=store.removal_generation()) is not None


class TestCollector:
    def test_unreferenced_old_files_go_and_referenced_or_young_ones_stay(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.kept_documents.mkdir(parents=True, exist_ok=True)
        stray = store.kept_documents / f"{'a' * 64}.pdf"
        young = store.kept_documents / f"{'b' * 64}.pdf"
        stray.write_bytes(b"x")
        young.write_bytes(b"y")
        old = time.time() - 7200
        os.utime(stray, (old, old))
        os.utime(store.original_path(zelda), (old, old))
        done = store.collect_files()
        assert done.removed == 1 and not stray.exists() and young.exists()
        assert store.original_path(zelda).exists()  # her row is there


class TestCommandLine:
    def test_hold_then_erase_then_list(self, store):
        from typer.testing import CliRunner

        from cvscan.cli import app

        runner = CliRunner()
        db = ["--db", str(store.path)]
        zelda = store.zelda  # type: ignore[attr-defined]
        placed = runner.invoke(app, ["hold", "place", "candidate", zelda, "Complaint 4", *db])
        assert placed.exit_code == 0, placed.output
        hold_id = placed.output.split()[1].rstrip(":")
        refused = runner.invoke(app, ["erase", zelda, "--yes", *db])
        assert refused.exit_code == 1 and "legal hold" in refused.output
        assert runner.invoke(app, ["hold", "release", hold_id, "Settled", *db]).exit_code == 0
        done = runner.invoke(app, ["erase", zelda, "--ref", "REQ-7", "--yes", *db])
        assert done.exit_code == 0, done.output
        assert "Erased 1 record(s)" in done.output
        listed = runner.invoke(app, ["erasures", "list", *db])
        assert "REQ-7" in listed.output
        assert runner.invoke(app, ["erasures", "reapply", *db]).exit_code == 0
        assert Store(store.path).get(zelda) is None


class TestPhysicalRemoval:
    def test_deleted_rows_are_overwritten(self, store):
        with store.connect() as conn:
            assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1

    def test_a_file_that_would_not_go_stays_pending_until_it_does(self, store, monkeypatch):
        zelda = store.zelda  # type: ignore[attr-defined]
        kept = store.original_path(zelda)
        real_unlink = Path.unlink

        def stuck(self, missing_ok=False):
            if self == kept:
                raise PermissionError(13, "in use")
            return real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(Path, "unlink", stuck)
        done = _erase(store, [zelda])
        assert done.files_pending == 1 and kept.exists()
        assert store.erasures()[0].files_pending == 1
        # Still stuck: the collector fails too, and the mark stays.
        old = time.time() - 7200
        os.utime(kept, (old, old))
        assert store.settle_pending().failed == 1
        assert store.erasures()[0].files_pending == 1
        monkeypatch.setattr(Path, "unlink", real_unlink)
        store.settle_pending()
        assert not kept.exists()
        assert store.erasures()[0].files_pending == 0

    def test_a_young_unreferenced_file_keeps_the_mark_until_the_collector_can_take_it(self, store):
        done = _erase(store, [store.zelda])  # type: ignore[attr-defined]
        with store.connect() as conn:
            conn.execute("UPDATE erasures SET files_pending = 1 WHERE id = ?", (done.id,))
        store.kept_documents.mkdir(parents=True, exist_ok=True)
        young = store.kept_documents / f"{'c' * 64}.pdf"
        young.write_bytes(b"y")
        assert store.settle_pending().deferred == 1
        assert store.erasures()[0].files_pending == 1
        old = time.time() - 7200
        os.utime(young, (old, old))
        store.settle_pending()
        assert not young.exists() and store.erasures()[0].files_pending == 0


class TestReviewRound1:
    """What the first review round found, each held to a test."""

    def test_a_torn_last_line_is_cut_before_the_next_append(self, store):
        journal = store.journal
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        with journal.log.open("a") as handle:
            handle.write('{"id": "half')  # a crash mid-write
        assert len(journal.intents()) == 1
        _erase(store, [store.other])  # type: ignore[attr-defined]
        assert len(journal.intents()) == 2
        assert all(one.done for one in journal.intents())

    def test_a_corrupt_line_in_the_middle_is_refused_not_skipped(self, store):
        from cvscan.store.journal import JournalCorrupt

        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        lines = store.journal.log.read_text().splitlines()
        store.journal.log.write_text("\n".join([lines[0][:-5], *lines[1:]]) + "\n")
        with pytest.raises(JournalCorrupt):
            store.journal.intents()

    def test_a_journal_without_its_key_fails_closed(self, store):
        from cvscan.store.journal import JournalKeyMissing

        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        (store.journal.directory / "key").unlink()
        with pytest.raises(JournalKeyMissing):
            store.is_suppressed(store.other)  # type: ignore[attr-defined]

    def test_an_intent_that_could_not_be_written_is_withdrawn(self, store, monkeypatch):
        from cvscan.store.journal import ErasureJournal

        real = ErasureJournal.write_intent

        def half(self, intent):
            real(self, intent)
            raise OSError(5, "fsync failed")

        monkeypatch.setattr(ErasureJournal, "write_intent", half)
        with pytest.raises(OSError):
            _erase(store, [store.zelda])  # type: ignore[attr-defined]
        assert store.journal.intents() == []
        assert store.get(store.zelda) is not None  # type: ignore[attr-defined]

    def test_a_hold_placed_after_a_restore_defers_the_replay_until_it_is_released(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        backup = tmp_path / "backup.db"
        with closing(sqlite3.connect(store.path)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
        _erase(store, [zelda])
        restored_path = tmp_path / "restored.db"
        shutil.copyfile(backup, restored_path)
        restored = Store(restored_path)
        hold = restored.place_hold("candidate", zelda, reason="Complaint 9", actor=CLI)
        [first] = restored.reapply_erasures(actor=CLI)
        assert first.deferred and restored.get(zelda) is not None
        assert restored.erasures()[0].deferred
        restored.release_hold(hold.id, reason="Closed", actor=CLI)
        [second] = restored.reapply_erasures(actor=CLI)
        assert not second.deferred and restored.get(zelda) is None
        assert not restored.erasures()[0].deferred
        assert all(one.done for one in restored.journal.intents())
        assert restored.reapply_erasures(actor=CLI) == []

    def test_a_replay_minimises_her_case_and_deletes_her_conversations(self, world, tmp_path):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        case_id = _full_case(world)
        chat = store.start_chat([zelda], "About her", owner_id=None)
        backup = tmp_path / "backup.db"
        with closing(sqlite3.connect(store.path)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
        _erase(store, [zelda])
        restored_path = tmp_path / "restored.db"
        shutil.copyfile(backup, restored_path)
        restored = Store(restored_path)
        restored.reapply_erasures(actor=CLI)
        record = restored.case_record(case_id)
        assert record is not None and record.case.minimised
        assert restored.chat_session(chat.id) is None
        dump = _everything(restored)
        assert NAME not in dump and SENTENCE not in dump

    def test_a_conversation_listing_someone_on_hold_is_never_deleted(self, store):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        elsewhere = store.start_chat([other], "Shortlist", owner_id=None)
        store.add_chat_message(elsewhere.id, "assistant", f"Compare with {NAME}")
        store.place_hold("candidate", other, reason="Appeal", actor=CLI)
        plan = store.erasure_plan([zelda])
        hit = next(one for one in plan.incidental if one.id == elsewhere.id)
        assert hit.held
        with pytest.raises(ErasureRefused, match="legal hold"):
            _erase(store, [zelda], conversations=[elsewhere.id])
        assert store.chat_session(elsewhere.id) is not None
        # A conversation listing them both is the held person's too: the erasure is refused.
        store.start_chat([zelda, other], "Both", owner_id=None)
        assert store.erasure_plan([zelda]).holds

    def test_minimised_events_and_bases_keep_only_scalars_of_their_kind(self, world, tmp_path):
        store = world.store
        case_id = _full_case(world)
        with store.connect() as conn:
            conn.execute(
                "UPDATE case_events SET detail = ? WHERE case_id = ? AND kind = 'case.opened'",
                (json.dumps({"template_version": "v1", "was": NAME, "now": {"name": NAME}}), case_id),
            )
            conn.execute(
                "UPDATE stage_decisions SET basis = ? WHERE case_id = ?",
                (json.dumps({"round": 1, "evaluations": ["Zelda", store.zelda]}), case_id),  # type: ignore[attr-defined]
            )
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        with store.connect() as conn:
            opened = conn.execute(
                "SELECT detail FROM case_events WHERE case_id = ? AND kind = 'case.opened'", (case_id,)
            ).fetchone()
            basis = conn.execute("SELECT basis FROM stage_decisions WHERE case_id = ?", (case_id,)).fetchone()
        assert json.loads(opened["detail"]) == {"template_version": "v1"}
        assert json.loads(basis["basis"])["evaluations"] == []

    def test_a_swapped_tag_is_a_different_plan(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.add_tags(zelda, ["first"])
        plan = store.erasure_plan([zelda])
        with store.connect() as conn:
            conn.execute(
                "UPDATE tags SET tag = 'second', tag_norm = 'second' WHERE candidate_id = ? AND tag = 'first'", (zelda,)
            )
        with pytest.raises(PlanChanged):
            store.erase(candidate_ids=[zelda], fingerprint=plan.fingerprint, actor=CLI)

    def test_only_a_removal_moves_the_generation(self, store):
        before = store.removal_generation()
        assert store.delete("not-a-candidate") is False
        assert store.reapply_erasures(actor=CLI) == []
        assert store.removal_generation() == before

    def test_a_document_arriving_after_her_erasure_leaves_no_copy(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        _erase(store, [zelda])
        path, digest = _pdf(tmp_path, "late.pdf", b"a late reference")
        document = SuppliedDocument(
            digest=digest, filename="late.pdf", source_path=str(store.kept_document_path(digest)), bytes=10
        )
        store.remember_document(zelda, document, original=path)
        assert not store.kept_document_path(digest).exists()

    def test_her_attached_documents_are_suppressed_too(self, world, tmp_path):
        store = world.store
        shared = _corpus_extras(store, tmp_path)
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        assert store.is_suppressed(shared)

    def test_the_api_will_not_start_on_an_unreadable_journal(self, store, monkeypatch):
        from fastapi.testclient import TestClient

        from cvscan.api.deps import get_settings
        from cvscan.api.main import RECOVERY_PAUSES, app  # noqa: F401
        from cvscan.store.journal import JournalCorrupt

        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        store.journal.log.write_text("not json\n" + store.journal.log.read_text())
        monkeypatch.setenv("CVSCAN_DB", str(store.path))
        monkeypatch.setattr("cvscan.api.main.RECOVERY_PAUSES", ())
        get_settings.cache_clear()
        try:
            with pytest.raises(JournalCorrupt), TestClient(app):
                pass
        finally:
            get_settings.cache_clear()


def _restored_after(store: Store, tmp_path: Path, erase) -> Store:
    """A copy of the database from before `erase` ran, opened beside the same journal."""
    backup = tmp_path / "backup.db"
    with closing(sqlite3.connect(store.path)) as src, closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)
    erase()
    restored_path = tmp_path / "restored.db"
    shutil.copyfile(backup, restored_path)
    return Store(restored_path)


class TestReviewRound2:
    """What the second review round found, each held to a test."""

    def test_a_replay_never_erases_someone_whose_cv_was_attached_to_her(self, store, tmp_path):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        kept = store.keep_document(other, tmp_path / "other.pdf")
        assert kept is not None
        store.remember_document(
            zelda, SuppliedDocument(digest=other, filename="cv.pdf", source_path=str(kept), bytes=kept.stat().st_size)
        )
        restored = _restored_after(store, tmp_path, lambda: _erase(store, [zelda]))
        assert not store.is_suppressed(other)  # her CV on record is not kept out of ingest
        restored.reapply_erasures(actor=CLI)
        assert restored.get(zelda) is None
        assert restored.get(other) is not None

    def test_a_lost_key_is_refused_even_when_every_erasure_is_recorded(self, store):
        from cvscan.store.journal import JournalKeyMissing

        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        (store.journal.directory / "key").unlink()
        with pytest.raises(JournalKeyMissing):
            store.reapply_erasures(actor=CLI)

    def test_a_deferred_replay_keeps_what_it_owes_and_moves_nothing_it_did_not_remove(self, store, tmp_path):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        both = store.start_chat([zelda, other], "Both", owner_id=None)
        restored = _restored_after(store, tmp_path, lambda: _erase(store, [zelda], conversations=[]))
        hold = restored.place_hold("candidate", other, reason="Appeal", actor=CLI)
        [first] = restored.reapply_erasures(actor=CLI)
        assert first.deferred and restored.chat_session(both.id) is not None
        generation = restored.removal_generation()
        [again] = restored.reapply_erasures(actor=CLI)  # nothing left it may remove
        assert again.deferred and restored.removal_generation() == generation
        with restored.connect() as conn:
            conn.execute("UPDATE erasures SET files_pending = 3")
        restored.release_hold(hold.id, reason="Closed", actor=CLI)
        [last] = restored.reapply_erasures(actor=CLI)
        assert not last.deferred and restored.chat_session(both.id) is None
        with restored.connect() as conn:
            assert conn.execute("SELECT files_pending FROM erasures").fetchone()[0] >= 3

    def test_a_record_changed_in_place_is_a_different_plan(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        plan = store.erasure_plan([zelda])
        with store.connect() as conn:
            conn.execute("UPDATE candidates SET headline = 'rescored' WHERE id = ?", (zelda,))
        with pytest.raises(PlanChanged):
            store.erase(candidate_ids=[zelda], fingerprint=plan.fingerprint, actor=CLI)

    def test_a_kept_cv_copy_is_only_ever_the_cv_it_is_named_for(self, store, tmp_path):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        assert store.keep_original(other, tmp_path / "zelda.pdf") is None  # the wrong file under her name
        assert not store.original_path(other).exists()
        store.original_path(zelda).write_bytes(b"someone else's CV")
        kept = store.keep_original(zelda, tmp_path / "zelda.pdf")
        assert kept is not None and hashlib.sha256(kept.read_bytes()).hexdigest() == zelda

    def test_a_cached_corpus_read_before_a_removal_is_not_handed_back(self, store, monkeypatch):
        from cvscan.pipeline import embed_corpus
        from cvscan.store.generation import StaleWork

        class Cached:
            model, endpoint = "m", ""

        real = store.vectors

        def meanwhile():
            store.delete(store.other)  # type: ignore[attr-defined]
            return real()

        monkeypatch.setattr(store, "vectors", meanwhile)
        with pytest.raises(StaleWork):
            embed_corpus(store, embed=Cached(), compute=False)  # type: ignore[arg-type]

    def test_a_directory_that_cannot_be_listed_is_a_failure_not_nothing(self, store, monkeypatch):
        real = Path.iterdir

        def refuse(self):
            if self == store.originals:
                raise PermissionError(13, "denied")
            return real(self)

        monkeypatch.setattr(Path, "iterdir", refuse)
        assert store.collect_files().failed == 1


class TestReviewRound3:
    def test_an_unreadable_kept_copy_is_left_and_a_failed_replacement_changes_nothing(
        self, store, tmp_path, monkeypatch
    ):
        zelda = store.zelda  # type: ignore[attr-defined]
        target = store.original_path(zelda)
        target.write_bytes(b"not her CV")
        import cvscan.store.documents as documents

        monkeypatch.setattr(documents, "_sha256_of", lambda path: None)
        assert store.keep_original(zelda, tmp_path / "zelda.pdf") is None
        assert target.read_bytes() == b"not her CV"  # unreadable is not wrong: left alone
        monkeypatch.undo()

        def refuse(self, other):
            raise PermissionError(13, "denied")

        monkeypatch.setattr(Path, "replace", refuse)
        assert store.keep_original(zelda, tmp_path / "zelda.pdf") is None  # no exception
        assert target.read_bytes() == b"not her CV"
        assert [one.name for one in store.originals.iterdir()] == [target.name]  # no partial left
