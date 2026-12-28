"""Single sign-on: starting and finishing a sign-in at the provider, and the logins linked to accounts.

The web app carries the browser; everything that needs the client secret or decides who someone is
happens here. A failure answers 400 with `{"code": …}`, one of a fixed set the web app words for
people: the provider's own text goes to the log, never to a page. See `cvscan.sso` and
docs/design/hiring-workflow.md, "Step 5c".
"""

from __future__ import annotations

import logging
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...accounts import Actor, User, new_token
from ...sso import UNREACHABLE, Pending, Provider, SsoError
from ...store import SsoRefused
from ..access import SESSION_HEADER, PrincipalDep
from ..deps import SsoDep, StoreDep

logger = logging.getLogger(__name__)

router = APIRouter(tags=["accounts"])

#: The provider said the person declined or could not sign in there.
CANCELLED = "provider_cancelled"
#: What a provider sends when the person declined or could not finish there (OIDC Core 3.1.2.6,
#: RFC 6749 4.1.2.1), as opposed to the provider failing.
DECLINED = frozenset(
    {"access_denied", "login_required", "consent_required", "interaction_required", "account_selection_required"}
)
#: SSO is not set up, or accounts are not on.
UNAVAILABLE = "sso_unavailable"
#: Linking needs a person signed in; an invite sign-in needs its link.
INCOMPLETE = "incomplete"

_LOCAL_PATH = re.compile(r"^/(?![/\\])[^\s\\]*$")


def local_path(value: str | None) -> str:
    """`value` if it is a path on this site, else "/": where to go after signing in is never another site.

    Dot segments are refused too, encoded or not: URL parsing collapses "/a/..//host" to "//host",
    which a browser reads as another site."""
    if not value or len(value) > 1000 or not _LOCAL_PATH.match(value):
        return "/"
    path = value.split("?", 1)[0].split("#", 1)[0].lower().replace("%2e", ".")
    return "/" if any(segment in (".", "..") for segment in path.split("/")) else value


