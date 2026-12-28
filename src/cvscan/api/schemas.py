"""Request and response models: the shapes the REST API takes and gives.

Domain records (`Candidate`, `Dossier`, `Interview`, `Facets`) are served as they are; these are
the envelopes around them and the bodies routes accept.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from ..interview import Interview
from ..models import Candidate
from ..research import Dossier, Verdict
from ..search import Role
from ..services.research import DossierReading

# ------------------------------------------------------------------ response models


class SearchResponse(BaseModel):
    total: int = Field(description="Candidates matching the filters, ignoring paging.")
    limit: int
    offset: int
    items: list[Candidate]
    tags: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Tags per candidate id, for the candidates on this page. Beside the records "
        "rather than inside them: a tag is the reviewer's own annotation, not part of the "
        "extraction, and it outlives the record being re-extracted or rescored.",
    )
    rule: str | None = Field(
        default=None,
        description="With `saved_position` or `custom_position`: the rule that position applied, in words.",
    )
    hidden_for_you: int = Field(
        default=0,
        description="How many candidates are left out for you, whatever the filters, because of your part in "
        "hiring cases: you evaluate them blind, owe a declaration, or have a conflict of interest. A count of "
        "all of them, never of those that match, so it says nothing about any of them.",
    )


class TagRequest(BaseModel):
    tags: list[str] = Field(description="Tags to add. Case-insensitive; repeats are ignored.")
    unit_id: str | None = Field(
        None,
        max_length=64,
        description="With units on, the unit the tags belong to: one of yours that has a record of the "
        "candidate. Needed only when you hold more than one such unit.",
    )


class TagResponse(BaseModel):
    candidate_id: str
    tags: list[str] = Field(description="Every tag the candidate carries now that you may see.")


class IngestedFile(BaseModel):
    filename: str = Field(
        description="How this file is named in this batch: its path relative to the server's CV root "
        "for a server-side ingest, or its uploaded name -- numbered when one batch repeats a name -- "
        "for an upload. Unique within the response, so `duplicate_of` identifies one file."
    )
    status: str = Field(description="ingested, unchanged, duplicate, skipped, or failed.")
    duplicate_of: str | None = Field(
        default=None, description="Set when this file duplicated another file in the same request."
    )
    candidate_id: str | None = None
    name: str | None = None
    education_score: float | None = None
    experience_score: float | None = None
    error: str | None = None
    reason: str | None = Field(
        default=None, description="Why a skipped file was not a CV. Set only when status is 'skipped'."
    )


class IngestResponse(BaseModel):
    ingested: int
    unchanged: int = Field(description="Files whose CV was already in the store before this request.")
    duplicate: int = Field(
        default=0,
        description="Files that repeated another file in this same request. Not 'unchanged': nothing "
        "about them was on file before the request.",
    )
    #: Files read but not stored because they are not CVs -- cover letters, transcripts.
    skipped: int
    failed: int
    ignored: int = Field(default=0, description="Files under a scanned path that are not PDFs.")
    unreadable: int = Field(
        default=0,
        description="Folders under a scanned path that could not be read. Anything inside them was "
        "not scanned, so a non-zero count means the corpus is incomplete.",
    )
    total_in_store: int
    files: list[IngestedFile]


class RescoreResponse(BaseModel):
    rescored: int


class DeleteResponse(BaseModel):
    deleted: str


class TagCount(BaseModel):
    tag: str
    candidates: int


class DuplicateGroup(BaseModel):
    email: str
    names: list[str]


# ------------------------------------------------------------------------- ingest


class ProfileRequest(BaseModel):
    """A person described in words, for whom no CV exists."""

    description: str = Field(
        min_length=1,
        description="The person in the caller's own words: their name and whatever pins it down "
        "-- an employer, a university, a city, a link. The description is the profile's identity: "
        "the same words name the same profile.",
    )
    unit_id: str | None = Field(
        None,
        max_length=64,
        description="With units on, the unit the profile is for (as for an upload).",
    )
    refresh: bool = Field(
        default=False,
        description="Search again for a description already profiled, replacing what is stored. "
        "Without it, a description already profiled is returned as it stands and nothing is spent.",
    )

    @field_validator("description")
    @classmethod
    def _says_something(cls, value: str) -> str:
        """A blank description is a bad request, not a search that will find nobody.

        Checked here rather than in the handler so it is answered before the deployment's own
        readiness is: a caller who sent nothing should be told that, whatever else is missing.
        """
        if not value.strip():
            raise ValueError("a description has to name somebody and say something that pins them down")
        return value.strip()


# ------------------------------------------------------------------------ research


class ResearchVersion(BaseModel):
    """One stored dossier, as it reads in a list."""

    version: int
    readable: bool = Field(
        default=True,
        description="False when the row is stored but no longer parses as a dossier. It is still a "
        "version somebody asked for, so it is listed and can be deleted -- and nothing else about "
        "it can be reported.",
    )
    computed_at: str | None = None
    identity: Verdict | None = None
    confidence: float | None = None
    findings: int | None = Field(default=None, description="Sources kept as being about this candidate.")
    confirmed: int | None = Field(default=None, description="Of those, the ones tied by more than a name.")
    rejected: int | None = Field(default=None, description="Same-name pages considered and thrown away.")


class ResearchDeleted(BaseModel):
    candidate_id: str
    deleted: int = Field(description="The version number that is gone. The others are untouched.")


# --------------------------------------------------------------- supplied documents


class DocumentDeleted(BaseModel):
    candidate_id: str
    detached: str


class DocumentRow(BaseModel):
    """One document a candidate sent, as the API lists it."""

    digest: str
    filename: str
    source_path: str
    bytes: int = 0
    found_at: str = ""
    #: True when a plain file of the recorded size is still at the recorded path. Named for what it
    #: actually checks: a `stat`, so that listing a folder of scans stays cheap. It is not a promise
    #: that the bytes are still this document's -- that is settled by the hash when it is
    #: downloaded, and a file replaced in place at the same length is `present` and still a 410.
    present: bool = True


# --------------------------------------------------------------- the virtual interview


class InterviewVersion(BaseModel):
    """One stored interview in a line, for a picker."""

    version: int
    readable: bool = True
    computed_at: str = ""
    verdict: str = ""
    role: str = ""
    questions: int = 0


class InterviewDeleted(BaseModel):
    candidate_id: str
    deleted: int


# --------------------------------------------------------------- similar candidates


class SimilarReason(BaseModel):
    """One thing two candidates have in common, and how much of the score it is."""

    kind: str
    detail: str
    weight: float


class SimilarMatch(BaseModel):
    candidate: Candidate
    score: float = Field(description="0 to 1, over meaning, shared skills and the shape of the career.")
    meaning: float = Field(description="The vector part alone: how close the two profiles read.")
    weak: bool = Field(
        description="True when this is merely the closest thing in the store rather than somebody "
        "genuinely like the candidate. A ranked list always has a first row."
    )
    why: str = Field(description="The reasons as one line.")
    shared_skills: list[str]
    reasons: list[SimilarReason]


class SimilarResponse(BaseModel):
    candidate_id: str
    limit: int
    matches: list[SimilarMatch]
    pending: int = Field(
        default=0,
        description="Candidates with no vector yet, so the meaning part of their score is missing. "
        "Non-zero until the corpus has been embedded, which `POST /embeddings` is how you do.",
    )


# ---------------------------------------------------------------------- embeddings


class EmbeddingStatus(BaseModel):
    candidates: int
    embedded: int = Field(description="Candidates whose stored vector is this model's and still current.")
    stale: int = Field(description="Vectors held whose record has changed under them, or another model's.")
    missing: int = Field(description="Candidates with no vector at all.")
    model: str
    endpoint: str
    dimensions: int | None = Field(default=None, description="Width of the vectors held for this model.")


class EmbeddingRun(BaseModel):
    computed: int = Field(description="Vectors computed by this call. Zero means the corpus was current.")
    candidates: int
    model: str


class EmbeddingsForgotten(BaseModel):
    forgotten: int


# ---------------------------------------------------------------------------- chat


class ChatStart(BaseModel):
    candidate_ids: list[str] = Field(
        min_length=1,
        description="Who the conversation is about. The agent reads these records and no others.",
    )
    title: str | None = Field(
        default=None,
        description="What to call it. Left out, the conversation is named after its first question.",
    )


#: A string that has to say something: surrounding space is trimmed, and what is left cannot be
#: empty. `min_length` alone would accept "   ", which reaches the store as a blank and is refused
#: there -- a 200 for a rename that did not happen.
Said = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ChatRename(BaseModel):
    title: Said = Field(
        description="What to call the conversation. A conversation nobody has named takes the name "
        "of its first answered question, so there is no way to ask for the generic name back: it "
        "would be indistinguishable from never having been named, and the next question would "
        "rename it again.",
    )


class Question(BaseModel):
    question: Said = Field(description="What to ask about the conversation's candidates.")


class ChatMessageResponse(BaseModel):
    role: str = Field(description="user or assistant.")
    text: str
    created_at: str
    steps: list[str] = Field(
        default_factory=list, description="What the agent did on the way to this answer, as it was recorded."
    )
    mentions: list[str] = Field(
        default_factory=list,
        description="Ids of the conversation's candidates an answer names, for a client that links them. "
        "Filled when one conversation is read, empty in a listing.",
    )


class ChatSessionResponse(BaseModel):
    id: str
    title: str
    candidate_ids: list[str]
    created_at: str
    updated_at: str
    messages: list[ChatMessageResponse] = Field(
        default_factory=list, description="The transcript. Empty in a listing, which is a list of conversations."
    )


class AnswerStep(BaseModel):
    tool: str
    detail: str


class AnswerResponse(BaseModel):
    text: str
    ok: bool = Field(description="Whether a turn actually produced an answer.")
    finish_reason: str | None = Field(default=None, description="completed, max-tokens, error, or null.")
    steps: list[AnswerStep] = Field(default_factory=list)
    mentions: list[str] = Field(
        default_factory=list,
        description="Ids of the conversation's candidates this answer names, for a client that links them.",
    )


# ------------------------------------------------------------------------- scholar


class ScholarResponse(BaseModel):
    looked_up: int = Field(description="Candidates whose publication record was found and applied.")
    no_orcid: int = Field(description="CVs with no ORCID written on them. The common case, not a failure.")
    not_found: int = Field(description="An ORCID no register knows, or one belonging to somebody else.")
    discarded: int = Field(
        default=0,
        description="Found, but not kept: a record was removed (an erasure, a delete) while the pass ran. "
        "Not a fact about these candidates: run the pass again.",
    )
    stopped: str | None = Field(
        default=None,
        description="Set when the pass ended early because the register stopped answering. The "
        "candidates after that point were not asked about and are in none of the counts, so the "
        "run is incomplete rather than finished: ask again when it is back.",
    )


# -------------------------------------------------------------------- capabilities


class Capability(BaseModel):
    ready: bool
    detail: str = Field(default="", description="What it is configured with, or what would make it work.")


class ChatGroup(BaseModel):
    """A group of candidates a conversation can be about, as the store holds them now."""

    name: str = Field(description="Everyone, a position's label, Featured or No open position.")
    ids: list[str]


class CandidateLines(BaseModel):
    """Lines about a candidate the library words, for a client to show as they are."""

    research_summary: str = Field(
        description="Why a scientist sits at their rung and how their record reads against its bars; "
        "empty for anyone off the research ladder."
    )


class Capabilities(BaseModel):
    """Which of the optional parts this deployment has, so a client knows before it asks."""

    extraction: Capability
    reviews: Capability
    server_side_ingest: Capability
    chat: Capability
    research: Capability
    web_search: Capability
    embeddings: Capability
    scholar: Capability
    interview: Capability = Field(description="Whether a virtual interview can run here.")
    featured: Capability = Field(
        description="Whether the Featured label is on (the profiles file's `featured` rule). When it is not, no "
        "candidate is featured and a client shows no badge, filter or 'featured first'."
    )
    demo: bool = Field(
        default=False,
        description="Whether this is the public read-only demo (CVSCAN_DEMO). Every request but a read is "
        "refused with 403, and each feature that would change the store or call a model reports not ready.",
    )


# ------------------------------------------------------------------------- readings


class ResearchView(Dossier):
    """A stored dossier, with the lines a reader is shown worked out once, server-side."""

    reading: DossierReading


class InterviewView(Interview):
    """A stored interview, with why each folded exchange was set aside."""

    set_aside: dict[str, str] = Field(
        default_factory=dict,
        description="Exchange number to the reason its generated text is folded away rather than shown "
        "as an answer. Only exchanges with `withdrawn_text` appear.",
    )


class InterviewBasisView(BaseModel):
    """What an interview run now would be answered from, said before anybody presses the button."""

    research_version: int | None = Field(description="The dossier it would read, or null for none.")
    told: str = Field(description="Why there is no dossier to use; empty when there is one.")
    warning: str = Field(description="What running now means accepting (run with anyway=true); else empty.")
    position: Role | None = Field(description="The rung cvscan would interview them for when none is chosen.")
