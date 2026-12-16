"""A candidate's publication record from the register: the profile behind an ORCID, their works, and
the shape of their career.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence

from .models import (
    BY_CITATIONS,
    BY_RECENCY,
    UNORDERED,
    UNREACHABLE,
    BudgetSpent,
    Fetcher,
    Output,
    Publication,
    Published,
    ScholarRecord,
    ScholarUnavailable,
    Trajectory,
)
from .names import names_agree, orcids_in, valid_orcid
from .register import (
    DEFAULT_MAILTO,
    OPENALEX_WORKS,
    WORK_FIELDS,
    _one_author,
    _publication,
    _record_from,
    _sole,
    as_author,
    author_url,
    fetch_json,
)

logger = logging.getLogger(__name__)


def for_text(
    text: str, name: str | None = None, *, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json
) -> ScholarRecord | None:
    """The publication record for the ORCID on this CV, if exactly one of them is this candidate's.

    The whole lookup in one call, because a CV is the only input any caller has: read the identifiers
    out of it, ask about each, and keep the ones whose profile is named like `name` -- see
    `names_agree` for why that check is here.

    *Exactly* one. A CV carries coauthors' and supervisors' ORCIDs as well as the candidate's, and on
    a common name more than one of them can pass a name check; taking the first would let the order
    they happen to appear in decide whose h-index goes on the shortlist. Two plausible answers is no
    answer, and the rule this feeds says an h-index that cannot be established is no h-index at all.
    """
    theirs: list[ScholarRecord] = []
    for orcid in orcids_in(text):
        record = by_orcid(orcid, mailto=mailto, fetch=fetch)
        if record is None:
            continue
        if not names_agree(name, record.name):
            logger.info("ORCID %s belongs to %r, not to %r; ignored", orcid, record.name, name)
            continue
        theirs.append(record)
        if len(theirs) > 1:
            # Two is already no answer, and a publication list can hold dozens of identifiers: the
            # rest of them cannot change this and are not worth a request each.
            break
    if len(theirs) == 1:
        return theirs[0]
    if theirs:
        logger.warning(
            "%r has %d ORCIDs on the page that could be theirs (%s); none used",
            name,
            len(theirs),
            ", ".join(record.orcid for record in theirs),
        )
    return None


def by_orcid(orcid: str, *, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json) -> ScholarRecord | None:
    """The author with this ORCID, or None if OpenAlex does not know it.

    Queried as a filter on the identifier rather than as a search over names, so the answer is
    either the right person or nobody. Raises `ScholarUnavailable` when the register cannot be
    reached at all, which no caller should record as "this person has no publications".
    """
    if not valid_orcid(orcid):
        return None
    try:
        payload = fetch(author_url(orcid, mailto))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # The register does not know this ORCID, which is an answer about the ORCID rather
            # than about the register, and is the same "nobody" the empty page below means.
            return None
        raise ScholarUnavailable(f"{UNREACHABLE} about ORCID {orcid}: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        # Raised rather than returned as "no record": an ORCID the register does not know and a
        # register that cannot be reached are different answers, and a caller that reports the
        # second as the first tells a reviewer that three hundred candidates have no publications.
        # What to do about it is the caller's -- an ingest carries on, a backfill stops.
        raise ScholarUnavailable(f"{UNREACHABLE} about ORCID {orcid}: {exc}") from exc
    author = _sole(payload)
    return _record_from(author, orcid) if author else None


#: Works read in one pass over somebody's output. The register serves 200 a page, and two pages
#: cover all but the most prolific candidate in a hiring corpus.
#:
#: Reading the list once is the difference between one request and twenty. OpenAlex meters a free
#: daily allowance -- a few hundred requests -- and the old shape spent one on the most-cited
#: works, another on the most recent, another on retractions, and one on *every* title the CV
#: claimed. That is seventeen requests for one candidate, six candidates a day, and a batch that
#: died half way down the list. Everything those requests asked for is in this one list.
WORKS_PER_PAGE = 200
MOST_WORKS_READ = 400


def works_of(
    identifier: str,
    *,
    mailto: str = DEFAULT_MAILTO,
    fetch: Fetcher = fetch_json,
    most: int = MOST_WORKS_READ,
) -> Output:
    """Everything the register lists for one author, in as few requests as it can be had.

    Ordered by citation count as it arrives, which costs nothing and means the first page is the
    part a reviewer cares about even when a very long list is cut short.
    """
    if not (valid_orcid(identifier) or identifier.upper().startswith("A")):
        return Output()
    read: list[Publication] = []
    cursor, total, complete = "*", 0, True
    while cursor and len(read) < most:
        url = f"{OPENALEX_WORKS}?" + urllib.parse.urlencode(
            {
                "filter": as_author(identifier),
                "sort": "cited_by_count:desc",
                "per-page": min(WORKS_PER_PAGE, most - len(read)),
                "select": WORK_FIELDS,
                "cursor": cursor,
                "mailto": mailto,
            }
        )
        try:
            payload = fetch(url)
        except BudgetSpent:
            # Not a page that failed: the allowance is gone, and the caller has a batch to stop.
            raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ScholarUnavailable) as exc:
            if read:
                # A page in hand is worth keeping. Marked incomplete so nothing downstream counts
                # on it, but a reviewer still sees the work rather than an empty panel.
                logger.warning("only part of the works of %s could be read: %s", identifier, exc)
                return Output(works=tuple(read), author=identifier, total=total, complete=False)
            raise ScholarUnavailable(f"{UNREACHABLE} for the works of {identifier}: {exc}") from exc
        results = payload.get("results") or []
        read.extend(_publication(work, identifier) for work in results)
        meta = payload.get("meta") or {}
        total = int(meta.get("count") or 0) or total
        cursor = (meta.get("next_cursor") or "") if results else ""
    if total > len(read):
        complete = False
    return Output(works=tuple(read), author=identifier, total=total or len(read), complete=complete)


def most_cited(works: Sequence[Publication], limit: int) -> tuple[Publication, ...]:
    """The works the field itself found worth building on, best first."""
    return tuple(sorted(works, key=lambda work: work.citations, reverse=True)[:limit])


def newest(works: Sequence[Publication], limit: int) -> tuple[Publication, ...]:
    """The most recent works. Dated ones first: an undated row cannot be called anybody's latest."""
    ranked = sorted(works, key=lambda work: (work.date or str(work.year or ""), work.year or 0), reverse=True)
    return tuple(ranked[:limit])