def _refused(code: str, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


class SsoStart(BaseModel):
    purpose: Literal["signin", "link", "invite"] = Field(
        description="signin; link (signed in: link a login to your account); invite (use an invite or reset link)."
    )
    next: str | None = Field(default=None, max_length=1000, description="A path on this site to go to after.")
    link_token: str | None = Field(default=None, max_length=200, description="For invite: the link's token.")


class SsoStarted(BaseModel):
    url: str = Field(description="Send the browser here.")
    binding: str = Field(
        description="Keep in an httpOnly cookie of the browser that starts, and send back to finish. Shown once."
    )


class SsoFinish(BaseModel):
    state: str = Field(max_length=200)
    binding: str = Field(max_length=200)
    code: str | None = Field(default=None, max_length=4096)
    error: str | None = Field(default=None, max_length=200, description="The provider's `error`, if it sent one.")


class SsoFinished(BaseModel):
    outcome: Literal["signed_in", "linked"]
    token: str | None = Field(default=None, description="For signed_in: the session, as from /auth/signin.")
    user: User | None = None
    login: str | None = Field(default=None, description="For linked: the login's id.")
    next: str


class LinkedLogin(BaseModel):
    id: str
    user_id: str
    issuer: str
    email: str | None = Field(default=None, description="What the provider last said; shown, never matched.")
    linked_at: str
    last_used_at: str | None = None


class MySso(BaseModel):
    label: str | None = Field(default=None, description="What the provider is called, when SSO is set up.")
    has_password: bool
    logins: list[LinkedLogin]


def _provider(sso: Provider | None, store) -> Provider:
    if sso is None or not store.has_accounts():
        raise _refused(UNAVAILABLE, 404)
    return sso


@router.post("/auth/sso/start", summary="Begin signing in, or linking a login, at the single sign-on provider")
def sso_start(body: SsoStart, request: Request, store: StoreDep, sso: SsoDep) -> SsoStarted:
    provider = _provider(sso, store)
    principal = request.state.principal
    user_id = session = None
    if body.purpose == "link":
        session = request.headers.get(SESSION_HEADER, "").strip()
        if principal.user is None or not session:
            raise _refused(INCOMPLETE, 401)
        user_id = principal.user.id
    elif body.purpose == "invite" and not body.link_token:
        raise _refused(INCOMPLETE)
    pending = Pending.new()
    binding = new_token()
    try:
        url = provider.authorization_url(pending)
    except SsoError as exc:
        logger.warning("single sign-on could not start: %s", exc.reason)
        raise _refused(exc.code, 502) from exc
    try:
        store.start_sso(
            state=pending.state,
            nonce=pending.nonce,
            verifier=pending.verifier,
            purpose=body.purpose,
            next_path=local_path(body.next),
            binding=binding,
            user_id=user_id,
            session_token=session,
            link_token=body.link_token,
        )
    except SsoRefused as exc:
        raise _refused(exc.code, 503 if exc.code == "busy" else 400) from exc
    return SsoStarted(url=url, binding=binding)


@router.post("/auth/sso/finish", summary="Finish at the single sign-on provider: sign in, or link the login")
def sso_finish(body: SsoFinish, store: StoreDep, sso: SsoDep) -> SsoFinished:
    provider = _provider(sso, store)
    try:
        # Taken first, whatever happens next: an attempt is used once.
        flow = store.take_sso_flow(body.state, body.binding)
    except SsoRefused as exc:
        raise _refused(exc.code) from exc
    if body.error or not body.code:
        logger.info("the single sign-on provider sent back %r instead of a code", body.error)
        raise _refused(CANCELLED if body.error is None or body.error in DECLINED else UNREACHABLE)
    try:
        identity = provider.identify(body.code, Pending(state=body.state, nonce=flow.nonce, verifier=flow.verifier))
    except SsoError as exc:
        logger.warning("single sign-on did not prove an identity: %s", exc.reason)
        raise _refused(exc.code, 502 if exc.code == UNREACHABLE else 400) from exc
    try:
        if flow.purpose == "link":
            assert flow.user_id is not None
            login = store.link_identity(
                flow.user_id,
                identity.issuer,
                identity.subject,
                identity.email,
                actor=Actor("user", flow.user_id),
                session_hash=flow.session_hash,
            )
            return SsoFinished(outcome="linked", login=login, next=flow.next_path)
        token = new_token()
        if flow.purpose == "invite":
            assert flow.link_hash is not None
            user = store.sso_use_link(
                flow.link_hash, identity.issuer, identity.subject, identity.email, identity.name, token
            )
        else:
            user = store.sso_sign_in(identity.issuer, identity.subject, identity.email, token)
    except SsoRefused as exc:
        raise _refused(exc.code) from exc
    return SsoFinished(outcome="signed_in", token=token, user=user, next=flow.next_path)


@router.get("/me/sso", summary="Your single sign-on logins, and whether you have a password")
def my_sso(principal: PrincipalDep, store: StoreDep, sso: SsoDep) -> MySso:
    user = principal.user
    if user is None:
        raise HTTPException(status_code=400, detail="This needs a person's sign-in, not the service token.")
    return MySso(
        label=sso.settings.label if sso is not None else None,
        has_password=store.has_password(user.id),
        logins=[LinkedLogin(**login) for login in store.identities(user.id)],
    )


@router.delete("/me/sso/{identity_id}", summary="Unlink one of your single sign-on logins")
def unlink_mine(identity_id: str, request: Request, principal: PrincipalDep, store: StoreDep) -> dict[str, bool]:
    user = principal.user
    if user is None:
        raise HTTPException(status_code=400, detail="This needs a person's sign-in, not the service token.")
    try:
        done = store.unlink_identity(
            identity_id,
            actor=principal.actor,
            user_id=user.id,
            own=True,
            keep_session=request.headers.get(SESSION_HEADER, "").strip() or None,
        )
    except SsoRefused as exc:
        raise HTTPException(
            status_code=409,
            detail="This login is your only way to sign in. Ask an admin for a reset link to set a password first.",
        ) from exc
    if not done:
        raise HTTPException(status_code=404, detail="No such login of yours.")
    return {"ok": True}


@router.get("/identities", summary="Every single sign-on login linked to an account")
def all_logins(store: StoreDep) -> list[LinkedLogin]:
    return [LinkedLogin(**login) for login in store.identities()]


@router.delete(
    "/users/{user_id}/identities/{identity_id}",
    summary="Unlink someone's single sign-on login; every session of theirs ends",
)
def unlink_theirs(user_id: str, identity_id: str, principal: PrincipalDep, store: StoreDep) -> dict[str, bool]:
    if not store.unlink_identity(identity_id, actor=principal.actor, user_id=user_id):
        raise HTTPException(status_code=404, detail="No such login of theirs.")
    return {"ok": True}
