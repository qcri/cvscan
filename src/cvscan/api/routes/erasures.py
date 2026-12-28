"""Erasure on request and legal holds, for admins (docs/erasure.md).

Erasing is two calls: `POST /erasures/plan` says what an erasure of the named records and cases would
do -- what is in scope, what cvscan suggests adding and why, what blocks it, what it found elsewhere
and will not change -- and `POST /erasures` executes that plan, refused with 412 and the new plan if
anything changed since it was read. Erasing does not grant reading: the plan shows names, emails,
case titles and counts, never evaluations, notes or hold reasons. Records hidden from the admin (a
conflict, a blind role) stop the plan here rather than being left out: another admin, or the
command line, completes it.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ...store.erasure import ErasurePlan, ErasureRefused, Incidental, PlanChanged
from ...store.hold_check import Hold
from ...store.holds import HoldRefused
from ...workflow.narrowing import Narrowing
from ..access import NarrowingDep, PrincipalDep
from ..deps import StoreDep

router = APIRouter(tags=["erasure"])

_ID = Field(min_length=1, max_length=200)


class ScopeBody(BaseModel):
    candidate_ids: list[str] = Field(default_factory=list, max_length=200)
    case_ids: list[str] = Field(default_factory=list, max_length=200)


class PlanRecordView(BaseModel):
    id: str
    name: str
    email: str | None
    present: bool = Field(description="False for a record already deleted whose data remains elsewhere.")
    reason: str = Field(description='"chosen", or why it is suggested.')
    chosen: bool
    units: list[str] = Field(default_factory=list, description="The units the record is in, by name.")


class PlanCaseView(BaseModel):
    id: str
    title: str
    candidate_name: str
    state: str
    reason: str
    chosen: bool
    unit_name: str | None = None
    covered: bool = Field(
        False, description="In scope because a chosen record's case: it goes or stays with that record, not on its own."
    )


class HoldLine(BaseModel):
    id: str
    kind: str
    placed_at: str


class IncidentalView(BaseModel):
    kind: str
    where: str
    count: int
    id: str | None = Field(None, description="For a conversation: its id, to delete it with the erasure.")
    held: bool = Field(False, description="A conversation listing someone on legal hold: it cannot be deleted.")


class PlanView(BaseModel):
    records: list[PlanRecordView]
    cases: list[PlanCaseView]
    conversations: int = Field(description="Conversations listing a chosen record: deleted with it.")
    holds: list[HoldLine] = Field(description="Active holds covering anything in scope: the erasure is refused.")
    incidental: list[IncidentalView] = Field(description="Elsewhere the person may be named: reported, not changed.")
    outside_files: list[str] = Field(description="Their files in folders cvscan reads but does not own.")
    fingerprint: str = Field(description="Send back with the erasure: a changed plan is refused.")


class EraseBody(ScopeBody):
    fingerprint: str = Field(min_length=1, max_length=64)
    end_cases: list[str] = Field(default_factory=list, max_length=200)
    conversations: list[str] = Field(default_factory=list, max_length=500)
    request_ref: str = Field("", max_length=200, description="Your reference for the request; no names, please.")


class ErasedView(BaseModel):
    id: str
    candidates: int
    cases: int
    conversations: int
    files_pending: int
    storage_pending: bool
    outside_files: list[str]


class ErasureLine(BaseModel):
    id: str
    at: str
    by: str
    request_ref: str
    candidate_count: int
    case_count: int
    conversation_count: int
    files_pending: int
    storage_pending: bool
    deferred: bool = Field(
        False, description="Re-applied after a restore, with part left because a legal hold now covers it."
    )


#: What an incidental mention reads as when it is in a record or case hidden from this admin.
HIDDEN_PLACE = "in a record hidden from your account"


def _view(plan: ErasurePlan, store, narrowing: Narrowing) -> PlanView:
    """The plan as this admin may read it: a mention found in a record or case hidden from them
    is counted, never placed."""

    def hidden(one: Incidental) -> bool:
        if one.candidate_id and narrowing.hides(one.candidate_id) is not None:
            return True
        return one.case_id is not None and _case_hidden(store, one.case_id, narrowing)

    return PlanView(
        records=[PlanRecordView(**{k: getattr(one, k) for k in PlanRecordView.model_fields}) for one in plan.records],
        cases=[
            PlanCaseView(
                **{k: getattr(one, k) for k in PlanCaseView.model_fields if k != "covered"},
                covered=bool(one.candidate_id) and one.candidate_id in plan.chosen_records,
            )
            for one in plan.cases
        ],
        conversations=plan.conversations,
        holds=[HoldLine(id=one.id, kind=one.kind, placed_at=one.placed_at) for one in plan.holds],
        incidental=[
            IncidentalView(
                kind=one.kind,
                where=HIDDEN_PLACE if hidden(one) else one.where,
                count=one.count,
                id=one.id,
                held=one.held,
            )
            for one in plan.incidental
        ],
        outside_files=plan.outside_files,
        fingerprint=plan.fingerprint,
    )


def _case_hidden(store, case_id: str, narrowing: Narrowing) -> bool:
    record = store.case_record(case_id)
    candidate = record.case.candidate_id if record is not None else ""
    return bool(candidate) and narrowing.hides(candidate) is not None


def _visible(plan: ErasurePlan, narrowing: Narrowing) -> None:
    """Stop, rather than leave out, records and cases hidden from this admin -- chosen or suggested:
    erasing does not grant reading, and an erasure that skipped them would be silently partial."""
    hidden = {one.id for one in plan.records if narrowing.hides(one.id) is not None}
    hidden |= {one.id for one in plan.cases if one.candidate_id and narrowing.hides(one.candidate_id) is not None}
    if hidden:
        raise HTTPException(
            status_code=403,
            detail=f"{len(hidden)} record(s) or case(s) in this erasure are hidden from your account (a conflict "
            "of interest or a blind role). Ask another admin to complete it, or run `cvscan erase` on the server.",
        )


@router.post("/erasures/plan", summary="What erasing these records and cases would do")
def plan_erasure(body: ScopeBody, store: StoreDep, narrowing: NarrowingDep) -> PlanView:
    if not body.candidate_ids and not body.case_ids:
        raise HTTPException(status_code=422, detail="Name a record or a case.")
    plan = store.erasure_plan(body.candidate_ids, body.case_ids)
    if not plan.chosen_records and not plan.chosen_cases:
        raise HTTPException(status_code=404, detail="Nothing by those ids to erase.")
    _visible(plan, narrowing)
    return _view(plan, store, narrowing)


@router.post(
    "/erasures",
    status_code=201,
    summary="Erase, exactly as planned",
    responses={412: {"description": "The plan changed: the body is the new plan."}},
)
def erase(body: EraseBody, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep) -> ErasedView:
    _visible(store.erasure_plan(body.candidate_ids, body.case_ids), narrowing)
    try:
        done = store.erase(
            candidate_ids=body.candidate_ids,
            case_ids=body.case_ids,
            fingerprint=body.fingerprint,
            end_cases=body.end_cases,
            conversations=body.conversations,
            request_ref=body.request_ref,
            actor=principal.actor,
        )
    except PlanChanged as exc:
        # The new plan is held to the same rule: a hidden record that entered scope stops it here.
        _visible(exc.plan, narrowing)
        return JSONResponse(  # type: ignore[return-value]
            status_code=412, content=_view(exc.plan, store, narrowing).model_dump()
        )
    except ErasureRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ErasedView(
        id=done.id,
        candidates=done.candidates,
        cases=done.cases,
        conversations=done.conversations,
        files_pending=done.files_pending,
        storage_pending=done.storage_pending,
        outside_files=done.outside_files,
    )


@router.get("/erasures", summary="Erasures done, newest first (counts only)")
def list_erasures(store: StoreDep) -> list[ErasureLine]:
    names = {user.id: user.name for user in store.users()}
    return [
        ErasureLine(
            id=one.id,
            at=one.at,
            by=names.get(one.actor_id or "", "")
            or {"cli": "the command line", "service": "the API token"}.get(one.actor_kind, one.actor_kind),
            request_ref=one.request_ref,
            candidate_count=one.candidate_count,
            case_count=one.case_count,
            conversation_count=one.conversation_count,
            files_pending=one.files_pending,
            storage_pending=one.storage_pending,
            deferred=one.deferred,
        )
        for one in store.erasures()
    ]


# Holds


class HoldView(BaseModel):
    id: str
    kind: Literal["candidate", "case"]
    subject_id: str
    subject: str = Field(description="The candidate's name or the case's title, as it stands now.")
    reason: str
    placed_by: str
    placed_at: str
    released_by: str | None = None
    released_at: str | None = None
    release_reason: str | None = None
    active: bool


class NewHold(BaseModel):
    kind: Literal["candidate", "case"]
    subject_id: str = _ID
    reason: str = Field(min_length=1, max_length=2000)


class Release(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


def _hold_view(store, hold: Hold, names: dict[str, str]) -> HoldView:
    subject = ""
    if hold.kind == "candidate" and hold.subject_id:
        found = store.get(hold.subject_id)
        subject = found.display_name if found else "A deleted candidate"
    elif hold.kind == "case" and hold.subject_id:
        record = store.case_record(hold.subject_id)
        subject = (
            "A minimised case" if record and record.case.minimised else (record.case.title if record else "A case")
        )
    return HoldView(
        id=hold.id,
        kind=hold.kind,
        subject_id=hold.subject_id,
        subject=subject,
        reason=hold.reason,
        placed_by=names.get(hold.placed_by or "", "the command line or the API token"),
        placed_at=hold.placed_at,
        released_by=names.get(hold.released_by or "") if hold.released_by else None,
        released_at=hold.released_at,
        release_reason=hold.release_reason,
        active=hold.active,
    )


def _hold_hidden(store, hold: Hold, narrowing: Narrowing) -> bool:
    """A hold whose subject is hidden from this admin: neither listed to them nor theirs to change."""
    if not hold.subject_id:
        return False
    if hold.kind == "candidate":
        return narrowing.hides(hold.subject_id) is not None
    return _case_hidden(store, hold.subject_id, narrowing)


def _refuse_hidden(hidden: bool) -> None:
    if hidden:
        raise HTTPException(
            status_code=403,
            detail="This record or case is hidden from your account (a conflict of interest or a blind role): "
            "ask another admin, or use `cvscan hold` on the server.",
        )


@router.get("/holds", summary="Legal holds, newest first")
def list_holds(
    store: StoreDep,
    narrowing: NarrowingDep,
    active: bool | None = Query(None, description="True: only active; false: only released."),
    candidate_id: str | None = Query(None, max_length=200, description="Only the active holds covering this record."),
    case_id: str | None = Query(None, max_length=200, description="Only the active holds covering this case."),
) -> list[HoldView]:
    names = {user.id: user.name for user in store.users()}
    if candidate_id or case_id:
        holds = store.holds_covering(
            candidate_ids=[candidate_id] if candidate_id else [], case_ids=[case_id] if case_id else []
        )
    else:
        holds = store.holds(active=active)
    return [_hold_view(store, one, names) for one in holds if not _hold_hidden(store, one, narrowing)]


@router.post("/holds", status_code=201, summary="Place a legal hold")
def place_hold(body: NewHold, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep) -> HoldView:
    if body.kind == "candidate":
        _refuse_hidden(narrowing.hides(body.subject_id) is not None)
    else:
        _refuse_hidden(_case_hidden(store, body.subject_id, narrowing))
    try:
        hold = store.place_hold(body.kind, body.subject_id, reason=body.reason, actor=principal.actor)
    except HoldRefused as exc:
        raise HTTPException(status_code=404 if "No such" in str(exc) else 422, detail=str(exc)) from exc
    return _hold_view(store, hold, {user.id: user.name for user in store.users()})


@router.post("/holds/{hold_id}/release", summary="Release a legal hold")
def release_hold(
    hold_id: str, body: Release, store: StoreDep, principal: PrincipalDep, narrowing: NarrowingDep
) -> HoldView:
    if (existing := store.hold(hold_id)) is not None:
        _refuse_hidden(_hold_hidden(store, existing, narrowing))
    try:
        hold = store.release_hold(hold_id, reason=body.reason, actor=principal.actor)
    except HoldRefused as exc:
        raise HTTPException(status_code=404 if "No such" in str(exc) else 409, detail=str(exc)) from exc
    return _hold_view(store, hold, {user.id: user.name for user in store.users()})
