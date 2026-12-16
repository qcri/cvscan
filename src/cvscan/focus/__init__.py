"""What kind of engineer a candidate is, so a shortlist can leave out the kinds it is not hiring.

A hiring round for AI engineers and scientists draws network engineers, systems administrators,
QHSE managers and telecom planners, and a reviewer reading three hundred CVs spends most of that
time deciding, one at a time, that this one is not relevant. The decision is worth making once.

Why a judgement and not a word list. In this corpus fifty-six candidates have "network", "telecom",
"infrastructure" or "cloud" somewhere in their job titles, and twenty-six of those also do machine
learning: an "RF Engineer & Data Analyst seeking a position in AI", an "AI researcher and lecturer
specializing in deep learning for medical image diagnosis". A rule written against those words
throws away half the group, and it is the half worth reading. What someone's work *is* cannot be
decided by what words appear in it.

Read from the record rather than the document. The CV was already extracted and already summarized;
the headline, the job titles, the skills and the assessment paragraph are a sentence of reasoning
away from an answer, and none of them needs the PDF opened again. So this is cheap enough to run
over a whole corpus and cheap enough to run again on one new arrival.

A judgement a reviewer cannot check is a judgement they have to take on faith, so every one carries
the sentence that justifies it, and the reviewer can disagree by naming the field themselves.

The package keeps the types apart from the model call:

- `models` -- the fields of work, the `Focus` judgement, and the record text it rests on (pure).
- `classifier` -- the prompt and `classify`, which asks a model.

Everything other modules import from `cvscan.focus` is re-exported here, lazily, so importing
`cvscan.focus.models` does not import the classifier.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._lazy import exports

if TYPE_CHECKING:
    from .classifier import SYSTEM, Judge, _default_judge, classify
    from .models import (
        FIELD_LABELS,
        FIELD_MEANINGS,
        MOST_OF_A_REASON,
        ROLES_SHOWN,
        SKILLS_SHOWN,
        FieldOfWork,
        Focus,
        described,
        fingerprint,
    )

__all__ = [
    "FIELD_LABELS",
    "FIELD_MEANINGS",
    "MOST_OF_A_REASON",
    "ROLES_SHOWN",
    "SKILLS_SHOWN",
    "SYSTEM",
    "FieldOfWork",
    "Focus",
    "Judge",
    "_default_judge",
    "classify",
    "described",
    "fingerprint",
]

__getattr__, __dir__ = exports(
    __name__,
    {
        "classifier": ("SYSTEM", "Judge", "_default_judge", "classify"),
        "models": (
            "FIELD_LABELS",
            "FIELD_MEANINGS",
            "MOST_OF_A_REASON",
            "ROLES_SHOWN",
            "SKILLS_SHOWN",
            "FieldOfWork",
            "Focus",
            "described",
            "fingerprint",
        ),
    },
)
