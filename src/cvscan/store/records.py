"""Small values the store hands back that are not models of their own elsewhere."""

from __future__ import annotations

import sqlite3
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

#: What a conversation is called before anybody has asked it anything. Named here, beside the chat
#: session the store keeps, so a surface can tell a conversation nobody has titled from one somebody
#: has -- which is what lets the API name it after its first question.
UNTITLED = "New conversation"


class Attachment(StrEnum):
    """What became of one attempt to attach a supplied document to a candidate."""

    #: A row was written: this candidate had not been given this document before.
    attached = "attached"
    #: This candidate already had this document. The original `found_at` stands.
    already = "already"
    #: There is no such candidate. The document was not attached to anything, which is a different
    #: answer from "already attached" and has to be counted as one.
    no_candidate = "no candidate"


@dataclass(frozen=True, slots=True)
class InterviewSummary:
    """One stored interview in the few values a picker needs, read without parsing the document."""

    version: int
    computed_at: str = ""
    verdict: str = ""
    role: str = ""
    questions: int = 0

    @property
    def described(self) -> str:
        when = self.computed_at[:10]
        return f"v{self.version} · {when} · {self.verdict} · {self.questions} question(s)"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One turn of a conversation: who spoke, what they said, and what it took to say it."""

    role: str
    text: str
    created_at: str
    #: For an answer, the tools the agent used, in order. Empty for a question.
    steps: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ChatSession:
    """A reviewer's conversation about a set of candidates."""

    id: str
    title: str
    candidate_ids: list[str]
    created_at: str
    updated_at: str
    #: The harness's own thread, once one question has been asked. Following it is what keeps the
    #: agent's context across turns; without it every question would start from nothing.
    harness_session_id: str | None = None
    messages: list[ChatMessage] = field(default_factory=list)
    #: The account that started it, which alone may use it once the install has accounts. None for
    #: one started without an account: before accounts, or from the command line.
    owner_id: str | None = None


@dataclass(frozen=True, slots=True)
class Facets:
    """Distinct values and ranges present in the store, for populating filter widgets."""

    institutions: list[tuple[str, int]] = field(default_factory=list)
    countries: list[tuple[str, int]] = field(default_factory=list)
    skills: list[tuple[str, int]] = field(default_factory=list)
    languages: list[tuple[str, int]] = field(default_factory=list)
    certifications: list[tuple[str, int]] = field(default_factory=list)
    #: The reviewer's own tags and how many candidates carry each.
    tags: list[tuple[str, int]] = field(default_factory=list)
    degree_levels: list[tuple[str, int]] = field(default_factory=list)
    employers: list[tuple[str, int]] = field(default_factory=list)
    #: Fields of work and how many candidates each holds. Empty until `cvscan focus` has run, which
    #: is what lets the control say "nobody has been judged yet" instead of offering ten options
    #: that would all filter nothing.
    fields_of_work: list[tuple[str, int]] = field(default_factory=list)
    years_experience: tuple[float, float] = (0.0, 0.0)
    #: None when no candidate has a ranked institution, rather than a fabricated range.
    world_ranks: tuple[int, int] | None = None
    total: int = 0


#: A vector for one candidate, as the store keeps it.
@dataclass(frozen=True, slots=True)
class Vector:
    candidate_id: str
    model: str
    text_hash: str
    values: list[float]
    computed_at: str

    @property
    def dimensions(self) -> int:
        return len(self.values)


def pack(vector: Sequence[float]) -> bytes:
    """A vector as bytes for SQLite: float32, which is precision enough for a cosine."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def note_activity(conn: sqlite3.Connection, candidate_id: str, at: str) -> None:
    """Activity on the candidate's record outside units, which the `records` retention period
    counts from (docs/retention.md). In the caller's transaction."""
    conn.execute(
        "INSERT INTO record_activity (candidate_id, at) VALUES (?, ?) "
        "ON CONFLICT (candidate_id) DO UPDATE SET at = excluded.at",
        (candidate_id, at),
    )
