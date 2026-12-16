"""The data a dossier is made of: verdicts, findings, the publication record, the frontier fit.

Pure types and the few constants their own properties read. Nothing here calls a model, the network
or the store, so the storage layer and any other reader can depend on these alone. The pydantic
models a judge fills (`Judgement`, `PublicationJudgement`, `FrontierFit`, `ClaimedPublications`)
are part of the prompt: their field names, descriptions and order travel with every request.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Verdict(StrEnum):
    """How firmly a source is tied to the candidate.

    A ladder rather than a score alone, because the four rungs mean different things to a reviewer:
    `stated` needs no judgement at all, and `unrelated` is a finding worth keeping so the next run
    does not present it again as new.
    """

    #: The CV itself gives this identifier. Nothing to infer.
    stated = "stated"
    #: Independent details agree -- employer, institution, city, field, co-authors.
    corroborated = "corroborated"
    #: The name matches and little else does. A reviewer should look before believing it.
    unconfirmed = "unconfirmed"
    #: Something argues against it: wrong field, wrong country, incompatible dates.
    unrelated = "unrelated"


#: How much a verdict is worth when the dossier's own confidence is worked out. A stated identifier
#: is near-certainty; a bare name match is close to nothing, however many of them there are.
VERDICT_WEIGHT: dict[Verdict, float] = {
    Verdict.stated: 1.0,
    Verdict.corroborated: 0.7,
    Verdict.unconfirmed: 0.15,
    Verdict.unrelated: 0.0,
}

SourceKind = Literal["github", "linkedin", "x", "scholar", "orcid", "site", "news", "paper", "other"]


class Finding(BaseModel):
    """One public page or profile, what it says, and whether it is this candidate."""

    kind: SourceKind = Field(description="What sort of source this is.")
    url: str = Field(description="The page itself, so a reviewer can check every word of this.")
    title: str = Field(description="The page's own title, or the profile's display name.")
    says: str = Field(
        description="What this source adds about the candidate, in one or two sentences. Only what "
        "the page actually says -- no inference, no filling in from the CV."
    )
    verdict: Verdict = Field(
        description="stated: the CV gives this exact profile or handle. corroborated: at least one "
        "detail beyond the name agrees -- employer, university, city, research field, co-author, or "
        "a link back to something the CV states. unconfirmed: the name matches and nothing else "
        "does. unrelated: something contradicts it -- a different field, country or era."
    )
    signals: list[str] = Field(
        default_factory=list,
        description="The specific agreements, each naming the thing that agreed: 'employer Northwind on "
        "both', 'MSc Waterloo 2015 on both', 'links to the github the CV states'.",
    )
    against: list[str] = Field(
        default_factory=list,
        description="What argues this is somebody else: a different discipline, a location the CV "
        "never mentions, dates that cannot both be true.",
    )


class Repository(BaseModel):
    """One public repository, as GitHub reports it."""

    name: str
    url: str
    description: str | None = None
    language: str | None = None
    stars: int = 0
    pushed_at: str | None = None


class GitHubProfile(BaseModel):
    """A public GitHub account, read from the API rather than from a search result."""

    login: str
    url: str
    name: str | None = None
    company: str | None = None
    location: str | None = None
    bio: str | None = None
    public_repos: int = 0
    followers: int = 0
    created_at: str | None = None
    #: True when the CV linked an organisation rather than a person. Real CVs do this: the link is
    #: to a project they worked on, and the account is not evidence of who they are.
    organisation: bool = False
    #: Languages across the repositories read, most-used first.
    languages: list[str] = Field(default_factory=list)
    #: The most-starred repositories, for a reviewer who wants to look at the work itself.
    notable: list[Repository] = Field(default_factory=list)
    #: When anything was last pushed to any repository they own -- not only the starred ones. A CV
    #: that claims active open-source work beside an account nobody has touched in four years is a
    #: thing to ask about, and stars alone cannot show it: the popular repository is often the old
    #: one, so the freshest push across everything is what says whether the account is alive.
    last_active: str | None = None


class Standing(StrEnum):
    """How far a body of published work has actually moved its field.

    Four honest answers and one refusal. Most competent research is `solid` -- that is what normal
    science looks like, and a scale where everything is `significant` tells a reviewer nothing.
    `too_early` exists because the alternative is condemning a first-year researcher for the
    citations their 2026 preprints have not had time to collect.
    """

    #: The field visibly reorganised around it: others build on it, it is named, it changed practice.
    groundbreaking = "groundbreaking"
    #: A real contribution others have taken up and built on.
    significant = "significant"
    #: Competent work that adds to its field without changing it. The usual answer.
    solid = "solid"
    #: Little sign anyone has used it. Said about the record, never about the person.
    slight = "slight"
    #: Too recent, or too thin a record, to say. Not a polite way of saying `slight`.
    too_early = "too-early"


class Attribution(StrEnum):
    """Whether the record found under a CV's ORCID looks like that candidate's work.

    Three values rather than two on purpose. A researcher who changed field, or whose CV emphasises
    the engineering they do now over the physics they published then, is not a namesake -- and being
    forced to choose between "theirs" and "somebody else's" would turn every career change into an
    accusation. `unclear` is where a reviewer's own judgement is wanted.
    """

    #: The work fits the person the CV describes.
    theirs = "theirs"
    #: It could be them. The fit is odd -- a different field, a gap, an unfamiliar affiliation --
    #: but people's careers are odd, and nothing here settles it.
    unclear = "unclear"
    #: The field, era or affiliation does not fit the person on the CV at all. Two people, one name.
    somebody_else = "somebody-else"


class WorkNote(BaseModel):
    """The model's reading of one publication."""

    number: int = Field(description="Which publication this is about, as numbered in the list given to you.")
    did: str = Field(
        description="What this work actually did, in one or two sentences a non-specialist reviewer "
        "can follow: the problem, the approach, and what came out. Where no abstract was given, say "
        "what can be told from the title and venue and no more -- do not invent a method."
    )


