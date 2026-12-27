"""A stage at work: open it, evaluate, reveal, decide, reopen, discuss; and the candidate's packet.

Every response here is built from `cvscan.workflow.stages.stage_access` for the principal asking,
admins and the service included: what someone may not see is never sent, so hiding it in the page
is never what protects it. Reading evaluations before the reveal, where a chair mode allows it, is
written to the case's log each time.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from ...models import ExtractedCV, IntegrityFlag, ScoreBreakdown
from ...pdf import document_at
from ...store import CaseNotFound
from ...workflow.cases import CaseRecord, CaseRole, Sight, Standing
from ...workflow.stages import (
    AnswersRefused,
    DecisionSight,
    Evaluation,
    EvaluationState,
    StageAccess,
    StageChanged,
    StageFile,
    StageRefused,
    StageState,
    assessment_visible,
    check_close,
    needs_intervention,
    stage_access,
    tally,
)
from ...workflow.templates import FormField
from ..access import Principal, PrincipalDep
from ..deps import StoreDep
from ..schemas import DocumentRow
from .candidates import get_pdf
from .cases import StageRules, _seen
from .documents import get_document

router = APIRouter(tags=["stages"])


# Shapes


class EvaluationView(BaseModel):
    id: str
    user_id: str
    user_name: str
    version: int
    answers: dict[str, Any]
    recommendation: str | None = None
    state: EvaluationState
    after_reveal: bool = Field(description="Submitted (or, for a draft, started) once evaluations could be read.")
    updated_at: str
    submitted_at: str | None = None


class EvaluatorFile(BaseModel):
    """One evaluator's evaluation as others read it: the current version, and every one before it."""

    user_id: str
    user_name: str
    current: EvaluationView
    amended: bool = Field(description="The current version is an amendment made after the reveal.")
    versions: list[EvaluationView] = Field(description="Every submitted version, oldest (the original) first.")


class RosterLine(BaseModel):
    assignment_id: str
    user_id: str
    user_name: str
    role: CaseRole
    deadline: str | None = None
    submitted_at: str | None = Field(None, description="When they first submitted; evaluators only.")
    late: bool = Field(False, description="Their own or the stage's deadline has passed and they have not submitted.")
    replaces: str | None = Field(None, description="The assignment this one replaces, if any.")
    declared: bool = Field(description="Has answered the conflict-of-interest question.")


class DepartedLine(BaseModel):
    assignment_id: str
    user_name: str
    role: CaseRole
    removed_at: str
    reason: str | None = Field(None, description="Why they left. Coordinators only.")
    replaced: bool
    replace_reason: str | None = Field(None, description="Why they were replaced as they were. Coordinators only.")


class TallyView(BaseModel):
    options: list[str]
    current: dict[str, int] = Field(description="Each evaluator's latest submitted recommendation, counted.")
    original: dict[str, int] = Field(description="The same count over first submissions, before any amendment.")
    submitted: int
    roster: int
    leading: str | None = None
    carries: bool | None = None
    needed: int | None = None


class DecisionView(BaseModel):
    round: int
    outcome: str
    rationale: str | None = Field(None, description="Absent where only the outcome may be read.")
    decided_by_name: str
    decided_at: str
    superseded_at: str | None = None
    reopen_reason: str | None = Field(None, description="Why the stage was reopened, superseding this decision.")
    evaluations_counted: int | None = Field(None, description="How many evaluations the decision rested on.")


class CommentView(BaseModel):
    id: str
    user_id: str
    user_name: str
    body: str
    created_at: str


class StageAllowed(BaseModel):
    evaluate: bool
    amend: bool
    decide: bool
    comment: bool
    open: bool
    close: str | None = Field(None, description="`closed` or `closed_early` if the stage can be closed now.")
    skip: bool
    reopen: bool


class StageWork(BaseModel):
    case_id: str
    case_title: str
    candidate_name: str
    case_state: str
    idx: int
    name: str
    description: str | None = None
    state: StageState
    rules: StageRules
    form: list[FormField]
    recommendation: list[str]
    outcomes: list[str] = Field(description="What the decider picks from.")
    my_roles: list[CaseRole]
    deadline: str | None = None
    opened_at: str | None = None
    roster_size: int | None = None
    submitted: int | None = Field(None, description="How many have submitted; for those who see the status.")
    revealed_at: str | None = None
    revealed_how: str | None = None
    revealed_submitted: int | None = None
    close_reason: str | None = None
    skip_reason: str | None = None
    reopen_reason: str | None = None
    round: int
    roster: list[RosterLine]
    departed: list[DepartedLine]
    mine: list[EvaluationView] = Field(description="Everything you wrote here, drafts too.")
    evaluations: list[EvaluatorFile]
    reads_evaluations: bool = Field(
        False, description="You may read the stage's submitted evaluations now (so an empty list means none)."
    )
    read_early: bool = Field(False, description="You are reading evaluations before the reveal; it is logged.")
    blind_until_submitted: bool = Field(
        False,
        description="Revealed, but you have not submitted: you read the others once yours is in, "
        "so your evaluation stays independent.",
    )
    decision_basis: str | None = Field(
        None, description="For the decider: send it with the decision; it is refused if the evaluations changed."
    )
    tally: TallyView | None = None
    decisions: list[DecisionView]
    comments: list[CommentView]
    discussion: bool = False
    allowed: StageAllowed
    needs_intervention: list[str]


