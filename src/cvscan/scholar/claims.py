"""Checking the publications a CV claims against the register, and what the claims establish about
who the candidate publishes as.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace

from .models import UNREACHABLE, Claim, Claimed, Fetcher, Output, Publication, ScholarUnavailable
from .names import _ANY_TOKEN, _fragments, names_agree
from .register import DEFAULT_MAILTO, OPENALEX_WORKS, WORK_FIELDS, _publication, fetch_json

logger = logging.getLogger(__name__)


#: Verified claims that must agree on one author before the register is asked about that author.
#: One is a coincidence away from being somebody else on the same paper -- a common name among
#: fifteen coauthors. Two separate papers the candidate themselves listed, both carrying the same
#: author, is that person.
CLAIMS_TO_TRUST_AN_AUTHOR = 2


def earned_author(claims: Sequence[Claim]) -> str:
    """The register's id for whoever wrote the papers this CV claimed, if the claims agree on one.

    This is the whole point of checking claims rather than only identifiers: a candidate who never
    wrote an ORCID on their CV, but who listed two papers the register holds with them in the author
    list, has identified themselves to it just as firmly -- by evidence instead of by assertion.
    """
    settled = {Claimed.verified, Claimed.probably}
    seen = Counter(claim.author_id for claim in claims if claim.outcome in settled and claim.author_id)
    if not seen:
        return ""
    ranked = seen.most_common()
    author, count = ranked[0]
    if count < CLAIMS_TO_TRUST_AN_AUTHOR:
        return ""
    if len(ranked) > 1 and ranked[1][1] >= CLAIMS_TO_TRUST_AN_AUTHOR:
        # Two author records, each carrying enough of this candidate's own papers to be called
        # theirs. The register splits one person across several records often enough that this is
        # the ordinary cause -- and taking the larger shard would put "20 works, 300 citations"
        # under the name of somebody who has forty and six hundred. Under-attribution reads as a
        # fact about the candidate, so neither shard is presented as the whole.
        logger.info("this candidate's claims name %d authors, none of them the whole record", len(ranked))
        return ""
    return author


def earned_name(claims: Sequence[Claim], author: str) -> str:
    """The byline this author publishes under, if the claims recognised one that is not the CV's.

    Empty when there is nothing to say, which is the ordinary case: the candidate's own name was on
    their papers and no second name had to be recognised at all.
    """
    for claim in claims:
        if claim.author_id == author and claim.known_as:
            return claim.known_as
    return ""


#: How much of two titles must be the same words for them to be the same paper. The register's
#: title search is fuzzy -- "Edge computing: A survey" returns several hundred works, headed by a
#: different paper with a similar name -- so the search finds candidates and this decides.
TITLE_AGREEMENT = 0.75
#: And how much for the register to be saying a claimed paper belongs to *somebody else*, which is
#: a statement about a candidate rather than about a search. Near-identity, symmetric, or nothing.
TITLE_CERTAINTY = 0.9
#: Register matches examined per claimed title. The right paper is rarely far down, and a claim
#: that needs twenty tries to match is a claim that did not match.
TITLE_TRIES = 5


def _title_words(title: str) -> set[str]:
    """A title as the words worth comparing, punctuation and case discarded."""
    return {word for word in _ANY_TOKEN.findall(title.casefold()) if len(word) > 2}


def titles_agree(claimed: str, found: str) -> bool:
    """Whether this work is worth checking the author list of.

    Containment rather than symmetric overlap: a CV routinely shortens a title or drops a subtitle,
    and "Edge computing: A survey" against "Edge computing: A survey of the state of the art" is one
    paper written twice. Deliberately generous, because it is only half a gate -- whatever it lets
    through still has to have the candidate in its author list before anything is attributed.
    """
    mine, theirs = _title_words(claimed), _title_words(found)
    if not mine or not theirs:
        return False
    return len(mine & theirs) / min(len(mine), len(theirs)) >= TITLE_AGREEMENT


def title_resemblance(claimed: str, found: str) -> float:
    """How much two titles are the same title, 0 to 1, counting every word in either of them."""
    mine, theirs = _title_words(claimed), _title_words(found)
    if not mine or not theirs:
        return 0.0
    return len(mine & theirs) / len(mine | theirs)


def titles_are_the_same(claimed: str, found: str) -> bool:
    """Whether two titles are the same title, near enough to say so about a person.

    Stricter than `titles_agree`, and symmetric, because of what it is used for. Saying a claimed
    paper is *somebody else's* is an accusation about a candidate's honesty, and containment cannot
    support one: "Edge computing: A survey" sits wholly inside "Mobile Edge Computing: A Survey",
    which is a different paper by different people. A near-miss must come out as "not found" -- a
    statement about the register -- rather than as a statement about them.
    """
    return title_resemblance(claimed, found) >= TITLE_CERTAINTY


#: Words of a claimed title to search on. The register wants roughly every term present, so asking
#: with the whole thing finds nothing whenever a CV drops a subtitle, adds one, or mistypes a word
#: -- and CVs do all three. The opening words carry the distinctiveness; `titles_agree` then decides
#: whether what came back is really the paper, on the full title rather than on this fragment.
TITLE_QUERY_WORDS = 8


#: Punctuation that means something to the register's filter grammar rather than to a title: a
#: comma separates filters, a colon separates a filter from its value, a pipe is an or. A title
#: containing any of them -- "Industrial internet of things: Recent advances, enabling technologies"
#: contains two -- is a 400 rather than a search, so they come out before the question is asked.
_FILTER_PUNCTUATION = str.maketrans({",": " ", ":": " ", "|": " ", "+": " "})


def _searchable(title: str) -> str:
    """The part of a claimed title to ask the register about, in words it will accept."""
    words = title.translate(_FILTER_PUNCTUATION).split()
    return " ".join(words[:TITLE_QUERY_WORDS])


def claimed_in(title: str, output: Output, author: str = "") -> Claim | None:
    """A claimed title found in this author's own works, or None if it is not among them.

    The register has already attributed every work in that list to them, which is the same evidence
    `verify_claim` goes looking for one title at a time -- and stronger than a title search, which
    finds papers by coincidence of words and then has to argue about the byline. It is also free:
    the list was fetched once for the dossier, and a candidate claiming twelve papers used to mean
    twelve more requests against an allowance that runs out.
    """
    cleaned = " ".join(title.split())[:400]
    if not output.works or len(_title_words(cleaned)) < 2:
        return None
    # `titles_agree` is containment, and containment is deliberately generous because it was only
    # ever half a gate: the author list was the other half. Here every work is already theirs, so
    # nothing is left to catch a near miss, and "confirmed" is a statement to a reviewer about a
    # person's honesty. So this asks for one of two much stronger things.
    claimed = _title_words(cleaned)
    for work in output.works:
        # The same paper, word for word bar punctuation and case.
        if titles_are_the_same(cleaned, work.title):
            return Claim(title=cleaned, outcome=Claimed.verified, work=work, author_id=author)
    # Or the CV shortened a title rather than misnaming one: every word of the claim is in the
    # work, the only thing missing is what the CV dropped, and no other paper of theirs fits. A
    # claim that has words the paper does not -- "medical image analysis" against their "medical
    # image segmentation" -- is a different paper and goes to the register like any other.
    shortened = [work for work in output.works if claimed <= _title_words(work.title)]
    if len(shortened) == 1:
        return Claim(title=cleaned, outcome=Claimed.verified, work=shortened[0], author_id=author)
    return None


def verify_claim(title: str, name: str | None, *, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json) -> Claim:
    """Look up one publication a CV claims, and say whether it is theirs.

    Two gates, and both are needed. The register has to hold a paper by that name -- which a title
    search finds loosely, so `titles_agree` decides whether it is really the same one. And the
    candidate has to be in its author list, judged by the same rule that decides whether an ORCID
    profile is theirs. A title on its own attributes papers by coincidence of words; a name on its
    own attributes them by coincidence of names. Together they are evidence.
    """
    cleaned = " ".join(title.split())[:400]
    if not (name or "").strip():
        # Nothing to check authorship against. The register may well hold this paper, but without a
        # name there is no way to say whose it is -- and the one thing that must not happen is for
        # an unreadable CV header to come out as "this candidate claimed somebody else's work".
        return Claim(title=cleaned, outcome=Claimed.not_found)
    if len(_title_words(cleaned)) < 2:
        # One word is not a title. Nothing here could tell the right paper from a thousand others.
        return Claim(title=cleaned, outcome=Claimed.not_found)
    url = f"{OPENALEX_WORKS}?" + urllib.parse.urlencode(
        {
            "filter": f"title.search:{_searchable(cleaned)}",
            "per-page": TITLE_TRIES,
            "select": WORK_FIELDS,
            "mailto": mailto,
        }
    )
    try:
        payload = fetch(url)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise ScholarUnavailable(f"{UNREACHABLE} about {cleaned[:60]!r}: {exc}") from exc

    near: dict | None = None
    for work in payload.get("results") or []:
        if not titles_agree(cleaned, work.get("title") or ""):
            continue
        near = near or work
        for entry in work.get("authorships") or []:
            author = entry.get("author") or {}
            if names_agree(name, author.get("display_name")):
                matched = (author.get("id") or "").rsplit("/", 1)[-1]
                return Claim(
                    title=cleaned,
                    outcome=Claimed.verified,
                    # Keyed by the author the register actually matched, so the position on this
                    # paper is this candidate's rather than whoever happens to be listed first.
                    work=_publication(work, (author.get("orcid") or "") or matched),
                    author_id=matched,
                )
    if near is None or not titles_are_the_same(cleaned, near.get("title") or ""):
        return Claim(title=cleaned, outcome=Claimed.not_found)
    # The register holds the paper and the CV's name is not in its byline as written. That is all
    # that has been established -- who wrote it is carried along so `settle` can see whether one
    # person recurs across this candidate's claims, which is usually what has happened.
    listed = (near.get("authorships") or [])[:12]
    return Claim(
        title=cleaned,
        outcome=Claimed.unconfirmed,
        work=_publication(near, ""),
        authors=tuple((entry.get("author") or {}).get("display_name") or "" for entry in listed),
        author_ids=tuple((entry.get("author") or {}).get("id", "").rsplit("/", 1)[-1] for entry in listed),
    )


#: Unconfirmed claims one author must recur across before they are taken to be the candidate under
#: another form of their name. Two, for the same reason two claims earn an author id: one shared
#: name on one paper is a coincidence, the same person across two papers a candidate listed as
#: their own is not.
CLAIMS_TO_RECOGNISE_A_NAME = 2


def settle(claims: Sequence[Claim], name: str | None) -> list[Claim]:
    """Second pass over a candidate's claims, resolving the ones their name did not match.

    A byline is not a CV header. People publish under a middle name, a maiden name, a
    transliteration, an initial, or the other half of a two-part family name -- and the register
    prints whatever the journal printed. So a claim whose title matched and whose byline did not
    carry the CV's name is not evidence of anything until you ask a second question: does one
    person appear across several of the papers this candidate listed as their own?

    On the live corpus a CV reading "Ahmed Ammar" listed ten papers, six of which name "Ahmed
    Kubba". Six papers by one stranger is not something a candidate's publication list contains.
    """
    unconfirmed = [one for one in claims if one.outcome is Claimed.unconfirmed]
    if len(unconfirmed) < CLAIMS_TO_RECOGNISE_A_NAME:
        return list(claims)
    mine = _fragments(name or "")
    # Counted by name rather than by register id: the register splits one person across several
    # author records often enough that keying on the id would miss exactly the people this is for.
    # The id comes after, for the position and for `earned_author`.
    seen: Counter[str] = Counter()
    ids: dict[str, Counter[str]] = {}
    for claim in unconfirmed:
        # Once per claim per name, so a paper listing somebody twice does not vote twice.
        for who in {one for one in claim.authors if one}:
            # Sharing a word with the candidate's name is the weak half of this; recurring across
            # their own claims is the strong half. Neither alone would be enough.
            if not (mine & _fragments(who)):
                continue
            seen[who] += 1
            where = claim.authors.index(who)
            found = claim.author_ids[where] if where < len(claim.author_ids) else ""
            if found:
                ids.setdefault(who, Counter())[found] += 1
    if not seen:
        return list(claims)
    ranked = seen.most_common()
    who, count = ranked[0]
    # On most of the papers their own name was not found on, and further ahead than anyone else.
    #
    # A fixed two was not enough of a bar. Sharing a word with the candidate's name is weak
    # evidence on a corpus where "Mohamed", "Ahmed" and "Khan" are everywhere, and a frequent
    # coauthor with a common given name clears two without difficulty -- at which point a reviewer
    # is told a real person publishes under a name that is somebody else's. Somebody who is on most
    # of these papers is not a coauthor, they are the candidate.
    enough = max(CLAIMS_TO_RECOGNISE_A_NAME, (len(unconfirmed) + 1) // 2)
    if count < enough or (len(ranked) > 1 and ranked[1][1] >= count):
        return list(claims)
    author_id = _one_of(ids.get(who))
    logger.info("%r appears to publish as %r; %d of their claims name that author", name, who, count)
    settled = []
    for claim in claims:
        if claim.outcome is Claimed.unconfirmed and who in claim.authors:
            settled.append(
                Claim(
                    title=claim.title,
                    outcome=Claimed.probably,
                    work=_publication_of(claim, who),
                    author_id=author_id,
                    known_as=who,
                    authors=claim.authors,
                    author_ids=claim.author_ids,
                )
            )
        else:
            settled.append(claim)
    return settled


def _one_of(tally: Counter[str] | None) -> str:
    """The register id behind a recurring byline, when the claims agree on one.

    A display name is not an identifier: the register can hold two people under it, and this name
    was arrived at by matching words rather than by looking anybody up. Stamping the commoner of
    two ids onto every claim would manufacture the agreement `earned_author` then reads as proof,
    and hand a reviewer somebody else's publication record. Split, and the name stands without one.
    """
    if not tally:
        return ""
    (best, count), rest = tally.most_common(1)[0], tally.most_common()[1:]
    return best if count > sum(other for _, other in rest) else ""


def _publication_of(claim: Claim, who: str) -> Publication | None:
    """The claim's work, with the author position now that it is known which author is theirs."""
    if claim.work is None or who not in claim.authors:
        return claim.work
    where = claim.authors.index(who)
    position = "first" if where == 0 else ("last" if where == len(claim.authors) - 1 else "middle")
    return replace(claim.work, position=position)
