"""Units: switching them on, keeping them, their people, and their records of candidates.

What a unit scopes is `cvscan.workflow.units`; the rules each change follows are the store's
(`cvscan.store.units`), which refuses in words (`UnitRefused`, answered 409). Admins keep units and
say who may use which CV database; a unit's staff add people to it and keep its records.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from ...accounts import AccountRole, normal_email
from ...store import Store, UnitRefused
from ...workflow.units import RecordHow, unit_name
from ..access import NarrowingDep, Principal, PrincipalDep
from ..deps import StoreDep

router = APIRouter(tags=["units"])


class UnitsStatus(BaseModel):
    on: bool = Field(description="Whether units are on. Once on, they stay on.")
    everything: bool = Field(description="Whether you see every unit's CV database (admins, install-wide staff).")


class UnitView(BaseModel):
    id: str
    name: str
    created_at: str
    archived_at: str | None = None
    records: int = Field(description="Candidates the unit has a live record of.")
    staff: int = Field(description="Staff granted the unit's CV database.")
    members: int = Field(description="People listed in the unit.")
    open_cases: int


class UnitName(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return unit_name(value)


class PersonView(BaseModel):
    id: str
    name: str
    email: str
    role: AccountRole
    active: bool
    granted: bool = Field(description="A staff member granted the unit's CV database.")
    member: bool = Field(description="Listed among the unit's people.")


class NewMember(BaseModel):
    email: str = Field(min_length=3, max_length=320, description="The exact email of an existing account.")


class Everything(BaseModel):
    on: bool


class RecordView(BaseModel):
    unit_id: str
    unit_name: str
    how: RecordHow
    position_ref: str | None = None
    added_at: str
    archived_at: str | None = None
    yours: bool = Field(description="One of your units: you may archive it.")


class UnitRef(BaseModel):
    id: str
    name: str


class CandidateUnits(BaseModel):
    """A candidate's records in the units you see, and where you may add one."""

    records: list[RecordView]
    add_to: list[UnitRef] = Field(description="Your units without a record of the candidate.")
    refer_to: list[UnitRef] = Field(description="Other live units you may refer the candidate to.")


class NewRecord(BaseModel):
    unit_id: str = Field(min_length=1, max_length=64)
    how: Literal[RecordHow.MANUAL, RecordHow.REFERRAL] = Field(
        description="`manual`: add to one of your units. `referral`: hand to another unit, which gets a "
        "record of its own and nothing your unit wrote."
    )


class UnitEventView(BaseModel):
    id: int
    at: str
    actor_kind: str
    actor_id: str | None
    action: str
    unit_id: str | None
    user_id: str | None
    candidate_id: str | None
    detail: dict[str, object]


def _refused(exc: UnitRefused) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _on(store: Store) -> None:
    if not store.units_on():
        raise HTTPException(status_code=409, detail="Units are off on this install.")


def _keeps(store: Store, principal: Principal, narrowing, unit_id: str) -> None:
    """Refuse anyone but an admin or a staff member whose CV database spans the unit; 404 for a unit
    they do not know of, as for one that does not exist."""
    if store.unit(unit_id) is None or not (principal.is_admin or narrowing.reach.holds(unit_id)):
        raise HTTPException(status_code=404, detail="No such unit.")


@router.get("/units/status", summary="Whether units are on, and whether you see all of them")
def units_status(store: StoreDep, narrowing: NarrowingDep) -> UnitsStatus:
    return UnitsStatus(on=store.units_on(), everything=narrowing.reach.everything)


@router.post("/units/on", summary="Turn units on, for good")
def turn_on(principal: PrincipalDep, store: StoreDep) -> UnitsStatus:
    """Today's staff keep the whole CV database; staff made later start with none. Cannot be undone."""
    store.turn_units_on(actor=principal.actor)
    return UnitsStatus(on=True, everything=True)


