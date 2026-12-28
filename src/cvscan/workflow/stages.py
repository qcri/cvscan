"""A stage at work: opening it, evaluations, the reveal, the decision, and who reads what when.

A stage goes ``waiting -> evaluating -> revealed -> decided``. A coordinator opens it, which fixes
its roster (its rules were fixed when the case chose its template version). Evaluators write
drafts only they can read and submit them once, for good. The stage reveals by its rule, in the
same transaction as whatever caused it, and a reveal is permanent. Its decider then records an
outcome with a rationale. A waiting stage can be skipped, and a decided one reopened, each with a
reason.

Everything here is pure: the store calls these checks inside its write transaction, and the API
calls `stage_access` for every principal -- admins and the service included -- so no route
decides on its own what a stage discloses.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any

from pydantic import BaseModel

from .cases import Assignment, CaseRecord, CaseRole, CaseStage, Standing
from .templates import (
    AIVisibility,
    ChairAccess,
    ChoiceField,
    EarlierStages,
    PassFailField,
    Reveal,
    ScaleField,
    Stage,
    TextField,
)


class StageState(StrEnum):
    WAITING = "waiting"
    EVALUATING = "evaluating"
    REVEALED = "revealed"
    DECIDED = "decided"
    SKIPPED = "skipped"


#: States in which the stage's evaluations have been revealed (or, sealed, closed).
CLOSED_STATES = frozenset({StageState.REVEALED, StageState.DECIDED})


class RevealHow(StrEnum):
    """How a stage's evaluations became readable. Shown, permanently, beside them."""

    #: Every evaluator on the roster submitted.
    ALL_SUBMITTED = "all_submitted"
    #: The stage deadline passed (`reveal: deadline`).
    DEADLINE = "deadline"
    #: A coordinator closed a `quorum_or_close` stage once the quorum was in.
    CLOSED = "closed"
    #: A coordinator closed the stage before its rule would have: "revealed early, N of M".
    CLOSED_EARLY = "closed_early"


class EvaluationState(StrEnum):
    #: Being written. Its author alone reads it.
    DRAFT = "draft"
    #: Submitted: immutable, and readable by whoever the stage's rules allow, when they allow it.
    SUBMITTED = "submitted"
    #: A draft the reveal overtook: frozen, still its author's alone.
    LAPSED = "lapsed"


class Evaluation(BaseModel):
    id: str
    case_id: str
    stage_idx: int
    assignment_id: str
    user_id: str
    user_name: str
    version: int
    answers: dict[str, Any]
    recommendation: str | None = None
    state: EvaluationState
    after_reveal: bool
    created_at: str
    updated_at: str
    submitted_at: str | None = None


class StageDecision(BaseModel):
    id: str
    stage_idx: int
    round: int
    outcome: str
    rationale: str
    decided_by: str
    decided_by_name: str
    decided_at: str
    superseded_at: str | None = None
    #: Why the stage was reopened, superseding this decision.
    reopen_reason: str | None = None
    #: What the decider had before them: `{"evaluations": [ids], "counts": {recommendation: n}}`.
    basis: dict[str, Any] | None = None


class StageComment(BaseModel):
    id: str
    stage_idx: int
    user_id: str
    user_name: str
    body: str
    created_at: str


class StageRefused(ValueError):
    """Something a stage's rules do not allow now, with the reason in words."""


class StageChanged(StageRefused):
    """The stage changed since the page the request was made from: read it again."""


