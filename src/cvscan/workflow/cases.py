"""Cases, the people in them, and who may see what of a case.

A case is one candidate through one template version. People take part through assignments:
coordinator of the whole case, or chair, evaluator or observer of one stage. Before anyone but a
coordinator sees more than the candidate's name and the rules, they declare whether they have a
conflict of interest; a conflict takes them out of the case for good.

Everything here is pure. `standing` and `CaseView` are the one place that decides what a case
shows to whom; the API calls them for every principal, admins and the service included, so a
conflict or a missing assignment cannot be bypassed by role.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum

from pydantic import BaseModel

from .templates import ChairAccess, TemplateDoc


class CaseRole(StrEnum):
    #: Runs the whole case: assigns people, sets deadlines, closes it. Staff or admin.
    COORDINATOR = "coordinator"
    #: Runs one stage and, from step 3, records its decision.
    CHAIR = "chair"
    #: Writes their own evaluation in one stage.
    EVALUATOR = "evaluator"
    #: Reads one stage after it reveals. Never writes.
    OBSERVER = "observer"


#: Every role declares a conflict of interest before seeing the case: coordinators pick the
#: evaluators, read their declarations and may decide stages, so they must be independent too. The
#: person opening a case declares as they open it.
DECLARING_ROLES = frozenset(CaseRole)


class Assignment(BaseModel):
    id: str
    case_id: str
    stage_idx: int | None
    user_id: str
    user_name: str
    role: CaseRole
    deadline: str | None = None
    assigned_by: str | None = None
    assigned_at: str
    removed_at: str | None = None
    remove_reason: str | None = None

    @property
    def active(self) -> bool:
        return self.removed_at is None


class Declaration(BaseModel):
    user_id: str
    user_name: str
    conflict: bool
    #: `declared` by the person, or `entered` by a coordinator.
    kind: str
    note: str | None = None
    recorded_by: str | None = None
    recorded_at: str


class CaseStage(BaseModel):
    idx: int
    name: str
    state: str


class Case(BaseModel):
    id: str
    candidate_id: str
    candidate_name: str
    title: str
    position_ref: str | None = None
    template_version_id: str
    template_name: str
    template_number: int
    state: str
    outcome: str | None = None
    close_reason: str | None = None
    opened_by: str
    opened_at: str
    closed_by: str | None = None
    closed_at: str | None = None


@dataclass(frozen=True, slots=True)
class CaseRecord:
    """A case with everything needed to decide what it shows: its template, people and declarations."""

    case: Case
    doc: TemplateDoc
    stages: list[CaseStage]
    assignments: list[Assignment]
    declarations: dict[str, Declaration]

    def active(self) -> list[Assignment]:
        """Assignments not removed, of people without a conflict."""
        return [one for one in self.assignments if one.active and not self.conflicted(one.user_id)]

    def conflicted(self, user_id: str) -> bool:
        found = self.declarations.get(user_id)
        return bool(found and found.conflict)

    def visible_to(self, mine: tuple[Assignment, ...]) -> list[Assignment]:
        """Who a participant (not a coordinator) sees: the case's coordinators and the people in
        the stages they are in -- not other stages' panels, and not who was removed."""
        stages = {one.stage_idx for one in mine if one.stage_idx is not None}
        return [one for one in self.active() if one.role is CaseRole.COORDINATOR or one.stage_idx in stages]

    def coordinators(self) -> list[Assignment]:
        return [one for one in self.active() if one.role is CaseRole.COORDINATOR]


class Sight(Enum):
    """How much of a case someone sees."""

    #: Nothing: the case is not theirs, or they have a conflict. Answered as "not found".
    NONE = "none"
    #: The candidate's name, the stages and their rules, and their own assignments -- until they
    #: declare whether they have a conflict.
    DECLARE_FIRST = "declare_first"
    #: The case, its stages and who is assigned. No conflict notes.
    PARTICIPANT = "participant"
    #: Everything, including who declared or was entered as conflicted and why.
    MANAGER = "manager"


@dataclass(frozen=True, slots=True)
class Standing:
    """Where one person stands in one case."""

    sight: Sight
    #: May change who is assigned, deadlines, and close the case.
    manages: bool
    #: Their own active assignments in the case.
    mine: tuple[Assignment, ...]
    #: Has assignments that need a declaration and has not declared.
    must_declare: bool