@router.get("/units", summary="The units you may see")
def list_units(
    store: StoreDep,
    principal: PrincipalDep,
    narrowing: NarrowingDep,
    archived: bool = Query(False, description="Include archived units (admins)."),
) -> list[UnitView]:
    """Admins and install-wide staff: every unit. Scoped staff: theirs."""
    if not store.units_on():
        return []
    counts = store.unit_counts()
    reach = narrowing.reach
    return [
        UnitView(
            id=unit.id,
            name=unit.name,
            created_at=unit.created_at,
            archived_at=unit.archived_at,
            **counts.get(unit.id, {"records": 0, "staff": 0, "members": 0, "open_cases": 0}),
        )
        for unit in store.units(archived=archived and principal.is_admin)
        if reach.holds(unit.id)
    ]


@router.post("/units", status_code=201, summary="Make a unit")
def create_unit(body: UnitName, principal: PrincipalDep, store: StoreDep) -> UnitView:
    _on(store)
    try:
        unit = store.create_unit(body.name, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return UnitView(id=unit.id, name=unit.name, created_at=unit.created_at, records=0, staff=0, members=0, open_cases=0)


@router.patch("/units/{unit_id}", summary="Rename a unit")
def rename_unit(unit_id: str, body: UnitName, principal: PrincipalDep, store: StoreDep) -> UnitRef:
    try:
        unit = store.rename_unit(unit_id, body.name, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return UnitRef(id=unit.id, name=unit.name)


@router.post("/units/{unit_id}/archive", summary="Archive a unit")
def archive_unit(unit_id: str, principal: PrincipalDep, store: StoreDep) -> UnitRef:
    """No new records, uploads, cases, templates or invites into it, and its grants stop giving
    access. Refused while it has open cases. Its records and closed cases are kept."""
    try:
        unit = store.archive_unit(unit_id, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return UnitRef(id=unit.id, name=unit.name)


class Filed(BaseModel):
    added: int = Field(description="New records: candidates the unit now has.")
    unfiled: int = Field(description="Candidates still in no unit.")


@router.get("/units/unfiled", summary="How many candidates no unit has a record of")
def count_unfiled(store: StoreDep) -> Filed:
    return Filed(added=0, unfiled=len(store.unfiled()))


@router.post("/units/{unit_id}/file-unfiled", summary="Give a unit a record of every candidate in no unit")
def file_unfiled(unit_id: str, principal: PrincipalDep, store: StoreDep) -> Filed:
    """For the CV database from before units: until a unit has a record of them, only admins and
    install-wide staff see those candidates."""
    _on(store)
    try:
        added = store.file_unfiled(unit_id, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return Filed(added=added, unfiled=len(store.unfiled()))


@router.get("/units/{unit_id}/people", summary="A unit's people: its staff and members")
def unit_people(unit_id: str, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep) -> list[PersonView]:
    _keeps(store, principal, narrowing, unit_id)
    granted = set(store.granted_to(unit_id))
    members = set(store.unit_people(frozenset({unit_id})).get(unit_id, []))
    return [
        PersonView(
            id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            active=user.active,
            granted=user.id in granted,
            member=user.id in members,
        )
        for user in store.users()
        if user.id in granted or user.id in members
    ]


@router.put("/units/{unit_id}/grants/{user_id}", summary="Let a staff member use a unit's CV database")
def grant(unit_id: str, user_id: str, principal: PrincipalDep, store: StoreDep) -> dict[str, bool]:
    try:
        store.grant(unit_id, user_id, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.delete("/units/{unit_id}/grants/{user_id}", summary="Take a unit's CV database from a staff member")
def revoke(unit_id: str, user_id: str, principal: PrincipalDep, store: StoreDep) -> dict[str, bool]:
    store.revoke(unit_id, user_id, actor=principal.actor)
    return {"ok": True}


@router.put("/users/{user_id}/all-units", summary="Give or take a staff member's access to every unit")
def set_everything(user_id: str, body: Everything, principal: PrincipalDep, store: StoreDep) -> dict[str, bool]:
    _on(store)
    try:
        store.set_everything(user_id, body.on, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return {"ok": True}


@router.post("/units/{unit_id}/members", status_code=201, summary="List an existing account among a unit's people")
def add_member(
    unit_id: str, body: NewMember, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> PersonView:
    """By exact email, so nobody browses the install's accounts to find one. Listing someone gives
    them no access: a member still sees only the cases they are assigned to."""
    _keeps(store, principal, narrowing, unit_id)
    found = store.user_by_email(normal_email(body.email))
    if found is None:
        raise HTTPException(status_code=404, detail="No account has that email. Invite them instead.")
    user = found[0]
    try:
        store.affiliate(unit_id, user.id, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return PersonView(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        active=user.active,
        granted=user.id in store.granted_to(unit_id),
        member=True,
    )


@router.delete("/units/{unit_id}/members/{user_id}", summary="Take someone off a unit's people")
def remove_member(
    unit_id: str, user_id: str, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> dict[str, bool]:
    _keeps(store, principal, narrowing, unit_id)
    store.unaffiliate(unit_id, user_id, actor=principal.actor)
    return {"ok": True}


@router.get("/unit-events", summary="Who changed which unit, grant or record, and when")
def unit_events(
    store: StoreDep, unit_id: str | None = Query(None, max_length=64), limit: int = Query(200, ge=1, le=1000)
) -> list[UnitEventView]:
    return [UnitEventView.model_validate(one, from_attributes=True) for one in store.unit_events(unit_id, limit=limit)]


# A candidate's records. Every route naming a candidate is refused, app-wide, for one outside the
# asker's units (404) or hidden by a case (403), before it runs.


@router.get("/candidates/{candidate_id}/units", summary="A candidate's records in the units you see")
def candidate_units(candidate_id: str, store: StoreDep, narrowing: NarrowingDep) -> CandidateUnits:
    if store.get(candidate_id) is None:
        raise HTTPException(status_code=404, detail="No such candidate.")
    if not store.units_on():
        return CandidateUnits(records=[], add_to=[], refer_to=[])
    reach = narrowing.reach
    records = store.records_of(candidate_id, reach.units)
    held = {record.unit_id for record in records}
    live = store.units()
    return CandidateUnits(
        records=[
            RecordView(
                unit_id=record.unit_id,
                unit_name=record.unit_name,
                how=RecordHow(record.how),
                position_ref=record.position_ref,
                added_at=record.added_at,
                archived_at=record.archived_at,
                yours=reach.holds(record.unit_id),
            )
            for record in records
        ],
        add_to=[UnitRef(id=unit.id, name=unit.name) for unit in live if reach.holds(unit.id) and unit.id not in held],
        # Another unit's records are never shown, so a unit that has one already is offered too;
        # referring there again changes nothing and says so.
        refer_to=[UnitRef(id=unit.id, name=unit.name) for unit in live if not reach.holds(unit.id)],
    )


@router.post("/candidates/{candidate_id}/units", status_code=201, summary="Add a candidate to a unit, or refer them")
def add_record(
    candidate_id: str, body: NewRecord, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> dict[str, bool | None]:
    """`added`: for one of your units, whether its record is new (false: it had one already). Not said
    for a referral -- whether another unit already had the candidate is that unit's business."""
    _on(store)
    if store.get(candidate_id) is None:
        raise HTTPException(status_code=404, detail="No such candidate.")
    reach = narrowing.reach
    if body.how is RecordHow.MANUAL and not reach.holds(body.unit_id):
        raise HTTPException(
            status_code=403, detail="You can add candidates only to your own units. Refer them instead."
        )
    if body.how is RecordHow.REFERRAL and reach.units is not None and body.unit_id in reach.units:
        raise HTTPException(status_code=422, detail="That is one of your units: add the candidate to it instead.")
    try:
        added = store.add_record(candidate_id, body.unit_id, body.how, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return {"ok": True, "added": added if body.how is RecordHow.MANUAL else None}


@router.post("/candidates/{candidate_id}/units/{unit_id}/archive", summary="Archive a unit's record of a candidate")
def archive_record(
    candidate_id: str, unit_id: str, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> dict[str, bool]:
    """Out of the unit's CV database, kept for its history. Refused while the unit has an open case
    for the candidate."""
    _on(store)
    if store.get(candidate_id) is None:
        raise HTTPException(status_code=404, detail="No such candidate.")
    if not narrowing.reach.holds(unit_id):
        raise HTTPException(status_code=404, detail="No such record.")
    try:
        store.archive_record(candidate_id, unit_id, actor=principal.actor)
    except UnitRefused as exc:
        raise _refused(exc) from exc
    return {"ok": True}