class AnswersRefused(StageRefused):
    """An evaluation whose answers do not fit the stage's form, with every problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True, slots=True)
class StageFile:
    """One stage of a case with everything written in it, loaded in one transaction."""

    record: CaseRecord
    idx: int
    evaluations: list[Evaluation] = field(default_factory=list)
    decisions: list[StageDecision] = field(default_factory=list)
    comments: list[StageComment] = field(default_factory=list)

    @property
    def stage(self) -> CaseStage:
        return next(one for one in self.record.stages if one.idx == self.idx)

    @property
    def rules(self) -> Stage:
        return self.record.doc.stages[self.idx]

    @property
    def state(self) -> StageState:
        return StageState(self.stage.state)

    def people(self, role: CaseRole) -> list[Assignment]:
        return [one for one in self.record.active() if one.stage_idx == self.idx and one.role is role]

    def evaluators(self) -> list[Assignment]:
        return self.people(CaseRole.EVALUATOR)

    def chair(self) -> Assignment | None:
        return next(iter(self.people(CaseRole.CHAIR)), None)

    def counted(self) -> list[Evaluation]:
        """Evaluations that count: by an active evaluator of the stage, never by someone who has
        since declared a conflict (their words are kept, and shown to nobody)."""
        active = {one.id for one in self.evaluators()}
        return [one for one in self.evaluations if one.assignment_id in active]

    def submitted(self) -> list[Evaluation]:
        """Every submitted version that counts, oldest first."""
        return [one for one in self.counted() if one.state is EvaluationState.SUBMITTED]

    def current(self) -> dict[str, Evaluation]:
        """Each evaluator's latest submitted version, by assignment."""
        found: dict[str, Evaluation] = {}
        for one in sorted(self.submitted(), key=lambda ev: ev.version):
            found[one.assignment_id] = one
        return found

    def originals(self) -> dict[str, Evaluation]:
        """Each evaluator's first submission, by assignment."""
        found: dict[str, Evaluation] = {}
        for one in sorted(self.submitted(), key=lambda ev: ev.version, reverse=True):
            found[one.assignment_id] = one
        return found

    def mine(self, user_id: str | None) -> list[Evaluation]:
        """Everything `user_id` wrote in the stage, drafts included, oldest first."""
        return sorted(
            (one for one in self.evaluations if user_id is not None and one.user_id == user_id),
            key=lambda ev: ev.version,
        )

    def has_submitted(self, user_id: str | None) -> bool:
        return any(one.state is EvaluationState.SUBMITTED for one in self.mine(user_id))

    def decision(self) -> StageDecision | None:
        """The decision standing now: the latest not superseded."""
        live = [one for one in self.decisions if one.superseded_at is None]
        return live[-1] if live else None

    def decider_ids(self) -> set[str]:
        """Who records the stage's outcome: its chair, or the case's coordinators."""
        if self.rules.decision.decider == "chair":
            chair = self.chair()
            return {chair.user_id} if chair else set()
        return {one.user_id for one in self.record.coordinators()}

    def eligible_decider_ids(self) -> set[str]:
        """The deciders who may actually decide: everyone in `decider_ids` but those whom the
        independence rules keep from reading this stage. Opening, the intervention flag and the
        decision itself all ask this one question."""
        return {one for one in self.decider_ids() if not self.decider_barred(one)}

    def decider_barred(self, user_id: str) -> str | None:
        """Why `user_id`, one of the deciders, cannot decide this stage; None if they can."""
        if earlier_cap(self.record, self.idx, user_id) is not EarlierCap.UNLIMITED:
            return "they evaluate a later stage that does not let its evaluators read this one"
        if self.rules.reveal is Reveal.SEALED and any(one.user_id == user_id for one in self.evaluators()):
            return "they evaluate in this sealed stage, whose evaluators never read each other"
        return None

    def decider_problem(self) -> str | None:
        """Why nobody can decide this stage, in words; None if someone can."""
        if self.eligible_decider_ids():
            return None
        who = "chair" if self.rules.decision.decider == "chair" else "coordinator"
        named = self.decider_ids()
        if not named:
            return f"The stage has no {who} to record its decision: assign one."
        why = "; ".join(sorted({reason for one in named if (reason := self.decider_barred(one))}))
        return f"No {who} can record this stage's decision: {why}. Assign another {who}."

    def blind_writer(self, user_id: str | None) -> bool:
        """An evaluator of a revealed stage who has not submitted yet. They read nobody else's
        evaluation, nor the discussion, until they submit -- so a late evaluation, a replacement's
        included, is still written independently -- unless they are its decider."""
        return (
            self.state is StageState.REVEALED
            and user_id is not None
            and any(one.user_id == user_id and not self.decided_without(one) for one in self.evaluators())
            and not self.has_submitted(user_id)
            and user_id not in self.eligible_decider_ids()
        )

    def decided_without(self, assignment: Assignment) -> bool:
        """The stage was decided while `assignment` was on it, before they submitted: they could
        read it then, so a reopening does not let them add a first evaluation."""
        return bool(self.decisions) and assignment.assigned_at <= self.decisions[-1].decided_at

    def basis(self) -> dict[str, Any]:
        """What a decision now would rest on: the counted evaluations, and the round."""
        current = self.current()
        counts = Counter(one.recommendation for one in current.values() if one.recommendation)
        return {
            "round": self.stage.round,
            "evaluations": sorted(one.id for one in current.values()),
            "counts": dict(sorted(counts.items())),
        }

    def basis_token(self) -> str:
        """A short fingerprint of `basis()`: a decision made on a page whose evidence has since
        changed -- an amendment, a recusal, a reopening -- is refused, not recorded."""
        return hashlib.sha256(json.dumps(self.basis(), sort_keys=True).encode()).hexdigest()[:16]