def chosen_from(output: Output, limit: int) -> tuple[tuple[Publication, ...], str]:
    """`limit` works and how they were picked, read off a list already in hand.

    The same judgement `works_for` makes against the network, made locally: most cited where
    anything is cited, most recent where nothing is, and honest about it where neither holds.
    """
    if not output.works or limit < 1:
        return (), BY_CITATIONS
    best = most_cited(output.works, limit)
    if best and best[0].citations:
        return best, BY_CITATIONS
    recent = newest(output.works, limit)
    if not any(work.year for work in recent):
        # The register dated none of it. Calling an arbitrary slice "their most recent" would be
        # inventing a fact about an early-career candidate to fill a field in.
        return recent, UNORDERED
    if not output.complete:
        # The list was cut short, and cut short by citation count -- so the newest work of all may
        # be in the part nobody read. Which of these is really their latest is not known here.
        return recent, UNORDERED
    return recent, BY_RECENCY


def works_for(
    orcid: str, *, limit: int = 3, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json
) -> tuple[tuple[Publication, ...], str]:
    """This author's most-cited works, and how they were chosen.

    Most cited first, because that is the work the field itself found worth building on. When none
    of it has been cited at all -- an early career, or a year's worth of preprints -- citations rank
    nothing, and the honest fallback is the most recent, which at least says what they are working
    on now. Which of the two happened is returned alongside, since a reviewer reading three titles
    should know whether they are looking at somebody's best work or merely their latest.

    Both orderings come off one reading of the list. Asking the register to sort it twice cost a
    second request to rearrange three rows already in hand.
    """
    if limit < 1:
        return (), BY_CITATIONS
    return chosen_from(works_of(orcid, mailto=mailto, fetch=fetch), limit)


def _works(orcid: str, *, sort: str, limit: int, mailto: str, fetch: Fetcher) -> tuple[Publication, ...]:
    url = f"{OPENALEX_WORKS}?" + urllib.parse.urlencode(
        {
            "filter": as_author(orcid),
            "sort": sort,
            "per-page": limit,
            "select": WORK_FIELDS,
            "mailto": mailto,
        }
    )
    try:
        payload = fetch(url)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise ScholarUnavailable(f"{UNREACHABLE} for the works of {orcid}: {exc}") from exc
    return tuple(_publication(work, orcid) for work in (payload.get("results") or []))


