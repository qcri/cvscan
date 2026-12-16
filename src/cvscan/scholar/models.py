"""The pure types of a publication record: the profile, the works, the career shape and the claims.

No network and no model calls. The store and the scoring core import these, so they must load without
anything that talks to OpenAlex.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class ScholarRecord:
    """What an author's public profile says about their published work."""

    orcid: str
    name: str
    h_index: int
    works: int
    citations: int
    affiliation: str | None
    source: str = "OpenAlex"
    #: The register's own id for this author, when the lookup went through it. Not stored with the
    #: record -- it is here so a caller can tell whether an ORCID and a candidate's own claimed
    #: papers point at the same person, which is the one case where the two disagree.
    author_id: str = ""
    #: (year, works, citations) newest first, and what the register says they work on. Both come
    #: off this same profile, and carrying them here is what stops the career shape asking for the
    #: identical profile a second time -- a wasted request per candidate against a metered register.
    by_year: tuple[tuple[int, int, int], ...] = ()
    topics: tuple[str, ...] = ()

    @property
    def is_orcid(self) -> bool:
        """Whether `orcid` is one. It holds an OpenAlex author id for a candidate identified by
        their own claims instead, and calling that an ORCID to a reviewer or a judge is a lie about
        where the identification came from."""
        return not self.orcid.upper().startswith("A")

    @property
    def identifier(self) -> str:
        """The identifier and what kind it is, for anything that shows it to a person."""
        return f"ORCID: {self.orcid}" if self.is_orcid else f"OpenAlex author: {self.orcid}"


#: Injected in tests, and the seam that keeps every other module free of HTTP.
Fetcher = Callable[[str], dict]


class ScholarUnavailable(Exception):
    """OpenAlex could not be reached, which is not the same as it not knowing somebody."""


#: How a spent allowance says so. Named because two other places recognise it in a message they
#: were handed: the surface that explains why a dossier has no published work, and a batch deciding
#: whether there is any point continuing.
ALLOWANCE_SPENT = "OpenAlex's daily allowance is spent"

#: And how an unreachable one says so. Every `ScholarUnavailable` message this module raises opens
#: with it, so a caller holding the sentence can tell "the register was not reachable" from "the
#: register was asked and holds nothing" -- which are the same silence on a dossier and opposite
#: facts about a candidate.
UNREACHABLE = "could not reach OpenAlex"


class BudgetSpent(ScholarUnavailable):
    """The register's allowance is gone until it resets: waiting will not help, only stopping will.

    A kind of `ScholarUnavailable` rather than a sibling of it, so that every caller that already
    handles an unreachable register keeps working -- an ingest carries on, a section is left out.
    The two callers that can do better than that catch this one first: a batch of claims stops
    asking, and a reviewer is told when it comes back rather than only that it went away.
    """

    def __init__(self, seconds: float, detail: str = "") -> None:
        self.seconds = max(0.0, seconds)
        self.detail = detail
        hours = self.seconds / 3600
        when = f"in about {hours:.0f}h" if hours >= 1 else f"in about {self.seconds / 60:.0f} minutes"
        super().__init__(f"{ALLOWANCE_SPENT}; it resets {when}. {detail}".strip())


#: What a work with no title in the register is called. Named rather than dropped: whether anything
#: of theirs is cited, and which retractions are the most recent, are both decided over this list,
#: and a row removed for having nothing to display would change both answers.
UNTITLED_WORK = "(untitled in the register)"


@dataclass(frozen=True, slots=True)
class Publication:
    """One published work, as the register has it.

    Everything here is a fact from OpenAlex rather than a judgement about it. What the work is
    *worth* is a separate question, asked of a model in `research`, and it needs all of this: a
    citation count means nothing without the year, the venue, and whether the candidate led the
    work or was fifteenth of two hundred names on it.
    """

    title: str
    year: int | None = None
    citations: int = 0
    venue: str = ""
    doi: str = ""
    #: article, preprint, book-chapter, dissertation. A preprint is not a peer-reviewed paper and a
    #: judge that cannot tell them apart will read a server upload as a publication.
    kind: str = ""
    #: Where the register says a free copy of the paper is. "Free to read" is all this
    #: establishes -- the register lists a location, not a licence -- and it is the whole basis on
    #: which cvscan will fetch anything: nothing here gets past a paywall.
    pdf_url: str = ""
    authors: int = 0
    #: first, middle, last -- where this candidate stands in the author list, which is what tells a
    #: reviewer whether the work is theirs or one they contributed to.
    position: str = ""
    abstract: str = ""
    topics: tuple[str, ...] = ()
    #: The register's own publication date, kept because ordering a career by year alone puts a
    #: whole year's output in whatever order the register happened to return it.
    date: str = ""
    retracted: bool = False

    @property
    def age(self) -> int | None:
        """Years since publication. A paper's citations only mean something against its age."""
        if self.year is None:
            return None
        return max(datetime.now(UTC).year - self.year, 0)


#: How a shortlist of somebody's work was chosen. Which one it was changes what the list means, so
#: it travels with the list rather than being inferred from it.
BY_CITATIONS = "citations"
BY_RECENCY = "recency"
#: Nothing was cited *and* the register would not answer for the newest. The works in hand came
#: back sorted by a citation count that is entirely zero, which is no order at all -- so they are
#: some of this candidate's work and cannot be called their latest.
UNORDERED = "unordered"