class Track(StrEnum):
    """The two ways into a frontier AI lab, which the same evidence does not read the same for.

    A scientist is hired for what they have found: novel results others take up. An engineer is
    hired for what they have built: systems that work at a scale where the difficulty is real.
    People who clear both bars exist and are rare; people who clear neither are the majority of any
    corpus, and saying so is not an insult to a good career spent elsewhere.
    """

    scientist = "scientist"
    engineer = "engineer"
    both = "both"
    neither = "neither"


#: How each track reads beside a number. "4 out of 10 · neither" is a sentence nobody would say;
#: what a reviewer is being told is which of the two jobs the evidence fits.
TRACK_LABELS: dict[str, str] = {
    "scientist": "as a scientist",
    "engineer": "as an engineer",
    "both": "on either track",
    "neither": "on neither track",
}


#: What a score means, in a frontier lab's own terms. Written down because a number without a
#: rubric is a mood: every candidate lands on seven, the scale stops separating anybody, and the
#: one person in the corpus who would genuinely be sought out is scored beside the twenty who
#: would not. A reviewer sees these bands next to the number.
BANDS: dict[int, str] = {
    10: "Would be sought out. Work the lab's own staff read, cite and build on.",
    9: "Clear senior hire. A track record of results the field has taken up.",
    8: "Strong hire. Real contributions in a relevant area, and evidence they led them.",
    7: "Would reach an onsite. Solid relevant work with depth, not yet field-moving.",
    6: "Would reach a screen. Relevant or adjacent work, evidence thinner than the claim.",
    5: "Capable in their own field; the AI evidence is light, dated, or applied only.",
    4: "Some AI exposure, mostly using other people's methods rather than building them.",
    3: "AI appears on the CV as a keyword rather than as work anyone can point to.",
    2: "No AI work in evidence. Their strength is somewhere else, and may be real.",
    1: "Nothing here bears on it at all.",
}


