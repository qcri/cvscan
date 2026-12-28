"""The virtual interview: what it would rest on, run one, read one, list them, and the notices that
are true about reading one today.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..interview import (
    Exchange,
    Interview,
    Interviewer,
    newer_research_unreadable,
    read_time_notices,
    why_no_dossier,
)
from ..models import Candidate
from ..research import Dossier
from ..search import Role
from ..store import InterviewSummary, Store
from ..store.generation import StaleWork
from ._versions import read_version
from .errors import CandidateGone, NeedsConfirmation

Progress = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class InterviewBasis:
    """What an interview run now would be answered from."""

    #: The newest dossier that reads, or None.
    dossier: Dossier | None
    #: Every stored research version, readable or not, newest first.
    stored_research: tuple[int, ...]

    @property
    def told(self) -> str:
        """Why there is no dossier to interview from -- not researched, or researched and unreadable.

        Handed to the interviewer whatever the case, so a CV-only run says which of the two it was.
        """
        return why_no_dossier(len(self.stored_research))

    @property
    def warning(self) -> str:
        """What the caller must accept before running, or "" when the basis is the current research.

        Two cases, the same problem: newer research is stored and will not read, so an older dossier
        would be used; or research is stored and none of it reads, so the run would be CV-only
        because of a broken file rather than a thin candidate.
        """
        if self.dossier is not None:
            return newer_research_unreadable(self.dossier.version, self.stored_research)
        return self.told if self.stored_research else ""


def interview_basis(store: Store, candidate_id: str) -> InterviewBasis:
    """The dossier an interview would use now, and what the store holds besides it."""
    return InterviewBasis(
        dossier=store.research_for(candidate_id),
        stored_research=tuple(store.research_numbers(candidate_id)),
    )


def run_interview(
    store: Store,
    candidate: Candidate,
    role: Role | None = None,
    *,
    confirmed: bool = False,
    interviewer: Interviewer | None = None,
    progress: Progress | None = None,
) -> Interview:
    """Write the questions, answer them from the record, grade the evidence, store the lot.

    Refused with `NeedsConfirmation` while the basis carries a warning, unless `confirmed`: three
    model calls are spent on every run, and a warning that arrives with the result arrives after
    they were spent. A confirmed run records the warning in the interview's `notices`, because a
    reader next week cannot see the state of the store today.

    Returns the stored interview with today's read-time notices attached (see `with_notices`).
    Raises `CandidateGone` when the candidate was deleted while it ran; `InterviewUnavailable` and
    `ExtractionError` pass through.
    """
    # Before anything is read -- the record, its dossier -- so a removal after this voids the run,
    # and the record is read again so what it starts from is what the generation describes.
    started = store.removal_generation()
    current = store.get(candidate.id)
    if current is None:
        raise CandidateGone(candidate.id)
    basis = interview_basis(store, current.id)
    warning = basis.warning
    if warning and not confirmed:
        raise NeedsConfirmation(warning, against=basis.dossier.version if basis.dossier else None)
    say = progress or (lambda _line: None)
    say("Writing the questions a frontier lab would ask for this position")
    fresh = (interviewer or Interviewer()).of(current, basis.dossier, role, basis.told)
    if warning:
        fresh = fresh.model_copy(update={"notices": [*fresh.notices, warning]})
    say(f"Answered {len(fresh.answered)} of {len(fresh.exchanges)} from the record")
    stored = store.remember_interview(current.id, fresh, started=started)
    if stored is None:
        raise CandidateGone(current.id) if store.get(current.id) is None else StaleWork()
    return with_notices(store, current.id, stored, newest=True)


def interview_versions(store: Store, candidate_id: str) -> list[tuple[int, InterviewSummary | None]]:
    """Every stored version, newest first, with its summary or None when that row will not read.

    Summaries, not documents: labelling every version used to parse every question, answer and
    grader note in every one of them.
    """
    # Numbers first, for the reason `research_versions` gives.
    numbers = store.interview_numbers(candidate_id)
    kept = store.interview_summaries(candidate_id)
    return [(number, kept.get(number)) for number in numbers]


def read_interview(store: Store, candidate_id: str, version: int | None = None) -> Interview | None:
    """The interview asked for (default: the newest that reads), as stored; None when none is stored.

    Raises `VersionUnreadable`, `VersionNotFound` or `NoneReadable` for the three other misses.
    """
    return read_version(
        store.interview_for(candidate_id, version), version, lambda: store.interview_numbers(candidate_id)
    )


def read_notices(store: Store, candidate_id: str, interview: Interview, *, newest: bool) -> list[str]:
    """Everything true about reading this interview today, stored notices first.

    `newest` is whether it is being shown as the newest version, which is when newer versions that
    will not read are worth saying: a reviewer deliberately opening an older one already knows.
    """
    candidate = store.get(candidate_id)
    dossier = store.research_for(candidate_id)
    research = store.research_numbers(candidate_id)
    stored = list(interview.notices)
    if dossier is None and research:
        # Every gap was answered against a CV alone because the stored research will not parse --
        # a fact about a file, which an operator can otherwise only read as thinness in the
        # candidate.
        stored.append(why_no_dossier(len(research)))
    if newest:
        summaries = store.interview_summaries(candidate_id)
        unreadable = [one for one in store.interview_numbers(candidate_id) if one not in summaries]
    else:
        unreadable = []
    return read_time_notices(
        interview.model_copy(update={"notices": stored}),
        dossier_version=dossier.version if dossier else 0,
        unreadable_interviews=unreadable,
        unreadable_research=newer_research_unreadable(dossier.version, research) if dossier else "",
        named_now=candidate.display_name if candidate else "",
    )


def with_notices(store: Store, candidate_id: str, interview: Interview, *, newest: bool) -> Interview:
    """A copy of the interview carrying `read_notices`; the stored document is left as it was run."""
    notices = read_notices(store, candidate_id, interview, newest=newest)
    return interview.model_copy(update={"notices": notices}) if notices != interview.notices else interview


def why_set_aside(exchange: Exchange) -> str:
    """Why this exchange's generated text is folded away rather than shown as an answer, or "".

    The reason is the exchange's own (`Exchange.set_aside_because`); this says what follows from it,
    so every surface that folds the text says the same thing.
    """
    why = exchange.set_aside_because
    if not why:
        return ""
    return f"{why}, so this is not shown as an answer. It was written in the candidate's voice and they did not say it."