@dataclass(frozen=True, slots=True)
class Published:
    """A candidate's publication record: the profile, their best work, and how "best" was decided."""

    record: ScholarRecord
    top: tuple[Publication, ...] = ()
    ranked_by: str = BY_CITATIONS
    trajectory: Trajectory = field(default_factory=lambda: Trajectory())
    #: Everything the register listed for them, which is where `top` and the retractions came from.
    #: Carried so that checking what the CV claims can be done against it rather than by asking the
    #: register once per claimed title.
    output: Output = field(default_factory=lambda: Output())

    @property
    def cited(self) -> bool:
        return any(one.citations for one in self.top)


@dataclass(frozen=True, slots=True)
class Output:
    """Everything one author has published, as far as the register was willing to list it."""

    works: tuple[Publication, ...] = ()
    #: Whose works these are, in whichever identifier asked for them. Carried so that a list read
    #: once can be handed on and the receiver can tell it is the right person's.
    author: str = ""
    #: What the register says the total is, which may exceed what was read.
    total: int = 0
    #: Whether `works` is all of it. A count taken from a truncated list -- how many retractions,
    #: whether nothing is cited -- would be a statement about the first 400 works pretending to be
    #: one about the career, so the callers that count check this first.
    complete: bool = True

    def __bool__(self) -> bool:
        return bool(self.works)


#: Years of output worth carrying. Long enough to see a career's shape, short enough that a
#: forty-year publication list does not become the largest thing in a dossier.
TRAJECTORY_YEARS = 12


@dataclass(frozen=True, slots=True)
class Trajectory:
    """The shape of a publication record over time, and what it is actually about.

    A hiring reviewer reads a citation count and cannot tell a career that is accelerating from one
    that stopped four years ago -- and those are different candidates. Nor can a CV be trusted to
    say which: a gap is the one thing a CV is written to smooth over, and the register keeps the
    dates. What the work is *about* is here for the same reason: a candidate presenting as one kind
    of researcher whose published work is all in another field is a thing to notice before the
    interview rather than during it.
    """

    #: (year, works, citations) newest first, most recent `TRAJECTORY_YEARS`.
    by_year: tuple[tuple[int, int, int], ...] = ()
    #: What the register says this author works on, most prominent first.
    topics: tuple[str, ...] = ()
    #: Works the register marks as retracted. Rare, and material in a way nothing else here is --
    #: which is why None means "not checked" rather than defaulting to zero. A question that could
    #: not be asked must not be reported as an answer of no.
    retracted: int | None = None
    #: Which ones, as far as a few. A bare count invites a reviewer to assume misconduct, and on a
    #: real corpus the commonest cause is a publisher retracting a compromised special issue whole
    #: -- three papers from one 2022 volume is a different fact about a person from three across a
    #: decade, and only the titles and years can tell them apart.
    retracted_works: tuple[Publication, ...] = ()

    @property
    def last_year(self) -> int | None:
        """The most recent year with any published work."""
        return next((year for year, works, _ in self.by_year if works), None)

    @property
    def quiet_years(self) -> int | None:
        """Years since they last published anything. None when they never have."""
        if (last := self.last_year) is None:
            return None
        return max(datetime.now(UTC).year - last, 0)

    @property
    def recent_works(self) -> int:
        """Works in the last three years, which is what "still doing this" looks like in a register."""
        this_year = datetime.now(UTC).year
        return sum(works for year, works, _ in self.by_year if year >= this_year - 2)


class Claimed(StrEnum):
    """What became of one publication a CV claimed.

    Three outcomes, none of which accuses anybody. cvscan can *confirm* that a paper is a
    candidate's; it cannot refute it, and it must not appear to. The live corpus settled that: a
    candidate whose CV header reads "Ahmed Ammar" publishes as "Ahmed Kubba", so seven of his own
    papers came back with his name absent from the byline. Told that seven claims were "credited to
    somebody else", a reviewer reads fabrication. What was actually being reported was a difference
    between how a person writes their name and how a journal prints it.
    """

    #: The register has the paper and the candidate is in its author list by name.
    verified = "verified"
    #: The register has the paper, the CV's name is not in the byline as written -- and one author
    #: recurs across several of this candidate's own claims and shares part of their name. Almost
    #: always the same person published under another form of it.
    probably = "probably"
    #: The register has the paper and nothing ties it to this candidate. A statement about what
    #: could be established, not about the candidate: bylines abbreviate, transliterate and reorder.
    unconfirmed = "unconfirmed"
    #: No paper of that name at all. Not proof of anything either: registers are incomplete, and
    #: workshop papers, theses, patents and regional journals are indexed thinly or not at all.
    not_found = "not-found"
    #: The register did not answer. Says nothing about the claim, and is kept as its own outcome so
    #: that a rate limit part-way through a list cannot come out looking like a finding.
    unchecked = "unchecked"


@dataclass(frozen=True, slots=True)
class Claim:
    """One publication a CV claimed, and what the register says about it."""

    title: str
    outcome: Claimed
    work: Publication | None = None
    #: The register's id for the author it matched, when it matched one. This is what a verified
    #: claim earns: an identifier for this person that no one had to write on a CV.
    author_id: str = ""
    #: Who the register says wrote it, when the CV's name was not among them as written.
    authors: tuple[str, ...] = ()
    #: Those authors' register ids, in the same order, so a name recurring across a candidate's own
    #: claims can be resolved to one person rather than to a string.
    author_ids: tuple[str, ...] = ()
    #: The byline `settle` recognised as this candidate's, when it is not the name on their CV.
    #: Carried because the identification is worthless without it: the next thing that happens to
    #: an earned author is a profile lookup, and that lookup checks the profile's name against the
    #: candidate's -- which is precisely the check this candidate fails, and the reason `settle`
    #: exists. Their CV says Ahmed Ammar; the register says Ahmed Kubba; both are them.
    known_as: str = ""
