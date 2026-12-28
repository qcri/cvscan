"""Retention: periods after which personal data goes by itself (docs/retention.md).

Every period is checked from both sides -- due and taken, not yet due and kept -- and every
protection (a hold, an open case, a conversation that lists someone held) is checked to win.
"""

# ruff: noqa: F811  (the fixtures are imported, and named again as test arguments)
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta, timezone

import pytest

from cvscan.accounts import CLI
from cvscan.models import SuppliedDocument
from cvscan.store import Store, retention
from cvscan.store.documents import FilesCollected
from cvscan.store.retention import CATCH_UP_EVERY, CATCH_UP_RETRY, PolicyChanged, RetentionRefused
from cvscan.workflow.units import RecordHow

from .test_erasure import NAME, World, _erase, _full_case, store, world  # noqa: F401  (fixtures)
from .test_workflow import _isolate  # noqa: F401  (fixture)

LONG_AGO = (datetime.now(UTC) - timedelta(days=400)).isoformat()
EVERYTHING = {
    "records": 365,
    "case_content": 180,
    "case_history": 365,
    "research": 90,
    "chats": 90,
    "events": 365,
    "backups": 90,
}


def _age(store: Store, sql: str, *params: object) -> None:
    with store.connect() as conn:
        conn.execute(sql, params)


def _age_candidate(store: Store, candidate_id: str) -> None:
    _age(store, "UPDATE candidates SET ingested_at = ? WHERE id = ?", LONG_AGO, candidate_id)


def _run(store: Store):
    return store.run_retention(actor=CLI, trigger="cli")


def _days_ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def _count(store: Store, sql: str, *params: object) -> int:
    with store.connect() as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _open_case(world: World, candidate_id: str) -> str:
    opened = world.as_("staff").post(
        "/cases",
        json={
            "candidate_id": candidate_id,
            "template_version_id": world.version(world.template()),
            "no_conflict": True,
        },
    )
    assert opened.status_code == 201, opened.text
    return str(opened.json()["id"])


class TestPolicy:
    def test_nothing_goes_until_a_period_is_set(self, store):
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        assert not store.retention_policy().set_up
        assert store.retention_preview().groups == []
        run = _run(store)
        assert run.counts == {}
        assert store.get(store.zelda) is not None  # type: ignore[attr-defined]

    def test_case_content_cannot_outlast_case_history(self, store):
        with pytest.raises(RetentionRefused, match="Case content"):
            store.set_retention_policy({"case_content": 400, "case_history": 365}, actor=CLI)
        with pytest.raises(RetentionRefused, match="Case content"):
            store.set_retention_policy({"case_content": "keep", "case_history": 365}, actor=CLI)
        with pytest.raises(RetentionRefused):
            store.set_retention_policy({"records": 0}, actor=CLI)
        with pytest.raises(RetentionRefused):
            store.set_retention_policy({"records": True}, actor=CLI)
        with pytest.raises(RetentionRefused, match="No such"):
            store.set_retention_policy({"forever": 1}, actor=CLI)
        saved = store.set_retention_policy({"case_content": 30, "case_history": "keep"}, actor=CLI)
        assert saved.revision == 1 and saved.days("case_content") == 30 and saved.days("case_history") is None

    def test_a_save_from_an_old_revision_is_refused_and_a_merge_keeps_the_rest(self, store):
        store.set_retention_policy({"records": 365, "chats": 90}, actor=CLI)
        with pytest.raises(PolicyChanged):
            store.set_retention_policy({"records": 30}, actor=CLI, revision=0)
        saved = store.set_retention_policy({"research": 30}, actor=CLI, merge=True)
        assert (saved.days("records"), saved.days("chats"), saved.days("research")) == (365, 90, 30)

    def test_a_run_from_an_old_preview_is_refused(self, store):
        store.set_retention_policy({"records": 365}, actor=CLI)
        revision = store.retention_preview().policy.revision
        store.set_retention_policy({"records": 30}, actor=CLI)
        with pytest.raises(RetentionRefused, match="changed"):
            store.run_retention(actor=CLI, trigger="api", revision=revision)


