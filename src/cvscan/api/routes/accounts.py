"""Accounts: signing in and out, one's own account, people, invite and reset links, and the history."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ...accounts import (
    MAX_PASSWORD,
    AccountRole,
    User,
    hash_password,
    new_token,
    normal_email,
    password_matches,
    password_problem,
)
from ...store import AccountOff, EmailTaken, LastAdmin, NoAdmin, UnitGone
from ..access import SESSION_HEADER, NarrowingDep, PrincipalDep, receiving_unit
from ..deps import SsoDep, StoreDep

router = APIRouter(tags=["accounts"])

_UNUSABLE = "This link has been used, has expired or was withdrawn."


class Throttle:
    """At most `allowed` failed sign-ins per email in `window` seconds, in this process.

    An attempt reserves its place before the password is checked (`begin`), so guesses sent in
    parallel count against the allowance while they are still being hashed. A per-process count is
    enough for a single-container install; it is a brake on guessing one person's password, not a
    defence against a botnet. It also lets anyone hold one account's sign-in back for the window by
    failing on purpose -- the price of the brake, and the reason the window is short.
    """

    def __init__(self, allowed: int = 5, window: float = 15 * 60) -> None:
        self.allowed, self.window = allowed, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._pending: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()

    def begin(self, key: str, now: float | None = None) -> int:
        """Reserve an attempt and return 0, or return how many seconds to wait (nothing reserved)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            failures = self._failures[key]
            while failures and failures[0] <= now - self.window:
                failures.popleft()
            if len(failures) + self._pending[key] < self.allowed:
                self._pending[key] += 1
                return 0
            oldest = failures[0] if failures else now
            return max(1, int(oldest + self.window - now))

    def finish(self, key: str, ok: bool) -> None:
        """Release the reservation: a failure is counted, a success clears the slate."""
        with self._lock:
            self._pending[key] = max(0, self._pending[key] - 1)
            if not self._pending[key]:
                del self._pending[key]
            if ok:
                self._failures.pop(key, None)
            else:
                self._failures[key].append(time.monotonic())


throttle = Throttle()


class AuthStatus(BaseModel):
    accounts: bool = Field(description="Whether this install signs people in with accounts.")
    sso: str | None = Field(
        default=None,
        description='With accounts on and single sign-on set up, what its button names ("Continue with …").',
    )


class SignIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=MAX_PASSWORD)


class Session(BaseModel):
    token: str = Field(description="Send as `X-Cvscan-Session` on every request. Shown once.")
    user: User


class PasswordChange(BaseModel):
    current: str = Field(max_length=MAX_PASSWORD)
    new: str = Field(max_length=MAX_PASSWORD)


