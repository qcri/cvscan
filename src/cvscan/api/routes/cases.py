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
from ...store import CaseNotFound, TemplateGone, UnitRefused
from ...store.case_deletion import CaseDeletionRefused, DeletionReason
from ...workflow.cases import (
    Assignment,
    AssignmentRefused,
    CaseRecord,
    CaseRole,
    Sight,
    Standing,
    standing,
)
from ...workflow.stages import (
    NO_ACCESS,
    DecisionSight,
    EvaluationState,
    StageFile,
    StageState,
    needs_intervention,
    stage_access,
)
from ...workflow.templates import AIVisibility, ChairAccess, Decision, EarlierStages, FormField, Reveal
from ...workflow.units import EVERYTHING, Reach
from ..access import NarrowingDep, Principal, PrincipalDep, refused_for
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
    unit_id: str | None = Field(
        default=None,
        max_length=64,
        description="With units on, the unit the case is for: one holding a record of the candidate. "
        "Fixed once the case opens. Scoped staff with one such unit may leave it out; install-wide "
        "staff and admins who leave it out open an install-wide case.",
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
    deadline: str | None = None
    opened_at: str | None = None
    roster_size: int | None = None
    submitted: int | None = Field(None, description="How many have submitted, for those who see the stage's status.")
    revealed_at: str | None = None
    revealed_how: str | None = None
    revealed_submitted: int | None = None
    outcome: str | None = Field(None, description="The stage's decision, for those who may read it.")
    mine: str | None = Field(
        None, description="Your evaluation here: to_do, draft, submitted, lapsed; absent if you do not evaluate."
    )
    needs_intervention: list[str] = Field(description="For those who see the status.")
    readable: bool = Field(False, description="You may open the stage's page.")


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
    replaces: str | None = Field(None, description="The evaluator this one replaced, after the stage opened.")


class DeclarationView(BaseModel):
    user_id: str
    user_name: str
    conflict: bool
    kind: str
    note: str | None = None
    recorded_at: str


class StageLine(BaseModel):
    """A stage in one line: what the case page shows of it to anyone who can see the case."""

    idx: int
    name: str
    state: str


class CaseSummary(BaseModel):
    id: str
    candidate_id: str = Field(description="The record the case was opened on.")
    title: str
    position_ref: str | None = None
    candidate_name: str
    template_name: str
    template_number: int
    state: str
    outcome: str | None = None
    opened_at: str
    my_roles: list[CaseRole]
    must_declare: bool
    stages: list[StageLine] = Field(default_factory=list, description="The stages and where each stands.")
    minimised: str | None = Field(
        None,
        description="Set when the case was minimised -- `request` (an erasure) or `retention`: it keeps no "
        "candidate, free text or evidence, and takes no change (docs/erasure.md).",
    )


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
    minimised: str | None = Field(
        None,
        description="Set when the case was minimised -- `request` (an erasure) or `retention`: it keeps no "
        "candidate, free text or evidence, and takes no change (docs/erasure.md).",
    )
    candidate_present: bool = Field(
        True, description="The candidate's record is still in the CV database (false once deleted)."
    )


class MyAssignment(BaseModel):
    id: str
    case_id: str
    case_title: str
    position_ref: str | None = None
    candidate_name: str
    case_state: str
    role: CaseRole
    stage_idx: int | None
    stage_name: str | None
    stage_state: str | None = None
    stage_deadline: str | None = None
    deadline: str | None = None
    must_declare: bool
    minimised: str | None = Field(None, description="As on a case: `request` or `retention` once minimised.")
    mine: str | None = Field(
        None,
        description="Your evaluation: to_do, draft, submitted, lapsed (evaluators); to_decide for a chair "
        "who records the decision of a stage that has revealed.",
    )


class NewAssignment(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    role: CaseRole
    stage_idx: int | None = Field(None, ge=0, description="Required except for a coordinator.")
    deadline: date | None = None
    replaces: str | None = Field(
        None, max_length=64, description="Once a stage has opened: the departed evaluator this one replaces."
    )
    reason: str | None = Field(None, max_length=1000, description="Why, for a replacement.")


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


def _reach(store, principal: Principal) -> Reach:
    """The units whose cases a staff member sees without a part in them (`cvscan.workflow.units`)."""
    user = principal.user
    if user is None or user.role not in CORPUS_ROLES:
        return EVERYTHING
    return store.reach_for(user)


def _standing(record: CaseRecord, principal: Principal, reach: Reach = EVERYTHING) -> Standing:
    """`reach`: with units on, staff see a case they have no part in only if it is one of their
    units' -- or, for install-wide staff, any case, including those opened before units."""
    user = principal.user
    corpus = principal.service or (user is not None and user.role in CORPUS_ROLES and reach.covers_case(record.case))
    return standing(record, user.id if user else None, admin=principal.is_admin, corpus=corpus)


def _seen(store, case_id: str, principal: Principal) -> tuple[CaseRecord, Standing]:
    """The case and where the principal stands, or 404 if they may not know of it. A stage whose
    deadline has passed reveals first, so nobody reads a case its own rules have moved on from."""
    store.settle(case_id)
    record = store.case_record(case_id)
    if record is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    seen = _standing(record, principal, _reach(store, principal))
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


def _my_part(file: StageFile, role: CaseRole, user_id: str) -> str | None:
    """What the person's part in the stage asks of them now: their evaluation's state, or, for a
    chair, the decision once the stage has revealed and they may record it."""
    if role is CaseRole.EVALUATOR:
        return _my_evaluation(file, user_id)
    if role is CaseRole.CHAIR and file.stage.state == StageState.REVEALED and user_id in file.eligible_decider_ids():
        return "to_decide"
    return None


def _my_evaluation(file: StageFile, user_id: str | None) -> str | None:
    """Where the person's own evaluation in the stage stands, if they evaluate there."""
    if user_id is None or not any(one.user_id == user_id for one in file.evaluators()):
        return None
    mine = file.mine(user_id)
    if any(one.state is EvaluationState.SUBMITTED for one in mine):
        return "submitted"
    if any(one.user_id == user_id and file.decided_without(one) for one in file.evaluators()):
        return "lapsed"
    if any(one.state is EvaluationState.DRAFT for one in mine):
        return "draft"
    if any(one.state is EvaluationState.LAPSED for one in mine):
        return "lapsed"
    return "to_do"


def _stage_view(file: StageFile, seen: Standing, user_id: str | None) -> StageView:
    rules, stage = file.rules, file.stage
    access = stage_access(file, seen, user_id) if seen.sight is not Sight.DECLARE_FIRST else NO_ACCESS
    decision = file.decision()
    return StageView(
        idx=file.idx,
        name=rules.name,
        state=stage.state,
        description=rules.description,
        rules=StageRules(
            reveal=rules.reveal,
            ai_visibility=rules.ai_visibility,
            chair_access=rules.chair_access,
            earlier_stages=rules.earlier_stages,
            decision=rules.decision,
            quorum=rules.quorum,
        ),
        form=list(rules.form),
        recommendation=list(rules.recommendation),
        deadline=stage.deadline,
        opened_at=stage.opened_at,
        roster_size=stage.roster_size,
        submitted=len(file.current()) if access.status else None,
        revealed_at=stage.revealed_at,
        revealed_how=stage.revealed_how,
        revealed_submitted=stage.revealed_submitted,
        outcome=decision.outcome if decision and access.decision is not DecisionSight.NONE else None,
        mine=_my_evaluation(file, user_id) if access.roles else None,
        needs_intervention=needs_intervention(file) if access.status else [],
        readable=access.any or access.manage,
    )


def _detail(store, record: CaseRecord, seen: Standing, user_id: str | None) -> CaseDetail:
    case, doc = record.case, record.doc
    stages = [_stage_view(store.stage_file(case.id, idx), seen, user_id) for idx in range(len(doc.stages))]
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
        candidate_id=None if seen.sight is Sight.DECLARE_FIRST or case.minimised else case.candidate_id,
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
        outcomes=[] if case.minimised else [*doc.outcomes, "withdrawn"],
        minimised=case.minimised_how if case.minimised else None,
        candidate_present=bool(case.candidate_id) and store.get(case.candidate_id) is not None,
    )


def _user(principal: Principal) -> str | None:
    return principal.user.id if principal.user else None


def _view(store, case_id: str, principal: Principal) -> CaseDetail:
    record, seen = _seen(store, case_id, principal)
    return _detail(store, record, seen, _user(principal))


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
def open_case(body: NewCase, principal: PrincipalDep, store: StoreDep, narrowing: NarrowingDep) -> CaseDetail:
    user = principal.user
    if user is None:
        raise HTTPException(status_code=400, detail="A case needs a person as its coordinator; sign in to open one.")
    if (hidden := narrowing.hides(body.candidate_id)) is not None:
        # Someone conflicted with, evaluating blind, or yet to declare on this candidate cannot be the
        # coordinator of another case about them: coordinating reads what they may not.
        raise refused_for(hidden)
    candidate = store.get(body.candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="No such candidate.")
    found = store.template_version(body.template_version_id)
    seen = narrowing.reach.seen
    if found is None or (seen is not None and found[0]["unit_id"] not in seen):
        # Another unit's template is not there for this person, as a missing one is not.
        raise HTTPException(status_code=404, detail="No such published template version.")
    info, doc = found
    version_id = info["id"]
    unit = _case_unit(store, narrowing, candidate.id, body.unit_id)
    if info["unit_id"] and info["unit_id"] != unit:
        raise HTTPException(
            status_code=422, detail="That template is another unit's: choose a shared one or your unit's."
        )
    name = candidate.display_name
    try:
        case_id = store.open_case(
            candidate_id=candidate.id,
            candidate_name=name,
            title=(body.title or "").strip() or f"{name} — {info['template_name']}",
            position_ref=body.position_ref,
            version_id=version_id,
            doc=doc,
            coordinator_id=user.id,
            actor=principal.actor,
            unit_id=unit,
        )
    except (UnitRefused, TemplateGone) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _view(store, case_id, principal)


def _case_unit(store, narrowing, candidate_id: str, asked: str | None) -> str | None:
    """The unit a new case is for: one of the opener's units holding a live record of the candidate.
    None for a case opened install-wide (units off, or install-wide staff naming no unit)."""
    if not store.units_on():
        if asked:
            raise HTTPException(status_code=409, detail="Units are off on this install.")
        return None
    reach = narrowing.reach
    live = {unit.id: unit.name for unit in store.units()}
    holding = {r.unit_id for r in store.records_of(candidate_id, reach.units) if r.unit_id in live}
    if asked:
        if asked not in holding:
            raise HTTPException(
                status_code=422, detail="That unit has no record of this candidate you can open a case for."
            )
        return asked
    if reach.everything:
        return None
    if len(holding) == 1:
        return next(iter(holding))
    names = ", ".join(sorted(live[one] for one in holding))
    raise HTTPException(status_code=422, detail=f"Say which of your units the case is for: {names}.")


@router.get("/cases", summary="Cases you can see")
def list_cases(
    principal: PrincipalDep, store: StoreDep, candidate_id: str | None = Query(None, max_length=200)
) -> list[CaseSummary]:
    store.settle_all()
    found = []
    # A candidate's cases include those opened on another record of the same person (the same
    # email), as narrowing and the other-cases warning count them, so nobody opens a second case
    # for someone who already has one under an older CV.
    about: list[str | None] = [candidate_id]
    if candidate_id is not None:
        about += store.same_person(frozenset({candidate_id})).get(candidate_id, [])
    records = [record for one in about for record in store.case_records(candidate_id=one)]
    reach = _reach(store, principal)
    for record in records:
        seen = _standing(record, principal, reach)
        if seen.sight is Sight.NONE:
            continue
        case = record.case
        found.append(
            CaseSummary(
                id=case.id,
                candidate_id=case.candidate_id,
                position_ref=case.position_ref,
                title=case.title,
                candidate_name=case.candidate_name,
                template_name=case.template_name,
                template_number=case.template_number,
                state=case.state,
                outcome=case.outcome,
                opened_at=case.opened_at,
                my_roles=sorted({one.role for one in seen.mine}),
                must_declare=seen.must_declare,
                stages=[StageLine(idx=stage.idx, name=stage.name, state=stage.state) for stage in record.stages],
                minimised=case.minimised_how if case.minimised else None,
            )
        )
    return found


@router.get("/cases/{case_id}", summary="A case: its stages and rules, and who is assigned")
def get_case(case_id: str, principal: PrincipalDep, store: StoreDep) -> CaseDetail:
    return _view(store, case_id, principal)


@router.get("/assignments/mine", summary="What you are assigned to, with any declaration still owed")
def my_assignments(principal: PrincipalDep, store: StoreDep) -> list[MyAssignment]:
    if principal.user is None:
        return []
    store.settle_all()
    mine = []
    for record in store.case_records():
        seen = _standing(record, principal)
        for one in seen.mine:
            file = store.stage_file(record.case.id, one.stage_idx) if one.stage_idx is not None else None
            mine.append(
                MyAssignment(
                    id=one.id,
                    case_id=record.case.id,
                    case_title=record.case.title,
                    position_ref=record.case.position_ref,
                    candidate_name=record.case.candidate_name,
                    case_state=record.case.state,
                    role=one.role,
                    stage_idx=one.stage_idx,
                    stage_name=record.doc.stages[one.stage_idx].name if one.stage_idx is not None else None,
                    stage_state=file.stage.state if file else None,
                    stage_deadline=file.stage.deadline if file else None,
                    deadline=one.deadline,
                    must_declare=seen.must_declare,
                    minimised=record.case.minimised_how if record.case.minimised else None,
                    mine=_my_part(file, one.role, principal.user.id) if file and not seen.must_declare else None,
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
            replaces=body.replaces,
            reason=(body.reason or "").strip() or None,
        )
    except AssignmentRefused as exc:
        raise _refused(exc) from exc
    return _view(store, case_id, principal)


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
    return _view(store, case_id, principal)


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
    return _view(store, case_id, principal)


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
    return _view(store, case_id, principal)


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
    return _left(record) if yourself else _view(store, case_id, principal)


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
    return _view(store, case_id, principal)


class CaseDeletion(BaseModel):
    reason: DeletionReason = Field(
        description="Why it is deleted, for the account history: opened by mistake, a duplicate of another "
        "case, a test, or other. Fixed words, so the history never holds a sentence naming the candidate."
    )


class CaseDeleted(BaseModel):
    deleted: bool = True


@router.post(
    "/cases/{case_id}/delete",
    summary="Delete a case and everything under it (admins)",
    responses={404: {"description": "No such case"}, 409: {"description": "A legal hold covers it"}},
)
def delete_case(case_id: str, body: CaseDeletion, principal: PrincipalDep, store: StoreDep) -> CaseDeleted:
    """For a case opened by mistake, for a test or twice: its stages, assignments, evaluations,
    decisions, comments and log all go, and the account history records who deleted it and why.
    What its evaluators were shown is kept, so the candidate's other cases still label their
    independence. Refused while a legal hold covers the case or its candidate."""
    try:
        gone = store.delete_case(case_id, reason=body.reason, actor=principal.actor)
    except CaseDeletionRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if gone is None:
        raise HTTPException(status_code=404, detail="No such case.")
    return CaseDeleted()


class OtherCase(BaseModel):
    """Another open case about the same person, where someone being assigned here already has a part."""

    id: str
    title: str
    parts: list[str] = Field(description="Their parts there, in words: “Evaluator in Interview”.")


class Overlap(BaseModel):
    """Someone's parts in other open cases about the same candidate. Whether a part exists and what
    the asker may read of it are kept apart: independence does not stop at what one coordinator
    administers."""

    cases: list[OtherCase] = Field(description="The cases the asker can read, named.")
    unseen: int = Field(0, description="Further cases with a part, which the asker cannot read: counted, not named.")


@router.get(
    "/cases/{case_id}/other-cases",
    summary="Someone's parts in other open cases about the same candidate, before assigning them here",
)
def other_cases(
    case_id: str, principal: PrincipalDep, store: StoreDep, user_id: str = Query(min_length=1, max_length=200)
) -> Overlap:
    """For whoever assigns people. Two parts about one person can pull against each other: a blind
    evaluator there has the candidate hidden from them in the CV database, while a chair or observer
    here reads what that stage withholds, and their evaluation there is then not independent. The
    coordinator decides knowing it; nothing is refused.

    The same person under another record (the same email) counts, as it does for narrowing.
    """
    record = _managed(store, case_id, principal)
    candidate_id = record.case.candidate_id
    people = [candidate_id, *store.same_person(frozenset({candidate_id})).get(candidate_id, [])]
    found: list[OtherCase] = []
    unseen = 0
    for about in people:
        for other in store.case_records(candidate_id=about):
            if other.case.id == case_id or other.case.state != "open":
                continue
            theirs = [one for one in other.active() if one.user_id == user_id]
            if not theirs:
                continue
            if _standing(other, principal, _reach(store, principal)).sight is Sight.NONE:
                # A case the asker cannot see (a conflict there; another unit's, from step 4b):
                # the overlap still counts, but the case stays unnamed, as everywhere else.
                unseen += 1
                continue
            parts = [
                f"{ROLE_WORD[one.role]} in {other.doc.stages[one.stage_idx].name}"
                if one.stage_idx is not None
                else ROLE_WORD[one.role]
                for one in sorted(theirs, key=lambda one: (one.stage_idx is None, one.stage_idx or 0))
            ]
            found.append(OtherCase(id=other.case.id, title=other.case.title, parts=parts))
    return Overlap(cases=found, unseen=unseen)


#: A part's name in a sentence.
ROLE_WORD = {
    CaseRole.COORDINATOR: "Coordinator",
    CaseRole.CHAIR: "Chair",
    CaseRole.EVALUATOR: "Evaluator",
    CaseRole.OBSERVER: "Observer",
}


@router.get("/cases/{case_id}/events", summary="The case's log: who did what, when")
def case_events(case_id: str, principal: PrincipalDep, store: StoreDep) -> list[CaseEvent]:
    _managed(store, case_id, principal)
    return [CaseEvent.model_validate(one) for one in store.case_events(case_id)]