class Evidence(BaseModel):
    """One thing the candidate did, and where cvscan saw it.

    The point of the whole section. A score with reasons under it can be argued with; a score
    without them is an opinion wearing a number, and a reviewer cannot tell the two apart until
    they have wasted an interview. Every strength carries the paper, role or repository it came
    from, so the reviewer can go and look.
    """

    shows: str = Field(
        description="What this demonstrates about them, in one sentence. Concrete and specific to "
        "them: 'trained and released a 7B parameter Arabic model' rather than 'experience with LLMs'."
    )
    source: str = Field(
        description="Where you saw it, named exactly as it was given to you: a paper's title with "
        "its year, a role with its employer and dates, or the GitHub account. Never a source you "
        "were not shown, and never a general impression dressed as one."
    )
    supports: Track = Field(
        default=Track.both,
        description="Which score this is evidence for: `scientist`, `engineer`, or `both`. A paper "
        "others built on supports the scientist score; a system they built and ran supports the "
        "engineer score; a released model that did both supports `both`. Never `neither` -- a "
        "thing that is evidence for no score is not evidence and does not belong here. It matters "
        "because the two numbers are shown separately, and a reviewer reading a scientist score "
        "wants the scientific evidence under it, not an engineering achievement that impresses.",
    )


class FrontierFit(BaseModel):
    """How this candidate reads against the hiring bar of a frontier AI lab.

    A separate question from `Standing`, which asks what their published work did for their own
    discipline. This asks something narrower and more useful to one kind of reviewer: on the
    evidence in front of us, what would a lab building frontier models make of them.
    """

    fits: Track = Field(
        description="Which case is the stronger one on this evidence. `neither` is the ordinary "
        "answer for a competent person whose work is not in this area, and is not a criticism of "
        "them. No default: answer it."
    )
    as_scientist: int | None = Field(
        default=None,
        description="1 to 10 against a research-scientist bar: novel results, work others took up, "
        "evidence they led it. Null only when there is not enough evidence to score -- which is a "
        "statement about what cvscan could see, not about the candidate.",
        ge=1,
        le=10,
    )
    as_engineer: int | None = Field(
        default=None,
        description="1 to 10 against a research-engineer bar: systems built and shipped, scale at "
        "which the difficulty is real, infrastructure and tooling others depend on. Null only when "
        "there is not enough evidence to score.",
        ge=1,
        le=10,
    )
    verdict: str = Field(
        description="The judgement itself, in a few sentences a reviewer acts on. Say what this "
        "person is good at and how far it goes, name the strongest single piece of evidence, and "
        "commit to the conclusion the scores state. Do not hedge to be safe: a paragraph that could "
        "be about anybody has told the reviewer nothing and cost them the time to read it."
    )
    strengths: list[Evidence] = Field(
        default_factory=list,
        description="The evidence the scores rest on, strongest first, at most five. Each one tied "
        "to a paper, a role or a repository you were actually shown. If there is nothing to put "
        "here, the scores must be low and `unjudgeable` or the verdict must say why.",
    )
    gaps: list[str] = Field(
        default_factory=list,
        description="What a frontier lab would look for and this evidence does not show. Absence "
        "of evidence, said as such -- 'no published work on training or scaling models' rather "
        "than 'cannot train models'. At most four, and none of them padding.",
    )
    unjudgeable: str = Field(
        default="",
        description="Set only when you are not scoring: one sentence on what was missing. An "
        "unreadable CV, a register that would not answer, a document that is not a CV at all. "
        "Never a polite way of saying the candidate is weak -- that is a low score with reasons.",
    )

    @property
    def score(self) -> int | None:
        """The number for the track they fit, which is the one a reviewer wants."""
        if self.fits in {Track.scientist, Track.engineer}:
            # Only the declared track. Falling back to the other one used to headline "5/10 ·
            # scientist" off an engineer score -- a false statement about the candidate assembled
            # out of a malformed answer. `_committed` reconciles the two before anybody sees this.
            return self.as_scientist if self.fits is Track.scientist else self.as_engineer
        both = [one for one in (self.as_scientist, self.as_engineer) if one is not None]
        if not both:
            return None
        # `both` says they clear two bars, so the number shown beside "on either track" is the one
        # that is true of both. `neither` takes the higher, which is the most that can be said.
        return min(both) if self.fits is Track.both else max(both)

    def evidence_for(self, track: Track) -> list[Evidence]:
        """The strengths behind one of the two scores, so a number is shown beside its own reasons."""
        return [one for one in self.strengths if one.supports in {track, Track.both}]

    @property
    def band(self) -> str:
        """What that number means, in the rubric's own words."""
        return BANDS.get(self.score or 0, "")


