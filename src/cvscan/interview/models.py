"""The data a virtual interview is made of: questions, answers, grades, exchanges and the verdict.

Pure types and the constants their own properties and defaults read. Nothing here calls a model or
the store. `Questions`, `Answers` and `Grades` (and the `Question`, `Answer`, `Grade` and `Verdict`
inside them) are the schemas the three model calls fill, so their field names, descriptions and
order are part of the prompt.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field, computed_field

from ..models import ROLE_LABELS, Role


class Coverage(StrEnum):
    """How far the record went towards answering one question.

    The axis the whole feature turns on, and it is about cvscan's knowledge rather than about the
    candidate. `not_in_the_record` is not a wrong answer; it is a question nobody here can speak
    to, and reading it as a failure is how a thin corpus becomes a bad applicant.
    """

    #: The evidence answers it, and the sources are named.
    from_the_record = "from-the-record"
    #: The evidence touches it -- enough to say something, not enough to settle it.
    partly = "partly"
    #: Nothing gathered speaks to this. A gap in what was found, said plainly.
    not_in_the_record = "not-in-the-record"


class Mark(StrEnum):
    """What the evidence behind one answer is worth to somebody deciding on an interview.

    Deliberately not a score out of ten. A mark here is a statement about a body of evidence on one
    subject, and four words carry that honestly where a number would invite an average.
    """

    #: Specific, sourced, and it is the kind of thing a lab is looking for.
    strong = "strong"
    #: Real evidence that answers the question without settling how good they are at it.
    adequate = "adequate"
    #: Something, but thin: a mention, a keyword, a claim with nothing under it.
    thin = "thin"
    #: Nothing to mark. Said about the record, never about the person.
    unevidenced = "unevidenced"


class Hiring(StrEnum):
    """The verdict a reviewer acts on."""

    hire = "hire"
    no_hire = "no-hire"
    #: Not a soft no. The record did not answer enough of the questions to support either word,
    #: and saying so is the only honest thing left.
    cannot_judge = "cannot-judge"


#: What a mark means, shown beside it so a reviewer can check the word against its definition.
MARKS: dict[Mark, str] = {
    Mark.strong: "Specific, sourced, and the kind of thing a frontier lab is looking for.",
    Mark.adequate: "Real evidence that answers the question without settling how good they are.",
    Mark.thin: "A mention, a keyword, or a claim with nothing underneath it.",
    Mark.unevidenced: "Nothing in the record speaks to this. About the record, not the person.",
}


#: Said wherever an exchange is shown. The single most important sentence in the feature: without
#: it a reviewer reads a reconstruction as a transcript, and attributes words to a real person who
#: never said them.
NOT_A_TRANSCRIPT = (
    "Nobody was asked these questions. The answers are what the evidence cvscan gathered supports "
    "this candidate saying, with the sources it drew them from -- they are a reading of the record, "
    "not anything the candidate said."
)


class Question(BaseModel):
    """One question, and why this candidate is being asked it."""

    ask: str = Field(
        description="The question, as an interviewer would put it. Specific to this candidate and "
        "this role: 'You report a 40% latency reduction on the serving path -- what was the "
        "bottleneck and how did you find it?' rather than 'Tell me about your experience.'"
    )
    probes: str = Field(
        description="What this question is testing, in a few words: 'depth behind a headline "
        "number', 'whether they led the work or were on it', 'systems thinking at scale'."
    )
    because: str = Field(
        description="What in this candidate's record made you ask it. Name the paper, role or "
        "repository. A question you would ask anybody is a question worth replacing."
    )


class Answer(BaseModel):
    """What the record supports this candidate saying, and where each part came from."""

    number: int = Field(description="Which question this answers, by its number.")
    answer: str = Field(
        description="The answer the gathered evidence supports, written as the candidate would give "
        "it. Every concrete detail in it must come from the evidence you were shown. Where the "
        "evidence runs out, stop -- an answer that trails into plausible invention is the one "
        "failure this whole feature exists to avoid, because a reviewer cannot tell the invented "
        "half from the real one. If nothing speaks to the question at all, say so in one sentence "
        "and set `covered` to not-in-the-record."
    )
    sources: list[str] = Field(
        default_factory=list,
        description="What the answer was drawn from, named as it was given to you: a paper's title "
        "and year, a role with its employer and dates, a repository, a page. One per distinct "
        "source. An answer with no source is not an answer, and will be treated as one.",
    )
    covered: Coverage = Field(
        description="How far the record went. Be strict: `from-the-record` means the evidence "
        "really does answer this, not that you could write something plausible. No default."
    )


class Grade(BaseModel):
    """The mark for one exchange, and the reason for it."""

    number: int = Field(description="Which question this grades, by its number.")
    mark: Mark = Field(
        description="What the evidence behind this answer is worth. You are marking the evidence, "
        "not the prose: a fluent answer with one weak source is `thin`, and a blunt answer citing a "
        "paper the candidate led is `strong`. No default."
    )
    note: str = Field(
        description="One or two sentences a reviewer reads: what the evidence establishes here, and "
        "what it leaves open."
    )
    false_premise: str = Field(
        description="Name anything the QUESTION or the 'asked because' rationale beneath it asserts "
        "about this candidate that the evidence does not support -- 'you report a 40% reduction', "
        "'your paper on X' -- when the record contains no such thing. Empty when the premise is "
        "sound, which is the usual case. This matters more than it looks: a reviewer may take these questions into a "
        "real interview and put a made-up premise to the candidate's face.",
    )
    beyond_its_sources: str = Field(
        description="Name any specific thing the answer asserts that the evidence does not support, "
        "INCLUDING a source it names that was never in the evidence you were shown -- a paper "
        "title, a repository, a page that does not appear above. A citation nobody can check is "
        "worse than none: it is what makes an invented answer look sourced. Also name anything "
        "-- a number, a system, a dataset, a venue, a claim about what they did. Empty when the "
        "answer stayed inside its sources, which is the usual case and the correct one. This is the "
        "single most valuable thing you can report: you are the only step that sees both the answer "
        "and the evidence it was drawn from, so an invention you do not name here reaches a hiring "
        "reviewer as something this candidate said about themselves. Answer it every time: the "
        "empty string when the answer stayed inside its sources, which is the usual case. It is not "
        "optional and it is not a place for prose about the answer -- that is what `note` is for, "
        "and a finding written there instead of here has no effect on anything.",
    )


class Exchange(BaseModel):
    """One question, the answer the record supports, and what it was worth. Stored as one thing
    because a reviewer reads them as one, and a grade filed away from its question is unreadable."""

    number: int = 0
    ask: str = ""
    probes: str = ""
    because: str = ""
    answer: str = ""
    sources: list[str] = Field(default_factory=list)
    covered: Coverage = Coverage.not_in_the_record
    mark: Mark = Mark.unevidenced
    note: str = ""
    #: What the question asserted about this candidate that the record does not support, if
    #: anything. A reviewer reading these may put them to the candidate in a real interview, so a
    #: premise nobody can evidence has to be visible before they do.
    false_premise: str = ""
    #: What the grader found in the answer that its sources do not support, if anything. Kept as a
    #: field rather than buried in `note` so every surface can put it where a reader cannot miss it,
    #: and so anything downstream can ask the question without reading prose.
    beyond_its_sources: str = ""
    #: True when cvscan concluded the answer is not supported -- no source named, or the grader
    #: found invention in it.
    withdrawn: bool = False
    #: Whether anything checked this answer against its sources. False when the grader returned no
    #: mark for it -- which is not the same as marking it unevidenced, and used to look identical:
    #: the grader is the only step that can catch an answer for inventing something, so an exchange
    #: it never saw is unverified prose however well sourced it looks.
    checked: bool = True
    #: Where the text goes when that happens. Moved out of `answer` rather than flagged beside it,
    #: because a flag is something a consumer has to remember to read: the CLI checks it,
    #: and an operator rendering `GET /interview` straight to a page would still have printed
    #: first-person prose cvscan had already concluded was unsupported. Kept, not deleted -- a model
    #: that wrote past its evidence is a thing worth being able to look at.
    withdrawn_text: str = ""

    @computed_field  # type: ignore[prop-decorator]  # pydantic's documented form
    @property
    def standing(self) -> bool:
        """Whether this answer may be shown in the candidate's voice at all.

        Three ways it may not: cvscan withdrew it, nothing checked it, or the record answered
        nothing and whatever was written therefore came from somewhere else. The surfaces ask this
        one question rather than each remembering the three.
        """
        return not self.withdrawn and self.checked and self.covered is not Coverage.not_in_the_record

    @property
    def answered(self) -> bool:
        """Whether this exchange may count towards a verdict.

        The same question as `standing`, deliberately: an answer a reviewer must not be shown in
        the candidate's voice is not one a hiring decision may rest on either, and two properties
        that were nearly the same were two chances to use the weaker one by accident.
        """
        return self.standing

    @property
    def means(self) -> str:
        """What this exchange's mark means, in the rubric's own words."""
        return MARKS.get(self.mark, "")

    @property
    def state(self) -> str:
        """The label to show beside this exchange: `withdrawn` where it is, else its coverage.

        Leaving `covered` alone keeps the finding, but "from-the-record" printed beside an answer
        the run threw out invites exactly the wrong conclusion.
        """
        return "withdrawn" if self.withdrawn else self.covered.value

    @property
    def premise_note(self) -> str:
        """What to say about the question's premise before the question itself, or "".

        Before, not after: this is the artefact a reviewer might put to a real candidate, and a
        correction read after a poisoned question arrives too late. An exchange the grader never
        saw was never screened either, and an unflagged question looks exactly like one that
        passed.
        """
        if self.false_premise:
            return f"This question assumes something the record does not support: {self.false_premise}"
        if not self.checked:
            return "Nothing checked this question's premise against the record."
        return ""

    @property
    def set_aside_because(self) -> str:
        """Why `withdrawn_text` is not shown as an answer, or "" when nothing was set aside.

        The reasons are kept apart because they are different findings. An invention the grader
        caught is the one case where something *did* check it; a missing source is missing
        provenance, not absent evidence, and saying more would overstate it against the candidate;
        an ungraded gap with no sources is, by the answerer's own account, unsupported throughout.
        """
        if not self.withdrawn_text:
            return ""
        if self.beyond_its_sources:
            return "The grader checked this and found a claim the evidence does not support"
        if self.withdrawn:
            return "No source was named for this, so it is not treated as evidence"
        if self.covered is Coverage.not_in_the_record and not self.sources:
            return "Nothing in this text is supported by the record"
        if self.covered is Coverage.not_in_the_record:
            return "The record answered nothing here"
        return "Nothing checked this against its sources"


class Verdict(BaseModel):
    """The judgement over the whole interview."""

    verdict: Hiring = Field(
        description="`hire` if the evidence, pushed with these questions, supports putting them in "
        "front of a hiring panel for this role. `no-hire` if it is answered and the answer is no. "
        "`cannot-judge` if the record could not answer enough of it -- which is a statement about "
        "what cvscan found and is not a soft no. No default: answer it."
    )
    because: str = Field(
        description="A few sentences a reviewer acts on. Name the exchanges that decided it. Where "
        "the verdict is `cannot-judge`, say what evidence would settle it -- that is a thing the "
        "reviewer can go and get."
    )
    strongest: int | None = Field(
        default=None, description="The number of the exchange that most supports them, if any did."
    )
    weakest: int | None = Field(
        default=None, description="The number of the exchange that most counts against them, if any did."
    )


class Interview(BaseModel):
    """A virtual interview, as computed on one day and kept as a version of its own.

    Not a transcript. Nobody was asked any of this and nobody answered it; the answers are what the
    evidence supports, and every surface that shows them says so before showing them.
    """

    candidate_id: str
    #: Filled by the store when the version is allocated. Zero means "not stored yet".
    version: int = 0
    computed_at: str = ""
    #: The name the interview was run under, so a renamed record cannot silently inherit it.
    interviewed_as: str = ""
    model: str = ""
    #: The position the questions were pitched at. The same evidence makes a different interview
    #: for a research assistant and for a principal scientist, so the role travels with it.
    role: Role | None = None
    #: Which dossier the answers were drawn from, so an interview can be told from one run later.
    from_research: int = 0
    exchanges: list[Exchange] = Field(default_factory=list)
    verdict: Hiring = Hiring.cannot_judge
    because: str = ""
    strongest: int | None = None
    weakest: int | None = None
    #: What could not be gathered, and why. A question nobody could answer because a register was
    #: down is not the same as one the candidate has no answer to.
    unavailable: list[str] = Field(default_factory=list)
    #: Things about this document rather than about the evidence: a newer dossier exists, a newer
    #: version will not read. Kept apart from `unavailable`, which means "what could not be
    #: gathered" -- a client treating those as evidence gaps would read "newer research exists" as
    #: thinness in the record, which is the one distinction this whole feature turns on.
    notices: list[str] = Field(default_factory=list)
    #: Set when exchanges were withdrawn after the verdict prose was written. `because` is the
    #: grader's own sentences and cvscan will not rewrite them -- but they may rest on an answer
    #: that has since been set aside, and a reviewer reading the headline explanation has no way to
    #: know that from the exchanges below it.
    caveat: str = ""
    #: Carried in the document rather than drawn by the surface. Every surface prints this above
    #: the interview, and an operator reading `GET /candidates/{id}/interview` gets transcript-shaped
    #: JSON -- a warning that lived only in one client would not be attached to the thing that travels.
    reconstruction: str = NOT_A_TRANSCRIPT

    @property
    def answered(self) -> list[Exchange]:
        """The exchanges the record could speak to."""
        return [one for one in self.exchanges if one.answered]

    @computed_field  # type: ignore[prop-decorator]  # pydantic's documented form
    @property
    def covered(self) -> str:
        """How much of the interview the record could answer, in one line.

        With the reasons, because this is the headline a reviewer reads. Counting only standing
        exchanges made a run whose grader failed read as "0 of 10 the record could answer" -- a
        sentence about the candidate's evidence, printed when what happened was a model call falling
        over. Withdrawn and unchecked are named separately for the same reason.
        """
        if not self.exchanges:
            return "no questions were put"
        withdrawn = sum(1 for one in self.exchanges if one.withdrawn)
        unchecked = sum(1 for one in self.exchanges if not one.checked)
        said = f"{len(self.answered)} of {len(self.exchanges)} questions the record could answer"
        if withdrawn:
            said += f" · {withdrawn} withdrawn as unsupported"
        if unchecked:
            said += f" · {unchecked} nothing checked"
        return said

    @computed_field  # type: ignore[prop-decorator]  # pydantic's documented form
    @property
    def role_label(self) -> str:
        """The position this was pitched at, always naming one.

        `None` means the CV fitted no rung of either ladder, not that the questions were aimed at
        nothing -- they were aimed at the generalist bar, and saying "no particular position" told
        a reviewer the interview was unfocused when it was not.
        """
        if self.role is None:
            return "an AI engineer or scientist (the CV fits no specific position)"
        return ROLE_LABELS.get(self.role, self.role.value)


def interview_stamp() -> str:
    """When this interview was computed, in UTC, to the second."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Questions(BaseModel):
    """The interview as written."""

    questions: list[Question] = Field(default_factory=list)


class Answers(BaseModel):
    """The answers the record supports, one per question."""

    answers: list[Answer] = Field(default_factory=list)


class Grades(BaseModel):
    """The marks and the verdict over them."""

    grades: list[Grade] = Field(default_factory=list)
    verdict: Verdict


class InterviewUnavailable(Exception):
    """A virtual interview cannot be run here, with a sentence saying what would make it run."""
