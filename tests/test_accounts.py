"""Accounts: sign-in, sessions, invites, and the route policy that keeps members out of the corpus."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from cvscan.accounts import CLI, AccountRole, hash_password, new_token, password_matches
from cvscan.api import app, get_settings, get_store
from cvscan.api.access import ROUTE_ACCESS, Access, access_for
from cvscan.api.routes import accounts as accounts_routes
from cvscan.store import EmailTaken, LastAdmin, Store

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


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "accounts.db")


def _client(store: Store, token: str | None = None) -> TestClient:
    settings = get_settings()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path, api_token=token)
    return TestClient(app)


def _account(store: Store, email: str, role: AccountRole) -> str:
    store.add_user(email, email.split("@")[0], role, hash_password(PASSWORD), actor=CLI)
    return email


def _session(client: TestClient, email: str) -> dict[str, str]:
    response = client.post("/auth/signin", json={"email": email, "password": PASSWORD}, headers=WEB)
    assert response.status_code == 200, response.text
    return {**WEB, "X-Cvscan-Session": response.json()["token"]}


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def _api_routes(routes) -> list[APIRoute]:
    """Every FastAPI route, inside included routers too (FastAPI keeps those as a route of their own)."""
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif (included := getattr(route, "original_router", None)) is not None:
            found.extend(_api_routes(included.routes))
    return found


def _routes() -> list[tuple[str, str]]:
    return [(method, route.path) for route in _api_routes(app.routes) for method in sorted(route.methods)]


class TestBeforeAccounts:
    def test_everything_is_open_as_it_always_was(self, store):
        client = _client(store)
        assert client.get("/candidates", headers=WEB).status_code == 200
        assert client.get("/auth/status").json() == {"accounts": False, "sso": None}


class TestPolicyTable:
    def test_every_listed_route_exists(self):
        """A stale entry would be a rule protecting nothing, or a typo leaving a route at the default."""
        assert set(ROUTE_ACCESS) <= set(_routes())

    def test_every_route_is_declared(self):
        """Which kind of person reaches a route is a decision; nobody gets one by default."""
        assert set(_routes()) <= set(ROUTE_ACCESS)

    def test_a_route_nobody_declared_is_for_admins_only(self):
        assert access_for("GET", "/candidates") is Access.STAFF
        assert access_for("POST", "/some/route/added/later") is Access.ADMIN

    def test_a_member_is_refused_every_staff_route(self, store):
        """Generated from the app's own routes, so a route added later is covered without a new test."""
        _account(store, "admin@example.org", AccountRole.ADMIN)
        member = _account(store, "member@example.org", AccountRole.MEMBER)
        client = _client(store)
        headers = _session(client, member)
        staff = [(m, p) for m, p in _routes() if access_for(m, p) in (Access.STAFF, Access.ADMIN)]
        assert len(staff) > 40
        for method, path in staff:
            response = client.request(method, _concrete(path), headers=headers)
            assert response.status_code == 403, (method, path, response.status_code)