# Opening


def earlier_stages_settled(record: CaseRecord, idx: int) -> bool:
    return all(one.state in (StageState.DECIDED, StageState.SKIPPED) for one in record.stages if one.idx < idx)


def check_open(file: StageFile, *, deadline: datetime | None, now: datetime) -> None:
    """Refuse to open a stage that could not run to a decision as it stands."""
    record, rules = file.record, file.rules
    if record.case.state != "open":
        raise StageRefused("The case is closed.")
    if file.state is not StageState.WAITING:
        raise StageRefused("That stage has already been opened.")
    if not earlier_stages_settled(record, file.idx):
        raise StageRefused("Earlier stages must be decided or skipped first.")
    evaluators = file.evaluators()
    if not evaluators:
        raise StageRefused("Assign at least one evaluator first.")
    if rules.decision.decider == "chair" and file.chair() is None:
        raise StageRefused("The chair records this stage's decision: assign a chair first.")
    if rules.decision.decider == "coordinator" and not record.coordinators():
        raise StageRefused("The coordinator records this stage's decision, and the case has none.")
    if (problem := file.decider_problem()) is not None:
        raise StageRefused(problem)
    if rules.quorum is not None and rules.quorum > len(evaluators):
        raise StageRefused(
            f"The quorum is {rules.quorum}, and only {len(evaluators)} evaluator"
            f"{'s are' if len(evaluators) != 1 else ' is'} assigned."
        )
    if rules.reveal is Reveal.DEADLINE and deadline is None:
        raise StageRefused("This stage reveals at its deadline: set one.")
    if deadline is not None and deadline <= now:
        raise StageRefused("The deadline has to be in the future.")


# The reveal


def reveal_due(file: StageFile, now: datetime) -> RevealHow | None:
    """Whether the stage's own rule reveals it now. Closing is a coordinator's act, not here."""
    if file.state is not StageState.EVALUATING:
        return None
    rules, stage = file.rules, file.stage
    if rules.reveal is Reveal.DEADLINE:
        if stage.deadline is not None and datetime.fromisoformat(stage.deadline) <= now:
            return RevealHow.DEADLINE
        return None
    if rules.reveal in (Reveal.ALL_SUBMITTED, Reveal.SEALED):
        evaluators = file.evaluators()
        # A departure nobody replaced blocks it: the roster the stage opened with is the promise,
        # and quietly revealing with fewer would let a removal manufacture a reveal.
        if len(evaluators) < (stage.roster_size or 0):
            return None
        done = file.current()
        if evaluators and all(one.id in done for one in evaluators):
            return RevealHow.ALL_SUBMITTED
    return None


