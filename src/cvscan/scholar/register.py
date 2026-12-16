"""Talking to OpenAlex: this install's settings, the one request seam, and reading what comes back.

`fetch_json` is the only code in cvscan that makes an OpenAlex request; everything else is handed a
`Fetcher`, which is how tests run without the network.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .models import (
    TRAJECTORY_YEARS,
    UNREACHABLE,
    UNTITLED_WORK,
    BudgetSpent,
    Fetcher,
    Publication,
    ScholarRecord,
    ScholarUnavailable,
)

logger = logging.getLogger(__name__)


#: OpenAlex asks callers to identify themselves for the faster, politer pool.
MAILTO_FLAG = "CVSCAN_OPENALEX_MAILTO"
UNIDENTIFIED = "cvscan@example.org"


def identifying_address() -> str:
    """The address this install sends to OpenAlex, or a placeholder if nobody set one."""
    return (os.environ.get(MAILTO_FLAG) or "").strip() or UNIDENTIFIED


#: OpenAlex has metered its API since February 2026. A caller with no key is allowed 1000 credits a
#: day, reset at midnight UTC; a free key raises that to 100,000. Set `CVSCAN_OPENALEX_KEY`.
KEY_FLAG = "CVSCAN_OPENALEX_KEY"


def register_key() -> str:
    """This install's OpenAlex key, if it has one. Never logged and never stored on a record."""
    return (os.environ.get(KEY_FLAG) or "").strip()


#: Read once here so every surface -- library, API, UI, and CLI -- lands in the same pool. Only
#: the CLI used to read the variable, which left the UI's research runs identifying as nobody.
DEFAULT_MAILTO = identifying_address()
OPENALEX_AUTHORS = "https://api.openalex.org/authors"
TIMEOUT_SECONDS = 20.0

#: Set `CVSCAN_LOOKUP_H_INDEX=0` where outbound requests are not wanted -- an air-gapped host, a
#: test suite, a demo of the bundled sample corpus. The CLI has `--no-lookup-h-index` for the same
#: reason; the API and the UI have no flags to offer, so they read this.
LOOKUP_FLAG = "CVSCAN_LOOKUP_H_INDEX"


def lookup_enabled() -> bool:
    """Whether this process may ask OpenAlex about a candidate. On unless the flag forbids it."""
    return (os.environ.get(LOOKUP_FLAG) or "").strip().lower() not in {"0", "false", "no", "off"}


#: A register asked seventeen questions about one candidate will occasionally say "not so fast".
#: It is a pause, not an answer, and treating it as one loses everything the other sixteen found.
RATE_LIMIT_TRIES = 4
RATE_LIMIT_PAUSE = 2.0

#: Longest pause worth taking inside a single request. OpenAlex meters a free daily allowance and
#: answers 429 for two entirely different reasons: "you are going too fast", which passes in
#: seconds, and "today's allowance is spent", which passes at midnight UTC and arrives as a
#: `Retry-After` of eleven hours. Sleeping on the second is pointless -- and worse than pointless
#: across a batch, where every remaining request pays the full backoff before failing anyway.
LONGEST_WAIT = 60.0


def _budget_spent(exc: urllib.error.HTTPError) -> BudgetSpent | None:
    """A 429 that a pause cannot fix, told apart from one that can by how long it asks for."""
    wait = float(exc.headers.get("Retry-After") or 0)
    if wait <= LONGEST_WAIT:
        return None
    try:
        said = json.loads(exc.read() or b"{}").get("message") or ""
    except (ValueError, OSError):  # pragma: no cover - a body that will not parse says nothing
        said = ""
    return BudgetSpent(wait, said)