def author_record(
    author: str, name: str | None, *, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json
) -> ScholarRecord | None:
    """The profile behind an author id, held to the same name check an ORCID's profile is.

    The id was earned by two of the candidate's own claims, which is strong -- and the name check
    stays anyway, because the cost of it is nothing and the cost of skipping it is the whole
    doctrine of this module.
    """
    found = _one_author(author, mailto=mailto, fetch=fetch)
    if not found or not names_agree(name, found.get("display_name")):
        return None
    return _record_from(found, author)


def published_for(
    text: str,
    name: str | None = None,
    *,
    limit: int = 3,
    author: str = "",
    also_known_as: str = "",
    mailto: str = DEFAULT_MAILTO,
    fetch: Fetcher = fetch_json,
    known: Output | None = None,
) -> Published | None:
    """What this candidate has published, if the CV names an ORCID that is theirs.

    The identity rule is the one this whole module is built on and is not relaxed here: the ORCID
    comes off the CV, the profile behind it has to be named like the candidate, and nothing is
    looked up by name. Attributing somebody else's papers to a candidate would be worse than
    attributing somebody else's h-index, which is the mistake this module already exists to avoid.
    """
    asked_already = False
    if author and known is not None and known.works and known.author == author:
        # Called back with an author their own claims earned, and their works already in hand. The
        # ORCID on the CV was read and weighed on the way here; reading it again to reach the same
        # conclusion is the whole first pass repeated.
        settled = author_record(author, also_known_as or name, mailto=mailto, fetch=fetch)
        if settled is not None:
            return _dossier(settled, known, limit, mailto=mailto, fetch=fetch)
        # Asked and answered: that author is not named like this candidate, under either name. The
        # ORCID on the CV is what is left, and the block below must not ask the same question again.
        asked_already = True
    record = for_text(text, name, mailto=mailto, fetch=fetch)
    if not asked_already and author and (record is None or (record.author_id and record.author_id != author)):
        # Either the CV named no ORCID the register knows, or it named one that belongs to a
        # different author than the candidate's own papers do. The second is the more important
        # case: an ORCID is something a person typed, and two of their papers carrying the same
        # author in the register is something the register itself attests. Where the two disagree,
        # the evidence wins -- otherwise a reviewer is shown this candidate's verified papers
        # beside a stranger's citation total.
        # Checked against the byline their own claims recognised, where there is one. The CV says
        # Ahmed Ammar and the register says Ahmed Kubba; holding this profile to the CV header
        # would reject the very author six of their own listed papers just identified.
        instead = author_record(author, also_known_as or name, mailto=mailto, fetch=fetch)
        if instead is not None:
            if record is not None:
                logger.info(
                    "the ORCID on this CV names author %s and their own claimed papers name %s; using the claims",
                    record.author_id,
                    author,
                )
            record = instead
    if record is None:
        return None
    if known is not None and known.works and known.author == record.orcid:
        # Already read, for this same author, by whoever identified them. Fetching it again is a
        # list query spent to receive what the caller is holding.
        return _dossier(record, known, limit, mailto=mailto, fetch=fetch)
    try:
        output = works_of(record.orcid, mailto=mailto, fetch=fetch)
    except BudgetSpent:
        # The works are the section. A register that stopped answering for a moment leaves a
        # dossier thinner than it should be; an allowance that has run out would leave every
        # remaining candidate in a batch that way, and a re-run would write those over dossiers
        # that had the works in them. The caller is told, and stops.
        raise
    except ScholarUnavailable as exc:
        # The profile is in hand and says how much they have published and how often it is cited.
        # Losing that because the works list would not come back would report a published author
        # as an unpublished one.
        logger.warning("could not read the works of %s: %s", record.orcid, exc)
        output = Output()
    return _dossier(record, output, limit, mailto=mailto, fetch=fetch)


def _dossier(record: ScholarRecord, output: Output, limit: int, *, mailto: str, fetch: Fetcher) -> Published:
    """A profile and a list of works, read into the sections a reviewer is shown."""
    top, ranked_by = chosen_from(output, limit)
    return Published(
        record=record,
        top=top,
        ranked_by=ranked_by,
        trajectory=_shape_of(record, record.orcid, output, mailto=mailto, fetch=fetch),
        output=output,
    )


def trajectory_for(
    orcid: str, *, mailto: str = DEFAULT_MAILTO, fetch: Fetcher = fetch_json, output: Output | None = None
) -> Trajectory:
    """How this author's output has run over the years, what it is about, and what was retracted."""
    if not (valid_orcid(orcid) or orcid.upper().startswith("A")):
        return Trajectory()
    record = _record_from(_one_author(orcid, mailto=mailto, fetch=fetch), orcid)
    return shape_of(record, orcid, output=output, mailto=mailto, fetch=fetch)


