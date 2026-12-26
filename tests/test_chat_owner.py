"""Conversations are private to the person who started them, once the install has accounts.

Somebody else's conversation must behave exactly like one that does not exist, on every route that
names one: reading, renaming, deleting and asking. Without accounts, or for the operator's service
token and command line, there is nobody to tell apart and every conversation is reachable as before.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cvscan.accounts import CLI, AccountRole, Actor, hash_password
from cvscan.api import app, get_settings, get_store
from cvscan.api.routes import accounts as accounts_routes
from cvscan.scoring import Scorer
from cvscan.store import EVERYONE, Store

from .conftest import TODAY, make_cv

PASSWORD = "correct-horse-battery"
WEB = {"X-Cvscan-Via": "web"}
TOKEN = "t0ken-for-scripts"
SERVICE = {"Authorization": f"Bearer {TOKEN}", "X-Cvscan-Via": "service"}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    monkeypatch.delenv("CVSCAN_API_TOKEN", raising=False)
    get_settings.cache_clear()
    accounts_routes.throttle = accounts_routes.Throttle()
    yield
    get_settings.cache_clear()
    app.dependency_overrides.clear()


def _with_candidates(path) -> Store:
    store = Store(path)
    scorer = Scorer(today=TODAY)
    for one, name in [("a1", "Amina Rahman"), ("c1", "Chen Wei")]:
        store.upsert(
            scorer.build(candidate_id=one, source_path=f"/cvs/{one}.pdf", cv=make_cv(full_name=name), raw_text="cv")
        )
    return store


@pytest.fixture
def store(tmp_path) -> Store:
    return _with_candidates(tmp_path / "chats.db")


class Install:
    """The API over `store`, with whoever has been given an account signed in."""

    def __init__(self, store: Store) -> None:
        settings = get_settings()
        app.dependency_overrides[get_store] = lambda: store
        app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path, api_token=TOKEN)
        self.client = TestClient(app)
        self.store = store
        self.headers: dict[str, dict[str, str]] = {}
        self.ids: dict[str, str] = {}

    def person(self, name: str, role: AccountRole = AccountRole.STAFF) -> dict[str, str]:
        email = f"{name}@example.org"
        self.ids[name] = self.store.add_user(email, name.title(), role, hash_password(PASSWORD), actor=CLI).id
        signed = self.client.post("/auth/signin", json={"email": email, "password": PASSWORD}, headers=WEB)
        self.headers[name] = {**WEB, "X-Cvscan-Session": signed.json()["token"]}
        return self.headers[name]

    def start(self, who: dict[str, str], ids: list[str], title: str = "") -> str:
        made = self.client.post("/chats", json={"candidate_ids": ids, "title": title}, headers=who)
        assert made.status_code == 201, made.text
        return str(made.json()["id"])


@pytest.fixture
def install(store) -> Install:
    install = Install(store)
    install.person("admin", AccountRole.ADMIN)
    install.person("sara")
    install.person("tariq")
    return install


class TestAConversationIsItsStartersAlone:
    def test_the_list_shows_only_your_own(self, install):
        sara, tariq = install.headers["sara"], install.headers["tariq"]
        hers = install.start(sara, ["a1", "c1"], "Compare")
        his = install.start(tariq, ["a1", "c1"], "Compare too")
        assert [one["id"] for one in install.client.get("/chats", headers=sara).json()] == [hers]
        assert [one["id"] for one in install.client.get("/chats", headers=tariq).json()] == [his]

    def test_admins_do_not_see_staff_conversations_either(self, install):
        """Private means private: an admin manages accounts, not what colleagues asked."""
        install.start(install.headers["sara"], ["a1", "c1"])
        assert install.client.get("/chats", headers=install.headers["admin"]).json() == []

    def test_a_profile_lists_only_your_conversations_about_that_person(self, install):
        sara, tariq = install.headers["sara"], install.headers["tariq"]
        hers = install.start(sara, ["a1"])
        install.start(tariq, ["a1"])
        about = install.client.get("/chats", params={"about": "a1"}, headers=sara).json()
        assert [one["id"] for one in about] == [hers]

    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            ("get", "", None),
            ("patch", "", {"title": "Mine now"}),
            ("delete", "", None),
            ("post", "/messages", {"question": "What did she ask?"}),
            ("post", "/messages/stream", {"question": "What did she ask?"}),
        ],
    )
    def test_someone_elses_is_not_there(self, install, method, path, body):
        """404, word for word what a conversation that does not exist answers, so whether it exists
        is not disclosed either -- and nothing about it changes."""
        hers = install.start(install.headers["sara"], ["a1", "c1"], "Hers")
        kwargs = {"json": body} if body is not None else {}
        theirs = getattr(install.client, method)(f"/chats/{hers}{path}", headers=install.headers["tariq"], **kwargs)
        missing = getattr(install.client, method)(f"/chats/nope{path}", headers=install.headers["tariq"], **kwargs)
        assert theirs.status_code == 404
        assert theirs.json()["detail"] == missing.json()["detail"].replace("nope", hers)
        kept = install.store.chat_session(hers)
        assert kept is not None and kept.title == "Hers" and kept.messages == []

    def test_your_own_works_on_every_route(self, install):
        sara = install.headers["sara"]
        hers = install.start(sara, ["a1", "c1"])
        assert install.client.get(f"/chats/{hers}", headers=sara).status_code == 200
        assert install.client.patch(f"/chats/{hers}", json={"title": "Shortlist"}, headers=sara).json()["title"] == (
            "Shortlist"
        )
        assert install.client.delete(f"/chats/{hers}", headers=sara).status_code == 200
        assert install.store.chat_session(hers) is None

    def test_each_person_reaches_all_of_theirs_and_none_of_anyone_elses(self, install):
        """The list holds all of a person's conversations and nobody else's; a profile holds the
        subset of them about that person alone."""
        sara, tariq = install.headers["sara"], install.headers["tariq"]
        hers = {install.start(sara, ["a1"]), install.start(sara, ["c1"]), install.start(sara, ["a1", "c1"])}
        install.start(tariq, ["a1"])
        install.start(tariq, ["a1", "c1"])
        listed = [one["id"] for one in install.client.get("/chats", headers=sara).json()]
        on_profiles = [
            one["id"]
            for who in ("a1", "c1")
            for one in install.client.get("/chats", params={"about": who}, headers=sara).json()
        ]
        assert sorted(listed) == sorted(hers)
        assert set(on_profiles) < hers and len(on_profiles) == 2

    def test_a_new_conversation_records_who_started_it(self, install):
        hers = install.start(install.headers["sara"], ["a1"])
        kept = install.store.chat_session(hers)
        assert kept is not None and kept.owner_id == install.ids["sara"]


class TestWhereThereIsNobodyToTellApart:
    def test_the_service_token_reaches_every_conversation(self, install):
        """The operator's scripts, like the command line, see the whole install."""
        hers = install.start(install.headers["sara"], ["a1", "c1"])
        assert [one["id"] for one in install.client.get("/chats", headers=SERVICE).json()] == [hers]
        assert install.client.get(f"/chats/{hers}", headers=SERVICE).status_code == 200

    def test_without_accounts_every_conversation_is_everyones(self, store):
        install = Install(store)
        made = install.start(WEB, ["a1", "c1"])
        assert install.store.chat_session(made).owner_id is None
        assert [one["id"] for one in install.client.get("/chats", headers=WEB).json()] == [made]

    def test_the_command_line_lists_everyones(self, install):
        install.start(install.headers["sara"], ["a1", "c1"])
        install.start(install.headers["tariq"], ["a1", "c1"])
        assert len(install.store.chat_sessions(owner=EVERYONE)) == 2


