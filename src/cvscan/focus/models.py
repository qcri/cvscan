"""The pure part of a focus judgement: the fields of work, the judgement itself, and what it rests on.

No model calls and no network: the store and the search filters import these, and they must load
without the classifier that produces a `Focus`.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator, model_validator

from ..models import Candidate


class FieldOfWork(StrEnum):
    """The kind of work a candidate's career has actually been.

    One value per candidate, chosen for what the work *is* rather than what it touches: almost
    every engineer here has used a cloud, and almost none of them is a cloud engineer. Deliberately
    short -- a vocabulary a reviewer can hold in their head is one they can filter with, and a long
    one only moves the judgement from the model to the person reading the list of options.
    """

    ai = "ai"
    software = "software"
    data = "data"
    infrastructure = "infrastructure"
    networking = "networking"
    it_support = "it_support"
    security = "security"
    hardware = "hardware"
    other_engineering = "other_engineering"
    other = "other"


#: How each reads on a page. The stored value is the enum; this is for people.
FIELD_LABELS: dict[FieldOfWork, str] = {
    FieldOfWork.ai: "AI and machine learning",
    FieldOfWork.software: "Software engineering",
    FieldOfWork.data: "Data engineering and analytics",
    FieldOfWork.infrastructure: "Infrastructure, cloud and DevOps",
    FieldOfWork.networking: "Networking and telecom",
    FieldOfWork.it_support: "IT support and administration",
    FieldOfWork.security: "Security",
    FieldOfWork.hardware: "Hardware and embedded",
    FieldOfWork.other_engineering: "Other engineering",
    FieldOfWork.other: "Something else",
}

#: What each value means, for the model being asked and for the README. Written as the question a
#: reviewer would actually be answering, because that is what makes the boundaries decidable.
FIELD_MEANINGS: dict[FieldOfWork, str] = {
    FieldOfWork.ai: (
        "machine learning, deep learning, NLP, computer vision, speech, LLMs, generative models, "
        "reinforcement learning or recommender systems -- building them, training them, or "
        "research whose subject is one of those"
    ),
    FieldOfWork.software: (
        "writing software: backend, frontend, mobile, embedded applications, APIs, platforms. The "
        "product is code that does something other than learn"
    ),
    FieldOfWork.data: (
        "pipelines, warehouses, ETL, business intelligence, analytics and reporting. Moving and "
        "shaping data for other people to use, rather than modelling it"
    ),
    FieldOfWork.infrastructure: (
        "cloud platforms, DevOps, SRE, Kubernetes, CI/CD, virtualization, data centres. Running the "
        "systems other people's software sits on"
    ),
    FieldOfWork.networking: (
        "networks and telecommunications: routing, switching, RF planning, 5G, fibre, VoIP, "
        "transmission, operator infrastructure"
    ),
    FieldOfWork.it_support: (
        "desktop support, service desk, system administration, ERP or Microsoft 365 administration, "
        "procurement, IT management inside a company that is not a technology company"
    ),
    FieldOfWork.security: (
        "information security, penetration testing, SOC, forensics, GRC and compliance, security architecture"
    ),
    FieldOfWork.hardware: ("electronics, chips, FPGA, PCB, robotics, mechatronics, control systems, instrumentation"),
    FieldOfWork.other_engineering: (
        "an engineering discipline outside computing: civil, mechanical, chemical, petroleum, "
        "industrial, biomedical, QHSE"
    ),
    FieldOfWork.other: "none of the above, or the record does not say enough to tell",
}


#: How much of the reason is kept. Enforced by shortening rather than by refusing: a sentence that
#: runs long is a sentence to trim, and rejecting the whole judgement over it throws away a correct
#: answer and leaves the candidate unjudged -- which is what a `max_length` here first did, to one
#: candidate in ten.
MOST_OF_A_REASON = 400


class Focus(BaseModel):
    """What one candidate's work is, and why that was decided."""

    field: FieldOfWork = Field(
        description="The single kind of work this career has mostly been. Judge the work itself, "
        "not the tools it touched and not what the candidate says they are seeking."
    )
    because: str = Field(
        description="One sentence, naming the evidence: the roles or the skills that decide it. A "
        "reviewer reads this to disagree with you, so point at what is on the CV rather than "
        "restating the label. Keep it under 300 characters."
    )
    #: True when the career is mostly one thing but carries real work in another -- an RF engineer
    #: who has published on deep learning. Named because it is exactly the candidate an exclusion
    #: filter would throw away by accident, and the reviewer should be able to find them.
    also_ai: bool = Field(
        default=False,
        description="True when the field is not `ai` but the CV nonetheless shows machine learning "
        "work somebody did: a role that built or trained models, a publication about them, or a "
        "thesis or substantial project of their own. False when AI is a tool they used, a module "
        "on a degree, a certificate, or an interest stated -- a taught AI degree with no modelling "
        "work behind it is not this.",
    )

    @field_validator("because")
    @classmethod
    def _short_enough(cls, said: str) -> str:
        """Trim rather than refuse. The reason is for a reviewer to read, and a long one is still
        worth having -- unlike the alternative, which is no judgement about the candidate at all.

        Empty is the one thing refused. A judgement whose evidence is a blank line is one a reviewer
        cannot disagree with, and being able to disagree with it is the whole reason it is stored.
        """
        said = " ".join(said.split())
        if not said:
            raise ValueError("a judgement has to say what decided it")
        return said if len(said) <= MOST_OF_A_REASON else said[: MOST_OF_A_REASON - 1].rstrip() + "…"

    @model_validator(mode="after")
    def _rescue_is_for_other_fields(self) -> Focus:
        """`also_ai` is the exception that keeps an AI-adjacent candidate out of an exclusion, so it
        means nothing on somebody whose field is already AI -- and left set there it would rescue
        them from an explicit exclusion of AI itself, which is the one thing it must not do."""
        if self.field is FieldOfWork.ai and self.also_ai:
            object.__setattr__(self, "also_ai", False)
        return self