class TestRecords:
    def test_an_install_wide_record_past_its_period_takes_the_corpus_and_is_kept_out(self, store):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, zelda)
        preview = store.retention_preview()
        assert [(one.kind, one.due) for one in preview.groups] == [("install_record", 1)]
        run = _run(store)
        assert run.counts["corpus"] == 1
        assert store.get(zelda) is None and store.get(other) is not None
        assert store.is_suppressed(zelda)
        with store.connect() as conn:
            until = conn.execute("SELECT until FROM suppressed").fetchone()["until"]
        assert until is not None  # for one records period, not for good

    def test_a_hold_or_an_open_case_keeps_the_record(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, zelda)
        hold = store.place_hold("candidate", zelda, reason="Complaint", actor=CLI)
        [group] = store.retention_preview().groups
        assert group.due == 0 and group.protected == {"on legal hold": 1}
        _run(store)
        assert store.get(zelda) is not None
        store.release_hold(hold.id, reason="Closed", actor=CLI)
        opened = world.as_("staff").post(
            "/cases",
            json={
                "candidate_id": zelda,
                "template_version_id": world.version(world.template()),
                "no_conflict": True,
            },
        )
        assert opened.status_code == 201, opened.text
        [group] = store.retention_preview().groups
        assert group.protected == {"an open case about the candidate": 1}

    def test_recent_activity_keeps_the_record(self, store, tmp_path):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, zelda)
        letter = tmp_path / "letter.txt"
        letter.write_bytes(b"a cover letter")
        store.remember_document(
            zelda, SuppliedDocument(digest="d1" * 32, filename="letter.txt", source_path=str(letter), bytes=14)
        )
        assert store.retention_preview().groups == []

    def test_deleting_a_case_never_makes_the_record_look_older(self, world):
        """The case that kept a record outside units active goes under case history; the record
        keeps the date of that closing all the same."""
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        case_id = _full_case(world)
        _age_candidate(store, zelda)
        month = _days_ago(31)
        _age(store, "UPDATE cases SET closed_at = ? WHERE id = ?", month, case_id)
        _age(store, "UPDATE record_activity SET at = ? WHERE candidate_id = ?", month, zelda)
        store.set_retention_policy({"records": 365, "case_content": 30, "case_history": 30}, actor=CLI)
        assert _run(store).counts == {"case_history": 1}
        assert _run(store).counts == {}
        assert store.get(zelda) is not None

    def test_an_open_case_keeps_the_record_and_research_through_a_run(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365, "research": 90}, actor=CLI)
        _age_candidate(store, zelda)
        _age(store, "INSERT INTO research VALUES (?, 1, '{}', ?)", zelda, LONG_AGO)
        _open_case(world, zelda)
        assert _run(store).counts == {}
        assert store.get(zelda) is not None
        assert _count(store, "SELECT COUNT(*) FROM research WHERE candidate_id = ?", zelda) == 1

    def test_the_last_record_waits_for_a_case_in_another_unit(self, world):
        """Expiring it would remove the CV while a case about the candidate is open elsewhere."""
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        physics = store.create_unit("Physics", actor=CLI).id
        chemistry = store.create_unit("Chemistry", actor=CLI).id
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        case_id = _open_case(world, zelda)
        _age(store, "UPDATE cases SET unit_id = ? WHERE id = ?", chemistry, case_id)
        _age(store, "UPDATE candidate_units SET active_at = ?", LONG_AGO)
        store.set_retention_policy({"records": 365}, actor=CLI)
        [group] = store.retention_preview().groups
        assert group.due == 0 and group.protected == {"an open case about the candidate": 1}
        assert _run(store).counts == {}
        assert _count(store, "SELECT COUNT(*) FROM candidate_units WHERE expired_at IS NULL") == 1

    def test_the_preview_counts_the_last_record_as_the_run_will_meet_it(self, world):
        """Two records due, and a conversation listing her and someone held: the first goes, the
        second is her last and stays -- in the preview as in the run."""
        store = world.store
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        for name in ("Physics", "Chemistry"):
            store.add_record(zelda, store.create_unit(name, actor=CLI).id, RecordHow.MANUAL, actor=CLI)
        store.start_chat([zelda, other], "Both", owner_id=None)
        store.place_hold("candidate", other, reason="Appeal", actor=CLI)
        _age(store, "UPDATE candidate_units SET active_at = ?", LONG_AGO)
        store.set_retention_policy({"records": 365}, actor=CLI)
        groups = store.retention_preview().groups
        assert sum(one.due for one in groups) == 1
        assert [one.protected for one in groups if one.protected] == [{retention.HELD_CONVERSATION: 1}]
        assert _run(store).counts == {"records": 1}
        assert store.get(zelda) is not None

    def test_the_preview_says_when_a_record_takes_the_cv(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        store.add_record(zelda, store.create_unit("Physics", actor=CLI).id, RecordHow.MANUAL, actor=CLI)
        _age(store, "UPDATE candidate_units SET active_at = ?", LONG_AGO)
        store.set_retention_policy({"records": 365}, actor=CLI)
        assert {one.kind: one.due for one in store.retention_preview().groups} == {"record": 1, "corpus": 1}
        assert _run(store).counts == {"records": 1, "corpus": 1}

    @pytest.mark.parametrize("change", ["hold", "activity"])
    def test_what_changes_between_plan_and_act_wins(self, store, monkeypatch, change):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, zelda)
        planned = retention._subjects

        def racing(conn, policy, now):
            found = list(planned(conn, policy, now))
            if change == "hold":
                store.place_hold("candidate", zelda, reason="Complaint", actor=CLI)
            else:
                _age(store, "INSERT INTO record_activity VALUES (?, ?)", zelda, datetime.now(UTC).isoformat())
            return iter(found)

        monkeypatch.setattr(retention, "_subjects", racing)
        assert _run(store).counts == {}
        assert store.get(zelda) is not None

    def test_what_goes_with_a_cv_is_not_counted_again_nor_said_to_stay(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365, "research": 90, "chats": 90}, actor=CLI)
        _age_candidate(store, zelda)
        _age(store, "INSERT INTO research VALUES (?, 1, '{}', 'garbled')", zelda)
        _age(store, "INSERT INTO research VALUES (?, 2, '{}', ?)", zelda, LONG_AGO)
        store.start_chat([zelda], "Hers", owner_id=None)
        _age(store, "UPDATE chat_sessions SET updated_at = ?", LONG_AGO)
        assert [(one.kind, one.due, one.protected) for one in store.retention_preview().groups] == [
            ("install_record", 1, {})
        ]
        assert _run(store).counts == {"corpus": 1}

    def test_when_the_cv_stays_after_all_its_own_old_research_and_chats_still_go(self, store, monkeypatch):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365, "research": 90, "chats": 90}, actor=CLI)
        _age_candidate(store, zelda)
        _age(store, "INSERT INTO research VALUES (?, 1, '{}', ?)", zelda, LONG_AGO)
        chat = store.start_chat([zelda], "Hers", owner_id=None)
        _age(store, "UPDATE chat_sessions SET updated_at = ?", LONG_AGO)
        planned = retention._subjects

        def racing(conn, policy, now):
            found = list(planned(conn, policy, now))
            _age(store, "INSERT INTO record_activity VALUES (?, ?)", zelda, datetime.now(UTC).isoformat())
            return iter(found)

        monkeypatch.setattr(retention, "_subjects", racing)
        assert _run(store).counts == {"research": 1, "chats": 1}
        assert store.get(zelda) is not None and store.chat_session(chat.id) is None

    def test_unreadable_dates_are_reported_never_acted_on(self, store):
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, zelda)
        _age(store, "INSERT INTO record_activity VALUES (?, 'not a date')", zelda)
        [group] = store.retention_preview().groups
        assert group.protected == {retention.UNREADABLE: 1}
        assert _run(store).counts == {}

    def test_a_unit_record_expires_alone_and_the_last_one_takes_the_corpus(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        physics = store.create_unit("Physics", actor=CLI).id
        chemistry = store.create_unit("Chemistry", actor=CLI).id
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        store.add_record(zelda, chemistry, RecordHow.MANUAL, actor=CLI)
        store.add_tags(zelda, ["physics shortlist"], unit=physics)
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age(store, "UPDATE candidate_units SET active_at = ? WHERE unit_id = ?", LONG_AGO, physics)
        run = _run(store)
        assert run.counts == {"records": 1}
        with store.connect() as conn:
            row = conn.execute(
                "SELECT expired_at, archived_at FROM candidate_units WHERE unit_id = ?", (physics,)
            ).fetchone()
            tags = conn.execute("SELECT COUNT(*) FROM tags WHERE unit_id = ?", (physics,)).fetchone()[0]
        assert row["expired_at"] and row["archived_at"] and tags == 0
        assert store.get(zelda) is not None  # Chemistry still has her
        # Brought back: a new arrival, with a fresh clock.
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        with store.connect() as conn:
            row = conn.execute(
                "SELECT expired_at, archived_at FROM candidate_units WHERE unit_id = ?", (physics,)
            ).fetchone()
        assert row["expired_at"] is None and row["archived_at"] is None
        _age(store, "UPDATE candidate_units SET active_at = ?", LONG_AGO)
        run = _run(store)
        assert run.counts == {"records": 2, "corpus": 1}
        assert store.get(zelda) is None

    def test_a_database_from_before_retention_is_dated_on_opening(self, store):
        """Built as the previous version left it: no activity columns, no activity table."""
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        with sqlite3.connect(store.path) as conn:
            conn.execute("ALTER TABLE candidate_units DROP COLUMN active_at")
            conn.execute("ALTER TABLE candidate_units DROP COLUMN expired_at")
            conn.execute("DROP TABLE record_activity")
            conn.execute(
                "INSERT INTO units (id, name, name_norm, created_at, created_by) VALUES ('u', 'U', 'u', ?, 'x')",
                (LONG_AGO,),
            )
            conn.execute(
                "INSERT INTO candidate_units (candidate_id, unit_id, how, added_at, archived_at) VALUES "
                "(?, 'u', 'manual', '2025-01-01T00:00:00+00:00', '2025-06-01T03:00:00+02:00')",
                (zelda,),
            )
            conn.execute(
                "INSERT INTO documents VALUES (?, '', 'd1', 'x.pdf', '/x', 1, '2025-03-01T00:00:00+00:00')", (other,)
            )
            # Her unit record's latest activity is a document added to it, after the archiving.
            conn.execute(
                "INSERT INTO documents VALUES (?, 'u', 'd2', 'y.pdf', '/y', 1, '2025-09-01T00:00:00+00:00')", (zelda,)
            )
        reopened = Store(store.path)
        with reopened.connect() as conn:
            assert conn.execute("SELECT active_at FROM candidate_units").fetchone()[0] == "2025-09-01T00:00:00+00:00"
            assert conn.execute("SELECT at FROM record_activity WHERE candidate_id = ?", (other,)).fetchone()[0] == (
                "2025-03-01T00:00:00+00:00"
            )

    def test_bringing_a_record_back_restarts_its_clock(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        physics = store.create_unit("Physics", actor=CLI).id
        chemistry = store.create_unit("Chemistry", actor=CLI).id
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        store.add_record(zelda, chemistry, RecordHow.MANUAL, actor=CLI)
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age(store, "UPDATE candidate_units SET active_at = ? WHERE unit_id = ?", LONG_AGO, physics)
        assert _run(store).counts == {"records": 1}
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        with store.connect() as conn:
            active = conn.execute("SELECT active_at FROM candidate_units WHERE unit_id = ?", (physics,)).fetchone()[0]
        assert datetime.fromisoformat(active) > datetime.now(UTC) - timedelta(minutes=5)
        assert _run(store).counts == {}


class TestCases:
    def test_content_then_history(self, world):
        store = world.store
        case_id = _full_case(world)
        store.set_retention_policy({"case_content": 180, "case_history": 365}, actor=CLI)
        _age(
            store,
            "UPDATE cases SET closed_at = ? WHERE id = ?",
            (datetime.now(UTC) - timedelta(days=200)).isoformat(),
            case_id,
        )
        assert _run(store).counts["case_content"] == 1
        record = store.case_record(case_id)
        assert record is not None and record.case.minimised and record.case.minimised_how == "retention"
        _age(store, "UPDATE cases SET closed_at = ? WHERE id = ?", LONG_AGO, case_id)
        assert _run(store).counts["case_history"] == 1
        with store.connect() as conn:
            for table in ("cases", "case_stages", "assignments", "evaluations", "stage_decisions", "case_events"):
                column = "id" if table == "cases" else "case_id"
                assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (case_id,)).fetchone()[0] == 0

    def test_a_held_case_stays(self, world):
        store = world.store
        case_id = _full_case(world)
        store.set_retention_policy({"case_content": 180, "case_history": 365}, actor=CLI)
        _age(store, "UPDATE cases SET closed_at = ? WHERE id = ?", LONG_AGO, case_id)
        store.place_hold("case", case_id, reason="Appeal", actor=CLI)
        assert _run(store).counts == {}
        record = store.case_record(case_id)
        assert record is not None and not record.case.minimised

    def test_closing_a_case_is_activity_on_the_record(self, world):
        store = world.store
        zelda = store.zelda  # type: ignore[attr-defined]
        store.turn_units_on(actor=CLI)
        physics = store.create_unit("Physics", actor=CLI).id
        store.add_record(zelda, physics, RecordHow.MANUAL, actor=CLI)
        _age(store, "UPDATE candidate_units SET active_at = ?", LONG_AGO)
        _full_case(world)  # a case in no unit, closed now
        with store.connect() as conn:
            active = conn.execute("SELECT active_at FROM candidate_units").fetchone()[0]
        assert active > LONG_AGO


class TestResearchChatsEvents:
    def test_old_research_and_conversations_go_unless_protected(self, store):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        store.set_retention_policy({"research": 90, "chats": 90}, actor=CLI)
        _age(store, "INSERT INTO research VALUES (?, 1, '{}', ?)", zelda, LONG_AGO)
        _age(store, "INSERT INTO research VALUES (?, 2, '{}', ?)", zelda, datetime.now(UTC).isoformat())
        old = store.start_chat([zelda], "Old", owner_id=None)
        held = store.start_chat([other], "Held", owner_id=None)
        _age(store, "UPDATE chat_sessions SET updated_at = ?", LONG_AGO)
        store.place_hold("candidate", other, reason="Appeal", actor=CLI)
        run = _run(store)
        assert run.counts == {"research": 1, "chats": 1}
        with store.connect() as conn:
            assert [row[0] for row in conn.execute("SELECT version FROM research")] == [2]
        assert store.chat_session(old.id) is None and store.chat_session(held.id) is not None

    def test_research_is_compared_as_times_and_counted_by_the_row(self, store):
        """Three rows of hers: old, made after the cut in another offset, and undated."""
        zelda = store.zelda  # type: ignore[attr-defined]
        store.set_retention_policy({"research": 90}, actor=CLI)
        cut = datetime.now(UTC) - timedelta(days=90)
        # An hour after the cut, written at -04:00: as text it sorts before the cut.
        later = (cut + timedelta(hours=1)).astimezone(timezone(timedelta(hours=-4))).isoformat()
        assert later < cut.isoformat()
        _age(store, "INSERT INTO research VALUES (?, 1, '{}', ?)", zelda, LONG_AGO)
        _age(store, "INSERT INTO research VALUES (?, 2, '{}', ?)", zelda, LONG_AGO)
        _age(store, "INSERT INTO research VALUES (?, 3, '{}', ?)", zelda, later)
        _age(store, "INSERT INTO interviews VALUES (?, 1, '{}', 'garbled')", zelda)
        [group] = store.retention_preview().groups
        assert (group.kind, group.due, group.protected) == ("research", 2, {retention.UNREADABLE: 1})
        assert _run(store).counts == {"research": 2}
        with store.connect() as conn:
            assert [row[0] for row in conn.execute("SELECT version FROM research")] == [3]
            assert conn.execute("SELECT COUNT(*) FROM interviews").fetchone()[0] == 1

    def test_events_go_but_not_those_about_someone_held(self, store):
        zelda, other = store.zelda, store.other  # type: ignore[attr-defined]
        store.set_retention_policy({"events": 365}, actor=CLI)
        _age(
            store, "INSERT INTO account_events (at, actor_kind, action, detail) VALUES (?, 'cli', 'x', '{}')", LONG_AGO
        )
        _age(store, "INSERT INTO skipped VALUES ('d', 'not a CV', NULL, ?)", LONG_AGO)
        for candidate_id in (zelda, other):
            _age(
                store,
                "INSERT INTO unit_events (at, actor_kind, action, candidate_id) VALUES (?, 'cli', 'record.added', ?)",
                LONG_AGO,
                candidate_id,
            )
        _age(store, "INSERT INTO unit_events (at, actor_kind, action) VALUES ('garbled', 'cli', 'x')")
        # SQLite reads '0' as a date in 4713 BC; retention's parser does not read it at all.
        _age(store, "INSERT INTO unit_events (at, actor_kind, action) VALUES ('0', 'cli', 'x')")
        # A hold on her released long ago, and a new one: the old one is history of a held person.
        released = store.place_hold("candidate", other, reason="First complaint", actor=CLI)
        store.release_hold(released.id, reason="Settled", actor=CLI)
        _age(store, "UPDATE holds SET released_at = ? WHERE id = ?", LONG_AGO, released.id)
        store.place_hold("candidate", other, reason="Appeal", actor=CLI)
        assert _run(store).counts["events"] == 3
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM account_events WHERE action = 'x'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM skipped").fetchone()[0] == 0
            left = [tuple(row) for row in conn.execute("SELECT candidate_id, at FROM unit_events ORDER BY id")]
        assert left == [(other, LONG_AGO), (None, "garbled"), (None, "0")]
        assert store.hold(released.id) is not None

    def test_lapsed_sign_ins_and_invites_go_with_no_setting(self, store):
        assert not store.retention_policy().set_up
        _age(
            store,
            "INSERT INTO users (id, email, name, role, password_hash, created_at) "
            "VALUES ('u', 'u@x', 'U', 'staff', 'h', ?)",
            LONG_AGO,
        )
        for token, expires in (("old", _days_ago(31)), ("new", _days_ago(29))):
            _age(store, "INSERT INTO sessions VALUES (?, 'u', ?, ?)", token, LONG_AGO, expires)
        rows = (
            ("unused-old", _days_ago(31), None),
            ("unused-new", _days_ago(29), None),
            ("used-old", LONG_AGO, _days_ago(366)),
            ("used-new", LONG_AGO, _days_ago(364)),
        )
        for name, expires, used in rows:
            _age(
                store,
                "INSERT INTO invites (id, token_hash, email, role, created_at, expires_at, used_at) "
                "VALUES (?, ?, 'x@y', 'staff', ?, ?, ?)",
                name,
                name,
                LONG_AGO,
                expires,
                used,
            )
        assert store.retention_catch_up(actor=CLI) is None  # not set up: housekeeping only, no run
        with store.connect() as conn:
            assert [row[0] for row in conn.execute("SELECT token_hash FROM sessions")] == ["new"]
            assert sorted(row[0] for row in conn.execute("SELECT id FROM invites")) == ["unused-new", "used-new"]
        assert store.retention_runs() == []

    def test_the_journal_keeps_erasures_for_as_long_as_backups(self, store):
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        lines = [json.loads(line) for line in store.journal.log.read_text().splitlines()]
        for line in lines:
            line["at"] = LONG_AGO
        store.journal.log.write_text("".join(json.dumps(line) + "\n" for line in lines))
        store.set_retention_policy({"backups": 90}, actor=CLI)
        assert _run(store).counts == {"journal": 1}
        assert store.journal.intents() == []
        assert store.is_suppressed(store.zelda)  # type: ignore[attr-defined]  (the database keeps it)

    def test_only_backups_prunes_the_journal(self, store):
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        lines = [json.loads(line) for line in store.journal.log.read_text().splitlines()]
        for line in lines:
            line["at"] = LONG_AGO
        store.journal.log.write_text("".join(json.dumps(line) + "\n" for line in lines))
        store.set_retention_policy({"events": 30, "backups": "keep"}, actor=CLI)
        _run(store)
        assert len(store.journal.intents()) == 1


class TestRuns:
    def test_the_daily_catch_up_runs_once_a_day(self, store):
        assert store.retention_catch_up(actor=CLI) is None  # nothing set up
        store.set_retention_policy({"events": 365}, actor=CLI)
        assert store.retention_catch_up(actor=CLI) is not None
        assert store.retention_catch_up(actor=CLI) is None
        past = (datetime.now(UTC) - CATCH_UP_EVERY - timedelta(minutes=1)).isoformat()
        _age(store, "UPDATE meta SET value = ? WHERE key IN ('retention.last_success', 'retention.last_attempt')", past)
        assert store.retention_catch_up(actor=CLI) is not None
        assert [one.trigger for one in store.retention_runs()] == ["daily", "daily"]

    def test_an_unfinished_daily_run_is_retried_after_an_hour_not_before(self, store):
        store.set_retention_policy({"events": 365}, actor=CLI)
        _age(store, "INSERT INTO meta VALUES ('retention.last_attempt', ?)", datetime.now(UTC).isoformat())
        assert store.retention_catch_up(actor=CLI) is None  # still running, as far as anyone knows
        stale = (datetime.now(UTC) - CATCH_UP_RETRY - timedelta(minutes=1)).isoformat()
        _age(store, "UPDATE meta SET value = ? WHERE key = 'retention.last_attempt'", stale)
        assert store.retention_catch_up(actor=CLI) is not None

    def test_a_run_that_fails_part_way_reports_what_it_removed(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]

        def broken() -> None:
            raise OSError("disk gone")

        monkeypatch.setattr(store, "collect_files", broken)
        with pytest.raises(OSError):
            _run(store)
        [run] = store.retention_runs()
        assert run.counts == {"corpus": 1} and run.error == "OSError" and run.finished_at
        # The cleanup is owed: the next run does it, though it removes nothing itself.
        monkeypatch.undo()
        collected: list[bool] = []
        monkeypatch.setattr(store, "collect_files", lambda: collected.append(True) or FilesCollected(1, 0))
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        assert _run(store).counts == {} and collected == [True]
        _run(store)
        assert collected == [True]  # done, so not owed again

    def test_a_removal_rolled_back_is_not_reported(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        real = retention._put

        def failing(conn, key, value):
            if key == "retention.cleanup_owed":
                raise sqlite3.OperationalError("disk I/O error")
            real(conn, key, value)

        monkeypatch.setattr(retention, "_put", failing)
        with pytest.raises(sqlite3.OperationalError):
            _run(store)
        [run] = store.retention_runs()
        assert run.counts == {} and run.error == "OperationalError"
        assert store.get(store.zelda) is not None  # type: ignore[attr-defined]

    def test_journal_pruning_is_recorded_even_if_its_first_write_fails(self, store, monkeypatch):
        _erase(store, [store.zelda])  # type: ignore[attr-defined]
        lines = [json.loads(line) for line in store.journal.log.read_text().splitlines()]
        for line in lines:
            line["at"] = LONG_AGO
        store.journal.log.write_text("".join(json.dumps(line) + "\n" for line in lines))
        store.set_retention_policy({"backups": 90}, actor=CLI)
        writes = {"left": 1}
        original = sqlite3.Connection.commit

        class Flaky(sqlite3.Connection):
            def commit(self) -> None:
                if writes["left"] and store.journal.intents() == []:
                    writes["left"] -= 1
                    raise sqlite3.OperationalError("disk I/O error")
                original(self)

        connect = sqlite3.connect
        monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, **{**k, "factory": Flaky}))
        run = _run(store)
        assert run.counts == {"journal": 1} and store.journal.intents() == []

    def test_a_policy_change_during_a_run_stops_it(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        planned = retention._subjects

        def changed(conn, policy, now):
            found = list(planned(conn, policy, now))
            store.set_retention_policy({"records": "keep"}, actor=CLI)
            return iter(found)

        monkeypatch.setattr(retention, "_subjects", changed)
        run = _run(store)
        assert run.counts == {} and run.error == "the periods changed during the run"
        assert store.get(store.zelda) is not None  # type: ignore[attr-defined]

    def test_a_daily_run_stopped_by_a_policy_change_is_retried(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        planned = retention._subjects

        def changed(conn, policy, now):
            found = list(planned(conn, policy, now))
            store.set_retention_policy({"records": 30}, actor=CLI)
            return iter(found)

        monkeypatch.setattr(retention, "_subjects", changed)
        run = store.retention_catch_up(actor=CLI)
        assert run is not None and run.error
        with store.connect() as conn:
            assert conn.execute("SELECT 1 FROM meta WHERE key = 'retention.last_success'").fetchone() is None
        assert store.retention_unfinished()
        monkeypatch.undo()
        monkeypatch.setattr(store, "collect_files", lambda: FilesCollected(1, 0))  # her CV is too young otherwise
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        stale = (datetime.now(UTC) - CATCH_UP_RETRY - timedelta(minutes=1)).isoformat()
        _age(store, "UPDATE meta SET value = ? WHERE key = 'retention.last_attempt'", stale)
        assert store.retention_catch_up(actor=CLI) is not None
        assert not store.retention_unfinished()

    def test_files_that_could_not_be_deleted_leave_the_run_unfinished(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        monkeypatch.setattr(store, "collect_files", lambda: FilesCollected(0, 1))
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        run = store.retention_catch_up(actor=CLI)
        assert run is not None and run.counts == {"corpus": 1}
        assert run.error == "1 file could not be deleted; the next run tries again"
        assert store.retention_unfinished()  # retried within the hour, not tomorrow

    def test_storage_left_unsettled_leaves_the_run_unfinished_until_it_settles(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        monkeypatch.setattr(store, "collect_files", lambda: FilesCollected(1, 0))
        monkeypatch.setattr(store, "_settle_storage", lambda: False)
        run = store.retention_catch_up(actor=CLI)
        assert run is not None and run.error and "settled" in run.error
        assert store.retention_unfinished()
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        assert _run(store).error is None
        with store.connect() as conn:
            assert conn.execute("SELECT 1 FROM meta WHERE key = 'retention.cleanup_owed'").fetchone() is None

    def test_removing_only_events_still_settles_the_database(self, store, monkeypatch):
        store.set_retention_policy({"events": 30}, actor=CLI)
        _age(
            store, "INSERT INTO account_events (at, actor_kind, action, detail) VALUES (?, 'cli', 'x', '{}')", LONG_AGO
        )
        monkeypatch.setattr(store, "_settle_storage", lambda: False)
        run = _run(store)
        assert run.counts == {"events": 1} and run.error and "settled" in run.error
        assert store.retention_unfinished()
        # The hourly look-in settles it, though the daily run is not due.
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        monkeypatch.setattr(store, "collect_files", lambda: FilesCollected(0, 0))
        _age(store, "INSERT INTO meta VALUES ('retention.last_success', ?)", datetime.now(UTC).isoformat())
        assert store.retention_catch_up(actor=CLI) is None
        assert not store.retention_unfinished()

    def test_a_removal_during_cleanup_keeps_the_cleanup_owed(self, store, monkeypatch):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]

        def collect() -> FilesCollected:
            # Another run commits a removal while this one collects: its files are not collected.
            _age(store, "UPDATE meta SET value = 'another' WHERE key = 'retention.cleanup_owed'")
            return FilesCollected(1, 0)

        monkeypatch.setattr(store, "collect_files", collect)
        monkeypatch.setattr(store, "_settle_storage", lambda: True)
        assert _run(store).error is None
        with store.connect() as conn:
            assert (
                conn.execute("SELECT value FROM meta WHERE key = 'retention.cleanup_owed'").fetchone()[0] == "another"
            )

    def test_the_command_line_says_when_a_run_stopped(self, store, monkeypatch):
        from typer.testing import CliRunner

        from cvscan.cli import app

        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        planned = retention._subjects

        def changed(conn, policy, now):
            found = list(planned(conn, policy, now))
            store.set_retention_policy({"records": "keep"}, actor=CLI)
            return iter(found)

        monkeypatch.setattr(retention, "_subjects", changed)
        result = CliRunner().invoke(app, ["retention", "run", "--db", str(store.path)])
        assert result.exit_code == 1 and "stopped" in result.output and "Nothing was due" not in result.output

    def test_a_run_names_no_one(self, store):
        store.set_retention_policy({"records": 365}, actor=CLI)
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        _run(store)
        with store.connect() as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM retention_runs")]
        assert NAME not in json.dumps(rows) and store.zelda not in json.dumps(rows)  # type: ignore[attr-defined]


class TestApi:
    def test_admins_set_preview_and_run_and_staff_cannot(self, world):
        store, admin = world.store, world.as_("admin")
        staff = world.as_("staff")
        assert staff.get("/retention").status_code == 403
        assert staff.put("/retention", json={"periods": {"records": 1}}).status_code == 403
        assert staff.get("/retention/preview").status_code == 403
        assert staff.get("/retention/runs").status_code == 403
        assert staff.post("/retention/run", json={"revision": 0}).status_code == 403
        assert store.retention_policy().revision == 0
        assert admin.put("/retention", json={"periods": {"records": True}}).status_code == 422
        assert admin.put("/retention", json={"periods": {"records": "30"}}).status_code == 422
        assert admin.get("/retention").json()["set_up"] is False
        refused = admin.put("/retention", json={"periods": {"case_content": 400, "case_history": 365}})
        assert refused.status_code == 422 and "Case content" in refused.json()["detail"]
        saved = admin.put("/retention", json={"periods": {"records": 365}, "revision": 0})
        assert saved.status_code == 200 and saved.json()["revision"] == 1
        stale = admin.put("/retention", json={"periods": {"records": 30}, "revision": 0})
        assert stale.status_code == 409 and store.retention_policy().days("records") == 365
        _age_candidate(store, store.zelda)  # type: ignore[attr-defined]
        # What unsaved periods would remove: shown, nothing saved, refused like a save if invalid.
        proposal = admin.post("/retention/preview", json={"periods": {"records": 30}})
        assert proposal.status_code == 200 and proposal.json()["groups"][0]["due"] == 1
        assert store.retention_policy().days("records") == 365
        bad = admin.post("/retention/preview", json={"periods": {"case_content": 400, "case_history": 365}})
        assert bad.status_code == 422
        assert staff.post("/retention/preview", json={"periods": {}}).status_code == 403
        preview = admin.get("/retention/preview").json()
        assert [(one["kind"], one["due"]) for one in preview["groups"]] == [("install_record", 1)]
        assert NAME not in json.dumps(preview)
        assert admin.post("/retention/run", json={"revision": 0}).status_code == 409
        ran = admin.post("/retention/run", json={"revision": preview["policy"]["revision"]})
        assert ran.status_code == 200 and ran.json()["counts"] == {"corpus": 1}
        assert admin.get("/retention/runs").json()[0]["by"]
