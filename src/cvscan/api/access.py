"""Who is asking, and whether the route they reached lets them in.

Before the first account exists, every request that passed the token check is let in, as it always
was -- unless the install is set to require accounts (`CVSCAN_ACCOUNTS=required`), in which case an
empty account table is a broken deployment (a database restored from before accounts, a wrong
volume) and every request but the health and status checks is refused until it is put right.

Once accounts exist:

- A request carrying `X-Cvscan-Session` is that person's, or refused if the session is no good.
- A request that says it is a script (`X-Cvscan-Via: service`) and carries `CVSCAN_API_TOKEN` is the
  **service**, with an admin's rights. Saying so is required: the web app holds the same token, so a
  request is never taken for the service just because something is missing from it.
- Anything else is anonymous: it reaches only the sign-in routes.

Each route's access is looked up in `ROUTE_ACCESS` by the route actually selected, the way the demo's
allow-list is. Every route is declared there -- the corpus routers as a whole with `declare`, the
account routes one by one -- and a test checks that none is missing. A route nobody declared is
refused to everyone but admins and the service, so forgetting to decide is never a way in.

This decides only which kind of person may reach a route. Workflow content (evaluations, comments,
tallies) will also need a per-case check inside the route, which an admin's role or the service
token does not satisfy by itself; see docs/design/hiring-workflow.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from ..accounts import CORPUS_ROLES, AccountRole, Actor, User
from ..workflow.independence import ExposureKind, ExposureSource
from ..workflow.narrowing import NOT_NARROWED, Hidden, Narrowing, Why
from ..workflow.units import EVERYTHING, INSTALL_WIDE
from .deps import SettingsDep, StoreDep

SESSION_HEADER = "x-cvscan-session"
VIA_HEADER = "x-cvscan-via"
#: The value of `X-Cvscan-Via` a script sends, with the API token, to act as the service.
VIA_SERVICE = "service"


class Access(Enum):
    #: Anyone, signed in or not: liveness, sign-in, accepting an invite.
    PUBLIC = "public"
    #: Any signed-in person, whatever their role.
    SIGNED_IN = "signed_in"
    #: Admins and staff (and the service): the whole CV database, as cvscan is used today. Also
    #: open before accounts exist, as it always was.
    STAFF = "staff"
    #: Admins and staff with accounts (and the service): seeing who has an account and inviting
    #: members. Never before accounts exist.
    PEOPLE = "people"
    #: Admins (and the service). Also what a route nobody declared gets.
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class Principal:
    """Who a request is from. Exactly one of the flags is true, or `user` is set."""

    user: User | None = None
    #: Before accounts exist: today's behaviour, everything open behind the token.
    legacy: bool = False
    #: A script with the API token that said so, once accounts exist.
    service: bool = False

    @property
    def anonymous(self) -> bool:
        return self.user is None and not self.legacy and not self.service

    @property
    def is_admin(self) -> bool:
        return self.service or (self.user is not None and self.user.role is AccountRole.ADMIN)

    @property
    def actor(self) -> Actor:
        """Who to record in the account history."""
        if self.user is not None:
            return Actor("user", self.user.id)
        return Actor("service")

    def may(self, access: Access) -> bool:
        if access is Access.PUBLIC or self.service:
            return True
        if self.legacy:
            # Before accounts exist, the corpus is open as it always was -- but nothing else:
            # accounts are managed only once the first admin is made on the server (`cvscan admin
            # create`), never by whoever holds the shared password.
            return access is Access.STAFF
        if self.user is None:
            return False
        if access is Access.SIGNED_IN:
            return True
        if access in (Access.STAFF, Access.PEOPLE):
            return self.user.role in CORPUS_ROLES
        return self.user.role is AccountRole.ADMIN


#: Every route's access, by method and route template. Account routes are listed here; the corpus
#: routers are added by `declare` as `main` includes them.
ROUTE_ACCESS: dict[tuple[str, str], Access] = {
    ("GET", "/health"): Access.PUBLIC,
    ("GET", "/auth/status"): Access.PUBLIC,
    ("POST", "/auth/signin"): Access.PUBLIC,
    # Single sign-on: starting is open (linking checks for a person inside), finishing is proved by
    # the attempt's state and the browser binding. Linked logins are a person's own, or an admin's.
    ("POST", "/auth/sso/start"): Access.PUBLIC,
    ("POST", "/auth/sso/finish"): Access.PUBLIC,
    ("GET", "/me/sso"): Access.SIGNED_IN,
    ("DELETE", "/me/sso/{identity_id}"): Access.SIGNED_IN,
    ("GET", "/identities"): Access.ADMIN,
    ("DELETE", "/users/{user_id}/identities/{identity_id}"): Access.ADMIN,
    ("GET", "/invites/{token}"): Access.PUBLIC,
    ("POST", "/invites/{token}/accept"): Access.PUBLIC,
    ("POST", "/auth/signout"): Access.SIGNED_IN,
    ("GET", "/me"): Access.SIGNED_IN,
    ("POST", "/me/password"): Access.SIGNED_IN,
    ("GET", "/me/narrowing"): Access.SIGNED_IN,
    # Staff pick people for committees and invite members; the routes refuse them anything more.
    ("GET", "/users"): Access.PEOPLE,
    ("GET", "/invites"): Access.PEOPLE,
    ("POST", "/invites"): Access.PEOPLE,
    ("DELETE", "/invites/{invite_id}"): Access.PEOPLE,
    ("PATCH", "/users/{user_id}"): Access.ADMIN,
    ("POST", "/users/{user_id}/reset"): Access.ADMIN,
    ("GET", "/account-events"): Access.ADMIN,
    # Units (step 4b): admins keep them and say who uses which CV database; staff see theirs, add
    # people to them and keep their records. Units need accounts, so never before accounts exist.
    ("GET", "/units/status"): Access.PEOPLE,
    ("POST", "/units/on"): Access.ADMIN,
    # Erasure and legal holds (docs/erasure.md): admins and the service only.
    ("POST", "/erasures/plan"): Access.ADMIN,
    ("POST", "/erasures"): Access.ADMIN,
    ("GET", "/erasures"): Access.ADMIN,
    ("GET", "/holds"): Access.ADMIN,
    ("POST", "/holds"): Access.ADMIN,
    ("POST", "/holds/{hold_id}/release"): Access.ADMIN,
    # Retention (docs/retention.md): admins and the service only.
    ("GET", "/retention"): Access.ADMIN,
    ("PUT", "/retention"): Access.ADMIN,
    ("GET", "/retention/preview"): Access.ADMIN,
    ("POST", "/retention/preview"): Access.ADMIN,
    ("POST", "/retention/run"): Access.ADMIN,
    ("GET", "/retention/runs"): Access.ADMIN,
    ("GET", "/units"): Access.PEOPLE,
    ("POST", "/units"): Access.ADMIN,
    ("PATCH", "/units/{unit_id}"): Access.ADMIN,
    ("POST", "/units/{unit_id}/archive"): Access.ADMIN,
    ("GET", "/units/{unit_id}/people"): Access.PEOPLE,
    ("PUT", "/units/{unit_id}/grants/{user_id}"): Access.ADMIN,
    ("DELETE", "/units/{unit_id}/grants/{user_id}"): Access.ADMIN,
    ("PUT", "/users/{user_id}/all-units"): Access.ADMIN,
    ("POST", "/units/{unit_id}/members"): Access.PEOPLE,
    ("DELETE", "/units/{unit_id}/members/{user_id}"): Access.PEOPLE,
    ("GET", "/unit-events"): Access.ADMIN,
    ("GET", "/units/unfiled"): Access.ADMIN,
    ("POST", "/units/{unit_id}/file-unfiled"): Access.ADMIN,
    ("GET", "/candidates/{candidate_id}/units"): Access.PEOPLE,
    ("POST", "/candidates/{candidate_id}/units"): Access.PEOPLE,
    ("POST", "/candidates/{candidate_id}/units/{unit_id}/archive"): Access.PEOPLE,
    # Hiring templates: admins write them; staff read the published ones to open a case.
    ("GET", "/templates"): Access.PEOPLE,
    ("GET", "/template-versions/{version_id}"): Access.PEOPLE,
    ("GET", "/templates/starters"): Access.ADMIN,
    ("POST", "/templates/validate"): Access.ADMIN,
    ("POST", "/templates"): Access.ADMIN,
    ("GET", "/templates/{template_id}"): Access.ADMIN,
    ("PUT", "/templates/{template_id}"): Access.ADMIN,
    ("POST", "/templates/{template_id}/publish"): Access.ADMIN,
    ("DELETE", "/templates/{template_id}"): Access.ADMIN,
    # Cases: staff and admins open them. Everything else is any signed-in person, and the route
    # then asks `cvscan.workflow.cases.standing` -- a member sees only their own cases, and a
    # conflict shuts out admins and the service too.
    ("POST", "/cases"): Access.PEOPLE,
    ("GET", "/cases"): Access.SIGNED_IN,
    ("GET", "/cases/{case_id}"): Access.SIGNED_IN,
    ("GET", "/assignments/mine"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/assignments"): Access.SIGNED_IN,
    ("DELETE", "/assignments/{assignment_id}"): Access.SIGNED_IN,
    ("PATCH", "/assignments/{assignment_id}"): Access.SIGNED_IN,
    ("PUT", "/cases/{case_id}/declaration"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/conflicts"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/close"): Access.SIGNED_IN,
    # Deleting a case outright: admins only. Coordinators close cases; retention and erasure minimise them.
    ("POST", "/cases/{case_id}/delete"): Access.ADMIN,
    ("GET", "/cases/{case_id}/events"): Access.SIGNED_IN,
    ("GET", "/cases/{case_id}/other-cases"): Access.SIGNED_IN,
    # Stages at work: the route asks `cvscan.workflow.stages.stage_access` for every principal.
    ("GET", "/cases/{case_id}/stages/{idx}"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/open"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/close"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/skip"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/reopen"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/decision"): Access.SIGNED_IN,
    ("PUT", "/cases/{case_id}/stages/{idx}/evaluation"): Access.SIGNED_IN,
    ("DELETE", "/cases/{case_id}/stages/{idx}/evaluation"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/evaluation/submit"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/evaluation/amend"): Access.SIGNED_IN,
    ("POST", "/cases/{case_id}/stages/{idx}/comments"): Access.SIGNED_IN,
    ("GET", "/cases/{case_id}/stages/{idx}/independence"): Access.SIGNED_IN,
    # The candidate through the case: its declared people, members included.
    ("GET", "/cases/{case_id}/candidate"): Access.SIGNED_IN,
    ("GET", "/cases/{case_id}/candidate/pdf"): Access.SIGNED_IN,
    ("GET", "/cases/{case_id}/candidate/documents/{digest}"): Access.SIGNED_IN,
}


def declare(router: APIRouter, access: Access) -> APIRouter:
    """Give every route of `router` the same access, and return the router for `include_router`."""
    for route in router.routes:
        for method in getattr(route, "methods", None) or ():
            ROUTE_ACCESS[(method.upper(), getattr(route, "path", ""))] = access
    return router


def access_for(method: str, route_path: str) -> Access:
    return ROUTE_ACCESS.get((method.upper(), route_path), Access.ADMIN)


#: Why an install that requires accounts refuses requests while its database has none. Checked in a
#: middleware in `main`, before routing, so nothing but the health and status checks gets through.
ACCOUNTS_MISSING = (
    "This install requires accounts but its database has none. Check that the right database is "
    "mounted, or make the first admin with `cvscan admin create`."
)


def _principal(request: Request, store, settings) -> Principal:
    if not store.has_accounts():
        return Principal(legacy=True)
    session = request.headers.get(SESSION_HEADER, "").strip()
    if session:
        user = store.session_user(session)
        if user is None:
            raise HTTPException(
                status_code=401, detail="Your sign-in has ended. Sign in again.", headers={"X-Cvscan-Signin": "1"}
            )
        return Principal(user=user)
    # The token middleware has already refused a wrong token, so a configured token here was given.
    if settings.api_token and request.headers.get(VIA_HEADER, "").strip().casefold() == VIA_SERVICE:
        return Principal(service=True)
    return Principal()


def enforce_access(request: Request, store: StoreDep, settings: SettingsDep) -> None:
    """App-wide: settle who is asking, keep it on the request, and refuse a route they may not use."""
    route_path = getattr(request.scope.get("route"), "path", "")
    principal = _principal(request, store, settings)
    request.state.principal = principal
    if principal.may(access_for(request.method, route_path)):
        # Every route naming a candidate in its path -- the sheet, its PDF, documents, tags,
        # research, interviews, similar, and any added later -- is refused for a candidate the
        # person's part in hiring cases hides from them. Lists filter for themselves.
        candidate_id = request.path_params.get("candidate_id")
        if candidate_id and (hidden := narrowing_of(request, store).hides(str(candidate_id))) is not None:
            raise refused_for(hidden)
        return
    if principal.legacy:
        raise HTTPException(
            status_code=403, detail="This install has no accounts yet. Make the first admin with `cvscan admin create`."
        )
    if principal.anonymous:
        raise HTTPException(status_code=401, detail="Sign in first.", headers={"X-Cvscan-Signin": "1"})
    raise HTTPException(status_code=403, detail="Your account does not have access to this.")


def narrowing_of(request: Request, store) -> Narrowing:
    """The candidates hidden from this request's person, worked out once per request.

    Only a person is narrowed: the service and the shared password before accounts have no part
    in any case, and a member sees no corpus to narrow.
    """
    cached = getattr(request.state, "narrowing", None)
    if cached is not None:
        return cached
    found = narrowing_now(store, get_principal(request))
    request.state.narrowing = found
    return found


def narrowing_now(store, principal: Principal) -> Narrowing:
    """What is kept from this person as the store stands now: what their cases hide, and, with a
    scope, everything outside their units. Only a person is narrowed: the service and the shared
    password before accounts have no part in any case, and a member sees no corpus to narrow."""
    if principal.user is None or principal.user.role not in CORPUS_ROLES:
        return NOT_NARROWED
    found = store.narrowing_for(principal.user.id)
    reach = store.reach_for(principal.user)
    if not reach.everything:
        found = found.within(reach, store.candidates_in(reach))
    return found


def receiving_unit(store, narrowing: Narrowing, asked: str | None) -> str:
    """The unit new candidates are filed under (an upload, an ingest, a sourced profile).

    Units off: none ('') -- and a unit asked for is refused rather than ignored. Install-wide
    staff and admins: the unit asked for, which must be live, or none (they file install-wide).
    Scoped staff: one of their units -- the one asked for, or their only one.
    """
    if not store.units_on():
        if asked:
            raise HTTPException(status_code=409, detail="Units are off on this install.")
        return INSTALL_WIDE
    reach = narrowing.reach
    if reach.everything:
        if not asked:
            return INSTALL_WIDE
        unit = store.unit(asked)
        if unit is None or unit.archived_at is not None:
            raise HTTPException(status_code=422, detail="No such unit, or it is archived.")
        return asked
    mine = reach.units or frozenset()
    if asked:
        if asked not in mine:
            raise HTTPException(status_code=403, detail="You can add candidates only to your own units.")
        return asked
    if len(mine) == 1:
        return next(iter(mine))
    if not mine:
        raise HTTPException(status_code=403, detail="You have no unit to add candidates to. Ask an admin.")
    names = ", ".join(sorted(unit.name for unit in store.units() if unit.id in mine))
    raise HTTPException(status_code=422, detail=f"Say which of your units these are for: {names}.")


def left_out(narrowing: Narrowing, store) -> frozenset[str]:
    """Every candidate a list must leave out for this person: those a case hides, and, with a
    scope, those outside their units -- for the lists that take ids to leave out rather than the
    reach (similar candidates, duplicates)."""
    if narrowing.reachable is None:
        return narrowing.ids
    return narrowing.ids | (store.candidates_in(EVERYTHING) - narrowing.reachable)


def writing_unit(store, narrowing: Narrowing, candidate_id: str, asked: str | None) -> str:
    """The unit something written about a candidate goes into (a tag, a document).

    Install-wide: the unit asked for, if the candidate has a record there, else install-wide ('').
    Scoped: one of the person's units with a record of the candidate -- the one asked for, or the
    only one; with several and none asked, the person is asked to choose. A unit given by the
    client is always checked, never trusted.
    """
    reach = narrowing.reach
    live = {unit.id for unit in store.units()}
    # Live records in live units only: nothing new is written into an archived unit.
    held = {
        record.unit_id: record.unit_name
        for record in store.records_of(candidate_id, reach.seen)
        if record.unit_id in live
    }
    if asked is not None:
        if asked == INSTALL_WIDE and reach.everything:
            return INSTALL_WIDE
        if asked not in held:
            raise HTTPException(status_code=403, detail="That unit has no record of this candidate that you can use.")
        return asked
    if reach.everything:
        return INSTALL_WIDE
    if len(held) == 1:
        return next(iter(held))
    if not held:  # pragma: no cover - a candidate out of reach is refused before any route runs
        raise HTTPException(status_code=404, detail="No such candidate.")
    names = ", ".join(sorted(held.values()))
    raise HTTPException(status_code=422, detail=f"Say which of your units this is for: {names}.")


def get_narrowing(request: Request, store: StoreDep) -> Narrowing:
    return narrowing_of(request, store)


NarrowingDep = Annotated[Narrowing, Depends(get_narrowing)]


def refused_for(hidden: Hidden) -> HTTPException:
    """The refusal for a hidden candidate: why, and the case to go to instead, if there is one.

    A 403 rather than a 404: the person already knows of the candidate through the case, so
    saying the record exists tells them nothing, and saying why tells them where to go.
    """
    if hidden.why is Why.OUT_OF_REACH:
        # As if it did not exist: the same answer as an unknown id, so nothing about another
        # unit's candidates can be learned by asking.
        return HTTPException(status_code=404, detail="No such candidate.")
    detail: dict[str, str | None] = {"message": hidden.sentence(), "why": hidden.why.value, "case_id": hidden.case_id}
    return HTTPException(status_code=403, detail=detail)


def shown_assessment(principal: Principal, store, candidate_ids, source: ExposureSource) -> None:
    """Note that this person was just shown cvscan's assessment of these candidates.

    The ledger `cvscan.workflow.independence` reads, to say whether a later evaluation of one of
    them is independent. Only people are noted: the service and the shared password have no part
    in any case.
    """
    if principal.user is not None:
        store.record_exposures(principal.user.id, candidate_ids, ExposureKind.ASSESSMENT, source)


def get_principal(request: Request) -> Principal:
    """The principal `enforce_access` settled for this request."""
    return getattr(request.state, "principal", None) or Principal()


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def install_wide(narrowing: NarrowingDep) -> None:
    """Refuse work over the whole CV database (embedding it, rescoring it, looking every candidate
    up) to staff whose CV database is only their units': it would act on, and count, candidates
    that are not theirs."""
    if not narrowing.reach.everything:
        raise HTTPException(status_code=403, detail="This works on the whole CV database: ask an admin.")


INSTALL_WIDE_ONLY = [Depends(install_wide)]