#: What the model is shown. Deliberately not the whole record: the fields below are what decide
#: the answer, and a candidate's addresses, grades and referees are neither evidence here nor
#: anything to send to a model that does not need them.
ROLES_SHOWN = 12
SKILLS_SHOWN = 40


def described(candidate: Candidate) -> str:
    """The part of a record this judgement rests on, as the model sees it."""
    cv = candidate.cv
    roles = [
        " · ".join(filter(None, [one.title, one.employer, one.summary]))[:400] for one in cv.experience[:ROLES_SHOWN]
    ]
    degrees = [
        " · ".join(filter(None, [one.degree, one.field_of_study, one.institution]))[:200] for one in cv.education[:6]
    ]
    parts = [
        f"<headline>{cv.headline or ''}</headline>",
        "<roles>\n" + "\n".join(f"- {one}" for one in roles) + "\n</roles>",
        "<education>\n" + "\n".join(f"- {one}" for one in degrees) + "\n</education>",
        f"<skills>{', '.join(cv.skills[:SKILLS_SHOWN])}</skills>",
        f"<assessment>{(cv.analysis or '')[:1500]}</assessment>",
    ]
    return "\n".join(parts)


def fingerprint(candidate: Candidate) -> str:
    """A short hash of exactly what a judgement was made from.

    Stored with the judgement so a later pass can tell whether the record has moved on. Re-ingesting
    a CV after an extraction change can rewrite the roles and the assessment -- a telecom engineer
    correctly re-read as an AI researcher -- and a judgement made from the old reading would go on
    hiding them with nothing to show that it is out of date. Over `described`, because that is
    precisely the text the model saw: anything it was not shown cannot have changed its answer.
    """
    return hashlib.sha256(described(candidate).encode("utf-8")).hexdigest()[:16]