class PublicationJudgement(BaseModel):
    """The model's reading of a candidate's published work. cvscan supplies every number in it."""

    standing: Standing = Field(
        description="How far this body of work has moved its field. Weigh citations against how old "
        "the work is and how much a field of that size cites at all; weigh a peer-reviewed journal "
        "against a preprint server; weigh leading the work against being one name among many."
    )
    assessment: str = Field(
        description="A few sentences a reviewer reads before an interview: what this candidate has "
        "actually accomplished, and what it contributes to their discipline. Concrete about the "
        "work, honest about its reach. Not a summary of the titles -- a judgement of the body."
    )
    attribution: Attribution = Field(
        description="Whether the record you were shown looks like this candidate's at all. The "
        "ORCID came off their own CV and the profile name agrees with theirs -- but two real people "
        "share a name more often than anyone expects, and a CV carries coauthors' identifiers too. "
        "Weigh the field, the era and the affiliation against the person the CV describes, and say "
        "why in `field_note`. Somebody else's citations read as this candidate's achievement is the "
        "worst thing this section can do -- and so is calling a career change an impostor, so use "
        "`unclear` when the fit is odd rather than impossible. No default: answer it.",
    )
    field_note: str = Field(
        description="One sentence on whether the published work is in the discipline the CV "
        "presents. Say so plainly when it is not: a candidate applying as one kind of researcher "
        "whose record is entirely in another field is the single most useful thing here."
    )
    concerns: list[str] = Field(
        default_factory=list,
        description="Anything a reviewer should weigh: preprints never peer-reviewed, everything "
        "sole-authored, output that stopped years ago, a retraction, a venue that does not review. "
        "Empty is a normal answer -- do not manufacture doubt.",
    )
    notes: list[WorkNote] = Field(default_factory=list, description="One note per publication given.")


class Judgement(BaseModel):
    """The model's reading of the whole search: what it found, and whether it is the candidate.

    This is the schema the model fills. The dossier around it adds what cvscan knows for itself --
    which sources were reachable, what was searched for, when, and by which model.
    """

    identity: Verdict = Field(
        description="The strongest thing that can honestly be said about the whole set of findings. "
        "If the only tie to the candidate is a common name, this is unconfirmed however much was "
        "found; a dossier about the wrong person is worse than no dossier."
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="How sure you are that the corroborated and stated findings are this candidate. "
        "Above 0.9 needs an identifier the CV itself states, or several independent agreements.",
    )
    summary: str = Field(
        description="What the public record shows about this candidate, in a short paragraph a "
        "reviewer can read before an interview. Say who they appear to be professionally, not what "
        "the CV already told us. If nothing was confirmed, say that instead."
    )
    adds: list[str] = Field(
        default_factory=list,
        description="Specific things the record adds that the CV does not say -- a maintained "
        "project, a talk, a company, a paper. One line each, each traceable to a finding.",
    )
    contradicts: list[str] = Field(
        default_factory=list,
        description="Where the public record disagrees with the CV: a title, a date range, an "
        "employer. Only genuine disagreements about the same person, not gaps.",
    )
    findings: list[Finding] = Field(
        default_factory=list,
        description="Every source you considered, each with its verdict -- including the ones you "
        "judged unrelated. Rejecting a namesake explicitly is part of the work: say which pages were "
        "about somebody else and why. cvscan keeps the ones about this candidate and counts the rest.",
    )