def check_close(file: StageFile, *, reason: str | None) -> RevealHow:
    """How a coordinator's close would reveal the stage, or why it cannot."""
    if file.record.case.state != "open":
        raise StageRefused("The case is closed.")
    if file.state is not StageState.EVALUATING:
        raise StageRefused("Only a stage being evaluated can be closed.")
    submitted = len(file.current())
    if submitted == 0:
        raise StageRefused("Nobody has submitted yet; there is nothing to reveal.")
    rules = file.rules
    if rules.reveal is Reveal.QUORUM_OR_CLOSE and submitted >= (rules.quorum or 0):
        return RevealHow.CLOSED
    if not (reason or "").strip():
        raise StageRefused("Closing before the stage's rule would reveal it needs a reason.")
    return RevealHow.CLOSED_EARLY


def needs_intervention(file: StageFile) -> list[str]:
    """What stops the stage from reaching a decision without a coordinator stepping in."""
    found: list[str] = []
    state, rules = file.state, file.rules
    if state is StageState.EVALUATING:
        evaluators = file.evaluators()
        missing = (file.stage.roster_size or 0) - len(evaluators)
        if missing > 0:
            found.append(
                f"{missing} evaluator{'s' if missing != 1 else ''} left the stage: replace them, or close it early."
            )
        if rules.quorum is not None and len(evaluators) < rules.quorum:
            found.append(f"Fewer evaluators remain than the quorum of {rules.quorum}.")
    if state is StageState.REVEALED:
        missing = (file.stage.roster_size or 0) - len(file.evaluators())
        if not file.current():
            found.append(
                "No evaluation counts: nobody has submitted, or everyone who did has left. "
                + ("Replace who left, or wait for a submission." if missing > 0 else "Wait for a submission.")
            )
    if state in (StageState.EVALUATING, StageState.REVEALED) and (problem := file.decider_problem()):
        found.append(problem)
    return found


# Evaluations


def _answer_problem(spec: ScaleField | ChoiceField | PassFailField | TextField, value: object) -> str | None:
    if isinstance(spec, ScaleField):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= spec.scale:
            return f"{spec.label}: pick a point from 1 to {spec.scale}"
    elif isinstance(spec, ChoiceField):
        if value not in spec.options:
            return f"{spec.label}: pick one of {', '.join(spec.options)}"
    elif isinstance(spec, PassFailField):
        if not isinstance(value, bool):
            return f"{spec.label}: pass or fail"
    elif not isinstance(value, str) or len(value) > 20000:
        return f"{spec.label}: text up to 20,000 characters"
    return None


def structured_answers(rules: Stage, answers: dict[str, Any]) -> dict[str, Any]:
    """Only the answers a minimised case keeps: a scale point, a pass or fail, one of a choice's
    options -- each valid for the field the stage's frozen form declares. Text, unknown fields and
    anything malformed are dropped, never kept by default."""
    fields = {spec.id: spec for spec in rules.form if not isinstance(spec, TextField)}
    return {
        key: value
        for key, value in answers.items()
        if (spec := fields.get(key)) is not None and _answer_problem(spec, value) is None
    }


def clean_answers(
    rules: Stage, answers: dict[str, Any], recommendation: str | None, *, complete: bool
) -> tuple[dict[str, Any], str | None]:
    """The answers as stored: only the form's fields, each checked against its field.

    A draft (`complete` False) may leave anything out; a submission must answer every required
    field and give a recommendation. Blank text counts as unanswered.
    """
    by_id = {one.id: one for one in rules.form}
    problems = [f"{key}: not a field of this stage's form" for key in answers if key not in by_id]
    kept: dict[str, Any] = {}
    for key, value in answers.items():
        spec = by_id.get(key)
        if spec is None or value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        if problem := _answer_problem(spec, value):
            problems.append(problem)
        else:
            kept[key] = value
    if recommendation is not None and recommendation not in rules.recommendation:
        problems.append(f"Recommendation: pick one of {', '.join(rules.recommendation)}")
    if complete and not problems:
        problems += [f"{one.label}: required" for one in rules.form if one.required and one.id not in kept]
        if recommendation is None:
            problems.append("Recommendation: required")
    if problems:
        raise AnswersRefused(problems)
    return kept, recommendation


def evaluator_assignment(file: StageFile, user_id: str | None) -> Assignment:
    found = next((one for one in file.evaluators() if user_id is not None and one.user_id == user_id), None)
    if found is None:
        raise StageRefused("You are not an evaluator in this stage.")
    return found