class TestConversationsFromBeforeAccounts:
    def test_the_first_admin_inherits_them(self, store):
        """Started under the shared login, so who asked is unknown; the admin who turns accounts on
        keeps them, privately, rather than every staff member reading them or nobody reaching them."""
        before = store.start_chat(["a1", "c1"], "From before", owner_id=None)
        admin = store.add_user("admin@example.org", "Admin", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        kept = store.chat_session(before.id)
        assert kept is not None and kept.owner_id == admin.id
        adopted = [one for one in store.account_events() if one["action"] == "chats.adopted"]
        assert len(adopted) == 1 and adopted[0]["detail"] == {"conversations": 1}

    def test_later_accounts_take_nothing(self, store):
        store.add_user("admin@example.org", "Admin", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        from_the_cli = store.start_chat(["a1", "c1"], "Operator's", owner_id=None)
        store.add_user("second@example.org", "Second", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        kept = store.chat_session(from_the_cli.id)
        assert kept is not None and kept.owner_id is None

    def _from_before_owners(self, path) -> None:
        """Turn the store at `path` back into one written before conversations had an owner."""
        with sqlite3.connect(path) as conn:
            conn.execute("DROP INDEX idx_chat_sessions_owner")
            conn.execute("ALTER TABLE chat_sessions DROP COLUMN owner_id")

    def test_an_upgrade_gives_them_to_the_earliest_admin(self, tmp_path):
        path = tmp_path / "old.db"
        store = _with_candidates(path)
        first = store.add_user("first@example.org", "First", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        store.add_user("later@example.org", "Later", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        self._from_before_owners(path)
        with sqlite3.connect(path) as conn:
            for one in ("x1", "x2"):
                conn.execute(
                    "INSERT INTO chat_sessions (id, title, candidate_ids, created_at, updated_at) "
                    "VALUES (?, 'Old', '[\"a1\", \"c1\"]', '2026-01-01', '2026-01-01')",
                    (one,),
                )
        upgraded = Store(path)
        assert {one.owner_id for one in upgraded.chat_sessions(owner=EVERYONE)} == {first.id}
        adopted = [one for one in upgraded.account_events() if one["action"] == "chats.adopted"]
        assert [(one["actor_kind"], one["target_id"], one["detail"]) for one in adopted] == [
            ("upgrade", first.id, {"conversations": 2})
        ]

    def test_an_upgrade_without_accounts_leaves_them_for_the_first_admin(self, tmp_path):
        path = tmp_path / "old.db"
        store = _with_candidates(path)
        made = store.start_chat(["a1", "c1"], "Old", owner_id=None)
        self._from_before_owners(path)
        upgraded = Store(path)
        assert upgraded.chat_session(made.id).owner_id is None
        admin = upgraded.add_user("a@example.org", "A", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        assert upgraded.chat_session(made.id).owner_id == admin.id

    def test_an_upgrade_keeps_the_first_admin_even_if_switched_off(self, tmp_path):
        """Switching an account off keeps what is attributed to it; it is not passed to a colleague."""
        path = tmp_path / "old.db"
        store = _with_candidates(path)
        first = store.add_user("first@example.org", "First", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        later = store.add_user("later@example.org", "Later", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        store.update_user(first.id, active=False, actor=Actor("user", later.id))
        made = store.start_chat(["a1", "c1"], "Old", owner_id=None)
        self._from_before_owners(path)
        assert Store(path).chat_session(made.id).owner_id == first.id

    def test_an_upgrade_interrupted_midway_is_finished_on_the_next_open(self, tmp_path, monkeypatch):
        """The column doubles as the record that the handover happened, so they land together."""
        from cvscan.store import migrations

        path = tmp_path / "old.db"
        store = _with_candidates(path)
        admin = store.add_user("a@example.org", "A", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        made = store.start_chat(["a1", "c1"], "Old", owner_id=None)
        self._from_before_owners(path)

        def crash(conn):
            raise RuntimeError("killed mid-upgrade")

        monkeypatch.setattr(migrations, "_hand_over", crash)
        with pytest.raises(RuntimeError):
            Store(path)
        with sqlite3.connect(path) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_sessions)")}
        assert "owner_id" not in columns, "the column must not outlive a handover that did not happen"
        monkeypatch.undo()
        assert Store(path).chat_session(made.id).owner_id == admin.id

    def test_two_processes_upgrading_at_once_both_open(self, tmp_path):
        """API workers restarting together: the second must find the work done, not fail on it."""
        import threading

        path = tmp_path / "old.db"
        store = _with_candidates(path)
        admin = store.add_user("a@example.org", "A", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        made = store.start_chat(["a1", "c1"], "Old", owner_id=None)
        self._from_before_owners(path)
        start, failures = threading.Barrier(4), []

        def open_it():
            start.wait()
            try:
                Store(path)
            except Exception as exc:  # any failure to open is the defect
                failures.append(exc)

        threads = [threading.Thread(target=open_it) for _ in range(4)]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        assert failures == []
        reopened = Store(path)
        assert reopened.chat_session(made.id).owner_id == admin.id
        assert len([one for one in reopened.account_events() if one["action"] == "chats.adopted"]) == 1

    def test_reopening_does_not_sweep_up_the_operators_conversations(self, tmp_path):
        """The handover happens once, with the column. After that an unowned conversation is one the
        operator started from the command line, and it stays theirs."""
        path = tmp_path / "chats.db"
        store = _with_candidates(path)
        store.add_user("admin@example.org", "Admin", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
        operators = store.start_chat(["a1", "c1"], "Operator's", owner_id=None)
        reopened = Store(path)
        assert reopened.chat_session(operators.id).owner_id is None
