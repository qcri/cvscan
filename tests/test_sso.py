"""Single sign-on: the provider checks in `cvscan.sso`, the store's links, and the API flow end to end
against a fake provider that checks PKCE, the client's credentials and the redirect URI as a real one
would."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient

from cvscan.accounts import CLI, AccountRole, hash_password
from cvscan.api import app, get_settings, get_store
from cvscan.api.deps import get_sso
from cvscan.api.routes import accounts as accounts_routes
from cvscan.api.routes.sso import local_path
from cvscan.sso import INVALID, REFUSED, UNREACHABLE, Pending, Provider, SsoError, SsoMisconfigured, SsoSettings
from cvscan.store import Store
from cvscan.store.identities import subject_tag

ISSUER = "https://idp.example.org"
CLIENT_ID = "cvscan-client"
#: Long enough to key HMAC, with characters RFC 6749 2.3.1 form-encodes (":" "/" " " "+" "%").
SECRET = "s3cret:with/odd chars+and%25-long-enough-to-key-hmac-sha256!"
PUBLIC = "https://cvscan.example.org"
PASSWORD = "correct-horse-battery"
WEB = {"X-Cvscan-Via": "web"}

SETTINGS = SsoSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=SECRET, label="Example ID", public_url=PUBLIC)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@dataclass
class FakeProvider:
    """An OIDC provider: discovery, keys, and a token endpoint that hands out ID tokens for codes it
    issued, after checking PKCE, the redirect URI and the client's credentials."""

    key: Any = field(default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048))
    kid: str = "key-1"
    issuer: str = ISSUER
    auth_methods: list[str] = field(default_factory=lambda: ["client_secret_basic"])
    algs: list[str] = field(default_factory=lambda: ["RS256"])
    codes: dict[str, dict[str, Any]] = field(default_factory=dict)
    key_fetches: int = 0
    token_calls: int = 0
    issued: int = 0
    extra_keys: list[dict[str, Any]] = field(default_factory=list)
    publish_kid: bool = True

    def jwk(self) -> dict[str, Any]:
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {**public, "use": "sig", "alg": "RS256", **({"kid": self.kid} if self.publish_kid else {})}

    def sign(self, claims: dict[str, Any], *, alg: str = "RS256", kid: str | None = None, key: Any = None) -> str:
        headers = {"kid": kid or self.kid} if self.publish_kid or kid else None
        return jwt.encode(claims, key or self.key, algorithm=alg, headers=headers)

    def claims(self, nonce: str, subject: str = "alice-123", **extra: Any) -> dict[str, Any]:
        now = int(time.time())
        return {
            "iss": self.issuer,
            "sub": subject,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "nonce": nonce,
            "email": "alice@idp.example.org",
            "name": "Alice Idp",
            **extra,
        }

    def authorize(self, url: str, *, subject: str = "alice-123", token: str | None = None, **extra: Any) -> str:
        """The person signs in at the provider: a code for what the authorization URL asked."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["response_type"] == "code" and query["client_id"] == CLIENT_ID
        assert query["code_challenge_method"] == "S256" and query["scope"] == "openid email profile"
        # The redirect URI registered at the provider, independently of what the client sends.
        assert query["redirect_uri"] == f"{PUBLIC}/api/sso/callback"
        code = f"code-{self.issued}"
        self.issued += 1
        self.codes[code] = {
            "challenge": query["code_challenge"],
            "redirect_uri": query["redirect_uri"],
            "id_token": token or self.sign(self.claims(query["nonce"], subject, **extra)),
        }
        return code

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks",
                    "token_endpoint_auth_methods_supported": self.auth_methods,
                    "id_token_signing_alg_values_supported": self.algs,
                },
            )
        if url == f"{ISSUER}/jwks":
            self.key_fetches += 1
            return httpx.Response(200, json={"keys": [self.jwk(), *self.extra_keys]})
        if url == f"{ISSUER}/token":
            self.token_calls += 1
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if "client_secret_basic" in self.auth_methods:
                scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
                # RFC 6749 2.3.1: each part form-encoded, then joined; compared as sent, so an
                # unencoded secret with ":" or "+" in it is refused.
                expected = f"{quote_plus(CLIENT_ID)}:{quote_plus(SECRET)}"
                if scheme != "Basic" or base64.b64decode(encoded).decode() != expected:
                    return httpx.Response(401, json={"error": "invalid_client"})
            elif (form.get("client_id"), form.get("client_secret")) != (CLIENT_ID, SECRET):
                return httpx.Response(401, json={"error": "invalid_client"})
            issued = self.codes.pop(form.get("code", ""), None)
            if (
                issued is None
                or form.get("grant_type") != "authorization_code"
                or form.get("redirect_uri") != issued["redirect_uri"]
                or _b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest()) != issued["challenge"]
            ):
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200, json={"access_token": "x", "token_type": "Bearer", "id_token": issued["id_token"]}
            )
        return httpx.Response(404)


@pytest.fixture
def idp() -> FakeProvider:
    return FakeProvider()


def _provider(idp: FakeProvider, settings: SsoSettings = SETTINGS, **kwargs: Any) -> Provider:
    return Provider(settings, client=httpx.Client(transport=httpx.MockTransport(idp)), **kwargs)


# Settings


class TestSettings:
    def test_nothing_set_is_no_sso(self):
        assert SsoSettings.from_env({}) is None
        assert SsoSettings.from_env({"CVSCAN_OIDC_ISSUER": " ", "CVSCAN_OIDC_LABEL": ""}) is None

    def test_half_set_stops_with_what_is_missing(self):
        with pytest.raises(SsoMisconfigured, match="CVSCAN_OIDC_CLIENT_SECRET, CVSCAN_PUBLIC_URL"):
            SsoSettings.from_env({"CVSCAN_OIDC_ISSUER": ISSUER, "CVSCAN_OIDC_CLIENT_ID": CLIENT_ID})
        for alone in ({"CVSCAN_PUBLIC_URL": PUBLIC}, {"CVSCAN_OIDC_LABEL": "QCRI"}):
            with pytest.raises(SsoMisconfigured, match="CVSCAN_OIDC_ISSUER"):
                SsoSettings.from_env(alone)

    @pytest.mark.parametrize(
        "issuer",
        ["https://idp.example.org:not-a-port", "https://idp.example.org:99999", "https://idp.example.org/t?x=1"],
    )
    def test_an_unusable_issuer_stops_the_start(self, issuer):
        env = {
            "CVSCAN_OIDC_ISSUER": issuer,
            "CVSCAN_OIDC_CLIENT_ID": CLIENT_ID,
            "CVSCAN_OIDC_CLIENT_SECRET": SECRET,
            "CVSCAN_PUBLIC_URL": PUBLIC,
        }
        with pytest.raises(SsoMisconfigured):
            SsoSettings.from_env(env)

    @pytest.mark.parametrize(
        "issuer", ["http://idp.example.org", "ftp://idp.example.org", "https://u:p@idp.example.org"]
    )
    def test_an_unsafe_issuer_is_refused(self, issuer):
        env = {
            "CVSCAN_OIDC_ISSUER": issuer,
            "CVSCAN_OIDC_CLIENT_ID": CLIENT_ID,
            "CVSCAN_OIDC_CLIENT_SECRET": SECRET,
            "CVSCAN_PUBLIC_URL": PUBLIC,
        }
        with pytest.raises(SsoMisconfigured):
            SsoSettings.from_env(env)

    def test_loopback_http_is_allowed_for_testing(self):
        env = {
            "CVSCAN_OIDC_ISSUER": "http://127.0.0.1:9000",
            "CVSCAN_OIDC_CLIENT_ID": CLIENT_ID,
            "CVSCAN_OIDC_CLIENT_SECRET": SECRET,
            "CVSCAN_PUBLIC_URL": "http://localhost:3000/",
        }
        settings = SsoSettings.from_env(env)
        assert settings is not None
        assert settings.redirect_uri == "http://localhost:3000/api/sso/callback"
        assert settings.label == "127.0.0.1"

    def test_secret_from_a_file_and_never_in_repr(self, tmp_path):
        secret_file = tmp_path / "secret"
        secret_file.write_text(SECRET + "\n")
        env = {
            "CVSCAN_OIDC_ISSUER": ISSUER,
            "CVSCAN_OIDC_CLIENT_ID": CLIENT_ID,
            "CVSCAN_OIDC_CLIENT_SECRET_FILE": str(secret_file),
            "CVSCAN_PUBLIC_URL": PUBLIC,
            "CVSCAN_OIDC_LABEL": "QCRI account",
        }
        settings = SsoSettings.from_env(env)
        assert settings is not None and settings.client_secret == SECRET and settings.label == "QCRI account"
        assert SECRET not in repr(settings)
        with pytest.raises(SsoMisconfigured, match="not both"):
            SsoSettings.from_env({**env, "CVSCAN_OIDC_CLIENT_SECRET": "x"})


# The provider checks


class TestProvider:
    def _identify(self, idp: FakeProvider, provider: Provider | None = None, **authorize: Any):
        provider = provider or _provider(idp)
        pending = Pending.new()
        code = idp.authorize(provider.authorization_url(pending), **authorize)
        return provider.identify(code, pending)

    def test_a_good_sign_in_proves_issuer_and_subject(self, idp):
        identity = self._identify(idp)
        assert (identity.issuer, identity.subject) == (ISSUER, "alice-123")
        assert identity.email == "alice@idp.example.org" and identity.name == "Alice Idp"

    def test_client_secret_post_when_basic_is_not_offered(self, idp):
        idp.auth_methods = ["client_secret_post"]
        assert self._identify(idp).subject == "alice-123"

    def test_a_wrong_verifier_is_refused_by_the_provider(self, idp):
        provider = _provider(idp)
        pending = Pending.new()
        code = idp.authorize(provider.authorization_url(pending))
        with pytest.raises(SsoError) as caught:
            provider.identify(code, replace(pending, verifier=Pending.new().verifier))
        assert caught.value.code == REFUSED

    def test_a_code_is_used_once(self, idp):
        provider = _provider(idp)
        pending = Pending.new()
        code = idp.authorize(provider.authorization_url(pending))
        provider.identify(code, pending)
        with pytest.raises(SsoError) as caught:
            provider.identify(code, pending)
        assert caught.value.code == REFUSED

    @pytest.mark.parametrize(
        "extra",
        [
            {"nonce": "someone-elses"},
            {"aud": "another-client"},
            {"iss": "https://evil.example.org"},
            {"exp": int(time.time()) - 3600},
            {"iat": int(time.time()) + 3600},
            {"aud": [CLIENT_ID, "another-client"]},
            {"aud": [CLIENT_ID, "another-client"], "azp": "another-client"},
            {"azp": "another-client"},
            {"sub": ""},
        ],
    )
    def test_a_token_that_does_not_check_out_is_refused(self, idp, extra):
        provider = _provider(idp)
        pending = Pending.new()
        url = provider.authorization_url(pending)
        claims = idp.claims(pending.nonce) | extra
        code = idp.authorize(url, token=idp.sign(claims))
        with pytest.raises(SsoError) as caught:
            provider.identify(code, pending)
        assert caught.value.code == INVALID

    def test_several_audiences_with_azp_ours_is_accepted(self, idp):
        assert self._identify(idp, aud=[CLIENT_ID, "other"], azp=CLIENT_ID).subject == "alice-123"

    def test_unsigned_and_hmac_tokens_are_refused_even_when_advertised(self, idp):
        idp.algs = ["RS256", "HS256", "none"]
        provider = _provider(idp)
        for token in (
            jwt.encode(idp.claims("n"), None, algorithm="none"),
            # HMAC keyed with the client secret: anyone holding the secret could mint these.
            jwt.encode(idp.claims("n"), SECRET, algorithm="HS256", headers={"kid": idp.kid}),
        ):
            with pytest.raises(SsoError) as caught:
                provider.verify(token, "n")
            assert caught.value.code == INVALID

    def test_an_algorithm_the_provider_does_not_advertise_is_refused(self, idp):
        other = ec.generate_private_key(ec.SECP256R1())
        public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(other.public_key()))
        idp.extra_keys = [{**public, "kid": "ec-1", "use": "sig", "alg": "ES256"}]
        token = idp.sign(idp.claims("n"), alg="ES256", key=other, kid="ec-1")
        with pytest.raises(SsoError, match="signed with 'ES256'"):
            _provider(idp).verify(token, "n")
        # Advertised, the same token and key are accepted: the advertisement was the only difference.
        idp.algs = ["RS256", "ES256"]
        assert _provider(idp).verify(token, "n").subject == "alice-123"

    def test_a_key_rotated_without_an_id_is_fetched_again(self, idp):
        idp.publish_kid = False
        now = [1000.0]
        provider = _provider(idp, clock=lambda: now[0])
        assert provider.verify(idp.sign(idp.claims("n")), "n").subject == "alice-123"
        idp.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now[0] += 61
        assert provider.verify(idp.sign(idp.claims("n")), "n").subject == "alice-123"
        assert idp.key_fetches == 2

    def test_keys_are_fetched_again_after_an_hour(self, idp):
        now = [1000.0]
        provider = _provider(idp, clock=lambda: now[0])
        provider.verify(idp.sign(idp.claims("n")), "n")
        now[0] += 3601
        provider.verify(idp.sign(idp.claims("n")), "n")
        assert idp.key_fetches == 2

    def test_an_endpoint_with_its_own_query_keeps_it(self, idp):
        provider = _provider(idp)
        provider.discovery()["authorization_endpoint"] = f"{ISSUER}/authorize?tenant=x"
        query = parse_qs(urlsplit(provider.authorization_url(Pending.new())).query)
        assert query["tenant"] == ["x"] and query["response_type"] == ["code"]

    def test_a_token_signed_by_another_key_is_refused(self, idp):
        provider = _provider(idp)
        stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with pytest.raises(SsoError) as caught:
            provider.verify(idp.sign(idp.claims("n"), key=stranger), "n")
        assert caught.value.code == INVALID

    def test_a_rotated_key_is_fetched_but_not_more_than_once_a_minute(self, idp):
        now = [1000.0]
        provider = _provider(idp, clock=lambda: now[0])
        assert self._identify(idp, provider).subject == "alice-123"
        assert idp.key_fetches == 1
        idp.key, idp.kid = rsa.generate_private_key(public_exponent=65537, key_size=2048), "key-2"
        # Within the minute: the new key id is not fetched again, so the token cannot be checked yet.
        with pytest.raises(SsoError):
            provider.verify(idp.sign(idp.claims("n")), "n")
        assert idp.key_fetches == 1
        now[0] += 61
        assert provider.verify(idp.sign(idp.claims("n")), "n").subject == "alice-123"
        assert idp.key_fetches == 2

    def test_a_discovery_document_naming_another_issuer_is_refused(self, idp):
        idp.issuer = "https://elsewhere.example.org"
        with pytest.raises(SsoError) as caught:
            _provider(idp).authorization_url(Pending.new())
        assert caught.value.code == UNREACHABLE

    def test_an_unreachable_provider_is_reported_as_such(self):
        def down(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        provider = Provider(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(down)))
        with pytest.raises(SsoError) as caught:
            provider.authorization_url(Pending.new())
        assert caught.value.code == UNREACHABLE


def test_where_to_go_after_is_always_on_this_site():
    assert local_path("/cases/abc?x=1") == "/cases/abc?x=1"
    for bad in (
        "//evil.example.org",
        "/\\evil.example.org",
        "https://evil.example.org",
        "evil",
        "",
        None,
        "/a b",
        "/a/..//evil.example.org",
        "/a/%2E%2E//evil.example.org",
        "/./x",
    ):
        assert local_path(bad) == "/"


# Through the API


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
    store = Store(tmp_path / "sso.db")
    store.add_user("admin@example.org", "Admin", AccountRole.ADMIN, hash_password(PASSWORD), actor=CLI)
    return store


@pytest.fixture
def client(store, idp) -> TestClient:
    settings = get_settings()
    provider = _provider(idp)
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path, api_token=None)
    app.dependency_overrides[get_sso] = lambda: provider
    return TestClient(app)


def _session(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    response = client.post("/auth/signin", json={"email": email, "password": password}, headers=WEB)
    assert response.status_code == 200, response.text
    return {**WEB, "X-Cvscan-Session": response.json()["token"]}


def _sso(
    client: TestClient,
    idp: FakeProvider,
    purpose: str = "signin",
    *,
    headers: dict[str, str] | None = None,
    subject: str = "alice-123",
    next_path: str | None = None,
    link_token: str | None = None,
    binding: str | None = None,
):
    """Start, sign in at the fake provider, and finish: the finish response."""
    started = client.post(
        "/auth/sso/start",
        json={"purpose": purpose, "next": next_path, "link_token": link_token},
        headers=headers or WEB,
    )
    assert started.status_code == 200, started.text
    url = started.json()["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    code = idp.authorize(url, subject=subject)
    return client.post(
        "/auth/sso/finish",
        json={"state": state, "code": code, "binding": binding or started.json()["binding"]},
        headers=WEB,
    )


def _link(store: Store, email: str, subject: str = "alice-123") -> str:
    user = store.user_by_email(email)
    assert user is not None
    store.link_identity(user[0].id, ISSUER, subject, None, actor=CLI)
    return user[0].id


def _code(response: httpx.Response) -> str:
    return response.json()["detail"]["code"]


class TestApiSignIn:
    def test_status_names_the_provider_only_with_accounts(self, client, store, tmp_path, idp):
        assert client.get("/auth/status").json() == {"accounts": True, "sso": "Example ID"}
        empty = Store(tmp_path / "empty.db")
        app.dependency_overrides[get_store] = lambda: empty
        assert client.get("/auth/status").json() == {"accounts": False, "sso": None}
        assert client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB).status_code == 404

    def test_a_linked_login_signs_in(self, client, store, idp):
        _link(store, "admin@example.org")
        finished = _sso(client, idp, next_path="/cases")
        assert finished.status_code == 200, finished.text
        body = finished.json()
        assert body["outcome"] == "signed_in" and body["next"] == "/cases"
        me = client.get("/me", headers={**WEB, "X-Cvscan-Session": body["token"]})
        assert me.json()["email"] == "admin@example.org"
        login = store.identities()[0]
        assert login["email"] == "alice@idp.example.org" and login["last_used_at"]

    def test_an_unlinked_login_is_refused_even_when_the_email_matches(self, client, store, idp):
        store.add_user("alice@idp.example.org", "Alice", AccountRole.MEMBER, hash_password(PASSWORD), actor=CLI)
        users = len(store.users())
        finished = _sso(client, idp)
        assert finished.status_code == 400 and _code(finished) == "not_linked"
        assert len(store.users()) == users and store.identities() == []

    def test_a_switched_off_account_cannot_sign_in(self, client, store, idp):
        member = store.add_user("m@example.org", "M", AccountRole.MEMBER, hash_password(PASSWORD), actor=CLI)
        _link(store, "m@example.org")
        store.update_user(member.id, actor=CLI, active=False)
        assert _code(_sso(client, idp)) == "account_off"

    def test_a_callback_in_another_browser_does_nothing_and_uses_the_attempt(self, client, store, idp):
        _link(store, "admin@example.org")
        started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB)
        url = started.json()["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        code = idp.authorize(url)
        wrong = client.post(
            "/auth/sso/finish", json={"state": state, "code": code, "binding": "another-browser"}, headers=WEB
        )
        assert _code(wrong) == "expired"
        right = client.post(
            "/auth/sso/finish", json={"state": state, "code": code, "binding": started.json()["binding"]}, headers=WEB
        )
        assert _code(right) == "expired"
        assert idp.token_calls == 0

    def test_an_attempt_is_used_once_and_expires(self, client, store, idp):
        _link(store, "admin@example.org")
        started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB).json()
        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        code = idp.authorize(started["url"])
        body = {"state": state, "code": code, "binding": started["binding"]}
        assert client.post("/auth/sso/finish", json=body, headers=WEB).status_code == 200
        assert _code(client.post("/auth/sso/finish", json=body, headers=WEB)) == "expired"
        started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB).json()
        with store.connect() as conn:
            conn.execute("UPDATE sso_flows SET expires_at = '2000-01-01T00:00:00+00:00'")
        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        late = {"state": state, "code": idp.authorize(started["url"]), "binding": started["binding"]}
        assert _code(client.post("/auth/sso/finish", json=late, headers=WEB)) == "expired"

    def test_cancelling_at_the_provider_is_said_plainly(self, client, idp):
        started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB).json()
        state = parse_qs(urlsplit(started["url"]).query)["state"][0]
        body = {"state": state, "error": "access_denied", "binding": started["binding"]}
        assert _code(client.post("/auth/sso/finish", json=body, headers=WEB)) == "provider_cancelled"
        assert _code(client.post("/auth/sso/finish", json=body, headers=WEB)) == "expired"
        for error, code in (("consent_required", "provider_cancelled"), ("server_error", "provider_unreachable")):
            started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB).json()
            state = parse_qs(urlsplit(started["url"]).query)["state"][0]
            body = {"state": state, "error": error, "binding": started["binding"]}
            assert _code(client.post("/auth/sso/finish", json=body, headers=WEB)) == code

    def test_next_cannot_leave_the_site(self, client, store, idp):
        _link(store, "admin@example.org")
        assert _sso(client, idp, next_path="//evil.example.org").json()["next"] == "/"

    def test_an_unreachable_provider_says_so(self, client, store):
        def down(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("slow", request=request)

        provider = Provider(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(down)))
        app.dependency_overrides[get_sso] = lambda: provider
        started = client.post("/auth/sso/start", json={"purpose": "signin"}, headers=WEB)
        assert started.status_code == 502 and _code(started) == "provider_unreachable"


class TestApiLinking:
    def test_linking_from_the_account_page_then_signing_in(self, client, store, idp):
        headers = _session(client, "admin@example.org")
        finished = _sso(client, idp, "link", headers=headers, next_path="/account")
        body = finished.json()
        assert (body["outcome"], body["token"], body["next"]) == ("linked", None, "/account")
        assert body["login"] == store.identities()[0]["id"]
        mine = client.get("/me/sso", headers=headers).json()
        assert mine["label"] == "Example ID" and mine["has_password"] is True
        assert [login["email"] for login in mine["logins"]] == ["alice@idp.example.org"]
        event = next(e for e in store.account_events() if e["action"] == "identity.linked")
        assert event["detail"]["via"] == "account" and event["detail"]["subject"] == subject_tag("alice-123")
        assert "alice-123" not in json.dumps(store.account_events())
        assert _sso(client, idp).json()["outcome"] == "signed_in"

    def test_linking_needs_someone_signed_in(self, client):
        started = client.post("/auth/sso/start", json={"purpose": "link"}, headers=WEB)
        assert started.status_code == 401 and _code(started) == "incomplete"

    def test_a_login_linked_to_someone_else_is_not_moved(self, client, store, idp):
        store.add_user("b@example.org", "B", AccountRole.STAFF, hash_password(PASSWORD), actor=CLI)
        _link(store, "b@example.org")
        headers = _session(client, "admin@example.org")
        assert _code(_sso(client, idp, "link", headers=headers)) == "linked_elsewhere"

    def test_a_second_login_from_the_same_provider_is_refused(self, client, store, idp):
        _link(store, "admin@example.org", subject="first")
        headers = _session(client, "admin@example.org")
        assert _code(_sso(client, idp, "link", headers=headers, subject="second")) == "already_linked"

    def test_unlinking_your_own_keeps_this_session_and_ends_the_others(self, client, store, idp):
        _link(store, "admin@example.org")
        here, elsewhere = _session(client, "admin@example.org"), _session(client, "admin@example.org")
        login = client.get("/me/sso", headers=here).json()["logins"][0]
        assert client.delete(f"/me/sso/{login['id']}", headers=here).status_code == 200
        assert client.get("/me", headers=here).status_code == 200
        assert client.get("/me", headers=elsewhere).status_code == 401
        assert store.identities() == []

    def test_no_one_unlinks_their_only_way_in(self, client, store, idp):
        token = store.add_invite("tok-1", "new@example.org", AccountRole.MEMBER, None, actor=CLI)
        assert token
        finished = _sso(client, idp, "invite", link_token="tok-1")
        headers = {**WEB, "X-Cvscan-Session": finished.json()["token"]}
        login = client.get("/me/sso", headers=headers).json()["logins"][0]
        assert client.delete(f"/me/sso/{login['id']}", headers=headers).status_code == 409
        assert len(store.identities()) == 1

    def test_an_admin_unlinks_and_every_session_ends(self, client, store, idp):
        member = store.add_user("m@example.org", "M", AccountRole.MEMBER, hash_password(PASSWORD), actor=CLI)
        _link(store, "m@example.org")
        theirs = _session(client, "m@example.org")
        admin = _session(client, "admin@example.org")
        logins = client.get("/identities", headers=admin).json()
        assert [login["user_id"] for login in logins] == [member.id]
        assert client.get("/identities", headers=theirs).status_code == 403
        store.add_user("staff@example.org", "S", AccountRole.STAFF, hash_password(PASSWORD), actor=CLI)
        staff = _session(client, "staff@example.org")
        assert client.get("/identities", headers=staff).status_code == 403
        assert client.delete(f"/users/{member.id}/identities/x", headers=staff).status_code == 403
        assert client.delete(f"/users/{member.id}/identities/{logins[0]['id']}", headers=theirs).status_code == 403
        assert client.delete(f"/users/{member.id}/identities/{logins[0]['id']}", headers=admin).status_code == 200
        assert client.get("/me", headers=theirs).status_code == 401
        assert any(e["action"] == "identity.unlinked" for e in store.account_events())
        assert client.delete(f"/users/{member.id}/identities/{logins[0]['id']}", headers=admin).status_code == 404


class TestApiLinks:
    def test_an_invite_makes_the_account_with_the_login_and_no_password(self, client, store, idp):
        store.add_invite("tok-1", "new@example.org", AccountRole.MEMBER, None, actor=CLI)
        finished = _sso(client, idp, "invite", link_token="tok-1")
        assert finished.status_code == 200, finished.text
        headers = {**WEB, "X-Cvscan-Session": finished.json()["token"]}
        me = client.get("/me", headers=headers).json()
        assert me["email"] == "new@example.org" and me["name"] == "Alice Idp" and me["role"] == "member"
        assert store.invite("tok-1") is None
        no_password = client.post("/auth/signin", json={"email": "new@example.org", "password": ""}, headers=WEB)
        assert no_password.status_code == 401
        changed = client.post("/me/password", json={"current": "", "new": "a-brand-new-password"}, headers=headers)
        assert changed.status_code == 409 and "reset link" in changed.json()["detail"]
        assert client.get("/me/sso", headers=headers).json()["has_password"] is False
        # Used up: the same link cannot start another.
        again = client.post("/auth/sso/start", json={"purpose": "invite", "link_token": "tok-1"}, headers=WEB)
        assert _code(again) == "link_unusable"

    def test_a_reset_link_adds_the_login_and_keeps_the_password(self, client, store, idp):
        member = store.add_user("m@example.org", "M", AccountRole.MEMBER, hash_password(PASSWORD), actor=CLI)
        store.add_reset("reset-1", member.id, actor=CLI)
        finished = _sso(client, idp, "invite", link_token="reset-1")
        assert finished.json()["user"]["id"] == member.id
        assert store.identities(member.id)[0]["issuer"] == ISSUER
        _session(client, "m@example.org")  # the password still works
        actions = [e["action"] for e in store.account_events()]
        assert "identity.linked" in actions and "reset.used" in actions

    def test_an_invite_whose_login_is_taken_makes_no_account(self, client, store, idp):
        _link(store, "admin@example.org")
        store.add_invite("tok-1", "new@example.org", AccountRole.MEMBER, None, actor=CLI)
        assert _code(_sso(client, idp, "invite", link_token="tok-1")) == "linked_elsewhere"
        assert store.user_by_email("new@example.org") is None
        assert store.invite("tok-1") is not None


def test_attempts_nobody_finished_go_with_the_daily_cleanup(store):
    for n in range(2):
        store.start_sso(
            state=f"s{n}", nonce="n", verifier="v", purpose="signin", next_path="/", binding=f"b{n}-binding-secret"
        )
    with store.connect() as conn:
        conn.execute("UPDATE sso_flows SET expires_at = '2000-01-01T00:00:00+00:00' WHERE purpose = 'signin'")
    store.start_sso(state="live", nonce="n", verifier="v", purpose="signin", next_path="/", binding="live-binding")
    with store.connect() as conn:
        # Starting one clears the lapsed ones already; put one lapsed back for the daily cleanup.
        conn.execute(
            "INSERT INTO sso_flows (state_hash, purpose, nonce, verifier, next_path, binding_hash, created_at, "
            "expires_at) VALUES ('old', 'signin', 'n', 'v', '/', 'x', '2000-01-01', '2000-01-01T00:10:00+00:00')"
        )
    store.retention_catch_up(actor=CLI)
    with store.connect() as conn:
        assert [row[0] for row in conn.execute("SELECT state_hash FROM sso_flows")] != []
        assert conn.execute("SELECT COUNT(*) FROM sso_flows WHERE state_hash = 'old'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sso_flows").fetchone()[0] == 1


def _started(client: TestClient, purpose: str, headers: dict[str, str] | None = None, **body: Any) -> dict[str, str]:
    started = client.post("/auth/sso/start", json={"purpose": purpose, **body}, headers=headers or WEB)
    assert started.status_code == 200, started.text
    url = started.json()["url"]
    return {"url": url, "state": parse_qs(urlsplit(url).query)["state"][0], "binding": started.json()["binding"]}


def _finish(client: TestClient, idp: FakeProvider, started: dict[str, str], subject: str = "alice-123"):
    code = idp.authorize(started["url"], subject=subject)
    return client.post(
        "/auth/sso/finish",
        json={"state": started["state"], "code": code, "binding": started["binding"]},
        headers=WEB,
    )


class TestApiRaces:
    def test_one_invite_started_twice_is_used_once(self, client, store, idp):
        store.add_invite("tok-1", "new@example.org", AccountRole.MEMBER, None, actor=CLI)
        first, second = _started(client, "invite", link_token="tok-1"), _started(client, "invite", link_token="tok-1")
        assert _finish(client, idp, first, subject="one").status_code == 200
        assert _code(_finish(client, idp, second, subject="two")) == "link_unusable"
        assert len(store.identities()) == 1

    def test_switched_off_between_start_and_finish(self, client, store, idp):
        member = store.add_user("m@example.org", "M", AccountRole.MEMBER, hash_password(PASSWORD), actor=CLI)
        store.add_reset("reset-1", member.id, actor=CLI)
        headers = _session(client, "m@example.org")
        link = _started(client, "link", headers=headers)
        reset = _started(client, "invite", link_token="reset-1")
        store.update_user(member.id, actor=CLI, active=False)
        assert _code(_finish(client, idp, link)) == "account_off"
        assert _code(_finish(client, idp, reset)) == "account_off"
        assert store.identities() == []
        assert store.invite("reset-1") is not None


class TestRound2:
    def test_a_link_dies_with_the_session_that_started_it(self, client, store, idp):
        headers = _session(client, "admin@example.org")
        link = _started(client, "link", headers=headers)
        assert client.post("/auth/signout", headers=headers).status_code == 200
        assert _code(_finish(client, idp, link)) == "signed_out"
        assert store.identities() == []

    def test_a_provider_dripping_bytes_is_given_up_on(self, idp):
        def drip(request: httpx.Request) -> httpx.Response:
            def body():
                for _ in range(50):
                    time.sleep(0.05)
                    yield b" "

            return httpx.Response(200, content=body())

        provider = Provider(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(drip)), deadline=0.3)
        started = time.monotonic()
        with pytest.raises(SsoError, match="took longer"):
            provider.discovery()
        assert time.monotonic() - started < 1.5

    def test_a_non_ascii_nonce_is_refused_not_a_crash(self, idp):
        with pytest.raises(SsoError) as caught:
            _provider(idp).verify(idp.sign(idp.claims("\u00e9")), "n")
        assert caught.value.code == INVALID

    def test_callers_needing_new_keys_at_once_share_one_fetch(self, idp):
        import threading

        now = [1000.0]
        provider = _provider(idp, clock=lambda: now[0])
        provider.verify(idp.sign(idp.claims("n")), "n")
        idp.key, idp.kid = rsa.generate_private_key(public_exponent=65537, key_size=2048), "key-2"
        now[0] += 61
        token = idp.sign(idp.claims("n"))
        results: list[str] = []
        threads = [
            threading.Thread(target=lambda: results.append(provider.verify(token, "n").subject)) for _ in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results == ["alice-123"] * 8
        assert idp.key_fetches == 2

    def test_a_failed_key_fetch_is_not_retried_at_once(self, idp):
        now = [1000.0]
        provider = _provider(idp, clock=lambda: now[0])
        provider.verify(idp.sign(idp.claims("n")), "n")
        idp.kid = "key-2"
        now[0] += 61
        broken = idp.__call__

        def down(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/jwks"):
                idp.key_fetches += 1
                return httpx.Response(503)
            return broken(request)

        provider._client = httpx.Client(transport=httpx.MockTransport(down))
        for _ in range(3):
            with pytest.raises(SsoError):
                provider.verify(idp.sign(idp.claims("n")), "n")
        assert idp.key_fetches == 2


class TestRound3:
    def test_an_issuer_that_is_a_prefix_of_ours_is_refused(self, idp):
        provider = _provider(idp)
        token = idp.sign(idp.claims("n", iss="https://idp.example"))
        with pytest.raises(SsoError) as caught:
            provider.verify(token, "n")
        assert caught.value.code == INVALID

    def test_a_compressed_answer_is_refused(self):
        def gzipped(request: httpx.Request) -> httpx.Response:
            assert request.headers["accept-encoding"] == "identity"
            return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"\x1f\x8b")

        provider = Provider(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(gzipped)))
        with pytest.raises(SsoError, match="gzip-encoded"):
            provider.discovery()

    def test_a_first_key_fetch_that_fails_is_not_retried_at_once(self, idp):
        now = [1000.0]
        fetches = []

        def no_keys(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/jwks"):
                fetches.append(1)
                return httpx.Response(503)
            return idp(request)

        provider = Provider(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(no_keys)), clock=lambda: now[0])
        for _ in range(3):
            with pytest.raises(SsoError):
                provider.verify(idp.sign(idp.claims("n")), "n")
        assert len(fetches) == 1
        now[0] += 61
        with pytest.raises(SsoError):
            provider.verify(idp.sign(idp.claims("n")), "n")
        assert len(fetches) == 2

    def test_a_stall_in_the_headers_on_a_real_socket_ends_at_the_deadline(self):
        import socket
        import threading

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        stop = threading.Event()

        def dribble():
            conn, _ = server.accept()
            conn.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            # Five seconds at most, so a regression fails the time check below instead of hanging.
            for _ in range(50):
                if stop.is_set():
                    break
                try:
                    conn.sendall(b"a")
                except OSError:
                    break
                time.sleep(0.1)
            conn.close()

        thread = threading.Thread(target=dribble, daemon=True)
        thread.start()
        settings = replace(SETTINGS, issuer=f"http://127.0.0.1:{port}")
        provider = Provider(settings, deadline=0.5)
        started = time.monotonic()
        try:
            with pytest.raises(SsoError) as caught:
                provider.discovery()
        finally:
            stop.set()
            server.close()
        assert time.monotonic() - started < 3
        assert caught.value.code == UNREACHABLE


def test_a_malformed_algorithm_is_refused_not_a_crash(idp):
    header = base64.urlsafe_b64encode(json.dumps({"alg": ["RS256"], "kid": idp.kid}).encode()).rstrip(b"=")
    body = base64.urlsafe_b64encode(json.dumps(idp.claims("n")).encode()).rstrip(b"=")
    token = f"{header.decode()}.{body.decode()}.c2ln"
    with pytest.raises(SsoError) as caught:
        _provider(idp).verify(token, "n")
    assert caught.value.code == INVALID