def check_write(file: StageFile, user_id: str | None) -> tuple[Assignment, Evaluation | None]:
    """The evaluator's assignment and the draft they may edit (None: start one), or why not."""
    if file.record.case.state != "open":
        raise StageRefused("The case is closed.")
    assignment = evaluator_assignment(file, user_id)
    if file.state not in (StageState.EVALUATING, StageState.REVEALED):
        raise StageRefused("This stage is not open for evaluations.")
    mine = [one for one in file.mine(user_id) if one.assignment_id == assignment.id]
    draft = next((one for one in mine if one.state is EvaluationState.DRAFT), None)
    if draft is not None:
        return assignment, draft
    if any(one.state is EvaluationState.SUBMITTED for one in mine):
        raise StageRefused("You have submitted. A submitted evaluation is never changed; after the reveal, amend it.")
    if file.decided_without(assignment):
        # Someone who replaced an evaluator after the reopening could not read it, and may write.
        raise StageRefused("The stage was decided without your evaluation, so it cannot be added now.")
    # Not yet submitted: their first draft, or a late one after the reveal. Until they submit they
    # read nobody else's evaluation (`StageFile.blind_writer`), so a late one is still independent.
    return assignment, None


def check_amend(file: StageFile, user_id: str | None) -> tuple[Assignment, Evaluation]:
    """The evaluation an amendment starts from, or why there can be none."""
    if file.record.case.state != "open":
        raise StageRefused("The case is closed.")
    assignment = evaluator_assignment(file, user_id)
    if file.rules.reveal is Reveal.SEALED:
        raise StageRefused("In a sealed stage evaluations are not amended: nobody reads the others.")
    if file.state is not StageState.REVEALED:
        raise StageRefused(
            "Evaluations are amended only after the reveal and before the decision."
            if file.state is not StageState.DECIDED
            else "The stage is decided. Amendments reopen with the stage."
        )
    mine = [one for one in file.mine(user_id) if one.assignment_id == assignment.id]
    if any(one.state is EvaluationState.DRAFT for one in mine):
        raise StageRefused("You already have an amendment in progress.")
    submitted = [one for one in mine if one.state is EvaluationState.SUBMITTED]
    if not submitted:
        raise StageRefused("There is nothing submitted to amend.")
    return assignment, submitted[-1]


# Who reads what


class EarlierCap(IntEnum):
    """How much of a stage someone may read because they evaluate in a later one."""

    NOTHING = 0
    DECISION_ONLY = 1
    FULL = 2
    UNLIMITED = 3


_CAP = {
    EarlierStages.NOTHING: EarlierCap.NOTHING,
    EarlierStages.DECISION_ONLY: EarlierCap.DECISION_ONLY,
    EarlierStages.FULL: EarlierCap.FULL,
}


def earlier_cap(record: CaseRecord, idx: int, user_id: str | None) -> EarlierCap:
    """The tightest `earlier_stages` rule over the later stages `user_id` evaluates in.

    A stage's rule says what its evaluators see of the stages before it. Restrictions intersect:
    being a coordinator too does not lift it. Someone who took part in stage `idx` themselves
    already saw it, so the cap does not hide it from them.
    """
    if user_id is None:
        return EarlierCap.UNLIMITED
    theirs = [one for one in record.active() if one.user_id == user_id]
    if any(one.stage_idx == idx for one in theirs):
        return EarlierCap.UNLIMITED
    caps = [
        _CAP[record.doc.stages[one.stage_idx].earlier_stages]
        for one in theirs
        if one.role is CaseRole.EVALUATOR and one.stage_idx is not None and one.stage_idx > idx
    ]
    return min(caps, default=EarlierCap.UNLIMITED)


class DecisionSight(StrEnum):
    NONE = "none"
    OUTCOME = "outcome"
    FULL = "full"