def standing(record: CaseRecord, user_id: str | None, *, admin: bool, corpus: bool) -> Standing:
    """What `user_id` sees of the case and may do in it.

    `admin`: an admin, or the service token. `corpus`: uses the whole CV database (admin or staff).
    A conflict overrides every role: a conflicted person sees nothing of the case, admins included.
    So does an outstanding declaration: until they declare, they see only what declaring needs.
    The service (`user_id` None) is never conflicted and is treated as an admin.
    """
    if user_id is not None and record.conflicted(user_id):
        return Standing(Sight.NONE, False, (), False)
    mine = tuple(one for one in record.active() if user_id is not None and one.user_id == user_id)
    declared = user_id is not None and user_id in record.declarations
    must_declare = any(one.role in DECLARING_ROLES for one in mine) and not declared
    if must_declare:
        # Declaring comes first, whatever else they are: restrictions intersect, roles never lift them.
        return Standing(Sight.DECLARE_FIRST, False, mine, True)
    coordinator = any(one.role is CaseRole.COORDINATOR for one in mine)
    manages = coordinator or admin
    if manages:
        sight = Sight.MANAGER
    elif mine or corpus:
        # Staff see cases about the candidates they already see -- the case, its stages and its
        # coordinators, not its panels (`CaseRecord.visible_to`).
        sight = Sight.PARTICIPANT
    else:
        sight = Sight.NONE
    return Standing(sight, manages, mine, must_declare)


class AssignmentRefused(ValueError):
    """An assignment the case's rules do not allow, with the reason in words."""


def check_assignment(
    record: CaseRecord, *, user_id: str, user_corpus: bool, role: CaseRole, stage_idx: int | None
) -> None:
    """Refuse an assignment the rules do not allow. The store calls this inside its transaction."""
    if record.case.state != "open":
        raise AssignmentRefused("The case is closed.")
    if record.conflicted(user_id):
        raise AssignmentRefused("This person has a conflict of interest with this case.")
    if role is CaseRole.COORDINATOR:
        if stage_idx is not None:
            raise AssignmentRefused("A coordinator runs the whole case, not one stage.")
        if not user_corpus:
            raise AssignmentRefused("A coordinator has to be staff or an admin.")
    else:
        if stage_idx is None or not 0 <= stage_idx < len(record.doc.stages):
            raise AssignmentRefused("Pick one of the case's stages.")
        state = next((one.state for one in record.stages if one.idx == stage_idx), "waiting")
        if state != "waiting":
            raise AssignmentRefused("That stage has started; its people are fixed.")
    same_stage = [one for one in record.active() if one.stage_idx == stage_idx]
    theirs = {one.role for one in same_stage if one.user_id == user_id}
    if role in theirs:
        raise AssignmentRefused(f"They are already {role.value} here.")
    if role is CaseRole.CHAIR and any(one.role is CaseRole.CHAIR for one in same_stage):
        raise AssignmentRefused("This stage already has a chair. Remove them first.")
    if stage_idx is not None:
        rules = record.doc.stages[stage_idx]
        pair = theirs | {role}
        if {CaseRole.CHAIR, CaseRole.EVALUATOR} <= pair and rules.chair_access is ChairAccess.AS_SUBMITTED:
            raise AssignmentRefused(
                "In this stage the chair reads evaluations as they are submitted, so the chair cannot also evaluate."
            )
        if {CaseRole.OBSERVER, CaseRole.EVALUATOR} <= pair:
            raise AssignmentRefused("An evaluator already reads the stage after it reveals; observer adds nothing.")


def check_removal(record: CaseRecord, assignment: Assignment) -> None:
    if record.case.state != "open":
        raise AssignmentRefused("The case is closed.")
    if not assignment.active:
        raise AssignmentRefused("That assignment was already removed.")
    if assignment.role is CaseRole.COORDINATOR and len(record.coordinators()) <= 1:
        raise AssignmentRefused("A case needs a coordinator. Add another before removing this one.")
    if assignment.stage_idx is not None:
        state = next((one.state for one in record.stages if one.idx == assignment.stage_idx), "waiting")
        if state != "waiting":
            raise AssignmentRefused("That stage has started; its people are fixed.")