class NoRecord(StrEnum):
    """Why a candidate has no publication record. Four causes that render identically as an absent
    section, and mean entirely different things about the person.

    Classified once. The reviewer's explanation and the premise the frontier judge scores from used
    to be two separate ladders of `if`s that had already drifted apart -- the surface saying "no
    ORCID on this CV" while the judge was told "this deployment does not query registers". A score
    produced from a different premise than the sentence printed beside it is worse than either.
    """

    #: Nothing to look up. A fact about the CV, and the ordinary case.
    no_identifier = "no-identifier"
    #: This deployment never asks. A fact about the deployment.
    never_asked = "never-asked"
    #: The register was asked too much today. A fact about the day.
    allowance_spent = "allowance-spent"
    #: The register could not be reached at all. A fact about the network, not the person.
    unreachable = "unreachable"
    #: An identifier that led nowhere, or a dossier written before this section existed.
    nothing_under_it = "nothing-under-it"


#: Said once, wherever a publication record is shown. Every number in that record is the
#: register's and every sentence in it is a model's, and a reader who cannot tell which is which
#: will read "the work is outside the discipline the CV presents" as a fact that was looked up.
#: One wording, imported by both surfaces, so they cannot come to describe this differently.
READING_NOTE = "The numbers are the register's. What follows is cvscan's reading of them."
#: And what marks one work's description as the reading rather than the record.
READS_AS = "reads as"
#: How the field note is introduced. Here for the same reason the other two are: a label written
#: twice is a label that drifts, and these two surfaces are meant to be one answer shown two ways.
FIELD_LABEL = "Field"
#: How each outcome of a claimed publication reads, for whatever shows the claims. The terminal and
#: a web page say the same five things; only the colour around them differs.
CLAIM_SAID = {
    "verified": "confirmed",
    "probably": "confirmed — published under another form of their name",
    "unconfirmed": "in the register; authorship not confirmed",
    "not-found": "not in the register",
    "unchecked": "the register did not answer",
}
#: The heading over the few works a publication record shows, by `ranked_by`. "Some of their work"
#: is not a hedge: nothing of theirs is cited and the register would not say which are newest, so
#: calling them the latest would be inventing a fact about an early-career candidate.
CHOSEN_HEADING = {
    "citations": "Most cited",
    "recency": "Most recent — nothing cited yet",
    "unordered": "Some of their work — nothing cited, and the register would not order it",
}


class ClaimCheck(BaseModel):
    """One publication a CV claimed, and what the register said about it.

    The other half of this section, and for most candidates the only half there is: 146 of the 304
    CVs in the sample corpus claim publications and only 20 name an ORCID. A claim is checkable
    without an identifier -- the title is nearly unique, and the author list closes the loop -- so
    this reaches the people the identifier alone never could.
    """

    title: str
    #: verified, probably, unconfirmed, not-found or unchecked.
    outcome: str
    year: int | None = None
    venue: str = ""
    citations: int = 0
    position: str = ""
    doi: str = ""
    #: Who the register says wrote it, when the claim turned out to be about somebody else's paper.
    authors: list[str] = Field(default_factory=list)

    @property
    def described(self) -> str:
        where = " · ".join(one for one in (str(self.year or ""), self.venue) if one)
        # `probably` is a confirmed claim everywhere else in this record -- it is the candidate who
        # publishes under another form of their name -- and showing it without its citations and
        # author position singled out exactly the people `settle` exists to be fair to.
        if self.outcome not in {"verified", "probably"}:
            return where
        seat = f"{self.position} author" if self.position else ""
        return " · ".join(one for one in (where, f"{self.citations} citations", seat) if one)


class Work(BaseModel):
    """One publication, as the dossier keeps it: the register's facts, and the model's reading."""

    title: str
    year: int | None = None
    citations: int = 0
    venue: str = ""
    doi: str = ""
    #: article, preprint, conference-paper, book-chapter. A preprint is not a reviewed paper.
    kind: str = ""
    authors: int = 0
    #: first, middle or last -- whether they led the work or contributed to it.
    position: str = ""
    #: What the work did, in the model's words. Empty when the model said nothing about it.
    did: str = ""

    @property
    def described(self) -> str:
        """One line for a surface with room for a heading: where it appeared and how it landed."""
        where = " · ".join(one for one in (str(self.year or ""), self.venue, self.kind) if one)
        cited = f"{self.citations} citation{'s' if self.citations != 1 else ''}"
        seat = f"{self.position} of {self.authors}" if self.position and self.authors else ""
        return " · ".join(one for one in (where, cited, seat) if one)