@dataclass(frozen=True, slots=True)
class StageAccess:
    """What one person may see and do in one stage. Every field is decided here, nowhere else."""

    #: Their roles in this stage.
    roles: frozenset[CaseRole]
    #: Who is on the stage, who submitted and when, who is late. Never content.
    status: bool
    #: Other people's submitted evaluations.
    evaluations: bool
    #: Reading them before the reveal (a chair, as the stage's chair mode allows): logged.
    early: bool
    decision: DecisionSight
    #: The tally of recommendations: the decider, after the reveal.
    tally: bool
    discussion: bool
    comment: bool
    evaluate: bool
    amend: bool
    decide: bool
    #: Open, close, skip, reopen, replace: a coordinator (or admin).
    manage: bool

    @property
    def any(self) -> bool:
        return self.status or self.evaluations or self.decision is not DecisionSight.NONE


NO_ACCESS = StageAccess(
    frozenset(), False, False, False, DecisionSight.NONE, False, False, False, False, False, False, False
)


def stage_access(file: StageFile, seen: Standing, user_id: str | None) -> StageAccess:
    """What `user_id`, standing `seen` in the case, may see and do in this stage.

    Content (evaluations, tallies, rationales, discussion) needs a real part in the case -- an
    assignment -- whatever the account's role: an admin who is not a coordinator manages a stage
    but reads none of it, and neither does the service.
    """
    if seen.must_declare or seen.sight.value == "none":
        return NO_ACCESS
    record, rules, state = file.record, file.rules, file.state
    open_case = record.case.state == "open"
    manage = seen.manages and open_case
    roles = frozenset(one.role for one in seen.mine if one.stage_idx == file.idx)
    coordinator = any(one.role is CaseRole.COORDINATOR for one in seen.mine)
    downstream = any(one.stage_idx is not None and one.stage_idx > file.idx for one in seen.mine)
    revealed = state in CLOSED_STATES
    sealed = rules.reveal is Reveal.SEALED
    # A decision standing now; `decisions` also holds those a reopening superseded, which stay
    # readable to whoever reads the decision -- the record does not forget what was decided.
    decided = state is StageState.DECIDED
    recorded = bool(file.decisions)
    cap = earlier_cap(record, file.idx, user_id)

    if not roles and not coordinator:
        # Someone from a later stage: they see what their own stage's rule shows of this one,
        # once it is decided -- its chairs and observers the decision, as by default.
        level = cap if cap is not EarlierCap.UNLIMITED else EarlierCap.DECISION_ONLY
        if not downstream or level is EarlierCap.NOTHING or not decided:
            return replace(NO_ACCESS, status=seen.manages, manage=manage)
        evaluations = level is EarlierCap.FULL and not sealed
        return replace(
            NO_ACCESS,
            status=seen.manages,
            evaluations=evaluations,
            decision=DecisionSight.FULL,
            discussion=evaluations,
            manage=manage,
        )

    is_chair = CaseRole.CHAIR in roles
    is_evaluator = CaseRole.EVALUATOR in roles
    is_decider = user_id is not None and user_id in file.eligible_decider_ids()
    blind = file.blind_writer(user_id)
    chair_reads_early = is_chair and (
        rules.chair_access is ChairAccess.AS_SUBMITTED
        or (rules.chair_access is ChairAccess.AFTER_OWN_SUBMISSION and is_evaluator and file.has_submitted(user_id))
    )
    if state is StageState.EVALUATING:
        evaluations = chair_reads_early
    elif blind:
        evaluations = False
    elif revealed and not sealed:
        evaluations = True
    elif revealed:
        evaluations = is_decider or CaseRole.OBSERVER in roles or chair_reads_early
    else:
        evaluations = False
    if recorded:
        # A rationale may quote the evaluations: whoever reads none of them yet -- a sealed stage's
        # evaluator, a late writer, a replacement after a reopening -- reads only the outcome.
        decision = DecisionSight.OUTCOME if (sealed or blind) and not evaluations else DecisionSight.FULL
    else:
        decision = DecisionSight.NONE
    tally = is_decider and revealed

    # A coordinator who also evaluates a later stage reads this one only as that stage allows.
    if cap is EarlierCap.NOTHING:
        evaluations = tally = False
        decision = DecisionSight.NONE
    elif cap is EarlierCap.DECISION_ONLY or (cap is EarlierCap.FULL and not decided):
        evaluations = tally = False
    # An early read is one that shows someone else's evaluation: a chair looking at an empty
    # stage, or at nothing but their own, has read nobody early.
    early = (
        evaluations
        and state is StageState.EVALUATING
        and any(one.user_id != user_id for one in file.current().values())
    )

    discussion = evaluations and revealed and not sealed
    comment = discussion and open_case and state is StageState.REVEALED and (is_evaluator or is_chair or coordinator)
    # Decided without them, then reopened: they may read it, not add a first evaluation to it.
    too_late = not file.has_submitted(user_id) and any(
        one.user_id == user_id and file.decided_without(one) for one in file.evaluators()
    )
    evaluate = open_case and is_evaluator and state in (StageState.EVALUATING, StageState.REVEALED) and not too_late
    amend = evaluate and state is StageState.REVEALED and not sealed and file.has_submitted(user_id)
    decide = open_case and is_decider and state is StageState.REVEALED
    return StageAccess(
        roles=roles,
        status=True,
        evaluations=evaluations,
        early=early,
        decision=decision,
        tally=tally,
        discussion=discussion,
        comment=comment,
        evaluate=evaluate,
        amend=amend,
        decide=decide,
        manage=manage,
    )


