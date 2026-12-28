"""Single sign-on with one OpenID Connect provider: an extra way into an existing account.

This module talks to the provider and decides whether what came back proves an identity. It never
decides whose account that is: `cvscan.store` links `(issuer, subject)` pairs to accounts, and only a
signed-in person, an invite or a reset link (an admin's logged action) makes a link. The email the
provider sends is for showing, never for matching.

The flow is the authorization code flow with PKCE (S256), `state` and `nonce`, for a confidential
client whose secret stays in the API's environment. See docs/design/hiring-workflow.md, "Step 5c".
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

#: Scopes asked for: an identity, and an email and name to show beside it.
SCOPES = "openid email profile"
#: Where the provider sends the browser back, under `CVSCAN_PUBLIC_URL`.
CALLBACK_PATH = "/api/sso/callback"
#: Signature algorithms an ID token may use. Never `none`, never HMAC: an HMAC key would be the
#: client secret, which is not a proof the provider signed anything.
ALLOWED_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
#: Clock difference tolerated on `exp`, `iat` and `nbf`.
LEEWAY_SECONDS = 60
#: How long a discovery document is trusted before it is fetched again.
DISCOVERY_TTL = 60 * 60
#: An ID token signed by a key id we do not know fetches the keys again, at most this often.
KEYS_REFRESH_SECONDS = 60
#: Every call to the provider gives up after this long.
TIMEOUT_SECONDS = 10.0
#: The longest a whole call to the provider may take, however its bytes trickle in.
DEADLINE_SECONDS = 20.0
#: The most of a provider's answer read.
MAX_RESPONSE_BYTES = 1 << 20


class SsoMisconfigured(ValueError):
    """The OIDC settings are incomplete or unsafe. Raised at start, so the API does not boot."""


class SsoError(Exception):
    """A sign-in through the provider did not prove an identity.

    `code` is one of a fixed set the web app words for people; `reason` is for the log only and may
    carry the provider's own text, which is never shown.
    """

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason


#: The provider could not be reached or answered with something unusable.
UNREACHABLE = "provider_unreachable"
#: The provider refused the code (expired, used, or not ours).
REFUSED = "provider_refused"
#: What came back does not prove an identity: bad signature, wrong issuer or audience, old, replayed.
INVALID = "token_invalid"


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _safe_url(url: str, what: str) -> str:
    """`url` if it is https, or http on loopback (for a provider run locally to test against)."""
    parts = urlsplit(url)
    try:
        parts.port  # noqa: B018 -- reading it is what checks it
    except ValueError as exc:
        raise SsoMisconfigured(f"{what} has an unusable port: {url!r}") from exc
    if not parts.hostname or parts.username or parts.password or parts.fragment:
        raise SsoMisconfigured(f"{what} must be a plain URL, not {url!r}")
    if parts.scheme == "https" or (parts.scheme == "http" and _loopback(parts.hostname)):
        return url
    raise SsoMisconfigured(f"{what} must use https (http only on this machine), not {url!r}")


@dataclass(frozen=True, slots=True)
class SsoSettings:
    issuer: str
    client_id: str
    client_secret: str
    #: What the button says after "Continue with".
    label: str
    #: Where people reach the web app, without a trailing slash.
    public_url: str

    @property
    def redirect_uri(self) -> str:
        return self.public_url + CALLBACK_PATH

    def __repr__(self) -> str:  # the secret never reaches a log or a traceback
        return f"SsoSettings(issuer={self.issuer!r}, client_id={self.client_id!r}, label={self.label!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SsoSettings | None:
        """The settings, None when SSO is not set up at all, or `SsoMisconfigured` when it half is."""
        env = os.environ if env is None else env

        def get(name: str) -> str:
            return (env.get(name) or "").strip()

        secret = get("CVSCAN_OIDC_CLIENT_SECRET")
        secret_file = get("CVSCAN_OIDC_CLIENT_SECRET_FILE")
        if secret and secret_file:
            raise SsoMisconfigured("set CVSCAN_OIDC_CLIENT_SECRET or CVSCAN_OIDC_CLIENT_SECRET_FILE, not both")
        if secret_file:
            try:
                secret = Path(secret_file).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise SsoMisconfigured(f"CVSCAN_OIDC_CLIENT_SECRET_FILE cannot be read: {exc.strerror}") from exc
            if not secret:
                raise SsoMisconfigured("CVSCAN_OIDC_CLIENT_SECRET_FILE is empty")
        values = {
            "CVSCAN_OIDC_ISSUER": get("CVSCAN_OIDC_ISSUER"),
            "CVSCAN_OIDC_CLIENT_ID": get("CVSCAN_OIDC_CLIENT_ID"),
            "CVSCAN_OIDC_CLIENT_SECRET": secret,
            "CVSCAN_PUBLIC_URL": get("CVSCAN_PUBLIC_URL"),
        }
        # Any of them set, the label included, means single sign-on was meant: half of it stops the
        # start rather than quietly leaving the button off.
        if not any(values.values()) and not get("CVSCAN_OIDC_LABEL"):
            return None
        if missing := [name for name, value in values.items() if not value]:
            raise SsoMisconfigured("single sign-on needs " + ", ".join(missing))
        issuer = _safe_url(values["CVSCAN_OIDC_ISSUER"], "CVSCAN_OIDC_ISSUER")
        if urlsplit(issuer).query:
            # OIDC Discovery 3: an issuer has no query; discovery hangs off its path.
            raise SsoMisconfigured("CVSCAN_OIDC_ISSUER must not have a query")
        public = _safe_url(values["CVSCAN_PUBLIC_URL"], "CVSCAN_PUBLIC_URL").rstrip("/")
        if urlsplit(public).query:
            raise SsoMisconfigured("CVSCAN_PUBLIC_URL must not have a query")
        label = get("CVSCAN_OIDC_LABEL") or urlsplit(issuer).hostname or "single sign-on"
        return cls(
            issuer=issuer,
            client_id=values["CVSCAN_OIDC_CLIENT_ID"],
            client_secret=secret,
            label=label[:60],
            public_url=public,
        )


def _oauth_error(body: bytes) -> str:
    """The `error` and `error_description` of an OAuth error answer, or that it had none."""
    try:
        value = json.loads(body)
    except ValueError:
        return "no OAuth error object"
    if not isinstance(value, dict):
        return "no OAuth error object"
    error = str(value.get("error", ""))[:100]
    description = str(value.get("error_description", ""))[:200]
    return f"{error}: {description}" if description else error or "no OAuth error object"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class Pending:
    """The secrets of one sign-in attempt, made at its start and kept by the store until it ends."""

    state: str
    nonce: str
    verifier: str

    @classmethod
    def new(cls) -> Pending:
        return cls(state=secrets.token_urlsafe(32), nonce=secrets.token_urlsafe(32), verifier=secrets.token_urlsafe(48))

    @property
    def challenge(self) -> str:
        return _b64url(hashlib.sha256(self.verifier.encode("ascii")).digest())


@dataclass(frozen=True, slots=True)
class Identity:
    """Who the provider says signed in. `issuer` and `subject` are the identity; the rest is shown."""

    issuer: str
    subject: str
    email: str | None
    name: str | None


class Provider:
    """One OIDC provider: its discovery document and keys, cached, and the two calls a sign-in makes.

    Thread-safe: the API serves requests on several threads.
    """

    def __init__(
        self,
        settings: SsoSettings,
        *,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
        deadline: float = DEADLINE_SECONDS,
    ) -> None:
        self.settings = settings
        # Given a client (tests), every call uses it. Otherwise each call has a client of its own,
        # which the deadline can close from another thread, ending a read that is stalled however
        # slowly the bytes come.
        self._client = client
        self._clock = clock
        self._deadline = deadline
        self._lock = threading.Lock()
        # Held while the keys are fetched, so callers that need them at once wait for one fetch.
        self._refreshing = threading.Lock()
        self._keys_tried_at = float("-inf")
        self._keys_failure: SsoError | None = None
        self._discovery: dict[str, Any] | None = None
        self._discovered_at = 0.0
        self._keys: list[dict[str, Any]] | None = None
        self._keys_at = float("-inf")

    # The provider's documents

    def _get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self._json(self._send("GET", url, **kwargs))

    def _send(self, method: str, url: str, **kwargs: Any) -> tuple[int, bytes]:
        """One call to the provider, bounded three ways: httpx's timeout on each wait, a size cap,
        and an absolute deadline on the whole call. The deadline is checked on every raw read (so
        compressed bytes that decode to nothing still count) and, with a client of our own, enforced
        by closing it from a timer, which ends a read stalled in the headers too."""
        client = self._client or httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)
        timer = threading.Timer(self._deadline, client.close) if self._client is None else None
        give_up = time.monotonic() + self._deadline
        headers = {**kwargs.pop("headers", {}), "Accept-Encoding": "identity"}
        try:
            if timer is not None:
                timer.daemon = True
                timer.start()
            with client.stream(method, url, headers=headers, **kwargs) as response:
                encoding = response.headers.get("content-encoding", "identity").strip().lower()
                if encoding not in ("", "identity"):
                    raise SsoError(UNREACHABLE, f"{url} answered {encoding}-encoded, though asked not to")
                body = bytearray()
                try:
                    for chunk in response.iter_raw():
                        body += chunk
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise SsoError(UNREACHABLE, f"{url} answered with more than {MAX_RESPONSE_BYTES} bytes")
                        if time.monotonic() > give_up:
                            raise SsoError(UNREACHABLE, f"{url} took longer than {self._deadline:.0f} s to answer")
                except httpx.StreamConsumed:
                    # A body already in memory (a transport that is not the network): nothing left
                    # to wait for, only the size to check.
                    body = bytearray(response.content)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise SsoError(
                            UNREACHABLE, f"{url} answered with more than {MAX_RESPONSE_BYTES} bytes"
                        ) from None
                return response.status_code, bytes(body)
        except (httpx.HTTPError, RuntimeError) as exc:
            # A client closed by the deadline mid-call surfaces as an httpx error or RuntimeError.
            if time.monotonic() > give_up:
                raise SsoError(UNREACHABLE, f"{url} took longer than {self._deadline:.0f} s to answer") from exc
            raise SsoError(UNREACHABLE, f"{url}: {type(exc).__name__}: {exc}") from exc
        finally:
            if timer is not None:
                timer.cancel()
                client.close()

    @staticmethod
    def _json(answer: tuple[int, bytes], url: str = "") -> dict[str, Any]:
        status, body = answer
        if status != 200:
            raise SsoError(UNREACHABLE, f"{url} answered HTTP {status}")
        try:
            value = json.loads(body)
        except ValueError as exc:
            raise SsoError(UNREACHABLE, f"{url} did not answer with JSON") from exc
        if not isinstance(value, dict):
            raise SsoError(UNREACHABLE, f"{url} did not answer with a JSON object")
        return value

    def discovery(self) -> dict[str, Any]:
        """The provider's discovery document, checked: same issuer, endpoints on safe URLs."""
        with self._lock:
            if self._discovery is not None and self._clock() - self._discovered_at < DISCOVERY_TTL:
                return self._discovery
        url = self.settings.issuer.rstrip("/") + "/.well-known/openid-configuration"
        document = self._json(self._send("GET", url), url)
        # OIDC Discovery 4.3: the issuer in the document must be exactly the one configured, or an
        # ID token's `iss` could be checked against something the configuration never named.
        if document.get("issuer") != self.settings.issuer:
            raise SsoError(UNREACHABLE, f"discovery says issuer {document.get('issuer')!r}, not the configured one")
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = document.get(name)
            if not isinstance(value, str):
                raise SsoError(UNREACHABLE, f"discovery has no {name}")
            try:
                _safe_url(value, name)
            except SsoMisconfigured as exc:
                raise SsoError(UNREACHABLE, str(exc)) from exc
        with self._lock:
            self._discovery = document
            self._discovered_at = self._clock()
        return document

    def _key_set(self, *, refresh: bool) -> list[dict[str, Any]]:
        """The provider's published keys, as JWK objects: those held, unless they are over an hour
        old or `refresh` asks again -- at most once a minute, failed tries included, and one fetch
        for any number of callers asking at once."""
        with self._lock:
            keys, fetched_at = self._keys, self._keys_at
        if keys is not None and not refresh and self._clock() - fetched_at < DISCOVERY_TTL:
            return keys
        with self._refreshing:
            with self._lock:
                keys, tried_at, failure = self._keys, self._keys_tried_at, self._keys_failure
                if self._clock() - tried_at < KEYS_REFRESH_SECONDS:
                    # Fetched or tried a moment ago, perhaps by a caller we waited for: what that
                    # gave stands, keys or the failure, until the minute is up.
                    if keys is not None:
                        return keys
                    if failure is not None:
                        raise failure
                self._keys_tried_at = self._clock()
            try:
                url = self.discovery()["jwks_uri"]
                listed = self._json(self._send("GET", url), url).get("keys")
                if not isinstance(listed, list):
                    raise SsoError(UNREACHABLE, "the provider's key set has no keys")
            except SsoError as exc:
                with self._lock:
                    self._keys_failure = exc
                if keys is not None:
                    return keys  # the provider is down: the keys held still check what they can
                raise
            keys = [key for key in listed if isinstance(key, dict)]
            with self._lock:
                self._keys, self._keys_at, self._keys_failure = keys, self._clock(), None
            return keys

    # A sign-in

    def authorization_url(self, pending: Pending) -> str:
        """Where to send the browser to sign in at the provider."""
        endpoint = self.discovery()["authorization_endpoint"]
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.client_id,
                "redirect_uri": self.settings.redirect_uri,
                "scope": SCOPES,
                "state": pending.state,
                "nonce": pending.nonce,
                "code_challenge": pending.challenge,
                "code_challenge_method": "S256",
            }
        )
        parts = urlsplit(endpoint)
        return parts._replace(query=f"{parts.query}&{query}" if parts.query else query).geturl()

    def identify(self, code: str, pending: Pending) -> Identity:
        """Exchange the code the provider sent back and prove who signed in. `SsoError` otherwise."""
        document = self.discovery()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.settings.redirect_uri,
            "code_verifier": pending.verifier,
        }
        methods = document.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        auth: httpx.BasicAuth | None = None
        if "client_secret_basic" in methods:
            # RFC 6749 2.3.1: the id and secret are form-encoded before they are joined.
            auth = httpx.BasicAuth(
                urlencode({"": self.settings.client_id})[1:], urlencode({"": self.settings.client_secret})[1:]
            )
        elif "client_secret_post" in methods:
            form |= {"client_id": self.settings.client_id, "client_secret": self.settings.client_secret}
        else:
            raise SsoError(UNREACHABLE, f"the provider takes no client secret method cvscan offers: {methods}")
        url = document["token_endpoint"]
        status, body = self._send("POST", url, data=form, auth=auth, headers={"Accept": "application/json"})
        if status in (400, 401):
            # RFC 6749 5.2: `invalid_grant` and friends. Only the error code and description go to
            # the log -- never the raw body, which a misbehaving proxy might fill with the request.
            raise SsoError(REFUSED, f"token endpoint answered {status}: {_oauth_error(body)}")
        answer = self._json((status, body), url)
        token = answer.get("id_token")
        if not isinstance(token, str) or not token:
            raise SsoError(INVALID, "the token endpoint sent no ID token")
        return self.verify(token, pending.nonce)

    def verify(self, token: str, nonce: str) -> Identity:
        """The identity an ID token proves, after every check OIDC Core 3.1.3.7 asks of a client."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise SsoError(INVALID, f"the ID token cannot be read: {exc}") from exc
        algorithm = header.get("alg")
        advertised = self.discovery().get("id_token_signing_alg_values_supported") or ["RS256"]
        # Types checked first: a list `alg` is unhashable, and a string `advertised` would match
        # by substring.
        if (
            not isinstance(algorithm, str)
            or not isinstance(advertised, list)
            or algorithm not in ALLOWED_ALGORITHMS
            or algorithm not in advertised
        ):
            raise SsoError(INVALID, f"the ID token is signed with {algorithm!r}")
        claims = None
        for refresh in (False, True):
            # With the keys held, then -- if none fits, or the one that should does not verify (a
            # provider that rotated a key without changing its id, or publishes none) -- with the
            # keys fetched again, which `_key_set` does at most once a minute.
            key = self._find_key(header.get("kid"), algorithm, refresh=refresh)
            if key is None:
                continue
            try:
                claims = jwt.decode(
                    token,
                    key=key.key,
                    algorithms=[algorithm],
                    audience=self.settings.client_id,
                    issuer=self.settings.issuer,
                    leeway=LEEWAY_SECONDS,
                    options={"require": ["iss", "sub", "aud", "exp", "iat"], "verify_iat": True},
                )
                break
            except jwt.InvalidSignatureError as exc:
                if refresh:
                    raise SsoError(INVALID, f"the ID token does not check out: {exc}") from exc
            except jwt.PyJWTError as exc:
                raise SsoError(INVALID, f"the ID token does not check out: {exc}") from exc
        if claims is None:
            raise SsoError(INVALID, f"no published key {header.get('kid')!r} can check the ID token")
        if claims["iss"] != self.settings.issuer:
            # Compared exactly here as well, whatever the JWT library's version does.
            raise SsoError(INVALID, "the ID token names another issuer")
        audience = claims["aud"]
        if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != self.settings.client_id:
            raise SsoError(INVALID, "the ID token is for several clients and not authorised for this one")
        if "azp" in claims and claims["azp"] != self.settings.client_id:
            raise SsoError(INVALID, "the ID token was issued to another client")
        sent = claims.get("nonce")
        # Compared as bytes: `compare_digest` refuses non-ASCII strings with a TypeError.
        if not isinstance(sent, str) or not secrets.compare_digest(sent.encode(), nonce.encode()):
            raise SsoError(INVALID, "the ID token's nonce is not this sign-in's")
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise SsoError(INVALID, "the ID token has no usable subject")
        email = claims.get("email")
        name = claims.get("name")
        return Identity(
            issuer=self.settings.issuer,
            subject=subject,
            email=email.strip()[:320] if isinstance(email, str) and email.strip() else None,
            name=name.strip()[:200] if isinstance(name, str) and name.strip() else None,
        )

    def _find_key(self, kid: object, algorithm: str, *, refresh: bool) -> jwt.PyJWK | None:
        """The published signing key the header names, bound to the header's algorithm, which PyJWT
        refuses if the key's type cannot make that signature (an RSA key for ES256)."""
        usable = [
            key
            for key in self._key_set(refresh=refresh)
            if key.get("use") in (None, "sig") and key.get("alg") in (None, algorithm)
        ]
        if kid is not None:
            usable = [key for key in usable if key.get("kid") == kid]
        if len(usable) != 1:
            return None  # none, or several to choose from without a key id: guessing is not checking
        try:
            return jwt.PyJWK(usable[0], algorithm=algorithm)
        except jwt.PyJWTError:
            return None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