class PublicationRecord(BaseModel):
    """What a candidate has published, and what it amounts to.

    Every number here is the register's; every sentence is the model's. Kept apart deliberately: a
    reviewer who disagrees with the assessment can still trust the citation counts under it, and
    one who disagrees with the counts knows the assessment was built on them.
    """

    #: The identifier all of this was looked up by, so the reviewer can check it themselves. The
    #: ORCID off the CV where there was one -- the same one the h-index rule uses -- and otherwise
    #: the register's own author id, which is what a candidate identified by their own claims has
    #: instead. `found_by` says which, and nothing should call this an ORCID without checking.
    orcid: str = ""
    works: int = Field(default=0, description="Works the register holds for this author, in total.")
    citations: int = 0
    h_index: int = 0
    ranked_by: str = Field(
        default="citations",
        description="How the works below were chosen: `citations` for their most cited, `recency` "
        "when nothing of theirs has been cited yet and the newest is all there is to show, and "
        "`unordered` when nothing was cited and the register would not answer for the newest "
        "either -- these are then some of their work and cannot be called their latest.",
    )
    #: The most recent year they published anything, and how much they have published lately: a
    #: record that stopped in 2019 and one still running are different candidates.
    last_year: int | None = None
    recent_works: int = 0
    #: What the register says they work on. The check the CV cannot be asked to do for itself.
    topics: list[str] = Field(default_factory=list)
    retracted: int | None = Field(
        default=None,
        description="Works the register marks as retracted. Null means the question could not be "
        "asked -- which is not the same answer as none, and must not be shown as one.",
    )
    top: list[Work] = Field(default_factory=list)
    #: What the CV claimed and what became of each claim. Present even when the register knows
    #: nothing else about the candidate: "you say eleven, the register confirms nine" is an answer
    #: on its own, and for most candidates it is the only one available.
    claims: list[ClaimCheck] = Field(default_factory=list)
    #: How this candidate was identified to the register: `orcid` when their CV gave one that
    #: resolved, `claims` when two of their own claimed papers named the same author, empty when
    #: neither -- in which case the claims below are all there is.
    found_by: str = ""
    #: Which works were retracted, as far as a few. A count on its own reads as misconduct, and the
    #: commonest cause is a publisher withdrawing a compromised issue whole: the years and venues
    #: are what let a reviewer tell one from the other.
    retracted_works: list[Work] = Field(default_factory=list)
    standing: Standing = Standing.too_early
    #: Whether the register's record looks like this candidate's at all. The ORCID is off their CV
    #: and the profile name agrees, which is as far as an identifier can take it; two people with
    #: one name defeat that, and only the shape of the work itself shows it. Anything but `theirs`
    #: turns the section into a question rather than an achievement. Defaults to `theirs` so a
    #: dossier stored before this was asked is not retroactively made into an accusation.
    attribution: Attribution = Attribution.theirs
    assessment: str = ""
    field_note: str = ""
    concerns: list[str] = Field(default_factory=list)

    @property
    def doubted(self) -> str:
        """Said in place of everything else when the record does not look like this candidate's.

        The numbers stay on the page -- a reviewer may want to check them -- but they stop being
        presented as this person's, because a skimmed "1,883 citations · h-index 21" is read as an
        achievement long before anyone reaches the paragraph explaining it is somebody else's.
        """
        if self.attribution is Attribution.theirs:
            return ""
        how = (
            "It was found through papers this CV claims"
            if self.found_by == "claims"
            else "The ORCID is the one their CV gives and the name on the profile agrees"
        )
        common = (
            f"{how} — but two people can share a name, and a CV can carry a coauthor's identifier. "
            "Read the numbers below as the profile's rather than as theirs until you have checked."
        )
        if self.attribution is Attribution.somebody_else:
            return f"This record does not look like this candidate's. {common}"
        return f"It is not clear this record is this candidate's. {common}"

    @property
    def confirmed_citations(self) -> int:
        """Citations on the papers that are certainly this candidate's.

        The register's author total is the sum of whatever it has filed under one author, and it
        files by disambiguation rather than by certainty: on this corpus one "Abdul Jabbar" record
        merges a nuclear physicist, a networking researcher and the NLP researcher whose CV this is,
        and reports 1,884 citations for the three of them together. The papers he listed and the
        register confirmed are his beyond argument, so their citations are a number a reviewer can
        actually use -- smaller than the profile's, and true.
        """
        return sum(one.citations for one in self.claims if one.outcome in {"verified", "probably"})

    @property
    def checked(self) -> str:
        """What became of the CV's own claims, in one line, or nothing when it claimed none."""
        if not self.claims:
            return ""
        verified = sum(1 for one in self.claims if one.outcome in {"verified", "probably"})
        unconfirmed = sum(1 for one in self.claims if one.outcome == "unconfirmed")
        unchecked = sum(1 for one in self.claims if one.outcome == "unchecked")
        missing = len(self.claims) - verified - unconfirmed - unchecked
        parts = [f"{verified} of {len(self.claims)} claimed publication(s) found in the register"]
        if verified and self.confirmed_citations:
            parts.append(f"{self.confirmed_citations} citations on those")
        if missing:
            # Said as a fact about the register, because that is what it is: workshop papers,
            # theses, regional journals and books are indexed thinly or not at all.
            parts.append(f"{missing} not in the register")
        if unconfirmed:
            parts.append(f"{unconfirmed} whose authorship could not be confirmed")
        if unchecked:
            parts.append(f"{unchecked} the register would not answer about")
        return " · ".join(parts)

    @property
    def counted(self) -> str:
        """The record in one line, for a surface with room for one."""
        parts = [f"{self.works} work{'s' if self.works != 1 else ''}", f"{self.citations} citations"]
        if self.h_index:
            parts.append(f"h-index {self.h_index}")
        if self.last_year:
            parts.append(f"last published {self.last_year}")
        if self.works and not self.top:
            # The register counted them and would not list them. Without this the panel shows
            # ninety works and no titles, and a reviewer reads the silence as cvscan finding
            # nothing rather than as a request that did not come back.
            parts.append("none of them could be listed")
        if self.retracted is None:
            parts.append("retractions not checked")
        return " · ".join(parts)

    @property
    def withdrawal(self) -> str:
        """The retractions in one factual line, or nothing to say.

        The count never travels without the span and the venues it came from. "4 retracted" reads
        as misconduct; "4 retracted, 2022-2023, across 3 venues" is the same number beside the shape
        that tells a reviewer whether they are looking at a publisher withdrawing a compromised
        issue or at something about this person. Both are facts and only one of them is fair alone,
        so this is what the surfaces print and the bare count is not.
        """
        if not self.retracted:
            return ""
        works = f"{self.retracted} work{'s' if self.retracted != 1 else ''} retracted"
        named = self.retracted_works
        if not named:
            return works
        years = sorted({work.year for work in named if work.year})
        venues = {work.venue for work in named if work.venue}
        when = ""
        if years:
            when = f"{years[0]}" if years[0] == years[-1] else f"{years[0]}-{years[-1]}"
        where = ""
        if len(venues) == 1:
            where = f"all in {next(iter(venues))}"
        elif len(venues) > 1:
            where = f"across {len(venues)} venue{'s' if len(venues) != 1 else ''}"
        shape = ", ".join(one for one in (when, where) if one)
        if len(named) >= self.retracted:
            return f"{works}, {shape}" if shape else works
        # The span and the venues describe only the ones named, and the register held more. Saying
        # "6 retracted, 2023, all in J" off the newest five would be a false pattern in the one
        # sentence written to stop a reviewer inferring one -- so the sample says it is a sample.
        of_them = f"the {len(named)} most recent"
        return f"{works}; {of_them} {'are' if len(named) != 1 else 'is'} {shape}" if shape else works


