"""The `Interviewer`: writes the questions, answers them from the record, and grades them, as
three separate model calls, then applies every check in `checks` before the interview is returned.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from ..models import ROLE_LABELS, Candidate, Role
from ..research.models import Dossier
from ..research.researcher import chosen_model
from ..research.text import plain, quoted
from .checks import (
    _fused,
    _grounded,
    _marked,
    _not_on_withdrawn_evidence,
    _only_standing_answers,
    _settled,
    _standing_only,
    _withdrawn,
)
from .models import Answers, Exchange, Grades, Hiring, Interview, InterviewUnavailable, Question, Questions, Verdict
from .prompts import (
    ANSWER_PROMPT,
    ANSWER_SYSTEM,
    ASK_PROMPT,
    ASK_SYSTEM,
    FENCED,
    GRADE_PROMPT,
    GRADE_SYSTEM,
    _asked,
    _exchanges_for_grading,
    evidence_for,
)

#: Most questions in one interview. Ten is what the user asked for and about what a reviewer will
#: read; past that the questions stop being the ones that matter and start being the ones left.
MOST_QUESTIONS = 10


def position_for(candidate: Candidate, asked_for: Role | None = None) -> Role | None:
    """Which position to interview this candidate for.

    A candidate is placed on every ladder of the profiles file that admits them, and reading only
    the first of them got `None` for twelve of every twenty researched candidates in the sample
    corpus, including a tenured professor placed as a principal scientist. An interview pitched at
    "no particular position" is the one thing this feature must not be.

    A rung on a research ladder wins where a candidate is on several, because this is an interview
    for a lab that hires people to find things out; otherwise the first ladder's. A reviewer who
    disagrees says so: every surface takes the position as an argument, and what is passed in is
    what is used.
    """
    if asked_for is not None:
        return asked_for
    return candidate.research_role or next(iter(candidate.fits_roles), None)


#: The three model calls, injectable like every other judge in cvscan so tests need no model.
Asker = Callable[[str], "Questions"]
Answerer = Callable[[str], "Answers"]
Grader = Callable[[str], "Grades"]


def _default_asker(prompt: str, *, model: str) -> Questions:
    from ..extract import ask_for

    return ask_for(Questions, prompt, system=ASK_SYSTEM, model=model)


def _default_answerer(prompt: str, *, model: str) -> Answers:
    from ..extract import ask_for

    return ask_for(Answers, prompt, system=ANSWER_SYSTEM, model=model)


def _default_grader(prompt: str, *, model: str) -> Grades:
    from ..extract import ask_for

    return ask_for(Grades, prompt, system=GRADE_SYSTEM, model=model)


@dataclass
class Interviewer:
    """Runs a virtual interview: writes the questions, answers them from the record, marks them.

    Three calls rather than one, and the split is the point. A model that writes a question and
    answers it in the same breath writes questions it can answer; a model that answers and marks in
    the same breath marks its own writing. Separating them lets the grader check every answer
    against the sources it named and against the same evidence they were drawn from -- which is the
    only check in the pipeline that can catch an answer for going beyond its record.
    """

    ask: Asker | None = None
    answer: Answerer | None = None
    grade: Grader | None = None
    model: str = ""

    def __post_init__(self) -> None:
        self.model = chosen_model(self.model)
        if self.ask is None:
            self.ask = partial(_default_asker, model=self.model)
        if self.answer is None:
            self.answer = partial(_default_answerer, model=self.model)
        if self.grade is None:
            self.grade = partial(_default_grader, model=self.model)

    def of(
        self,
        candidate: Candidate,
        dossier: Dossier | None = None,
        role: Role | None = None,
        no_research_because: str = "",
    ) -> Interview:
        """Interview one candidate for one position. Does not store it; that is the store's job.

        `no_research_because` is how a caller holding the store says *why* there is no dossier. It
        matters: "nobody has researched them" and "their research is stored and will not read" are
        a fact about the candidate and a fact about a file, and only the first should make a
        reviewer read this interview as thinner evidence.
        """

        position = position_for(candidate, role)
        told = ROLE_LABELS.get(position, "") if position else ""
        unavailable: list[str] = []
        if dossier is None:
            # Said out loud, in the document, because it changes what every answer below is worth:
            # without research this is an interview conducted from a CV, and a CV is the one source
            # here that nobody has checked.
            unavailable.append(
                no_research_because
                or "This candidate has not been researched, so the answers rest on their CV alone -- "
                "no publication record, no repositories, nothing corroborated from the web."
            )
        # After the notes above and before the first call, so all three calls read the same thing
        # and that thing includes what this run already knows it could not get.
        evidence = evidence_for(candidate, dossier, unavailable)
        questions = self._write(evidence, told or "AI engineer or scientist", unavailable)
        if not questions:
            raise InterviewUnavailable("no questions could be written for this candidate")
        exchanges = _grounded(self._answers(evidence, questions, unavailable))
        marks, verdict = self._marks(evidence, told or "AI engineer or scientist", exchanges, unavailable)
        # Withdrawn before the verdict is settled, so an interview carried by three invented answers
        # cannot reach `hire` on the strength of them: they no longer count as answered.
        standing = _only_standing_answers(_withdrawn(marks))
        settled = _settled(standing, _not_on_withdrawn_evidence(standing, _standing_only(standing, verdict)))
        # Only the ones the grader's own finding withdrew. An answer `_grounded()` set aside for
        # naming no source was already gone before `because` was written, so listing it here would
        # tell a reviewer the verdict prose predates a withdrawal that in fact preceded it.
        gone = [str(one.number) for one in standing if one.beyond_its_sources]
        return Interview(
            candidate_id=candidate.id,
            interviewed_as=candidate.display_name,
            model=self.model,
            role=position,
            from_research=dossier.version if dossier else 0,
            exchanges=standing,
            verdict=settled.verdict,
            because=plain(settled.because, 4000),
            caveat=(
                f"The reasoning above was written before exchange(s) {', '.join(gone)} were set aside as "
                "unsupported. Anything in it that rests on those answers does not stand."
                if gone
                else ""
            ),
            strongest=settled.strongest,
            weakest=settled.weakest,
            # The dossier's gaps as well as this run's. A `not-in-the-record` answer is often
            # explained by something research could not reach days ago, and an interview that kept
            # only its own notes hid the explanation from the one person reading the verdict.
            unavailable=[*(dossier.unavailable if dossier else []), *unavailable],
        )

    def _write(self, evidence: str, role: str, unavailable: list[str]) -> list[Question]:
        from ..extract import ExtractionError

        prompt = ASK_PROMPT.format(role=quoted(role, 100), evidence=evidence, most=MOST_QUESTIONS, fenced=FENCED)
        asker = self.ask or partial(_default_asker, model=self.model)
        try:
            return list(asker(prompt).questions)[:MOST_QUESTIONS]
        except ExtractionError as exc:
            raise InterviewUnavailable(f"the questions could not be written: {exc}") from exc

    def _answers(self, evidence: str, questions: Sequence[Question], unavailable: list[str]) -> list[Exchange]:
        from ..extract import ExtractionError

        prompt = ANSWER_PROMPT.format(evidence=evidence, questions=_asked(questions), fenced=FENCED)
        answerer = self.answer or partial(_default_answerer, model=self.model)
        try:
            return _fused(questions, answerer(prompt).answers)
        except ExtractionError as exc:
            # The questions are worth having without the answers -- they are what a human
            # interviewer would ask. Marked unchecked, not merely unanswered: nothing looked at
            # these at all, and leaving `checked` at its default presented a model failure as a
            # record that had nothing to say -- the one confusion this module exists to prevent.
            # Unchecked also makes both surfaces say the premise was never screened.
            unavailable.append(f"the record could not be read for answers: {exc}")
            return [one.model_copy(update={"checked": False}) for one in _fused(questions, [])]

    def _marks(
        self, evidence: str, role: str, exchanges: Sequence[Exchange], unavailable: list[str]
    ) -> tuple[list[Exchange], Verdict]:
        from ..extract import ExtractionError

        # Any text at all, in either field: `_only_standing_answers` has not run yet at this point,
        # so prose that is about to be set aside is still sitting in `answer`.
        if not any(one.answered or one.answer or one.withdrawn_text for one in exchanges):
            # Nothing answered *and* nothing written that a reviewer could open: there is nothing
            # for a grader to weigh and no verdict it could reach but this one. Retained prose is
            # the exception -- it is still text about a real applicant, visible in the panel, and
            # this call is the only step that can name what in it the evidence does not carry.
            # Which of the two it was. "The record answered none of these" is a statement about
            # the candidate's evidence; "nothing was able to answer them" is a statement about a
            # run that failed, and a reviewer reading the first when the second happened has been
            # told something about a person that is not true.
            failed = all(not one.checked for one in exchanges)
            return list(exchanges), Verdict(
                verdict=Hiring.cannot_judge,
                because=(
                    "Nothing was able to answer these questions -- see what could not be gathered. "
                    "This is not a statement about the candidate."
                    if failed
                    else "The record answered none of the questions put."
                ),
            )
        prompt = GRADE_PROMPT.format(
            role=quoted(role, 100), evidence=evidence, exchanges=_exchanges_for_grading(exchanges), fenced=FENCED
        )
        grader = self.grade or partial(_default_grader, model=self.model)
        try:
            marked = grader(prompt)
        except ExtractionError as exc:
            # Every exchange marked unchecked, not merely returned as it was. `checked` defaults to
            # True for an exchange that has been through `_marked()`, so leaving these alone left
            # reconstructed first-person answers standing -- rendered in the candidate's voice on a
            # page whose whole claim is that nothing unverified appears there. Nothing checked them:
            # the grading call is the step that would have, and it failed.
            unavailable.append(f"the interview could not be graded: {exc}")
            return [one.model_copy(update={"checked": False}) for one in exchanges], Verdict(
                verdict=Hiring.cannot_judge, because="The interview was not graded."
            )
        return _marked(exchanges, marked.grades), marked.verdict