def fetch_json(url: str) -> dict:
    """One request to the register, waiting out a momentary rate limit rather than failing on it.

    Checking a dozen claimed titles turns one candidate into a handful of requests, and OpenAlex
    answers a burst of those with 429 often enough to matter. A short 429 is the register asking
    for a moment; the earlier code reported it as "could not reach OpenAlex" and threw away every
    claim checked before it. A long one is the daily allowance, and is raised straight away.
    """
    # Added here rather than threaded through every caller's URL, so that it is attached exactly
    # once, is absent from the URLs the tests build and assert on, and cannot be logged by any of
    # them: the seam below this line is the only code in cvscan that makes an OpenAlex request.
    if (key := register_key()) and "api_key=" not in url:
        url = f"{url}&api_key={urllib.parse.quote(key)}" if "?" in url else f"{url}?api_key={urllib.parse.quote(key)}"
    request = urllib.request.Request(url, headers={"User-Agent": f"cvscan (mailto:{DEFAULT_MAILTO})"})
    for attempt in range(RATE_LIMIT_TRIES):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            spent = _budget_spent(exc) if exc.code == 429 else None
            if spent is not None:
                raise spent from exc
            if exc.code not in {429, 503} or attempt == RATE_LIMIT_TRIES - 1:
                raise
            wait = float(exc.headers.get("Retry-After") or 0) or RATE_LIMIT_PAUSE * (2**attempt)
            logger.info("the register asked for %.0fs before the next request", wait)
            time.sleep(min(wait, LONGEST_WAIT))
    raise urllib.error.URLError("gave up after repeated rate limits")  # pragma: no cover - loop always returns


def _record_from(author: dict, identifier: str) -> ScholarRecord:
    """One author profile, read the same way whichever identifier asked for it."""
    stats = author.get("summary_stats") or {}
    institutions = author.get("last_known_institutions") or []
    counted = sorted(
        (
            (int(row.get("year") or 0), int(row.get("works_count") or 0), int(row.get("cited_by_count") or 0))
            for row in (author.get("counts_by_year") or [])
            if row.get("year")
        ),
        reverse=True,
    )
    return ScholarRecord(
        orcid=identifier,
        name=author.get("display_name") or "",
        h_index=int(stats.get("h_index") or 0),
        works=int(author.get("works_count") or 0),
        citations=int(author.get("cited_by_count") or 0),
        affiliation=(institutions[0] or {}).get("display_name") if institutions else None,
        author_id=(author.get("id") or "").rsplit("/", 1)[-1],
        by_year=tuple(counted[:TRAJECTORY_YEARS]),
        topics=tuple((one.get("display_name") or "") for one in (author.get("topics") or [])[:5]),
    )


#: What the register is asked for per work. Named rather than left to the default, because the
#: default is every field OpenAlex has -- a few hundred kilobytes per work, most of it references.
WORK_FIELDS = (
    "title,publication_year,publication_date,cited_by_count,type,doi,primary_location,authorships,"
    "abstract_inverted_index,topics,best_oa_location,is_retracted"
)
OPENALEX_WORKS = "https://api.openalex.org/works"
#: How much of an abstract is worth carrying. Long enough to say what a paper did, short enough that
#: three of them do not crowd out everything else a judge is reading.
ABSTRACT_LIMIT = 1200


def _abstract(index: dict[str, list[int]] | None) -> str:
    """OpenAlex publishes abstracts as an inverted index -- word to the positions it appears at --
    because a word list is not a reproduction of the text. Putting it back is arithmetic, not a
    licence problem, and it is the only description of the work the register carries.

    Frequently absent: a publisher that does not license abstracts leaves it null, and roughly half
    the works on a real corpus have none. That is a gap to say nothing about, not one to guess into.
    """
    if not index:
        return ""
    words = sorted((position, word) for word, positions in index.items() for position in positions)
    text = " ".join(word for _, word in words)
    return text[:ABSTRACT_LIMIT].rstrip() + ("..." if len(text) > ABSTRACT_LIMIT else "")


