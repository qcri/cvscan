"""Which candidates the CV database hides from one person, because of their part in hiring cases.

Taking part narrows privilege; it never widens it (docs/design/hiring-workflow.md, "Overlapping
roles"). A staff member who evaluates a candidate blind would otherwise open the ordinary candidate
page and read cvscan's assessment there; one with a conflict of interest would read the candidate's
file as if they had none. So the corpus -- every list, search, export, sheet, document and the chat
agent -- leaves such candidates out for that person, and the case is where they read them, under
the case's rules.

The reasons, strongest first:

- `conflict`: they declared, or a coordinator entered, a conflict of interest on a case of this
  candidate -- any case, open or closed, since a conflict is about the person, not the procedure.
- `declare`: they have a part in an open case of this candidate and have not yet declared whether
  they have a conflict.
- `evaluating`: an open case would hide cvscan's assessment from them now
  (`assessment_visible`, the same rule as the case's candidate packet, so there is one definition).

Pure: the store gathers the cases, this decides.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from .cases import CaseRecord, standing
from .stages import assessment_visible


class Why(StrEnum):
    CONFLICT = "conflict"
    DECLARE = "declare"
    EVALUATING = "evaluating"


#: Strongest first: when several cases say different things, the strongest is the one given.
_STRENGTH = {Why.CONFLICT: 0, Why.DECLARE: 1, Why.EVALUATING: 2}


@dataclass(frozen=True, slots=True)
class Hidden:
    """One candidate left out of the corpus for one person."""

    candidate_id: str
    why: Why
    #: The case that says so: where to read the candidate instead (none for a conflict).
    case_id: str | None

    def sentence(self) -> str:
        if self.why is Why.CONFLICT:
            return (
                "You have a conflict of interest with this candidate, so their record is not shown to you "
                "anywhere in cvscan."
            )
        if self.why is Why.DECLARE:
            return (
                "You have a part in a hiring case for this candidate. Declare whether you have a conflict of "
                "interest in the case first; until then their record is not shown to you here."
            )
        return (
            "You are evaluating this candidate in a hiring case, and its rules hide cvscan's assessment from "
            "you for now. Read the candidate through the case; their record here comes back when the case's "
            "rules allow it."
        )


@dataclass(frozen=True, slots=True)
class Narrowing:
    """The candidates hidden from one person. Empty for nearly everyone, nearly always."""

    hidden: Mapping[str, Hidden] = field(default_factory=dict)

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(self.hidden)

    def __bool__(self) -> bool:
        return bool(self.hidden)

    def hides(self, candidate_id: str) -> Hidden | None:
        return self.hidden.get(candidate_id)

    def with_same_person(self, others: Mapping[str, Iterable[str]]) -> Narrowing:
        """This narrowing, also hiding each hidden candidate's other records.

        A candidate is one PDF, so the same person's updated CV is a second record. `others` maps a
        hidden candidate to the records cvscan takes for the same person (the same email); each
        is hidden for the same reason. Hiding more is the safe direction: a mistaken match costs a
        record that comes back once the case allows, while a missed one would show the person's
        scores under their other file.
        """
        found = dict(self.hidden)
        for candidate_id, theirs in others.items():
            source = self.hidden.get(candidate_id)
            if source is None:
                continue
            for other in theirs:
                held = found.get(other)
                if held is None or _STRENGTH[source.why] < _STRENGTH[held.why]:
                    found[other] = Hidden(other, source.why, source.case_id)
        return Narrowing(found)


NOT_NARROWED = Narrowing()


def narrowing(records: Iterable[CaseRecord], user_id: str, submitted: Mapping[str, set[int]]) -> Narrowing:
    """What the corpus hides from `user_id`, given every case they have or had a part in.

    `submitted` maps a case id to the stages where they have submitted an evaluation.
    """
    found: dict[str, Hidden] = {}

    def note(record: CaseRecord, why: Why) -> None:
        candidate_id = record.case.candidate_id
        hidden = Hidden(candidate_id, why, None if why is Why.CONFLICT else record.case.id)
        held = found.get(candidate_id)
        if held is None or _STRENGTH[why] < _STRENGTH[held.why]:
            found[candidate_id] = hidden

    for record in records:
        if record.conflicted(user_id):
            note(record, Why.CONFLICT)
            continue
        if record.case.state != "open":
            continue
        seen = standing(record, user_id, admin=False, corpus=True)
        if seen.must_declare:
            note(record, Why.DECLARE)
        elif not assessment_visible(record, user_id, submitted.get(record.case.id, set())):
            note(record, Why.EVALUATING)
    return Narrowing(found)
