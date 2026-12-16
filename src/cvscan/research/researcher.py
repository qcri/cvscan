"""The `Researcher`: one dossier, assembled in order from every other part of the package.

Also whether research can run in this deployment at all, and which model judges it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from ..models import Candidate
from ..scholar import LOOKUP_FLAG as SCHOLAR_FLAG
from ..scholar import (
    Claim,
    Claimed,
    Output,
    Published,
    ScholarUnavailable,
    earned_author,
    earned_name,
    orcids_in,
)
from ..scholar import lookup_enabled as scholar_lookup_enabled
from ..websearch import Result, SearchUnavailable
from .claims import Checked, ClaimsReader, _default_claims_reader, check_claims, claimed_by
from .evidence import (
    CLAIMS_UNREAD,
    _claims_for_bar,
    _facts,
    _found_for_bar,
    _no_record_because,
    _published_for_bar,
    _roles,
    _unavailable,
    github_for,
)
from .frontier import BAR_PROMPT, BarJudge, _committed, _default_bar_judge
from .github import _with_github, github_profile
from .handles import Handles, handles_in
from .models import (
    ClaimedWork,
    Dossier,
    Finding,
    FrontierFit,
    GitHubProfile,
    PublicationRecord,
    ResearchUnavailable,
    Track,
    Verdict,
)
from .publications import (
    PublicationsJudge,
    _default_publications,
    _default_publications_judge,
    _only_claims,
    assess,
)
from .text import plain
from .web import (
    PER_QUERY,
    PROMPT,
    Judge,
    Search,
    _cleaned,
    _confidence,
    _default_judge,
    _default_search,
    _identity,
    _searched,
    queries_for,
)


def chosen_model(model: str = "") -> str:
    """Which model will actually judge a dossier, resolved the way extraction resolves it.

    Named and used rather than recorded separately: a dossier that says it was judged by one model
    while the request went to another is provenance that cannot be checked, and the earlier code
    stored whatever `CVSCAN_MODEL` happened to be -- the empty string, most of the time.
    """
    from ..extract import chosen_model as resolved

    return resolved(model)


#: Findings the identity judge tied to this candidate by more than a shared name. Anything weaker is
#: a page about somebody else, and a score built on it would be a score about somebody else.
TIED = frozenset({Verdict.stated, Verdict.corroborated})


@dataclass(slots=True)
class Researcher:
    """Everything a dossier is made from, with each part replaceable.

    A dataclass rather than a function with six keyword arguments: a test wants a fixed search and a
    fixed judge, the UI wants the real ones, and both want the same ordering of the work.
    """

    search: Search = _default_search
    profile: Callable[[str], GitHubProfile] = github_profile
    #: None means "ask the model cvscan is configured for", built in `__post_init__` so the name
    #: recorded on the dossier is the name the request was sent to.
    judge: Judge | None = None
    #: Where the publication record comes from, and who reads it. Both replaceable for the same
    #: reason the others are: a test wants fixed papers and a fixed reading of them.
    publications: Callable[..., Published | None] = _default_publications
    #: Reads the publication titles off the CV, so each can be checked. None uses the model.
    claims_reader: ClaimsReader | None = None
    #: Asks the register about one claimed title. Injectable so tests need no network.
    verify: Callable[..., Checked] = check_claims
    papers_judge: PublicationsJudge | None = None
    bar_judge: BarJudge | None = None
    model: str = ""

    def __post_init__(self) -> None:
        self.model = chosen_model(self.model)
        if self.judge is None:
            self.judge = partial(_default_judge, model=self.model)
        if self.papers_judge is None:
            self.papers_judge = partial(_default_publications_judge, model=self.model)
        if self.bar_judge is None:
            self.bar_judge = partial(_default_bar_judge, model=self.model)

    def about(self, candidate: Candidate) -> Dossier:
        """Research one candidate and return the dossier. Does not store it; that is the store's job."""
        handles = handles_in(candidate)
        unavailable: list[str] = []
        account = self._github(handles, unavailable)
        # The register is asked about this candidate before it is asked about their claims, so that
        # the claims can be checked against what it already said they published. Where the CV names
        # no ORCID there is nothing to ask yet, and the claims themselves do the identifying.
        published = self._published(candidate, unavailable)
        stated = self._claims_on_cv(candidate, unavailable)
        checked = self._checked(candidate, unavailable, stated, published)
        claims = checked.claims
        # A CV with no ORCID can still have identified its author: two of its own claimed papers
        # naming the same person in the register is evidence of exactly the kind the ORCID rule
        # asks for, arrived at from the other end. And where the CV *did* name one that belongs to
        # somebody else, the papers they listed themselves are the better evidence of the two.
        earned = earned_author(claims)
        if earned and (published is None or (published.record.author_id and published.record.author_id != earned)):
            instead = self._published(candidate, unavailable, earned, checked.works, earned_name(claims, earned))
            if instead is not None:
                # The claims were checked against whoever the CV pointed at, and that is no longer
                # who this dossier is about. Checked again against the right person's work -- the
                # matching itself is free, and showing a reviewer one author's confirmed claims
                # beside another author's publication record is the confusion this exists to stop.
                published, claims = (
                    instead,
                    self._checked(candidate, unavailable, stated, instead, claims).claims,
                )
        results, queries = self._web(candidate, handles, unavailable)
        prompt = PROMPT.format(
            facts=_facts(candidate, handles),
            results=_searched(results),
            github=github_for(account),
            unavailable=_unavailable(unavailable),
        )
        judged = self.judge(prompt) if self.judge else _default_judge(prompt, model=self.model)
        considered = _with_github(judged.findings, account, handles)
        about_them = [one for one in considered if one.verdict is not Verdict.unrelated]
        record = self._assessed(published, candidate, unavailable, claims)
        return Dossier(
            candidate_id=candidate.id,
            researched_as=candidate.display_name,
            model=self.model,
            identity=(verdict := _identity(judged.identity, about_them)),
            confidence=_confidence(judged.confidence, verdict, about_them),
            summary=plain(judged.summary, 4000),
            adds=[plain(one, 400) for one in judged.adds],
            contradicts=[plain(one, 400) for one in judged.contradicts],
            findings=[_cleaned(one) for one in about_them],
            rejected=len(considered) - len(about_them),
            github=account,
            publications=record,
            frontier=self._against_the_bar(
                candidate, handles, record, account, unavailable, [one for one in about_them if one.verdict in TIED]
            ),
            queries=queries,
            unavailable=unavailable,
        )

    def _against_the_bar(
        self,
        candidate: Candidate,
        handles: Handles,
        record: PublicationRecord | None,
        account: GitHubProfile | None,
        unavailable: list[str],
        findings: Sequence[Finding] = (),
    ) -> FrontierFit | None:
        """How they read against a frontier lab's bar, asked of everything else already gathered.

        Runs for every candidate, not only the ones with publications: an engineer who has built
        things and never written a paper is the case a publication record cannot answer, and
        refusing to judge them would leave the reviewer with the impression that nothing was found.
        """
        from ..extract import ExtractionError

        prompt = BAR_PROMPT.format(
            facts=_facts(candidate, handles),
            roles=_roles(candidate),
            published=_published_for_bar(record, _no_record_because(candidate, unavailable)),
            claims=_claims_for_bar(record, unavailable),
            github=github_for(account),
            # Only the sources the identity judge tied to this candidate. A page about a namesake is
            # somebody else's evidence, and scoring this person on it is the mistake the whole
            # rejected-findings mechanism exists to prevent.
            found=_found_for_bar(findings),
            # Given to the judge because it is the difference between "no evidence of AI work" and
            # "the evidence could not be reached today", and only one of those is about the person.
            unavailable=_unavailable(unavailable),
        )
        judge = self.bar_judge or partial(_default_bar_judge, model=self.model)
        try:
            return _committed(judge(prompt))
        except ExtractionError as exc:
            # Said on the page rather than left as a missing section. An absent verdict and a
            # verdict of nothing-much look identical to a reviewer scrolling past, and this one is
            # a fact about a model call rather than about the candidate.
            unavailable.append(f"could not judge them against a frontier lab's bar: {exc}")
            return FrontierFit(
                fits=Track.neither,
                verdict="",
                unjudgeable=f"cvscan could not reach a judgement: {plain(str(exc), 300)}",
            )

    def _claims_on_cv(self, candidate: Candidate, unavailable: list[str]) -> list[ClaimedWork]:
        """What the CV says it published. A model reads it, so it is read once and kept: whose
        works those claims get checked against can change, and the CV does not."""
        from ..extract import ExtractionError

        if not scholar_lookup_enabled():
            return []
        read = self.claims_reader or partial(_default_claims_reader, model=self.model)
        try:
            return list(claimed_by(candidate, read))
        except ExtractionError as exc:
            unavailable.append(f"{CLAIMS_UNREAD}: {exc}")
            return []

    def _checked(
        self,
        candidate: Candidate,
        unavailable: list[str],
        claimed: Sequence[ClaimedWork],
        published: Published | None = None,
        already: Sequence[Claim] = (),
    ) -> Checked:
        """And what the register says about each of them.

        Asked whether or not the CV names an ORCID, because it answers a different question. An
        identifier says who they are; a claim says what they say they did, and a reviewer holding a
        CV wants to know whether it is true.
        """
        if not claimed:
            return Checked(claims=[])
        try:
            return self.verify(candidate, claimed, published, already)
        except ScholarUnavailable as exc:
            # The register would not answer at all. What the CV lists is still known -- it was read
            # off the document before any of this -- and returning nothing would report a candidate
            # who listed fifteen papers as one who listed none, to the reviewer and to the judge
            # that is about to score them. Kept as claims nobody could check, which is what they are.
            unavailable.append(str(exc))
            return Checked(
                claims=[Claim(title=one.title[:400], outcome=Claimed.unchecked) for one in claimed if one.title.strip()]
            )

    def _published(
        self,
        candidate: Candidate,
        unavailable: list[str],
        author: str = "",
        known: Output | None = None,
        also_known_as: str = "",
    ) -> Published | None:
        """What the register holds. A register that is down costs this section and nothing else."""
        try:
            found = (
                self.publications(candidate, author, known, also_known_as) if author else self.publications(candidate)
            )
        except ScholarUnavailable as exc:
            unavailable.append(str(exc))
            return None
        if found is None and not scholar_lookup_enabled() and orcids_in(candidate.identifying_text):
            # The CV names an ORCID and this deployment is configured never to ask about one. Said
            # out loud, because a dossier with no publications section reads as "nothing published"
            # -- and for a candidate whose CV puts an ORCID on it, that is the wrong conclusion.
            unavailable.append(f"publication record: {SCHOLAR_FLAG} is off, so the ORCID on this CV was not looked up")
        return found

    def _assessed(
        self,
        published: Published | None,
        candidate: Candidate,
        unavailable: list[str],
        claims: Sequence[Claim] = (),
    ) -> PublicationRecord | None:
        """The reading of it, asked for only when there is something to read.

        Most candidates have no ORCID on their CV and most of the rest have no works under it: this
        is the common case, and it costs nothing -- no model call is made, and the dossier simply
        has no publications section rather than an empty one saying nothing was found.
        """
        if published is None or not published.top:
            # Nothing to read: either the register holds no profile, or it holds one whose works
            # could not be listed. What became of the claims is still the answer to a real
            # question, and the profile's own numbers go with them where there is a profile.
            # A profile saying they have works, with none of them in hand, is a works list that
            # would not come back -- not a candidate with nothing published. A profile saying zero
            # is the register answering the question, and there is nothing to show.
            record = published.record if published is not None and published.record.works else None
            if not claims and record is None:
                return None
            return _only_claims(claims, record)
        from ..extract import ExtractionError  # local: extract is heavy, and only a live run needs it

        judge = self.papers_judge or partial(_default_publications_judge, model=self.model)
        try:
            return assess(published, candidate, judge, claims)
        except ExtractionError as exc:
            # The reading failed, not the record. Returning nothing would drop the register's own
            # counts and every checked claim out of the dossier -- and out of the frontier score,
            # which would then be told this candidate claims no publications. What is lost here is
            # the model's paragraph about the work; what is kept is every fact under it.
            unavailable.append(f"could not judge the published work: {exc}")
            return _only_claims(claims, published.record)

    def _github(self, handles: Handles, unavailable: list[str]) -> GitHubProfile | None:
        if not handles.github:
            return None
        try:
            return self.profile(handles.github)
        except ResearchUnavailable as exc:
            unavailable.append(str(exc))
            return None

    def _web(
        self, candidate: Candidate, handles: Handles, unavailable: list[str]
    ) -> tuple[dict[str, list[Result]], list[str]]:
        found: dict[str, list[Result]] = {}
        queries = queries_for(candidate, handles)
        for query in queries:
            try:
                found[query] = self.search(query, PER_QUERY)
            except SearchUnavailable as exc:
                unavailable.append(f"web search: {exc}")
                break
        return found, list(found)


def lookup_enabled() -> bool:
    """Whether research can run here at all.

    Two requirements, and both are things a deployment can be missing on purpose. Without web search
    there is nothing to research from. And a store built sidecar-only was configured never to call a
    model, which is a supported way to run cvscan and no way at all to judge a dossier -- offering
    the button there would spend a reviewer's search quota to reach a failure that was knowable
    before they clicked.

    Whether a *credential* resolves is deliberately not guessed at: the SDK reads a logged-in token
    as well as the environment, and a check that got that wrong would disable a button that works.
    A run with no credential fails as `ExtractionError`, which both surfaces report as a sentence.
    """
    from ..extract import sidecar_only
    from ..websearch import API_KEY_ENV

    if sidecar_only():
        return False
    return bool(os.environ.get(API_KEY_ENV))


def why_not_ready() -> str:
    """One sentence naming what would make research work, for a surface that has to explain itself."""
    from ..extract import sidecar_only
    from ..websearch import API_KEY_ENV

    if sidecar_only():
        return (
            "Research needs a model to judge what it finds, and this deployment is sidecar-only "
            "(CVSCAN_BACKEND=sidecar), which never calls one."
        )
    return f"Research needs web search: set {API_KEY_ENV} (free tier, no card) and restart."
