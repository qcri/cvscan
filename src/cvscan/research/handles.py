"""The identifiers a CV states for itself: GitHub, LinkedIn, X, ORCID and personal sites.

These are the only ties between a candidate and a page that need no judgement, so they are read
strictly -- a profile URL rather than a repository, a labelled handle rather than a bare word, and
the placeholders a CV writes where a handle would go recognised as saying nothing.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass

from ..models import Candidate
from ..scholar import orcids_in

#: A GitHub *profile* URL and nothing else: `github.com/name`, with no second path segment. A
#: repository URL is deliberately not matched -- a CV that writes "built on github.com/pallets/flask"
#: is naming a library it used, and reading `pallets` as the candidate's account is exactly the
#: match-on-somebody-else this module exists to prevent. Case-insensitive: OCR and pasted CVs
#: uppercase hosts, and losing the strongest identifier to that would fall back to weaker matching.
GITHUB_LOGIN = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/?(?![\w/-])",
    re.IGNORECASE,
)
#: The same for LinkedIn, whose public profiles all live under /in/.
LINKEDIN_PROFILE = re.compile(
    r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9\-_%]{3,100})", re.IGNORECASE
)
#: And for X, which is still twitter.com on half the CVs that mention it.
X_HANDLE = re.compile(r"(?:https?://)?(?:www\.)?(?:twitter|x)\.com/([A-Za-z0-9_]{1,15})(?:/|$)", re.IGNORECASE)
#: Paths that are a site's own pages rather than somebody's account. Casefolded before the check, so
#: `GitHub.com/Orgs/acme` is caught with the lower-case spelling.
NOT_A_HANDLE = frozenset(
    {
        "home",
        "login",
        "logout",
        "join",
        "share",
        "intent",
        "search",
        "hashtag",
        "i",
        "about",
        "in",
        "jobs",
        "orgs",
        "topics",
        "trending",
        "explore",
        "features",
        "sponsors",
        "marketplace",
        "apps",
        "collections",
        "pricing",
        "settings",
        "notifications",
        "issues",
        "pulls",
        "new",
        "blog",
        "readme",
        "enterprise",
        "security",
        "site",
        "company",
        "school",
        "showcase",
        "pub",
        "posts",
        "feed",
        "help",
    }
)


@dataclass(frozen=True, slots=True)
class Handles:
    """Identifiers the CV itself gives. These are the only ties that need no judgement."""

    github: str | None = None
    linkedin: str | None = None
    x: str | None = None
    orcid: str | None = None
    sites: tuple[str, ...] = ()

    @property
    def any(self) -> bool:
        return bool(self.github or self.linkedin or self.x or self.orcid or self.sites)


#: A handle a CV names without linking it: "GitHub: lina-k", "LinkedIn — /in/lina-marouf", "X: @lina".
#: The label is what makes this safe: a bare word is nothing, but a word a candidate wrote under
#: "GitHub" on their own CV is their account. The lookahead keeps it off a URL, which the patterns
#: above read properly rather than capturing "https" as somebody's name.
LABELLED = {
    "github": re.compile(r"github(?:\.com)?\s*[:\-\u2013]\s*@?(?!https?:)([A-Za-z0-9][A-Za-z0-9-]{0,38})", re.I),
    "linkedin": re.compile(r"linkedin(?:\.com)?\s*[:\-\u2013]\s*/?(?:in/)?@?(?!https?:)([A-Za-z0-9\-_%]{3,100})", re.I),
    "x": re.compile(r"(?:twitter|x)\s*[:\-\u2013]\s*@?(?!https?:)([A-Za-z0-9_]{1,15})", re.I),
}


def handles_in(candidate: Candidate) -> Handles:
    """The accounts a CV states, read from its links and its text.

    Both, because a CV that writes "github.com/lina-k" in a contact line often has no link recorded
    for it -- and plenty write "GitHub: lina-k" with no URL at all, which `LABELLED` picks up. An
    identifier found here is the strongest evidence in the whole module: the candidate put it on
    their own CV.
    """
    text = candidate.identifying_text
    orcids = orcids_in(text)
    return Handles(
        github=_first_handle(GITHUB_LOGIN, text) or _first_handle(LABELLED["github"], text, labelled=True),
        linkedin=_first_handle(LINKEDIN_PROFILE, text) or _first_handle(LABELLED["linkedin"], text, labelled=True),
        x=_first_handle(X_HANDLE, text) or _first_handle(LABELLED["x"], text, labelled=True),
        orcid=orcids[0] if orcids else None,
        sites=tuple(_personal_sites(candidate.cv.links or [])),
    )


#: What a CV writes where a handle would go when there is none. A labelled line is trusted, so the
#: words that mean "nothing here" have to be recognised or cvscan looks up an account called `n/a`
#: -- and, worse, stops paying for the search that would have found the real person.
#: Punctuation is stripped before the check, so one spelling covers "n/a", "N.A." and "not-provided".
#: Deliberately short: `todo`, `nope` and `xxx` are things a person might really call an account, and
#: rejecting a real handle costs the dossier its strongest evidence. A rejected handle is not the end
#: of it either -- `queries_for` puts the search back, so the person is still findable.
NO_HANDLE = frozenset(
    {
        "n",
        "na",
        "none",
        "nil",
        "null",
        "nan",
        "no",
        "notprovided",
        "notavailable",
        "unavailable",
        "tbd",
        "tba",
        "pending",
        "onrequest",
        "uponrequest",
        "notapplicable",
        "notlisted",
        "nothing",
    }
)


#: Words that only ever appear as the start of "on request", "not provided", "upon request". A URL
#: naming one of these is that account and is left alone; a *labelled* line saying "GitHub: on" is a
#: phrase that ran out of room, and looking up an account called `on` would both miss the candidate
#: and stop cvscan searching for them by name.
NO_HANDLE_ALONE = frozenset({"on", "upon", "not", "by", "to", "see", "ask", "email", "contact", "via"})


def _first_handle(pattern: re.Pattern[str], text: str, *, labelled: bool = False) -> str | None:
    """The first handle in this text that could be somebody's account.

    `labelled` for the patterns that read a bare handle after a label rather than a URL. A URL is
    unambiguous -- `github.com/not` is that account, odd as it is -- but the value after "GitHub:" is
    prose, and prose has more ways of saying nothing.
    """
    for found in pattern.finditer(text):
        handle = found.group(1)
        if handle.casefold() in NOT_A_HANDLE:
            continue
        if labelled and handle.casefold() in NO_HANDLE_ALONE:
            continue
        # Both the token and the token with the word after it: a pattern captures one token, so
        # "GitHub: on request" would otherwise be read as an account called "on".
        if _means_nothing(handle) or _means_nothing(handle + _next_word(text, found.end())):
            continue
        return handle
    return None


def _means_nothing(value: str) -> bool:
    """Whether this is what a CV writes where a handle would go when there is none."""
    return re.sub(r"[^a-z0-9]", "", value.casefold()) in NO_HANDLE


def _next_word(text: str, at: int) -> str:
    """The word after a match, for reading a two-word placeholder as the phrase it is.

    Deliberately blind to line breaks. Reading on past a newline can only ever *reject* a handle --
    the pair has to spell a placeholder to matter -- and a rejected handle is recoverable, because
    `queries_for` puts the search back and the person is still found by name. Stopping at the line
    would instead let "GitHub: not" followed by a line starting "provided" through as an account
    called `not`, and a wrong identity is the failure this module exists to avoid.
    """
    following = text[at : at + 24].lstrip()
    return following.split()[0] if following[:1].isalpha() else ""


#: Hosts whose links say nothing about the person beyond "they used this site".
NOT_PERSONAL = ("github.com", "linkedin.com", "twitter.com", "x.com", "orcid.org", "researchgate.net")


def _personal_sites(links: Iterable[str]) -> list[str]:
    """Links that might be the candidate's own page, in the order the CV gave them.

    Matched on the host, not on the URL as a string: "x.com" appears inside "alex.com", and a
    substring test threw away exactly the kind of link this is looking for -- somebody's own domain.
    """
    kept = []
    for link in links:
        if not link.startswith("http"):
            continue
        host = (urllib.parse.urlsplit(link).hostname or "").casefold()
        platform = any(host == one or host.endswith(f".{one}") for one in NOT_PERSONAL)
        if platform or host.startswith("scholar.google."):
            continue
        kept.append(link)
    return kept
