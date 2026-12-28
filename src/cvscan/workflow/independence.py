"""What a person has been shown, and whether it makes an evaluation not independent.

Exposure belongs to a person (docs/design/hiring-workflow.md, review round 1, finding 3). cvscan
records, per person and candidate, each time it showed them something a stage may withhold --
cvscan's own assessment, other people's evaluations, a decision's full rationale -- and when. The
record is kept across removal and reassignment, and across cases.

An evaluator who was shown, before they submitted, something their stage withholds is **not
independent** in that stage. They may still evaluate -- refusing would forbid the panel that sits on
every stage -- but everyone on the stage sees the label and why. The guarantee is narrowed honestly:
the ledger starts when an install starts keeping it, and it knows only what cvscan itself showed.

Pure: the store records exposures and reads them back; this says what they mean.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel

from .cases import Assignment, CaseRecord
from .templates import AIVisibility, EarlierStages


class ExposureKind(StrEnum):
    #: cvscan's own assessment: scores, verdicts, the assessment paragraph, research or interview
    #: verdicts, or the assistant's answers about the candidate.
    ASSESSMENT = "assessment"
    #: Other people's submitted evaluations in one stage of one case.
    EVALUATIONS = "evaluations"
    #: The full rationale of a stage's decision.
    RATIONALE = "rationale"


class ExposureSource(StrEnum):
    """Where it was shown: the words a reader needs to judge how much it weighs."""

    LIST = "list"
    SHEET = "sheet"
    EXPORT = "export"
    SIMILAR = "similar"
    RESEARCH = "research"
    INTERVIEW = "interview"
    CHAT = "chat"
    UPLOAD = "upload"
    PROFILE = "profile"
    CASE = "case"
    STAGE = "stage"


class Exposure(BaseModel):
    """The first time one person was shown one kind of thing about one candidate, from one place."""

    user_id: str
    candidate_id: str
    kind: ExposureKind
    source: ExposureSource
    #: For what was shown through a case: which case and stage. None for the CV database.
    case_id: str | None = None
    stage_idx: int | None = None
    first_at: str


class IndependenceNote(BaseModel):
    """One reason an evaluation is not independent, in words, with when it happened."""

    kind: ExposureKind
    source: ExposureSource
    at: str
    text: str
    #: Shown before this case was opened: earlier screening, which the case cannot undo.
    before_case: bool


_ASSESSMENT_WORDS = {
    ExposureSource.LIST: "Saw cvscan's scores for this candidate in the candidate list",
    ExposureSource.EXPORT: "Exported cvscan's scores for this candidate",
    ExposureSource.SHEET: "Opened cvscan's assessment of this candidate",
    ExposureSource.SIMILAR: "Saw cvscan's scores for this candidate among similar candidates",
    ExposureSource.RESEARCH: "Read cvscan's research verdict on this candidate",
    ExposureSource.INTERVIEW: "Read the virtual interview's verdict on this candidate",
    ExposureSource.CHAT: "Read cvscan's assistant answering about this candidate",
    ExposureSource.UPLOAD: "Saw cvscan's scores for this candidate when uploading their CV",
    ExposureSource.PROFILE: "Saw cvscan's profile of this candidate, built from the public record",
    ExposureSource.CASE: "Read cvscan's assessment of this candidate through a case",
    ExposureSource.STAGE: "Read cvscan's assessment of this candidate through a case",
}


def _stage_name(record: CaseRecord, exposure: Exposure) -> str:
    idx = exposure.stage_idx
    if exposure.case_id == record.case.id and idx is not None and 0 <= idx < len(record.doc.stages):
        return f"stage “{record.doc.stages[idx].name}”"
    return "a stage of another case about this candidate"


def _text(record: CaseRecord, exposure: Exposure) -> str:
    elsewhere = "" if exposure.candidate_id == record.case.candidate_id else ", under another CV of theirs"
    if exposure.kind is ExposureKind.ASSESSMENT:
        return _ASSESSMENT_WORDS[exposure.source] + elsewhere
    where = _stage_name(record, exposure)
    if exposure.kind is ExposureKind.EVALUATIONS:
        return f"Read the evaluations of {where}{elsewhere}"
    return f"Read the full decision of {where}{elsewhere}"


def _withheld(record: CaseRecord, stage_idx: int, exposure: Exposure) -> bool:
    """Whether stage `stage_idx` withholds from its evaluators what `exposure` showed."""
    rules = record.doc.stages[stage_idx]
    if exposure.kind is ExposureKind.ASSESSMENT:
        return rules.ai_visibility is not AIVisibility.ALWAYS
    if exposure.case_id == record.case.id and exposure.stage_idx == stage_idx:
        # This very stage's evaluations or decision, read before submitting: withheld by definition.
        return True
    # An earlier stage of this case: what the stage's earlier-stages rule would have shown. Only
    # `full` shows evaluations and rationales. A later stage of this case, or any stage of another
    # case about the candidate, is another committee's judgement, which no rule of this stage shows:
    # leave to read this case's earlier work is not leave to be anchored by a different search.
    earlier_here = (
        exposure.case_id == record.case.id and exposure.stage_idx is not None and exposure.stage_idx < stage_idx
    )
    return not (earlier_here and rules.earlier_stages is EarlierStages.FULL)


def notes(
    record: CaseRecord, assignment: Assignment, exposures: Iterable[Exposure], submitted_at: str | None
) -> list[IndependenceNote]:
    """Why `assignment` (an evaluator's) is not independent; empty when it is.

    Counts what the evaluator was shown before they first submitted in the stage -- or so far, if
    they have not -- that the stage withholds. One note per kind and source, the earliest.
    """
    if assignment.stage_idx is None or not 0 <= assignment.stage_idx < len(record.doc.stages):
        return []
    found: dict[tuple[ExposureKind, ExposureSource, str | None, int | None], IndependenceNote] = {}
    for one in sorted(exposures, key=lambda exposure: exposure.first_at):
        # Any record of the person counts (`Store.exposures_about` gathers them); only the person
        # who was shown it matters here.
        if one.user_id != assignment.user_id:
            continue
        if submitted_at is not None and one.first_at >= submitted_at:
            continue
        if not _withheld(record, assignment.stage_idx, one):
            continue
        key = (one.kind, one.source, one.case_id, one.stage_idx)
        if one.kind is ExposureKind.ASSESSMENT:
            key = (one.kind, one.source, None, None)
        if key in found:
            continue
        found[key] = IndependenceNote(
            kind=one.kind,
            source=one.source,
            at=one.first_at,
            text=_text(record, one),
            before_case=one.first_at < record.case.opened_at,
        )
    return list(found.values())


def notes_for(
    record: CaseRecord, assignment: Assignment, exposures: Iterable[Exposure], submitted_at: str | None
) -> list[IndependenceNote]:
    """`notes`, or for a minimised case the notes frozen when it was minimised.

    A minimised case's exposures are gone, so its notes are what they were at that moment; a
    minimised case whose evaluator has none frozen was independent then.
    """
    if record.case.minimised:
        frozen = assignment.frozen_independence
        return [IndependenceNote.model_validate(one) for one in json.loads(frozen)] if frozen else []
    return notes(record, assignment, exposures, submitted_at)
