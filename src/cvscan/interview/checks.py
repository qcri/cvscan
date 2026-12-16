"""Holding an interview to its evidence: joining answers and grades to questions by number,
withdrawing answers with no source or with invention in them, and keeping a verdict from standing
on withdrawn evidence or on too little of the interview answered.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from ..research.text import plain
from .models import Answer, Coverage, Exchange, Grade, Hiring, Mark, Question, Verdict

logger = logging.getLogger(__name__)


#: How much of the interview has to have been answerable for a verdict to mean anything. Below
#: this, `hire` and `no-hire` are both statements about cvscan's coverage wearing the clothes of a
#: statement about a person, so neither is allowed.
ENOUGH_TO_JUDGE = 0.5


def _fused(questions: Sequence[Question], answers: Sequence[Answer]) -> list[Exchange]:
    """Questions joined to their answers by number.

    By number rather than by order: an answerer that returns nine answers for ten questions, or
    returns them shuffled, would otherwise slide every answer onto the wrong question -- and an
    answer under somebody else's question reads as an answer they gave to it.
    """
    # First answer per number wins, as with grades. Letting the last one win meant a model that
    # answered a question twice could replace a sourced answer with a weaker or invented one, and
    # nothing recorded that it had contradicted itself.
    found: dict[int, Answer] = {}
    for one in answers:
        found.setdefault(one.number, one)
    exchanges = []
    for number, question in enumerate(questions, start=1):
        answer = found.get(number)
        exchanges.append(
            Exchange(
                number=number,
                ask=plain(question.ask, 1000),
                probes=plain(question.probes, 300),
                because=plain(question.because, 500),
                answer=plain(answer.answer, 4000) if answer else "",
                sources=[plain(one, 300) for one in (answer.sources if answer else []) if one.strip()][:6],
                covered=answer.covered if answer else Coverage.not_in_the_record,
            )
        )
    return exchanges


def _marked(exchanges: Sequence[Exchange], grades: Sequence[Grade]) -> list[Exchange]:
    """The exchanges with their marks on them, joined by number for the same reason."""
    # First grade per number wins, but an invention reported by ANY grade with that number counts.
    # A later duplicate carrying an empty `beyond_its_sources` used to erase an earlier finding,
    # which left a specific unsupported claim standing with nothing downstream to signal it.
    found: dict[int, Grade] = {}
    for one in grades:
        kept = found.setdefault(one.number, one)
        # Both findings, not just the first one I happened to add this for. A premise flagged only
        # by a later duplicate used to be discarded, and the question then showed as though it had
        # passed the screen -- a direct path to a reviewer carrying a made-up premise into a real
        # interview, which is the worst thing this feature can cause.
        rescued = {
            field: getattr(one, field)
            for field in ("beyond_its_sources", "false_premise")
            if getattr(one, field) and not getattr(kept, field)
        }
        if rescued:
            found[one.number] = kept.model_copy(update=rescued)
    marked = []
    for exchange in exchanges:
        grade = found.get(exchange.number)
        marked.append(
            exchange.model_copy(
                update={
                    # A mark from the grader never lifts an answer cvscan has already set aside.
                    # `_grounded` withdraws an answer that names no source at all, and a `strong`
                    # landing on it afterwards would show a reviewer a judgement about a candidate
                    # on prose the code had already concluded says nothing.
                    "mark": (grade.mark if grade else Mark.unevidenced) if not exchange.withdrawn else Mark.unevidenced,
                    "checked": grade is not None,
                    "note": (
                        plain(grade.note, 1000)
                        if grade
                        else "The grader returned no mark for this exchange, so nothing has checked "
                        "the answer against the sources it names."
                    ),
                    "beyond_its_sources": plain(grade.beyond_its_sources, 600) if grade else "",
                    "false_premise": plain(grade.false_premise, 600) if grade else "",
                }
            )
        )
    return marked


def _grounded(exchanges: Sequence[Exchange]) -> list[Exchange]:
    """The exchanges, held to the rule the prompts asked for.

    An answer with no source is not an answer. The model is asked for sources and mostly gives
    them, and the one time it does not is the one time a reviewer would be reading something with
    nothing behind it -- so the coverage is corrected here rather than trusted there. Nothing is
    deleted: the text stays, and it is marked as what it is.
    """
    kept = []
    for one in exchanges:
        if one.answered and not one.sources:
            kept.append(
                one.model_copy(
                    update={
                        "covered": Coverage.not_in_the_record,
                        "mark": Mark.unevidenced,
                        "withdrawn": True,
                        "answer": "",
                        "withdrawn_text": one.answer,
                        "note": plain(
                            f"{one.note} cvscan asked what this answer was drawn from and no source was named, "
                            "so it is not treated as evidence.".strip(),
                            1000,
                        ),
                    }
                )
            )
            continue
        kept.append(one)
    return kept


def _only_standing_answers(exchanges: Sequence[Exchange]) -> list[Exchange]:
    """The last pass: `answer` holds standing prose or nothing at all.

    Three states end with text that must not be read as an answer -- withdrawn, never checked, and
    the record answering nothing -- and the surfaces were each deciding how to present each of them.
    That is three chances to get it wrong and a fourth for anybody consuming the API, who has no
    `standing` property to ask. So the text moves once, here, and `answer` becomes a field that is
    safe to render in the candidate's voice by construction.
    """
    return [
        one
        if one.standing or not one.answer
        else one.model_copy(update={"answer": "", "withdrawn_text": one.withdrawn_text or one.answer})
        for one in exchanges
    ]


def _withdrawn(exchanges: Sequence[Exchange]) -> list[Exchange]:
    """Answers the grader found invention in, marked as not standing.

    Run after grading, because the grader is the only step that sees both an answer and the evidence
    it came from -- and therefore the only one that can catch a number, a system or a dataset that
    is not in the record. Its finding used to live in a sentence of prose under the answer, which is
    where a reader looks last. Now the answer itself is marked as withdrawn, and the surfaces stop
    presenting it as an answer at all.
    """
    # `covered` is left as the answerer set it. Rewriting it to `not-in-the-record` collapsed "the
    # record had evidence and the answer overclaimed on top of it" into "the record answered
    # nothing" -- two different findings about a candidate, and only one of them is about them. The
    # answer stops standing either way, which is what keeps it out of the verdict and off the page.
    return [
        one.model_copy(update={"withdrawn": True, "mark": Mark.unevidenced}) if one.beyond_its_sources else one
        for one in exchanges
    ]


def _standing_only(exchanges: Sequence[Exchange], verdict: Verdict) -> Verdict:
    """The verdict with any pointer at a withdrawn exchange removed.

    `strongest` and `weakest` are rendered as "the exchange that decided it", and an exchange whose
    answer cvscan has withdrawn decided nothing. Pointing at one would put the weight of the verdict
    on the very text the run concluded was unsupported.
    """
    # Every exchange that is not standing, not only the withdrawn ones: an unchecked answer and one
    # the record could not speak to decided just as little, and `standing` is the question the rest
    # of this module asks.
    withdrawn = {one.number for one in exchanges if not one.standing}
    if not withdrawn & {verdict.strongest, verdict.weakest}:
        return verdict
    return verdict.model_copy(
        update={
            "strongest": None if verdict.strongest in withdrawn else verdict.strongest,
            "weakest": None if verdict.weakest in withdrawn else verdict.weakest,
        }
    )


def _not_on_withdrawn_evidence(exchanges: Sequence[Exchange], verdict: Verdict) -> Verdict:
    """A hire or a no-hire may not stand once evidence under it has been withdrawn.

    The grader reaches its verdict with every answer in view, and only afterwards does cvscan
    withdraw the ones it found inventing. Keeping the verdict then asks a reviewer to trust a
    judgement formed partly on something the run has since rejected -- and cvscan cannot know how
    much weight it carried, because the grader was not asked to say.

    Conservative on purpose, and in both directions: a `hire` built on a fabricated answer wastes a
    panel's time, and a `no-hire` built on one costs a real person an interview they should have
    had. Where the run cannot tell, it says so -- which is the same rule the coverage gate applies,
    for the same reason. `caveat` names the exchanges, so the reviewer can see what happened.
    """
    # Every withdrawal, not only the grader's own findings. An answer `_grounded()` set aside for
    # naming no source is still shown to the grader as first-person prose, so the verdict can rest
    # on it just as easily -- and cvscan has no more reason to trust one than the other.
    withdrawn = [one.number for one in exchanges if one.withdrawn]
    if not withdrawn or verdict.verdict is Hiring.cannot_judge:
        return verdict
    listed = ", ".join(str(one) for one in withdrawn)
    return verdict.model_copy(
        update={
            "verdict": Hiring.cannot_judge,
            "strongest": None,
            "weakest": None,
            "because": plain(
                f"Exchange(s) {listed} were set aside as unsupported, and this verdict was reached with them "
                f"in view. It cannot stand on evidence the run has withdrawn. What the grader said on the "
                f"fuller set: {verdict.because}",
                4000,
            ),
        }
    )


def _settled(exchanges: Sequence[Exchange], verdict: Verdict) -> Verdict:
    """The verdict, held to how much of the interview the record could actually answer.

    The rule the whole feature rests on. A `hire` or a `no-hire` drawn from an interview the record
    could barely answer is a statement about cvscan's coverage wearing the clothes of a statement
    about a person -- and of the two, `no-hire` is the one that costs somebody an interview they
    should have had. Below the bar, neither word is available.
    """
    answered = [one for one in exchanges if one.answered]
    if not exchanges or len(answered) / len(exchanges) >= ENOUGH_TO_JUDGE:
        return verdict
    if verdict.verdict is Hiring.cannot_judge:
        return verdict
    logger.info("the record answered %d of %d questions; the verdict cannot stand", len(answered), len(exchanges))
    return verdict.model_copy(
        update={
            "verdict": Hiring.cannot_judge,
            # And nothing decided it. A `cannot-judge` beside an exchange badged "the exchange that
            # decided it" reads as "this answer was the problem", which is the collapse from "we
            # could not find out" to "we found out and it was poor" that this rule exists to stop.
            "strongest": None,
            "weakest": None,
            "because": plain(
                f"The record answered {len(answered)} of {len(exchanges)} questions, which is not enough to "
                f"support a hiring verdict either way. What the grader said on that evidence: {verdict.because}",
                4000,
            ),
        }
    )