def _is_them(entry: dict, identifier: str) -> bool:
    """Whether this authorship is the person named by `identifier`.

    Either kind of identifier, and neither matches on an empty one. That last part is not a detail:
    the earlier version compared ORCID suffixes, and every string ends with the empty string -- so a
    work looked up without one reported its *first* author as the candidate, which on a claim check
    is the difference between "contributed to" and "led".
    """
    if not identifier:
        return False
    author = entry.get("author") or {}
    if identifier.upper().startswith("A"):
        return (author.get("id") or "").rsplit("/", 1)[-1].upper() == identifier.upper()
    return ((author.get("orcid") or "").casefold()).endswith(identifier.casefold())


def _publication(work: dict, identifier: str) -> Publication:
    source = (work.get("primary_location") or {}).get("source") or {}
    authorships = work.get("authorships") or []
    mine = [one for one in authorships if _is_them(one, identifier)]
    return Publication(
        # A row the register holds without a title is still a work it holds. Dropping it would be a
        # display decision quietly changing a factual one: whether anything of theirs is cited, and
        # which of their retractions are the most recent, are both read off this list.
        title=(work.get("title") or "").strip() or UNTITLED_WORK,
        year=work.get("publication_year"),
        citations=int(work.get("cited_by_count") or 0),
        venue=(source.get("display_name") or "").strip(),
        doi=(work.get("doi") or "").strip(),
        kind=(work.get("type") or "").strip(),
        pdf_url=((work.get("best_oa_location") or {}) or {}).get("pdf_url") or "",
        authors=len(authorships),
        position=(mine[0].get("author_position") or "") if mine else "",
        abstract=_abstract(work.get("abstract_inverted_index")),
        topics=tuple((one.get("display_name") or "") for one in (work.get("topics") or [])[:3]),
        date=(work.get("publication_date") or "").strip(),
        retracted=bool(work.get("is_retracted")),
    )


def as_author(identifier: str) -> str:
    """The register's filter for "works by this person", from either kind of identifier.

    An ORCID is what a CV states. An OpenAlex author id is what a verified claim earns: the
    candidate named a paper, the register has it, and they are in its author list -- which is the
    same standard of evidence arrived at from the other end. Both name one author to the register,
    so everything downstream takes either.
    """
    return f"author.id:{identifier}" if identifier.upper().startswith("A") else f"author.orcid:{identifier}"


def author_url(identifier: str, mailto: str) -> str:
    """Where to ask about one author, named rather than searched for.

    A filtered list and a direct lookup return the same author, and the register prices them
    differently: the list is billed against the daily allowance and the direct lookup, measured
    against the live API with nothing left to spend, is served anyway. Every profile in this module
    is known by identifier, so none of them needs to be searched for.
    """
    named = identifier if identifier.upper().startswith("A") else f"orcid:{identifier}"
    return f"{OPENALEX_AUTHORS}/{named}?" + urllib.parse.urlencode({"mailto": mailto})


def _one_author(orcid: str, *, mailto: str, fetch: Fetcher) -> dict:
    """The register's profile for one author, by whichever identifier names them."""
    named = f"ORCID {orcid}" if not orcid.upper().startswith("A") else f"author {orcid}"
    try:
        payload = fetch(author_url(orcid, mailto))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # The register knows the shape of the identifier and has nobody behind it. That is an
            # answer -- "no such author" -- and not a failure to reach anything.
            return {}
        raise ScholarUnavailable(f"{UNREACHABLE} about {named}: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        # Named for what it is: a candidate identified by their own claims has an author id here,
        # and this sentence reaches a reviewer through the dossier's list of what could not be asked.
        raise ScholarUnavailable(f"{UNREACHABLE} about {named}: {exc}") from exc
    return _sole(payload)


def _sole(payload: dict) -> dict:
    """One entity, however the register wrapped it. A direct lookup answers with the entity; the
    filtered form answers with a page containing it, and both spellings are in use here."""
    if "results" in payload:
        results = payload.get("results") or []
        return results[0] if results else {}
    return payload if payload.get("id") else {}