class Dossier(BaseModel):
    """A judgement about one candidate, as computed on one day, kept as a version of its own."""

    candidate_id: str
    #: Filled by the store when the version is allocated. Zero means "not stored yet".
    version: int = 0
    computed_at: str = ""
    #: The name the dossier was researched under, so a renamed record cannot silently inherit it.
    researched_as: str = ""
    model: str = ""
    identity: Verdict = Verdict.unconfirmed
    confidence: float = 0.0
    summary: str = ""
    adds: list[str] = Field(default_factory=list)
    contradicts: list[str] = Field(default_factory=list)
    #: Only the sources about this candidate. A page that turned out to be a namesake is somebody
    #: else's record, and keeping it in a dossier about this person is noise a reviewer has to read
    #: past -- so the judge names them, cvscan counts them, and they are not stored.
    findings: list[Finding] = Field(default_factory=list)
    #: How many same-name pages were considered and rejected. Kept as a number because a dossier
    #: that checked twenty pages and kept twelve is a different thing from one that found twelve.
    rejected: int = 0
    github: GitHubProfile | None = None
    #: What they have published and what it amounts to. None when the CV names no ORCID that is
    #: theirs, or when the register holds no work under it -- which is most candidates, and not a
    #: failure. Absent on dossiers written before this existed, which is why it defaults.
    publications: PublicationRecord | None = None
    #: How they read against a frontier AI lab's bar, on the evidence above. A different question
    #: from `publications`, which asks what their work did for their own field -- this asks what
    #: one kind of employer would make of them, and it is answered for candidates with no published
    #: work at all. None when research could not gather enough to ask, and on dossiers written
    #: before this existed, which is why it defaults.
    frontier: FrontierFit | None = None
    #: What cvscan searched for, so the same dossier can be argued with or repeated.
    queries: list[str] = Field(default_factory=list)
    #: Sources that could not be reached this run, and why. A rate limit is not an absence.
    unavailable: list[str] = Field(default_factory=list)

    @property
    def confirmed(self) -> list[Finding]:
        """Findings tied to the candidate by more than a name."""
        return [one for one in self.findings if one.verdict in {Verdict.stated, Verdict.corroborated}]

    def about_a_different_name(self, display_name: str) -> bool:
        """Whether the record has been renamed since this dossier was researched.

        A candidate's id is the hash of their PDF, so it never moves -- but a re-extraction can read
        the name differently, and the identity judgement in here was made about the name as it stood
        then. Held to the same rule an h-index lookup is: two names that agree are the same person,
        and one that does not is worth a reviewer's attention rather than a silent inheritance.
        """
        from ..scholar.names import names_agree

        if not self.researched_as or not display_name:
            return False
        return not names_agree(display_name, self.researched_as)

    @property
    def counted(self) -> str:
        """How the sources add up, for a surface that has room for one line about it."""
        kept = f"{len(self.confirmed)} of {len(self.findings)} sources tied to this candidate"
        return f"{kept} · {self.rejected} namesake(s) rejected" if self.rejected else kept

    @property
    def matched(self) -> bool:
        """Whether anything here is firmly about this candidate."""
        return self.identity in {Verdict.stated, Verdict.corroborated}