def shape_of(
    record: ScholarRecord,
    orcid: str,
    *,
    output: Output | None = None,
    mailto: str = DEFAULT_MAILTO,
    fetch: Fetcher = fetch_json,
) -> Trajectory:
    """The same trajectory, built from a profile and a works list the caller already has.

    Nothing here is fetched twice. The years and the subjects came off the profile request that
    identified the candidate; the retractions are read out of their works rather than asked for
    separately, because a work that was withdrawn says so in the list like every other fact.
    """
    withdrawn: tuple[Publication, ...] = ()
    retracted: int | None = None
    if output is not None and not output.works and output.author:
        # The register answered about this author and listed nothing. Nothing published is nothing
        # retracted, and asking a second time cannot make that more true.
        return Trajectory(by_year=record.by_year, topics=record.topics, retracted=0)
    if output is not None and not output.works:
        # Nothing was read at all -- the works request failed. A retraction request is the same
        # register, moments later, and "not known" is the honest answer either way.
        return Trajectory(by_year=record.by_year, topics=record.topics)
    if output is not None and output.works:
        marked = [work for work in output.works if work.retracted]
        withdrawn = newest(marked, RETRACTIONS_NAMED)
        # Only a fact about the whole career if the whole career was read. On a truncated list
        # "2 retracted" would be a statement about the first four hundred works wearing the
        # clothes of one about the person, so that case falls through to asking outright.
        retracted = len(marked) if output.complete else None
    if retracted is None:
        try:
            retracted, withdrawn = _retracted(orcid, mailto=mailto, fetch=fetch)
        except ScholarUnavailable as exc:
            # Softly, including when the allowance is what ran out: this is a top-up on a list
            # already read, and `retracted = None` says "not known", which is true and is shown.
            # Only the retraction question failed. The shape of the career and what it is about are
            # already in hand, and throwing them away would lose the most of this for the least of
            # it. What is not known stays unknown -- `retracted` is None, not zero.
            logger.warning("could not check retractions for %s: %s", orcid, exc)
            retracted = None
    return Trajectory(
        by_year=record.by_year,
        topics=record.topics,
        retracted=retracted,
        retracted_works=withdrawn,
    )


def _shape_of(record: ScholarRecord, orcid: str, output: Output, *, mailto: str, fetch: Fetcher) -> Trajectory:
    """The trajectory, or an empty one when the register stopped answering part-way.

    The works are the expensive part and are already in hand by the time this runs: losing the
    shape of a career because a follow-up request timed out would throw away a whole section over
    the least of its parts.
    """
    try:
        return shape_of(record, orcid, output=output, mailto=mailto, fetch=fetch)
    except ScholarUnavailable as exc:
        logger.warning("no trajectory for %s: %s", orcid, exc)
        return Trajectory()


#: How many retracted works are named. Enough to see whether they came from one volume or a career.
RETRACTIONS_NAMED = 5


def _retracted(orcid: str, *, mailto: str, fetch: Fetcher) -> tuple[int, tuple[Publication, ...]]:
    """How many of this author's works the register marks as retracted, and which ones.

    Asked for on its own rather than read off the works already fetched: a retraction is not going
    to be among somebody's three most-cited papers, and it is the one thing here that a reviewer
    must not miss because it happened to rank fourth.

    Named rather than only counted, because the count alone is unfair. On a real corpus the usual
    cause is a publisher withdrawing a compromised special issue in bulk, which says something about
    the venue and very little about the author -- and a reviewer shown "4 retracted" with nothing
    else will read misconduct into it. The years and titles are what let them tell the two apart.
    """
    url = f"{OPENALEX_WORKS}?" + urllib.parse.urlencode(
        {
            "filter": f"{as_author(orcid)},is_retracted:true",
            "sort": "publication_date:desc",
            "per-page": RETRACTIONS_NAMED,
            "select": "title,publication_year,doi,type,primary_location,authorships",
            "mailto": mailto,
        }
    )
    try:
        payload = fetch(url)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise ScholarUnavailable(f"{UNREACHABLE} about retractions for {orcid}: {exc}") from exc
    named = tuple(_publication(work, orcid) for work in (payload.get("results") or []))
    return int((payload.get("meta") or {}).get("count") or 0), named
