"""Hiring cases: open one for a candidate, assign people, record conflicts of interest, close it.

Every read and every change goes through `cvscan.workflow.cases.standing`, for every principal:
a conflict or an outstanding declaration limits admins and the service like anyone else, and a
case someone has no part in answers 404, so its existence is not disclosed either.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ...accounts import CORPUS_ROLES
from ...store import CaseNotFound
from ...workflow.cases import (
    Assignment,
    AssignmentRefused,
    CaseRecord,
    CaseRole,
    Sight,
    Standing,
    standing,
)
from ...workflow.templates import AIVisibility, ChairAccess, Decision, EarlierStages, FormField, Reveal
from ..access import Principal, PrincipalDep
from ..deps import StoreDep

router = APIRouter(tags=["cases"])

_NOT_FOUND = "No such case."


class NewCase(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=200)
    template_version_id: str = Field(
        min_length=1,
        max_length=64,
        description="The published version to follow. A hiring round keeps one version for all its candidates.",
    )
    title: str | None = Field(default=None, max_length=200, description="Defaults to candidate and template.")
    position_ref: str | None = Field(default=None, max_length=200, description="The position, if any.")
    no_conflict: Literal[True] = Field(
        description="You open the case as its coordinator, so you declare first that you have no "
        "conflict of interest with the candidate."
    )


class StageRules(BaseModel):
    reveal: Reveal
    ai_visibility: AIVisibility
    chair_access: ChairAccess
    earlier_stages: EarlierStages
    decision: Decision
    quorum: int | None = None


class StageView(BaseModel):
    idx: int
    name: str
    state: str
    description: str | None = None
    rules: StageRules
    form: list[FormField]
    recommendation: list[str]


class AssignmentView(BaseModel):
    id: str
    stage_idx: int | None
    user_id: str
    user_name: str
    role: CaseRole
    deadline: str | None = None
    assigned_at: str
    removed_at: str | None = None
    remove_reason: str | None = Field(None, description="Coordinators only.")


class DeclarationView(BaseModel):
    user_id: str
    user_name: str
    conflict: bool
    kind: str
    note: str | None = None
    recorded_at: str


class CaseSummary(BaseModel):
    id: str
    title: str
    candidate_name: str
    template_name: str
    template_number: int
    state: str
    outcome: str | None = None
    opened_at: str
    my_roles: list[CaseRole]
    must_declare: bool


class CaseDetail(BaseModel):
    id: str
    title: str
    candidate_id: str | None = Field(None, description="Hidden until the person has declared.")
    candidate_name: str
    position_ref: str | None = None
    template_name: str
    template_number: int
    state: str
    outcome: str | None = None
    close_reason: str | None = None
    opened_at: str
    closed_at: str | None = None
    sight: str = Field(description="declare_first, participant or manager.")
    needs_coordinator: bool = Field(False, description="Its coordinators all left it: an admin appoints one.")
    manages: bool
    must_declare: bool
    stages: list[StageView]
    assignments: list[AssignmentView] = Field(description="Yours only until you have declared.")
    declarations: list[DeclarationView] = Field(default_factory=list, description="Coordinators only.")
    outcomes: list[str] = Field(description="How the case can be closed.")


class MyAssignment(BaseModel):
    id: str
    case_id: str
    case_title: str
    candidate_name: str
    case_state: str
    role: CaseRole
    stage_idx: int | None
    stage_name: str | None
    deadline: str | None = None
    must_declare: bool


class NewAssignment(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    role: CaseRole
    stage_idx: int | None = Field(None, ge=0, description="Required except for a coordinator.")
    deadline: date | None = None


class DeadlineChange(BaseModel):
    deadline: date | None


class DeclarationBody(BaseModel):
    conflict: bool
    note: str | None = Field(default=None, max_length=1000, description="Seen by the case's coordinators only.")


class EnteredConflict(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=1000)


class Closing(BaseModel):
    outcome: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=1000)


class CaseEvent(BaseModel):
    id: int
    at: str
    actor_kind: str
    actor_id: str | None = None
    actor_name: str | None = None
    subject_name: str | None = Field(None, description="Who the event is about, if anyone.")
    kind: str
    detail: dict[str, object]


def _standing(record: CaseRecord, principal: Principal) -> Standing:
    user = principal.user
    corpus = principal.service or (user is not None and user.role in CORPUS_ROLES)
    return standing(record, user.id if user else None, admin=principal.is_admin, corpus=corpus)


def _seen(store, case_id: str, principal: Principal) -> tuple[CaseRecord, Standing]:
    """The case and where the principal stands, or 404 if they may not know of it."""
    record = store.case_record(case_id)
    if record is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    seen = _standing(record, principal)
    if seen.sight is Sight.NONE:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return record, seen


def _managed(store, case_id: str, principal: Principal) -> CaseRecord:
    record, seen = _seen(store, case_id, principal)
    if seen.must_declare:
        raise HTTPException(status_code=403, detail="Declare whether you have a conflict of interest first.")
    if not seen.manages:
        raise HTTPException(status_code=403, detail="Only the case's coordinators can do this.")
    return record


def _assignment_view(one: Assignment, *, manager: bool) -> AssignmentView:
    view = AssignmentView.model_validate(one.model_dump())
    return view if manager else view.model_copy(update={"remove_reason": None})


def _detail(record: CaseRecord, seen: Standing) -> CaseDetail:
    case, doc = record.case, record.doc
    states = {one.idx: one.state for one in record.stages}
    stages = [
        StageView(
            idx=idx,
            name=stage.name,
            state=states.get(idx, "waiting"),
            description=stage.description,
            rules=StageRules(
                reveal=stage.reveal,
                ai_visibility=stage.ai_visibility,
                chair_access=stage.chair_access,
                earlier_stages=stage.earlier_stages,
                decision=stage.decision,
                quorum=stage.quorum,
            ),
            form=list(stage.form),
            recommendation=list(stage.recommendation),
        )
        for idx, stage in enumerate(doc.stages)
    ]
    manager = seen.sight is Sight.MANAGER
    if seen.sight is Sight.DECLARE_FIRST:
        people = list(seen.mine)
    elif manager:
        people = record.assignments
    else:
        people = record.visible_to(seen.mine)
    declarations = (
        [
            DeclarationView(
                user_id=one.user_id,
                user_name=one.user_name,
                conflict=one.conflict,
                kind=one.kind,
                note=one.note,
                recorded_at=one.recorded_at,
            )
            for one in record.declarations.values()
        ]
        if manager
        else []
    )
    return CaseDetail(
        id=case.id,
        title=case.title,
        candidate_id=None if seen.sight is Sight.DECLARE_FIRST else case.candidate_id,
        candidate_name=case.candidate_name,
        position_ref=case.position_ref,
        template_name=case.template_name,
        template_number=case.template_number,
        state=case.state,
        outcome=case.outcome,
        close_reason=case.close_reason if manager else None,
        opened_at=case.opened_at,
        closed_at=case.closed_at,
        sight=seen.sight.value,
        needs_coordinator=case.state == "open" and not record.coordinators(),
        manages=seen.manages,
        must_declare=seen.must_declare,
        stages=stages,
        assignments=[_assignment_view(one, manager=manager) for one in people],
        declarations=declarations,
        outcomes=[*doc.outcomes, "withdrawn"],
    )


def _left(record: CaseRecord) -> CaseDetail:
    """What someone who just declared a conflict gets back: they are out of the case, so nothing
    of it beyond what they already saw."""
    case = record.case
    return CaseDetail(
        id=case.id,
        title=case.title,
        candidate_name=case.candidate_name,
        template_name=case.template_name,
        template_number=case.template_number,
        state=case.state,
        opened_at=case.opened_at,
        sight=Sight.NONE.value,
        manages=False,
        must_declare=False,
        stages=[],
        assignments=[],
        outcomes=[],
    )


def _refused(exc: AssignmentRefused) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


@router.post("/cases", status_code=201, summary="Open a hiring case for a candidate")
def open_case(body: NewCase, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    user = principal.user
    if user is None:
        raise HTTPException(status_code=400, detail="A case needs a person as its coordinator; sign in to open one.")
    candidate = store.get(body.candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="No such candidate.")
    found = store.template_version(body.template_version_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such published template version.")
    info, doc = found
    version_id = info["id"]
    name = candidate.display_name
    case_id = store.open_case(
        candidate_id=candidate.id,
        candidate_name=name,
        title=(body.title or "").strip() or f"{name} — {info['template_name']}",
        position_ref=body.position_ref,
        version_id=version_id,
        doc=doc,
        coordinator_id=user.id,
        actor=principal.actor,
    )
    record, seen = _seen(store, case_id, principal)
    return _detail(record, seen)


@router.get("/cases", summary="Cases you can see")
def list_cases(
    principal: PrincipalDep, store: StoreDep, candidate_id: str | None = Query(None, max_length=200)
) -> list[CaseSummary]:
    found = []
    for record in store.case_records(candidate_id=candidate_id):
        seen = _standing(record, principal)
        if seen.sight is Sight.NONE:
            continue
        case = record.case
        found.append(
            CaseSummary(
                id=case.id,
                title=case.title,
                candidate_name=case.candidate_name,
                template_name=case.template_name,
                template_number=case.template_number,
                state=case.state,
                outcome=case.outcome,
                opened_at=case.opened_at,
                my_roles=sorted({one.role for one in seen.mine}),
                must_declare=seen.must_declare,
            )
        )
    return found


@router.get("/cases/{case_id}", summary="A case: its stages and rules, and who is assigned")
def get_case(case_id: str, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    return _detail(*_seen(store, case_id, principal))


@router.get("/assignments/mine", summary="What you are assigned to, with any declaration still owed")
def my_assignments(principal: PrincipalDep, store: StoreDep) -> list[MyAssignment]:
    if principal.user is None:
        return []
    mine = []
    for record in store.case_records():
        seen = _standing(record, principal)
        for one in seen.mine:
            mine.append(
                MyAssignment(
                    id=one.id,
                    case_id=record.case.id,
                    case_title=record.case.title,
                    candidate_name=record.case.candidate_name,
                    case_state=record.case.state,
                    role=one.role,
                    stage_idx=one.stage_idx,
                    stage_name=record.doc.stages[one.stage_idx].name if one.stage_idx is not None else None,
                    deadline=one.deadline,
                    must_declare=seen.must_declare,
                )
            )
    return mine


@router.post("/cases/{case_id}/assignments", status_code=201, summary="Assign someone to the case or a stage")
def add_assignment(case_id: str, body: NewAssignment, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    _managed(store, case_id, principal)
    person = store.user(body.user_id)
    if person is None:
        raise HTTPException(status_code=404, detail="No such account.")
    try:
        store.add_assignment(
            case_id,
            user_id=person.id,
            user_corpus=person.role in CORPUS_ROLES,
            role=body.role,
            stage_idx=body.stage_idx,
            deadline=body.deadline.isoformat() if body.deadline else None,
            actor=principal.actor,
        )
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _detail(*_seen(store, case_id, principal))


@router.delete("/assignments/{assignment_id}", summary="Remove someone's assignment")
def remove_assignment(
    assignment_id: str,
    principal: PrincipalDep,
    store: StoreDep,
    reason: str | None = Query(None, max_length=500),
) -> CaseDetail:
    case_id = store.case_of_assignment(assignment_id)
    if case_id is None:
        raise HTTPException(status_code=404, detail="No such assignment.")
    _managed(store, case_id, principal)
    try:
        store.remove_assignment(assignment_id, reason=reason, actor=principal.actor)
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _detail(*_seen(store, case_id, principal))


@router.patch("/assignments/{assignment_id}", summary="Change an assignment's deadline")
def change_assignment(assignment_id: str, body: DeadlineChange, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    case_id = store.case_of_assignment(assignment_id)
    if case_id is None:
        raise HTTPException(status_code=404, detail="No such assignment.")
    _managed(store, case_id, principal)
    try:
        store.set_deadline(assignment_id, body.deadline.isoformat() if body.deadline else None, actor=principal.actor)
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _detail(*_seen(store, case_id, principal))


@router.put("/cases/{case_id}/declaration", summary="Declare whether you have a conflict of interest")
def declare(case_id: str, body: DeclarationBody, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    user = principal.user
    if user is None:
        raise HTTPException(status_code=400, detail="A declaration is a person's.")
    record, seen = _seen(store, case_id, principal)
    # Anyone who can see a case may recuse themself from it -- an admin or staff member who is not
    # assigned included. Only the assigned are asked for "no conflict".
    if not seen.mine and not body.conflict:
        raise HTTPException(status_code=403, detail="You are not assigned to this case.")
    try:
        store.declare(case_id, user.id, conflict=body.conflict, note=body.note, entered=False, actor=principal.actor)
    except (AssignmentRefused, CaseNotFound) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if body.conflict:
        return _left(record)
    return _detail(*_seen(store, case_id, principal))


@router.post("/cases/{case_id}/conflicts", status_code=201, summary="Record that someone has a conflict of interest")
def enter_conflict(case_id: str, body: EnteredConflict, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    record = _managed(store, case_id, principal)
    if store.user(body.user_id) is None:
        raise HTTPException(status_code=404, detail="No such account.")
    yourself = principal.user is not None and principal.user.id == body.user_id
    try:
        # A coordinator recording their own conflict is declaring it, and leaves the case.
        store.declare(case_id, body.user_id, conflict=True, note=body.note, entered=not yourself, actor=principal.actor)
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _left(record) if yourself else _detail(*_seen(store, case_id, principal))


@router.post("/cases/{case_id}/close", summary="Close the case with an outcome")
def close_case(case_id: str, body: Closing, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    record = _managed(store, case_id, principal)
    allowed = [*record.doc.outcomes, "withdrawn"]
    if body.outcome not in allowed:
        raise HTTPException(status_code=422, detail=f"Outcome must be one of: {', '.join(allowed)}.")
    try:
        store.close_case(case_id, outcome=body.outcome, reason=body.reason, actor=principal.actor)
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _detail(*_seen(store, case_id, principal))


@router.get("/cases/{case_id}/events", summary="The case's log: who did what, when")
def case_events(case_id: str, principal: PrincipalDep, store: StoreDep) -> list[CaseEvent]:
    _managed(store, case_id, principal)
    return [CaseEvent.model_validate(one) for one in store.case_events(case_id)]