class ResearchUnavailable(Exception):
    """Research cannot run here, with a sentence saying what would make it run."""


class ClaimedWork(BaseModel):
    """One publication a CV says the candidate has."""

    title: str = Field(description="The title exactly as the CV writes it.")
    year: int | None = Field(default=None, description="The year the CV gives, if it gives one.")
    venue: str = Field(default="", description="The journal or conference the CV names, if it names one.")


class ClaimedPublications(BaseModel):
    """What a CV claims to have published, before anything has been checked."""

    titles: list[ClaimedWork] = Field(default_factory=list)


def stamp() -> str:
    """An ISO timestamp, as every stored time in cvscan is written."""
    return datetime.now(UTC).isoformat()


#: Fields a dossier is summarised by in a list. Named here so the CLI and the UI agree.
SUMMARY_FIELDS = ("version", "computed_at", "identity", "confidence")


def describe(dossier: Dossier) -> str:
    """One line for a list of versions."""
    when = dossier.computed_at[:16].replace("T", " ")
    return (
        f"v{dossier.version} · {when} · {dossier.identity.value} "
        f"({dossier.confidence:.0%}) · {len(dossier.confirmed)}/{len(dossier.findings)} sources"
        + (f", {dossier.rejected} rejected" if dossier.rejected else "")
    )