class TestWithAccounts:
    @pytest.fixture
    def admin(self, store) -> str:
        return _account(store, "admin@example.org", AccountRole.ADMIN)

    def test_web_without_a_session_must_sign_in(self, store, admin):
        response = _client(store).get("/candidates", headers=WEB)
        assert response.status_code == 401
        assert response.headers["x-cvscan-signin"] == "1"

    def test_a_bad_session_must_sign_in_again(self, store, admin):
        response = _client(store).get("/candidates", headers={**WEB, "X-Cvscan-Session": "forged"})
        assert response.status_code == 401

    def test_without_a_token_configured_there_is_no_service(self, store, admin):
        """Direct calls on an install with accounts and no token are anonymous, not admin."""
        assert _client(store).get("/candidates").status_code == 401

    def test_a_script_that_says_so_is_the_service(self, store, admin):
        client = _client(store, token=TOKEN)
        assert client.get("/candidates", headers=SERVICE).status_code == 200
        assert client.patch("/users/nobody", json={"active": True}, headers=SERVICE).status_code == 404

    def test_the_token_does_not_stand_in_for_a_web_session(self, store, admin):
        client = _client(store, token=TOKEN)
        headers = {"Authorization": f"Bearer {TOKEN}", **WEB}
        assert client.get("/candidates", headers=headers).status_code == 401

    def test_staff_see_the_corpus_and_invite_members_only(self, store, admin):
        staff = _account(store, "c@example.org", AccountRole.STAFF)
        client = _client(store)
        headers = _session(client, staff)
        assert client.get("/candidates", headers=headers).status_code == 200
        assert client.get("/users", headers=headers).status_code == 200
        assert client.post("/invites", json={"email": "x@example.org"}, headers=headers).status_code == 201
        for role in ("staff", "admin"):
            body = {"email": f"{role}@example.org", "role": role}
            assert client.post("/invites", json=body, headers=headers).status_code == 403
        assert client.get("/account-events", headers=headers).status_code == 403
        user_id = client.get("/me", headers=headers).json()["id"]
        assert client.patch(f"/users/{user_id}", json={"role": "admin"}, headers=headers).status_code == 403
        assert client.post(f"/users/{user_id}/reset", headers=headers).status_code == 403

    def test_a_member_can_see_who_they_are(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        client = _client(store)
        headers = _session(client, member)
        assert client.get("/me", headers=headers).json()["role"] == "member"
        assert client.get("/candidates", headers=headers).status_code == 403

    def test_sign_out_ends_the_session(self, store, admin):
        client = _client(store)
        headers = _session(client, admin)
        assert client.post("/auth/signout", headers=headers).status_code == 200
        assert client.get("/me", headers=headers).status_code == 401

    def test_wrong_password_and_unknown_email_read_the_same(self, store, admin):
        client = _client(store)
        wrong = client.post("/auth/signin", json={"email": admin, "password": "not-the-password"}, headers=WEB)
        unknown = client.post("/auth/signin", json={"email": "nobody@example.org", "password": PASSWORD}, headers=WEB)
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()

    def test_email_is_matched_without_case(self, store, admin):
        client = _client(store)
        assert (
            client.post("/auth/signin", json={"email": " Admin@Example.ORG ", "password": PASSWORD}).status_code == 200
        )

    def test_repeated_failures_are_throttled(self, store, admin):
        client = _client(store)
        for _ in range(5):
            client.post("/auth/signin", json={"email": admin, "password": "wrong-password!"})
        response = client.post("/auth/signin", json={"email": admin, "password": PASSWORD})
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0

    def test_switching_an_account_off_ends_its_sessions_and_sign_in(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        client = _client(store)
        theirs = _session(client, member)
        ours = _session(client, admin)
        user_id = client.get("/me", headers=theirs).json()["id"]
        assert client.patch(f"/users/{user_id}", json={"active": False}, headers=ours).status_code == 200
        assert client.get("/me", headers=theirs).status_code == 401
        assert client.post("/auth/signin", json={"email": member, "password": PASSWORD}).status_code == 401

    def test_a_role_change_ends_sessions(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        client = _client(store)
        theirs = _session(client, member)
        user_id = client.get("/me", headers=theirs).json()["id"]
        client.patch(f"/users/{user_id}", json={"role": "staff"}, headers=_session(client, admin))
        assert client.get("/me", headers=theirs).status_code == 401

    def test_the_last_admin_cannot_be_removed(self, store, admin):
        client = _client(store)
        headers = _session(client, admin)
        user_id = client.get("/me", headers=headers).json()["id"]
        assert client.patch(f"/users/{user_id}", json={"role": "member"}, headers=headers).status_code == 409
        assert client.patch(f"/users/{user_id}", json={"active": False}, headers=headers).status_code == 409
        with pytest.raises(LastAdmin):
            store.update_user(user_id, actor=CLI, active=False)

    def test_changing_password_ends_other_sessions_only(self, store, admin):
        client = _client(store)
        here = _session(client, admin)
        elsewhere = _session(client, admin)
        body = {"current": PASSWORD, "new": "another-long-password"}
        assert client.post("/me/password", json=body, headers=here).status_code == 200
        assert client.get("/me", headers=here).status_code == 200
        assert client.get("/me", headers=elsewhere).status_code == 401

    def test_a_short_password_is_refused(self, store, admin):
        client = _client(store)
        body = {"current": PASSWORD, "new": "short"}
        assert client.post("/me/password", json=body, headers=_session(client, admin)).status_code == 422


class TestInvites:
    @pytest.fixture
    def setup(self, store):
        admin = _account(store, "admin@example.org", AccountRole.ADMIN)
        client = _client(store)
        return client, _session(client, admin)

    def test_an_invite_makes_an_account_and_signs_in_once(self, setup):
        client, admin = setup
        made = client.post("/invites", json={"email": "New@Example.org", "role": "staff"}, headers=admin).json()
        token = made["token"]
        assert client.get(f"/invites/{token}", headers=WEB).json() == {
            "kind": "invite",
            "email": "new@example.org",
            "role": "staff",
            "name": None,
        }
        accepted = client.post(f"/invites/{token}/accept", json={"name": "New", "password": PASSWORD}, headers=WEB)
        assert accepted.status_code == 200
        session = {**WEB, "X-Cvscan-Session": accepted.json()["token"]}
        assert client.get("/me", headers=session).json()["role"] == "staff"
        again = client.post(f"/invites/{token}/accept", json={"name": "Twice", "password": PASSWORD}, headers=WEB)
        assert again.status_code == 404

    def test_the_token_is_not_stored(self, setup, store):
        client, admin = setup
        token = client.post("/invites", json={"email": "n@example.org"}, headers=admin).json()["token"]
        with store.connect() as conn:
            dump = "\n".join(conn.iterdump())
        assert token not in dump

    def test_a_withdrawn_invite_cannot_be_used(self, setup):
        client, admin = setup
        made = client.post("/invites", json={"email": "n@example.org"}, headers=admin).json()
        assert client.delete(f"/invites/{made['id']}", headers=admin).status_code == 200
        assert client.get(f"/invites/{made['token']}", headers=WEB).status_code == 404

    def test_an_expired_invite_cannot_be_used(self, setup, store):
        client, admin = setup
        made = client.post("/invites", json={"email": "n@example.org"}, headers=admin).json()
        with store.connect() as conn:
            conn.execute("UPDATE invites SET expires_at = '2000-01-01T00:00:00+00:00'")
        body = {"name": "Late", "password": PASSWORD}
        assert client.post(f"/invites/{made['token']}/accept", json=body, headers=WEB).status_code == 404

    def test_an_existing_email_cannot_be_invited(self, setup):
        client, admin = setup
        assert client.post("/invites", json={"email": "admin@example.org"}, headers=admin).status_code == 409


class TestPasswords:
    def test_hashes_are_salted_and_verify(self):
        one, two = hash_password(PASSWORD), hash_password(PASSWORD)
        assert one != two
        assert password_matches(PASSWORD, one) and not password_matches("wrong-password", one)

    def test_no_account_never_matches(self):
        assert not password_matches(PASSWORD, None)


class TestReviewFindings:
    """Each test pins one defect the first code review found."""

    def test_before_accounts_nobody_manages_accounts_from_the_web(self, store):
        """No first account, and so no adminless install, can come from the shared-password web app."""
        client = _client(store)
        assert client.post("/invites", json={"email": "m@example.org"}, headers=WEB).status_code == 403
        assert client.get("/users", headers=WEB).status_code == 403
        assert not store.has_accounts()

    def test_an_invite_cannot_make_the_first_account(self, store):
        from cvscan.store import NoAdmin

        token = new_token()
        store.add_invite(token, "m@example.org", AccountRole.MEMBER, None, actor=CLI)
        with pytest.raises(NoAdmin):
            store.accept_invite(token, "M", hash_password(PASSWORD))
        assert not store.has_accounts()

    def test_a_made_up_invite_costs_no_password_hash(self, store, monkeypatch):
        _account(store, "admin@example.org", AccountRole.ADMIN)
        client = _client(store)
        calls = []
        monkeypatch.setattr(accounts_routes, "hash_password", lambda value: calls.append(value) or "x")
        body = {"name": "N", "password": PASSWORD}
        assert client.post("/invites/made-up/accept", json=body, headers=WEB).status_code == 404
        assert calls == []

    def test_a_sign_in_racing_a_reset_gets_no_session(self, store):
        admin = _account(store, "admin@example.org", AccountRole.ADMIN)
        user, checked = store.user_by_email(admin)
        store.set_password(user.id, hash_password("a-brand-new-password"), actor=CLI)  # the reset lands mid-check
        assert not store.open_session(user.id, "token-from-old-password", password_hash=checked)
        assert store.session_user("token-from-old-password") is None

    def test_a_password_change_cannot_overwrite_a_newer_reset(self, store):
        admin = _account(store, "admin@example.org", AccountRole.ADMIN)
        user, checked = store.user_by_email(admin)
        store.set_password(user.id, hash_password("the-reset-password"), actor=CLI)
        assert not store.set_password(user.id, hash_password("stale-change-pass"), actor=CLI, was=checked)
        assert password_matches("the-reset-password", store.user_by_email(admin)[1])

    def test_a_switched_off_account_gets_no_session(self, store):
        admin = _account(store, "admin@example.org", AccountRole.ADMIN)
        _account(store, "other@example.org", AccountRole.ADMIN)
        user, _ = store.user_by_email(admin)
        store.update_user(user.id, actor=CLI, active=False)
        assert not store.open_session(user.id, "t")

    def test_parallel_guesses_count_while_they_are_checked(self):
        throttle = accounts_routes.Throttle(allowed=5)
        admitted = [throttle.begin("a@example.org") == 0 for _ in range(8)]
        assert admitted.count(True) == 5
        for _ in range(5):
            throttle.finish("a@example.org", ok=False)
        assert throttle.begin("a@example.org") > 0

    def test_a_success_clears_the_count_and_its_reservation(self):
        throttle = accounts_routes.Throttle(allowed=2)
        assert throttle.begin("k") == 0
        throttle.finish("k", ok=False)
        assert throttle.begin("k") == 0
        throttle.finish("k", ok=True)
        assert throttle.begin("k") == 0 and throttle.begin("k") == 0

    def test_accepting_an_invite_opens_a_session_only_for_the_hash_it_set(self, store, monkeypatch):
        """A reset landing between making the account and opening its session wins."""
        _account(store, "admin@example.org", AccountRole.ADMIN)
        client = _client(store)
        admin = _session(client, "admin@example.org")
        token = client.post("/invites", json={"email": "n@example.org"}, headers=admin).json()["token"]
        original = store.accept_invite

        def accept_then_reset(*args, **kwargs):
            user = original(*args, **kwargs)
            store.set_password(user.id, hash_password("reset-by-an-admin"), actor=CLI)
            return user

        monkeypatch.setattr(store, "accept_invite", accept_then_reset)
        body = {"name": "N", "password": PASSWORD}
        assert client.post(f"/invites/{token}/accept", json=body, headers=WEB).status_code == 409


class TestConceptualReview:
    """Each test pins one finding of the conceptual review (gpt-6.3-astra, gemini-4-carbon, gpt-6.1-sol)."""

    @pytest.fixture
    def admin(self, store) -> str:
        return _account(store, "admin@example.org", AccountRole.ADMIN)

    def test_the_token_alone_is_not_the_service(self, store, admin):
        """A web server left on an old version sends the token and no marker: it gets nothing."""
        client = _client(store, token=TOKEN)
        bare = {"Authorization": f"Bearer {TOKEN}"}
        assert client.get("/candidates", headers=bare).status_code == 401
        assert client.get("/users", headers=bare).status_code == 401

    def test_saying_service_without_a_configured_token_is_anonymous(self, store, admin):
        assert _client(store).get("/candidates", headers={"X-Cvscan-Via": "service"}).status_code == 401

    def test_an_install_that_requires_accounts_refuses_an_empty_database(self, store, monkeypatch):
        """Checked before routing, so the schema pages and unknown paths are refused too."""
        monkeypatch.setenv("CVSCAN_ACCOUNTS", "required")
        monkeypatch.setenv("CVSCAN_DB", str(store.path))
        get_settings.cache_clear()
        client = TestClient(app)
        for method, path in [
            ("GET", "/candidates"),
            ("POST", "/invites"),
            ("GET", "/openapi.json"),
            ("GET", "/nope"),
            ("POST", "/health"),
        ]:
            response = client.request(method, path, headers=WEB)
            assert response.status_code == 503, (method, path)
            assert response.headers["cache-control"] == "private, no-store"
        assert client.get("/health").status_code == 200
        assert client.get("/auth/status").status_code == 200
        _account(store, "admin@example.org", AccountRole.ADMIN)
        assert client.get("/openapi.json").status_code == 200

    def test_cvscan_accounts_rejects_a_typo(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_ACCOUNTS", "requird")
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="CVSCAN_ACCOUNTS"):
            get_settings()

    def test_responses_are_private_by_default(self, store, admin):
        client = _client(store)
        response = client.get("/me", headers=_session(client, admin))
        assert response.headers["cache-control"] == "private, no-store"

    def test_a_reset_link_sets_a_new_password_and_ends_sessions(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        client = _client(store)
        ours, theirs = _session(client, admin), _session(client, member)
        user_id = client.get("/me", headers=theirs).json()["id"]
        made = client.post(f"/users/{user_id}/reset", headers=ours)
        assert made.status_code == 201
        token = made.json()["token"]
        peek = client.get(f"/invites/{token}", headers=WEB).json()
        assert peek["kind"] == "reset" and peek["email"] == member and peek["name"] == "m"
        accepted = client.post(f"/invites/{token}/accept", json={"password": "a-fresh-password"}, headers=WEB)
        assert accepted.status_code == 200
        assert accepted.json()["user"]["id"] == user_id
        assert client.get("/me", headers=theirs).status_code == 401
        again = client.post("/auth/signin", json={"email": member, "password": "a-fresh-password"}, headers=WEB)
        assert again.status_code == 200
        assert client.post(f"/invites/{token}/accept", json={"password": "a-third-password"}).status_code == 404

    def test_a_new_reset_link_replaces_the_old_one(self, store, admin):
        user_id = store.user_by_email(admin)[0].id
        first, second = new_token(), new_token()
        store.add_reset(first, user_id, actor=CLI)
        store.add_reset(second, user_id, actor=CLI)
        assert store.invite(first) is None and store.invite(second) is not None

    def test_an_invite_still_needs_a_name(self, store, admin):
        client = _client(store)
        token = client.post("/invites", json={"email": "n@example.org"}, headers=_session(client, admin)).json()[
            "token"
        ]
        assert client.post(f"/invites/{token}/accept", json={"password": PASSWORD}, headers=WEB).status_code == 422

    def test_email_and_name_change_keep_the_id(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        client = _client(store)
        ours = _session(client, admin)
        user_id = store.user_by_email(member)[0].id
        body = {"email": "M.New@Example.org", "name": "Maryam New"}
        changed = client.patch(f"/users/{user_id}", json=body, headers=ours).json()
        assert changed["id"] == user_id and changed["email"] == "m.new@example.org" and changed["name"] == "Maryam New"
        assert client.post("/auth/signin", json={"email": "m.new@example.org", "password": PASSWORD}).status_code == 200
        taken = client.patch(f"/users/{user_id}", json={"email": admin}, headers=ours)
        assert taken.status_code == 409
        with pytest.raises(EmailTaken):
            store.update_user(user_id, actor=CLI, email=admin)

    def test_every_account_change_is_in_the_history(self, store, admin):
        client = _client(store)
        ours = _session(client, admin)
        admin_id = store.user_by_email(admin)[0].id
        made = client.post("/invites", json={"email": "n@example.org"}, headers=ours).json()
        accepted = client.post(f"/invites/{made['token']}/accept", json={"name": "N", "password": PASSWORD})
        new_id = accepted.json()["user"]["id"]
        client.patch(f"/users/{new_id}", json={"role": "staff"}, headers=ours)
        client.post(f"/users/{new_id}/reset", headers=ours)
        events = client.get("/account-events", headers=ours).json()
        actions = [event["action"] for event in reversed(events)]
        assert actions == ["user.created", "invite.created", "user.created", "user.changed", "reset.created"]
        first, changed = events[-1], events[1]
        assert first["actor_kind"] == "cli"
        assert changed["actor_id"] == admin_id and changed["detail"] == {"role": ["member", "staff"]}
        assert changed["target_name"] == "N"

    def test_the_history_never_holds_a_secret(self, store, admin):
        client = _client(store)
        ours = _session(client, admin)
        token = client.post("/invites", json={"email": "n@example.org"}, headers=ours).json()["token"]
        client.post(f"/invites/{token}/accept", json={"name": "N", "password": PASSWORD})
        dump = repr(store.account_events())
        assert token not in dump and PASSWORD not in dump and "scrypt$" not in dump

    def test_staff_cannot_withdraw_an_admins_reset_link(self, store, admin):
        staff = _account(store, "s@example.org", AccountRole.STAFF)
        client = _client(store)
        ours, theirs = _session(client, admin), _session(client, staff)
        admin_id = store.user_by_email(admin)[0].id
        link = client.post(f"/users/{admin_id}/reset", headers=ours).json()
        assert client.delete(f"/invites/{link['id']}", headers=theirs).status_code == 403
        invite = client.post("/invites", json={"email": "n@example.org"}, headers=ours).json()
        assert client.delete(f"/invites/{invite['id']}", headers=theirs).status_code == 200

    def test_a_reset_link_shows_the_accounts_current_email(self, store, admin):
        member = _account(store, "m@example.org", AccountRole.MEMBER)
        user_id = store.user_by_email(member)[0].id
        token = new_token()
        store.add_reset(token, user_id, actor=CLI)
        store.update_user(user_id, actor=CLI, email="m.new@example.org")
        assert store.invite(token)["email"] == "m.new@example.org"
        assert [one["email"] for one in store.invites()] == ["m.new@example.org"]

    def test_demo_refusals_are_private_too(self, store, monkeypatch):
        monkeypatch.setenv("CVSCAN_DEMO", "1")
        get_settings.cache_clear()
        response = TestClient(app).post("/candidates", json={})
        assert response.status_code == 403
        assert response.headers["cache-control"] == "private, no-store"