class UserChange(BaseModel):
    role: AccountRole | None = None
    active: bool | None = None
    email: str | None = Field(default=None, min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    name: str | None = Field(default=None, min_length=1, max_length=200)


class InviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    role: AccountRole = AccountRole.MEMBER
    unit_id: str | None = Field(
        default=None,
        max_length=64,
        description="With units on, the unit they join on accepting. Scoped staff invite into one of "
        "their units (needed only if they have several).",
    )


class InviteCreated(BaseModel):
    id: str
    kind: Literal["invite", "reset"]
    email: str
    role: AccountRole
    expires_at: str
    unit_id: str | None = None
    token: str = Field(description="Goes in the invite link. Shown once; only its hash is kept.")


class Invite(BaseModel):
    id: str
    kind: Literal["invite", "reset"]
    email: str
    role: AccountRole
    invited_by: str | None = None
    created_at: str
    expires_at: str
    unit_id: str | None = None


class InvitePeek(BaseModel):
    kind: Literal["invite", "reset"]
    email: str
    role: AccountRole
    name: str | None = Field(default=None, description="For a reset link, the account's name.")


class InviteAccept(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200, description="Needed for an invite.")
    password: str = Field(max_length=MAX_PASSWORD)


class AccountEvent(BaseModel):
    id: int
    at: str
    actor_kind: str = Field(description="user, service (the API token), cli (`cvscan admin`) or invite.")
    actor_id: str | None = None
    actor_name: str | None = None
    action: str
    target_id: str | None = None
    target_name: str | None = None
    detail: dict[str, object]


def _refuse_weak(password: str) -> None:
    if problem := password_problem(password):
        raise HTTPException(status_code=422, detail=problem)


def _signed_in(principal) -> User:
    if principal.user is None:
        raise HTTPException(status_code=400, detail="This needs a person's sign-in, not the service token.")
    return principal.user


@router.get("/auth/status", summary="Whether this install uses accounts")
def auth_status(store: StoreDep, sso: SsoDep) -> AuthStatus:
    accounts = store.has_accounts()
    return AuthStatus(accounts=accounts, sso=sso.settings.label if accounts and sso is not None else None)


@router.post("/auth/signin", summary="Sign in with an email and password")
def sign_in(body: SignIn, store: StoreDep) -> Session:
    key = normal_email(body.email)
    if wait := throttle.begin(key):
        raise HTTPException(
            status_code=429, detail=f"Too many tries. Wait {wait} s.", headers={"Retry-After": str(wait)}
        )
    ok = False
    try:
        found = store.user_by_email(body.email)
        stored = found[1] if found else None
        token = new_token()
        # The session opens only if the hash just checked is still the stored one and the account is
        # still on: a reset or a switch-off that lands mid-check wins.
        ok = bool(
            password_matches(body.password, stored)
            and found is not None
            and store.open_session(found[0].id, token, password_hash=stored)
        )
    finally:
        throttle.finish(key, ok)
    if not ok or found is None:
        raise HTTPException(status_code=401, detail="That email and password do not match an active account.")
    return Session(token=token, user=found[0])


@router.post("/auth/signout", summary="End this sign-in")
def sign_out(request: Request, store: StoreDep) -> dict[str, bool]:
    if token := request.headers.get(SESSION_HEADER, "").strip():
        store.close_session(token)
    return {"ok": True}


@router.get("/me", summary="Who is signed in")
def me(principal: PrincipalDep) -> User:
    return _signed_in(principal)


class MyNarrowing(BaseModel):
    """What your part in hiring cases keeps from you in the CV database, in counts only."""

    hidden: int = Field(description="Candidates left out of every list, search and page for you.")
    assistant: bool = Field(
        description="Whether you may use the assistant: it cannot leave anyone out, so it is "
        "off while anything is hidden from you."
    )


@router.get("/me/narrowing", summary="What your part in hiring cases keeps from you")
def my_narrowing(principal: PrincipalDep, narrowing: NarrowingDep) -> MyNarrowing:
    _signed_in(principal)
    return MyNarrowing(hidden=narrowing.hidden_count, assistant=not narrowing)


@router.post("/me/password", summary="Change your own password")
def change_password(
    body: PasswordChange, request: Request, principal: PrincipalDep, store: StoreDep
) -> dict[str, bool]:
    user = _signed_in(principal)
    found = store.user_by_email(user.email)
    stored = found[1] if found else None
    if found is not None and stored is None:
        # Setting a first password on the strength of a session alone would let a stolen session
        # become a lasting way in. An admin's reset link is the way.
        raise HTTPException(
            status_code=409,
            detail="You sign in with single sign-on and have no password. Ask an admin for a reset link to set one.",
        )
    if not password_matches(body.current, stored):
        raise HTTPException(status_code=403, detail="Your current password is not right.")
    _refuse_weak(body.new)
    session = request.headers.get(SESSION_HEADER, "").strip()
    if not store.set_password(
        user.id, hash_password(body.new), actor=principal.actor, keep_session=session, was=stored
    ):
        raise HTTPException(status_code=409, detail="Your password was changed meanwhile. Sign in again.")
    return {"ok": True}


@router.get("/users", summary="Everyone with an account you may see")
def list_users(
    store: StoreDep,
    narrowing: NarrowingDep,
    principal: PrincipalDep,
    email: str | None = Query(None, max_length=320, description="Exactly this email, and nobody else."),
) -> list[User]:
    """Admins and install-wide staff: everyone. With units on, scoped staff: their units' people and
    themselves -- and anyone by exact email, to add to a committee or a unit without browsing the
    install's accounts."""
    if email is not None:
        found = store.user_by_email(normal_email(email))
        return [found[0]] if found else []
    users = store.users()
    reach = narrowing.reach
    if reach.everything:
        return users
    units = reach.units or frozenset()
    known = {one for people in store.unit_people(units).values() for one in people}
    known |= {one for unit in units for one in store.granted_to(unit)}
    me = principal.user.id if principal.user else None
    return [user for user in users if user.id in known or user.id == me]


@router.patch("/users/{user_id}", summary="Change someone's role, email or name, or switch their account off or on")
def change_user(user_id: str, body: UserChange, principal: PrincipalDep, store: StoreDep) -> User:
    try:
        user = store.update_user(
            user_id, actor=principal.actor, role=body.role, active=body.active, email=body.email, name=body.name
        )
    except LastAdmin as exc:
        raise HTTPException(status_code=409, detail="That would leave no active admin.") from exc
    except EmailTaken as exc:
        raise HTTPException(status_code=409, detail="Another account already has that email.") from exc
    if user is None:
        raise HTTPException(status_code=404, detail="No such account.")
    return user


@router.post("/users/{user_id}/reset", status_code=201, summary="Make a password reset link for someone")
def create_reset(user_id: str, principal: PrincipalDep, store: StoreDep) -> InviteCreated:
    token = new_token()
    try:
        made = store.add_reset(token, user_id, actor=principal.actor)
    except AccountOff as exc:
        raise HTTPException(status_code=409, detail="That account is switched off. Switch it on first.") from exc
    if made is None:
        raise HTTPException(status_code=404, detail="No such account.")
    return InviteCreated(**made, token=token)


@router.get("/account-events", summary="Who changed which account, and when")
def account_events(store: StoreDep, limit: int = Query(200, ge=1, le=1000)) -> list[AccountEvent]:
    return [AccountEvent.model_validate(one) for one in store.account_events(limit)]


@router.get("/invites", summary="Invite and reset links not yet used")
def list_invites(store: StoreDep, narrowing: NarrowingDep) -> list[Invite]:
    """With units on, scoped staff see the invites into their units only."""
    units = narrowing.reach.units
    return [
        Invite.model_validate(one)
        for one in store.invites()
        if units is None or (one["unit_id"] is not None and one["unit_id"] in units)
    ]


@router.post("/invites", status_code=201, summary="Make an invite link for one email and role")
def create_invite(
    body: InviteRequest, principal: PrincipalDep, store: StoreDep, narrowing: NarrowingDep
) -> InviteCreated:
    if body.role is not AccountRole.MEMBER and not principal.is_admin:
        raise HTTPException(status_code=403, detail="Only an admin can invite someone as admin or staff.")
    if store.user_by_email(body.email):
        raise HTTPException(status_code=409, detail="That email already has an account.")
    unit = receiving_unit(store, narrowing, body.unit_id) or None
    token = new_token()
    try:
        made = store.add_invite(
            token,
            body.email,
            body.role,
            principal.user.id if principal.user else None,
            actor=principal.actor,
            unit_id=unit,
        )
    except UnitGone as exc:
        raise HTTPException(status_code=409, detail="That unit is archived.") from exc
    return InviteCreated(**made, token=token)


@router.delete("/invites/{invite_id}", summary="Withdraw an invite or reset link")
def delete_invite(invite_id: str, principal: PrincipalDep, store: StoreDep, narrowing: NarrowingDep) -> dict[str, bool]:
    found = store.unused_link(invite_id)
    units = narrowing.reach.units
    # A link outside the person's units is missing to them, before saying who may withdraw it.
    if found is None or (units is not None and found.get("unit_id") not in units):
        raise HTTPException(status_code=404, detail="No such unused link.")
    if not principal.is_admin and (found["kind"] != "invite" or found["role"] != AccountRole.MEMBER.value):
        raise HTTPException(status_code=403, detail="Only an admin can withdraw this link.")
    if not store.delete_invite(invite_id, actor=principal.actor):
        raise HTTPException(status_code=404, detail="No such unused link.")
    return {"ok": True}


@router.get("/invites/{token}", summary="What an invite link is for, before accepting it")
def peek_invite(token: str, store: StoreDep) -> InvitePeek:
    found = store.invite(token)
    if found is None:
        raise HTTPException(status_code=404, detail=_UNUSABLE)
    return InvitePeek(
        kind=found["kind"],
        email=found["email"],
        role=AccountRole(found["role"]),
        name=found["name"] if found["kind"] == "reset" else None,
    )


@router.post(
    "/invites/{token}/accept",
    summary="Use an invite link (make the account) or a reset link (set a new password), and sign in",
)
def accept_invite(token: str, body: InviteAccept, store: StoreDep) -> Session:
    _refuse_weak(body.password)
    # A cheap look first, so a made-up token costs no password hash; the store checks again, in the
    # transaction that uses the link.
    found = store.invite(token)
    if found is None:
        raise HTTPException(status_code=404, detail=_UNUSABLE)
    if found["kind"] == "invite" and not (body.name and body.name.strip()):
        raise HTTPException(status_code=422, detail="Give your name.")
    password_hash = hash_password(body.password)
    try:
        user = store.accept_invite(token, body.name, password_hash)
    except EmailTaken as exc:
        raise HTTPException(status_code=409, detail="That email already has an account.") from exc
    except NoAdmin as exc:
        raise HTTPException(status_code=409, detail="This install has no admin yet.") from exc
    if user is None:
        raise HTTPException(status_code=404, detail=_UNUSABLE)
    session = new_token()
    # Guarded like a sign-in: a reset or switch-off between making the account and this line wins.
    if not store.open_session(user.id, session, password_hash=password_hash):
        raise HTTPException(status_code=409, detail="The account was changed meanwhile. Sign in.")
    return Session(token=session, user=user)
