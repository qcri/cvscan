"""A virtual interview: the questions a frontier lab would ask, answered from the record.

The answers here were never spoken by anybody. They are what the evidence cvscan has gathered --
the CV, the register, the papers, the repositories, the pages tied to this candidate -- supports
this person saying, assembled by a model and carrying the sources it drew each one from. That is
the whole design and it is also its one danger: a page of questions and answers looks exactly like
a transcript, and a reviewer who reads it as one has been told a real applicant said things they
never said.

So three rules run through this module, and two of them are enforced in code rather than asked for
in a prompt. An answer with no source is not an answer. A question the record cannot speak to is
reported as a gap in what cvscan knows, never as a candidate who answered badly. And a verdict
needs enough answered questions behind it to mean anything -- below that bar it is `cannot_judge`,
whatever the grader thought, because "we could not find out" and "we found out and it was poor"
are the two things a hiring decision must never confuse.

What is being graded, then, is not a performance. It is how far the evidence goes when pushed with
the questions that matter for the role. That is a genuinely useful thing to know before spending an
hour of somebody's time -- and it is a different thing from an interview, which is why nothing here
calls it one without the word "virtual" attached.

One limit, stated because it is not obvious from the code. The checks here govern the *answers*:
whether they name sources, whether the grader found them claiming more than those sources carry,
whether anything checked them at all. They do not govern the grader's own prose. `Grade.note` and
`Verdict.because` are sentences a model wrote about evidence it was shown, and a wrong number in
one of them reaches a reviewer as guidance. That is a smaller hazard than the one this module is
built around -- nothing in that prose is attributed to the candidate, and none of it is written in
their voice -- but it is real, and closing it would take a fourth model call whose only job was to
check the third one. It has not been added.

The package is split by concern, and the types stand apart from everything that calls a model:

- `models` -- the pure data an interview is made of (no model calls, no store).
- `prompts` -- the shared evidence block and what each of the three calls is told.
- `checks` -- holding answers, grades and the verdict to the evidence.
- `notices` -- what is true about reading a stored interview today.
- `interviewer` -- the `Interviewer` that runs the three calls, and the position it interviews for.

Everything other modules import from `cvscan.interview` is re-exported here, lazily: a name is loaded
from its submodule the first time it is asked for, so importing `cvscan.interview.models` does not
import the modules that call a model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._lazy import exports

if TYPE_CHECKING:
    from .checks import (
        ENOUGH_TO_JUDGE,
        _fused,
        _grounded,
        _marked,
        _not_on_withdrawn_evidence,
        _only_standing_answers,
        _settled,
        _standing_only,
        _withdrawn,
    )
    from .interviewer import MOST_QUESTIONS, Answerer, Asker, Grader, Interviewer, position_for
    from .models import (
        MARKS,
        NOT_A_TRANSCRIPT,
        Answer,
        Answers,
        Coverage,
        Exchange,
        Grade,
        Grades,
        Hiring,
        Interview,
        InterviewUnavailable,
        Mark,
        Question,
        Questions,
        Verdict,
        interview_stamp,
    )
    from .notices import (
        NOT_RESEARCHED,
        RESEARCH_UNREADABLE,
        newer_research_unreadable,
        read_time_notices,
        why_no_dossier,
    )
    from .prompts import (
        ANSWER_PROMPT,
        ANSWER_SYSTEM,
        ASK_PROMPT,
        ASK_SYSTEM,
        EVIDENCE,
        FENCED,
        GRADE_PROMPT,
        GRADE_SYSTEM,
        _asked,
        _exchanges_for_grading,
        evidence_for,
    )


__all__ = [
    "ANSWER_PROMPT",
    "ANSWER_SYSTEM",
    "ASK_PROMPT",
    "ASK_SYSTEM",
    "ENOUGH_TO_JUDGE",
    "EVIDENCE",
    "FENCED",
    "GRADE_PROMPT",
    "GRADE_SYSTEM",
    "MARKS",
    "MOST_QUESTIONS",
    "NOT_A_TRANSCRIPT",
    "NOT_RESEARCHED",
    "RESEARCH_UNREADABLE",
    "Answer",
    "Answerer",
    "Answers",
    "Asker",
    "Coverage",
    "Exchange",
    "Grade",
    "Grader",
    "Grades",
    "Hiring",
    "Interview",
    "InterviewUnavailable",
    "Interviewer",
    "Mark",
    "Question",
    "Questions",
    "Verdict",
    "_asked",
    "_exchanges_for_grading",
    "_fused",
    "_grounded",
    "_marked",
    "_not_on_withdrawn_evidence",
    "_only_standing_answers",
    "_settled",
    "_standing_only",
    "_withdrawn",
    "evidence_for",
    "interview_stamp",
    "newer_research_unreadable",
    "position_for",
    "read_time_notices",
    "why_no_dossier",
]

__getattr__, __dir__ = exports(
    __name__,
    {
        "checks": (
            "ENOUGH_TO_JUDGE",
            "_fused",
            "_grounded",
            "_marked",
            "_not_on_withdrawn_evidence",
            "_only_standing_answers",
            "_settled",
            "_standing_only",
            "_withdrawn",
        ),
        "interviewer": (
            "MOST_QUESTIONS",
            "Answerer",
            "Asker",
            "Grader",
            "Interviewer",
            "position_for",
        ),
        "models": (
            "MARKS",
            "NOT_A_TRANSCRIPT",
            "Answer",
            "Answers",
            "Coverage",
            "Exchange",
            "Grade",
            "Grades",
            "Hiring",
            "Interview",
            "InterviewUnavailable",
            "Mark",
            "Question",
            "Questions",
            "Verdict",
            "interview_stamp",
        ),
        "notices": (
            "NOT_RESEARCHED",
            "RESEARCH_UNREADABLE",
            "newer_research_unreadable",
            "read_time_notices",
            "why_no_dossier",
        ),
        "prompts": (
            "ANSWER_PROMPT",
            "ANSWER_SYSTEM",
            "ASK_PROMPT",
            "ASK_SYSTEM",
            "EVIDENCE",
            "FENCED",
            "GRADE_PROMPT",
            "GRADE_SYSTEM",
            "_asked",
            "_exchanges_for_grading",
            "evidence_for",
        ),
    },
)