class Opening(BaseModel):
    deadline: datetime | None = Field(
        None, description="The stage's deadline. Required for `reveal: deadline`; without a zone it is read as UTC."
    )

    @field_validator("deadline")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)


class StageClosing(BaseModel):
    reason: str | None = Field(None, max_length=1000, description="Required when closing early.")


class Reasoned(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _said(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("say why")
        return value.strip()


class Draft(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict, max_length=60)
    recommendation: str | None = Field(None, max_length=40)


class DecisionBody(BaseModel):
    outcome: str = Field(min_length=1, max_length=40)
    rationale: str = Field(min_length=1, max_length=10000)
    basis: str = Field(
        min_length=1, max_length=64, description="The stage's `decision_basis` as you read it: what you decided on."
    )

    @field_validator("rationale")
    @classmethod
    def _said(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a decision needs its rationale")
        return value.strip()


class CommentBody(BaseModel):
    body: str = Field(min_length=1, max_length=10000)

    @field_validator("body")
    @classmethod
    def _said(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("empty")
        return value.strip()


class Assessment(BaseModel):
    """cvscan's own reading of the candidate: an opinion, shown per the stage's AI-visibility rule."""

    education_score: ScoreBreakdown
    experience_score: ScoreBreakdown
    best_world_rank: int | None = None
    featured_for: list[str] = Field(default_factory=list)
    integrity_flags: list[IntegrityFlag] = Field(default_factory=list)


class CandidatePacket(BaseModel):
    """What an assigned person reads about the candidate: the CV and what came with it."""

    case_id: str
    candidate_id: str
    name: str
    cv: ExtractedCV
    raw_text: str
    has_pdf: bool
    documents: list[DocumentRow]
    assessment: Assessment | None = None
    assessment_note: str | None = Field(None, description="Why the assessment is not shown, when it is not.")


# Building responses


def _view(one: Evaluation) -> EvaluationView:
    return EvaluationView.model_validate(one.model_dump())


def _user_id(principal: Principal) -> str | None:
    return principal.user.id if principal.user else None


def _late(file: StageFile, deadline: str | None, now: datetime) -> bool:
    due = [one for one in (deadline, file.stage.deadline) if one]
    if not due or file.state is not StageState.EVALUATING:
        return False
    return any(_moment(one) <= now for one in due)


def _moment(text: str) -> datetime:
    """An assignment's deadline is a date (due by its end, UTC); a stage's is a moment."""
    if len(text) == 10:
        return datetime.fromisoformat(text).replace(hour=23, minute=59, second=59, tzinfo=UTC)
    found = datetime.fromisoformat(text)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _work(file: StageFile, seen: Standing, access: StageAccess, user_id: str | None) -> StageWork:
    record, rules, stage = file.record, file.rules, file.stage
    now = datetime.now(UTC)
    manager = seen.sight is Sight.MANAGER
    firsts = file.originals()
    on_stage = bool(access.roles) or manager
    roster: list[RosterLine] = []
    departed: list[DepartedLine] = []
    if access.status:
        for one in record.active():
            if one.stage_idx != file.idx:
                continue
            first = firsts.get(one.id)
            roster.append(
                RosterLine(
                    assignment_id=one.id,
                    user_id=one.user_id,
                    user_name=one.user_name,
                    role=one.role,
                    deadline=one.deadline,
                    submitted_at=first.submitted_at if first else None,
                    late=one.role is CaseRole.EVALUATOR and first is None and _late(file, one.deadline, now),
                    replaces=one.replaces,
                    declared=one.user_id in record.declarations,
                )
            )
        # Who took each departed evaluator's place, ever: a replacement who later left still did.
        replaced = {one.replaces: one for one in record.assignments if one.replaces}
        for one in record.assignments:
            if one.stage_idx == file.idx and one.removed_at and stage.opened_at and one.removed_at >= stage.opened_at:
                departed.append(
                    DepartedLine(
                        assignment_id=one.id,
                        user_name=one.user_name,
                        role=one.role,
                        removed_at=one.removed_at,
                        reason=one.remove_reason if manager else None,
                        replaced=one.id in replaced,
                        replace_reason=replaced[one.id].replace_reason if manager and one.id in replaced else None,
                    )
                )
    evaluations: list[EvaluatorFile] = []
    if access.evaluations:
        by_assignment: dict[str, list[Evaluation]] = {}
        for written in file.submitted():
            by_assignment.setdefault(written.assignment_id, []).append(written)
        for versions in by_assignment.values():
            versions.sort(key=lambda ev: ev.version)
            current = versions[-1]
            evaluations.append(
                EvaluatorFile(
                    user_id=current.user_id,
                    user_name=current.user_name,
                    current=_view(current),
                    amended=len(versions) > 1,
                    versions=[_view(one) for one in versions],
                )
            )
        evaluations.sort(key=lambda one: one.versions[0].submitted_at or "")
    decisions = (
        [
            DecisionView(
                round=one.round,
                outcome=one.outcome,
                rationale=one.rationale if access.decision is DecisionSight.FULL else None,
                decided_by_name=one.decided_by_name,
                decided_at=one.decided_at,
                superseded_at=one.superseded_at,
                reopen_reason=one.reopen_reason if on_stage else None,
                evaluations_counted=len(one.basis["evaluations"]) if one.basis else None,
            )
            for one in file.decisions
        ]
        if access.decision is not DecisionSight.NONE
        else []
    )
    counted = tally(file) if access.tally else None
    close: str | None = None
    if access.manage and file.state is StageState.EVALUATING:
        try:
            close = check_close(file, reason="(asked)").value
        except StageRefused:
            close = None
    return StageWork(
        case_id=record.case.id,
        case_title=record.case.title,
        candidate_name=record.case.candidate_name,
        case_state=record.case.state,
        idx=file.idx,
        name=rules.name,
        description=rules.description,
        state=file.state,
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
        outcomes=list(rules.decision.outcomes),
        my_roles=sorted(access.roles),
        deadline=stage.deadline,
        opened_at=stage.opened_at,
        roster_size=stage.roster_size,
        submitted=len(file.current()) if access.status else None,
        revealed_at=stage.revealed_at,
        revealed_how=stage.revealed_how,
        revealed_submitted=stage.revealed_submitted,
        close_reason=stage.close_reason if on_stage else None,
        skip_reason=stage.skip_reason if on_stage else None,
        reopen_reason=stage.reopen_reason if on_stage else None,
        round=stage.round,
        roster=roster,
        departed=departed,
        mine=[_view(one) for one in file.mine(user_id) if CaseRole.EVALUATOR in access.roles or one.user_id == user_id],
        evaluations=evaluations,
        reads_evaluations=access.evaluations,
        read_early=access.early,
        blind_until_submitted=file.blind_writer(user_id),
        decision_basis=file.basis_token() if access.decide else None,
        tally=TallyView.model_validate(asdict(counted)) if counted else None,
        decisions=decisions,
        comments=[CommentView.model_validate(one.model_dump()) for one in file.comments] if access.discussion else [],
        discussion=access.discussion,
        allowed=StageAllowed(
            evaluate=access.evaluate,
            amend=access.amend,
            decide=access.decide,
            comment=access.comment,
            open=access.manage and file.state is StageState.WAITING,
            close=close,
            skip=access.manage and file.state is StageState.WAITING,
            reopen=access.manage and file.state is StageState.DECIDED,
        ),
        needs_intervention=needs_intervention(file) if access.status else [],
    )


def _load(store, case_id: str, idx: int, principal: Principal) -> tuple[StageFile, Standing, StageAccess]:
    """The stage and what the principal may do in it; 404 if they may not know of it."""
    _record, seen = _seen(store, case_id, principal)
    if seen.must_declare:
        raise HTTPException(status_code=403, detail="Declare whether you have a conflict of interest first.")
    try:
        file = store.stage_file(case_id, idx)
    except CaseNotFound as exc:
        raise HTTPException(status_code=404, detail="No such stage.") from exc
    access = stage_access(file, seen, _user_id(principal))
    if not access.any and not access.manage:
        raise HTTPException(status_code=404, detail="No such stage.")
    return file, seen, access


def _respond(store, case_id: str, idx: int, principal: Principal) -> StageWork:
    file, seen, access = _load(store, case_id, idx, principal)
    if access.early:
        # Logged when what they can read grows: who, and how many evaluations they could see.
        store.log_early_read(case_id, idx, count=len(file.current()), actor=principal.actor)
    return _work(file, seen, access, _user_id(principal))


def _refused(exc: Exception) -> HTTPException:
    if isinstance(exc, AnswersRefused):
        return HTTPException(status_code=422, detail=exc.problems)
    if isinstance(exc, StageChanged):
        return HTTPException(status_code=412, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


def _person(principal: Principal) -> str:
    if principal.user is None:
        raise HTTPException(status_code=400, detail="Only a person evaluates, decides or discusses; sign in.")
    return principal.user.id


# Routes


@router.get("/cases/{case_id}/stages/{idx}", summary="A stage: its status, your evaluation, and what you may read")
def get_stage(case_id: str, idx: int, principal: PrincipalDep, store: StoreDep) -> StageWork:
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/open", summary="Open a stage for evaluations; its roster is then fixed")
def open_stage(case_id: str, idx: int, body: Opening, principal: PrincipalDep, store: StoreDep) -> StageWork:
    access = _load(store, case_id, idx, principal)[2]
    if not access.manage:
        raise HTTPException(status_code=403, detail="Only the case's coordinators can open a stage.")
    try:
        store.open_stage(case_id, idx, deadline=body.deadline, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/close", summary="Close a stage: its evaluations are revealed, for good")
def close_stage(case_id: str, idx: int, body: StageClosing, principal: PrincipalDep, store: StoreDep) -> StageWork:
    access = _load(store, case_id, idx, principal)[2]
    if not access.manage:
        raise HTTPException(status_code=403, detail="Only the case's coordinators can close a stage.")
    try:
        store.close_stage(case_id, idx, reason=body.reason, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/skip", summary="Skip a stage that has not opened")
def skip_stage(case_id: str, idx: int, body: Reasoned, principal: PrincipalDep, store: StoreDep) -> StageWork:
    access = _load(store, case_id, idx, principal)[2]
    if not access.manage:
        raise HTTPException(status_code=403, detail="Only the case's coordinators can skip a stage.")
    try:
        store.skip_stage(case_id, idx, reason=body.reason, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/reopen", summary="Reopen a decided stage, with a reason")
def reopen_stage(case_id: str, idx: int, body: Reasoned, principal: PrincipalDep, store: StoreDep) -> StageWork:
    access = _load(store, case_id, idx, principal)[2]
    if not access.manage:
        raise HTTPException(status_code=403, detail="Only the case's coordinators can reopen a stage.")
    try:
        store.reopen_stage(case_id, idx, reason=body.reason, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/decision", summary="Record the stage's outcome, with its rationale")
def decide_stage(case_id: str, idx: int, body: DecisionBody, principal: PrincipalDep, store: StoreDep) -> StageWork:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.decide:
        raise HTTPException(status_code=403, detail="You do not record this stage's decision, or not now.")
    try:
        store.decide_stage(
            case_id,
            idx,
            user_id=user_id,
            outcome=body.outcome,
            rationale=body.rationale,
            basis=body.basis,
            actor=principal.actor,
        )
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.put("/cases/{case_id}/stages/{idx}/evaluation", summary="Save your draft evaluation (only you can read it)")
def save_draft(case_id: str, idx: int, body: Draft, principal: PrincipalDep, store: StoreDep) -> EvaluationView:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.evaluate:
        raise HTTPException(status_code=403, detail="You do not evaluate in this stage, or not now.")
    try:
        saved = store.save_draft(
            case_id,
            idx,
            user_id=user_id,
            answers=body.answers,
            recommendation=body.recommendation,
            actor=principal.actor,
        )
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _view(saved)


@router.post(
    "/cases/{case_id}/stages/{idx}/evaluation/submit",
    summary="Submit your evaluation, for good: exactly the answers sent, which must be complete",
)
def submit_evaluation(case_id: str, idx: int, body: Draft, principal: PrincipalDep, store: StoreDep) -> StageWork:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.evaluate:
        raise HTTPException(status_code=403, detail="You do not evaluate in this stage, or not now.")
    try:
        store.submit_evaluation(
            case_id,
            idx,
            user_id=user_id,
            answers=body.answers,
            recommendation=body.recommendation,
            actor=principal.actor,
        )
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/evaluation/amend", summary="Start amending your submitted evaluation")
def amend_evaluation(case_id: str, idx: int, principal: PrincipalDep, store: StoreDep) -> StageWork:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.amend:
        raise HTTPException(status_code=403, detail="You cannot amend in this stage now.")
    try:
        store.start_amendment(case_id, idx, user_id=user_id, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.delete("/cases/{case_id}/stages/{idx}/evaluation", summary="Discard the amendment you have not submitted")
def discard_amendment(case_id: str, idx: int, principal: PrincipalDep, store: StoreDep) -> StageWork:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.evaluate:
        raise HTTPException(status_code=403, detail="You do not evaluate in this stage, or not now.")
    try:
        store.discard_amendment(case_id, idx, user_id=user_id, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


@router.post("/cases/{case_id}/stages/{idx}/comments", status_code=201, summary="Post to the stage's discussion")
def post_comment(case_id: str, idx: int, body: CommentBody, principal: PrincipalDep, store: StoreDep) -> StageWork:
    user_id = _person(principal)
    access = _load(store, case_id, idx, principal)[2]
    if not access.comment:
        raise HTTPException(status_code=403, detail="You cannot post to this stage's discussion now.")
    try:
        store.add_comment(case_id, idx, user_id=user_id, body=body.body, actor=principal.actor)
    except (StageRefused, CaseNotFound) as exc:
        raise _refused(exc) from exc
    return _respond(store, case_id, idx, principal)


# The candidate, through the case


def _packet_access(store, case_id: str, principal: Principal) -> CaseRecord:
    """The case, for someone with a part in it. Seeing that a case exists -- as staff and admins
    do -- is not a part in it: the candidate's files through the case are for its people only."""
    record, seen = _seen(store, case_id, principal)
    if seen.must_declare:
        raise HTTPException(status_code=403, detail="Declare whether you have a conflict of interest first.")
    if not seen.mine:
        raise HTTPException(status_code=404, detail="Case not found.")
    return record


def _candidate(store, record: CaseRecord):
    candidate = store.get(record.case.candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="The candidate's record is no longer in cvscan.")
    return candidate


#: The parts of `ExtractedCV` that are cvscan's opinion, blanked while the assessment is hidden.
OPINIONS_HIDDEN: dict[str, Any] = {"update": {"analysis": None, "interview_questions": [], "addressed_to_screener": []}}


@router.get("/cases/{case_id}/candidate", summary="The candidate's CV and documents, for the case's people")
def candidate_packet(case_id: str, principal: PrincipalDep, store: StoreDep) -> CandidatePacket:
    record = _packet_access(store, case_id, principal)
    candidate = _candidate(store, record)
    user_id = _user_id(principal)
    submitted = store.submitted_stages(case_id, user_id) if user_id else set()
    visible = assessment_visible(record, user_id, submitted)
    assessment = (
        Assessment(
            education_score=candidate.education_score,
            experience_score=candidate.experience_score,
            best_world_rank=candidate.best_world_rank,
            featured_for=candidate.featured_for,
            integrity_flags=candidate.integrity_flags,
        )
        if visible
        else None
    )
    # Three parts of the extraction are cvscan's opinion rather than the CV's content -- its
    # assessment paragraph, the questions it aims at the profile's weak points, and the passages it
    # flagged as addressed to a screener -- so they follow the assessment's rule too.
    cv = candidate.cv if visible else candidate.cv.model_copy(**OPINIONS_HIDDEN)
    return CandidatePacket(
        case_id=case_id,
        candidate_id=candidate.id,
        name=candidate.display_name,
        cv=cv,
        raw_text=candidate.raw_text,
        has_pdf=not candidate.from_search,
        documents=[
            DocumentRow(
                digest=one.digest,
                filename=one.filename,
                source_path=one.source_path,
                bytes=one.bytes,
                found_at=one.found_at,
                present=document_at(one.source_path, one.bytes) is not None,
            )
            for one in store.documents_for(candidate.id)
        ],
        assessment=assessment,
        assessment_note=None
        if visible
        else "cvscan's own assessment is hidden while you still have an evaluation to write in this case, "
        "so your judgement is your own. The stage's rules say when it appears.",
    )


@router.get(
    "/cases/{case_id}/candidate/pdf",
    summary="The candidate's CV as it arrived, for the case's people",
    response_class=Response,
)
def candidate_pdf(case_id: str, principal: PrincipalDep, store: StoreDep) -> Response:
    record = _packet_access(store, case_id, principal)
    return get_pdf(_candidate(store, record).id, store)


@router.get(
    "/cases/{case_id}/candidate/documents/{digest}",
    summary="One of the candidate's documents, for the case's people",
    response_class=Response,
)
def candidate_document(case_id: str, digest: str, principal: PrincipalDep, store: StoreDep) -> Response:
    record = _packet_access(store, case_id, principal)
    return get_document(_candidate(store, record).id, digest, store)