# The tally


@dataclass(frozen=True, slots=True)
class Tally:
    """Recommendations counted for the decider: a count, never a decision."""

    options: list[str]
    current: dict[str, int]
    original: dict[str, int]
    submitted: int
    roster: int
    #: For `vote`: the most-recommended option, if one leads alone.
    leading: str | None
    #: For `vote`: whether `leading` reaches the rule (majority, or `at_least`).
    carries: bool | None
    needed: int | None


def tally(file: StageFile) -> Tally:
    rules = file.rules
    current = Counter(one.recommendation for one in file.current().values() if one.recommendation)
    original = Counter(one.recommendation for one in file.originals().values() if one.recommendation)
    submitted = sum(current.values())
    leading = carries = needed = None
    if rules.decision.rule == "vote" and submitted:
        ranked = current.most_common()
        top, count = ranked[0]
        if len(ranked) == 1 or ranked[1][1] < count:
            leading = top
        needed = rules.decision.at_least or submitted // 2 + 1
        carries = leading is not None and count >= needed
    return Tally(
        options=list(rules.recommendation),
        current={one: current.get(one, 0) for one in rules.recommendation},
        original={one: original.get(one, 0) for one in rules.recommendation},
        submitted=submitted,
        roster=file.stage.roster_size or len(file.evaluators()),
        leading=leading,
        carries=carries,
        needed=needed,
    )


# cvscan's own assessment


def assessment_visible(record: CaseRecord, user_id: str | None, submitted_in: set[int]) -> bool:
    """Whether `user_id` may see cvscan's assessment of the case's candidate now.

    Every stage they evaluate in has its say, and the strictest wins. Each rule keeps its own
    promise: `after_submission` waits for their own submission in that stage; `after_reveal`
    waits for the reveal *and*, if they have not submitted by then, for their (late) submission;
    `never` holds for as long as the case is open, since a decided stage can be reopened.
    `submitted_in` holds the stages where they have submitted. Someone who evaluates nowhere in
    the case is not limited here.
    """
    states = {one.idx: StageState(one.state) for one in record.stages}
    over = {StageState.DECIDED, StageState.SKIPPED}
    for one in record.active():
        if user_id is None or one.user_id != user_id or one.role is not CaseRole.EVALUATOR or one.stage_idx is None:
            continue
        rule = record.doc.stages[one.stage_idx].ai_visibility
        state = states.get(one.stage_idx, StageState.WAITING)
        mine = one.stage_idx in submitted_in
        if rule is AIVisibility.NEVER and record.case.state == "open":
            return False
        if rule is AIVisibility.AFTER_REVEAL and state not in over and (state is not StageState.REVEALED or not mine):
            return False
        if rule is AIVisibility.AFTER_SUBMISSION and state not in over and not mine:
            return False
    return True
