"""A GitHub account the CV names: read from the REST API, then reconciled with the findings.

The account is looked up directly rather than searched for, and because cvscan knows the CV states
it, the identity judge's finding for that page is corrected by what was found: a personal account
is `stated`, an organisation is never more than `unconfirmed`.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .handles import Handles
from .models import Finding, GitHubProfile, Repository, ResearchUnavailable, Verdict
from .text import linkable, plain

#: The GitHub REST API, versioned as its docs ask.
GITHUB_API = "https://api.github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
#: Read from the environment so it never reaches the chat agent's shell, as with the search key.
GITHUB_TOKEN_ENV = "GITHUB_TOKEN"
#: Repositories read per account, most recently pushed first.
REPOS_READ = 30
#: Repositories shown, most-starred first.
REPOS_SHOWN = 5


def github_profile(login: str, *, timeout: float = 15.0) -> GitHubProfile:
    """The public profile and repositories for a username.

    Unauthenticated GitHub allows sixty requests an hour per address, which is two accounts a
    minute and no more; a token in the environment raises it to five thousand. Either way the limit
    is reported as itself -- `ResearchUnavailable` -- because "no repositories" and "GitHub would
    not answer" mean opposite things to a reviewer.
    """
    account = _github_get(f"/users/{urllib.parse.quote(login)}", timeout=timeout)
    if not isinstance(account, dict):
        raise ResearchUnavailable(f"GitHub returned no account for {login!r}")
    repos = _github_get(
        f"/users/{urllib.parse.quote(login)}/repos?per_page={REPOS_READ}&sort=pushed&type=owner",
        timeout=timeout,
    )
    listed = repos if isinstance(repos, list) else []
    owned = [repo for repo in listed if isinstance(repo, dict) and not repo.get("fork")]
    languages: dict[str, int] = {}
    for repo in owned:
        if language := repo.get("language"):
            languages[language] = languages.get(language, 0) + 1
    notable = sorted(owned, key=lambda repo: int(repo.get("stargazers_count") or 0), reverse=True)[:REPOS_SHOWN]
    pushes = [str(repo.get("pushed_at")) for repo in owned if repo.get("pushed_at")]
    return GitHubProfile(
        login=str(account.get("login") or login),
        url=linkable(str(account.get("html_url") or f"https://github.com/{login}")),
        # An account's own free text: written by whoever owns it, shown to a reviewer, so flattened
        # here for the same reason the findings are.
        name=plain(account.get("name") or "", 120) or None,
        company=plain(account.get("company") or "", 120) or None,
        location=plain(account.get("location") or "", 120) or None,
        bio=plain(account.get("bio") or "", 400) or None,
        public_repos=int(account.get("public_repos") or 0),
        followers=int(account.get("followers") or 0),
        created_at=account.get("created_at"),
        organisation=str(account.get("type") or "User") != "User",
        languages=[plain(name, 40) for name in sorted(languages, key=lambda name: languages[name], reverse=True)],
        notable=[
            Repository(
                name=plain(str(repo.get("name") or ""), 100),
                url=linkable(str(repo.get("html_url") or "")),
                description=plain(repo.get("description") or "", 300) or None,
                language=repo.get("language"),
                stars=int(repo.get("stargazers_count") or 0),
                pushed_at=repo.get("pushed_at"),
            )
            for repo in notable
        ],
        last_active=max(pushes) if pushes else None,
    )


def _github_get(path: str, *, timeout: float) -> object:
    headers = dict(GITHUB_HEADERS)
    if token := os.environ.get(GITHUB_TOKEN_ENV):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{GITHUB_API}{path}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ResearchUnavailable(f"GitHub has no account at {path.split('/')[2]!r}") from exc
        if exc.code in {403, 429}:
            limited = "" if os.environ.get(GITHUB_TOKEN_ENV) else f" Set {GITHUB_TOKEN_ENV} to raise the limit."
            raise ResearchUnavailable(f"GitHub refused the request ({exc.code}); rate limited.{limited}") from exc
        raise ResearchUnavailable(f"GitHub returned {exc.code} for {path}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ResearchUnavailable(f"could not reach GitHub: {exc}") from exc


def _with_github(findings: list[Finding], account: GitHubProfile | None, handles: Handles) -> list[Finding]:
    """Make sure a GitHub account the CV states is in the findings, whatever the judge listed.

    The strongest evidence in the dossier is the one thing the judge did not have to infer, so it is
    not left to remember it.
    """
    if account is None:
        return findings
    page = _same_page(account.url)
    if page in {_same_page(one.url) for one in findings}:
        # The judge listed it, and cvscan knows something about this page it did not have to infer:
        # the CV names this account. That decides the verdict in both directions -- an organisation
        # is demoted however the judge read it, because anyone can link an org; a personal account
        # the CV states is `stated`, because a judge that called it merely "unconfirmed" would hold
        # a whole dossier down to fifteen per cent over the one identifier nobody had to guess at.
        return [_verified(one, account, handles) if _same_page(one.url) == page else one for one in findings]
    work = f"{account.public_repos} public repositories, {account.followers} followers" + (
        f", mostly {', '.join(account.languages[:3])}" if account.languages else ""
    )
    # An organisation the CV links is a project they were part of, not proof of who they are: the
    # account is worth showing and the verdict stays open, because anyone can link an org.
    stated = Finding(
        kind="github",
        url=account.url,
        title=f"GitHub: {account.login}",
        says=(f"A GitHub organisation, not a personal account. {work}" if account.organisation else work),
        verdict=Verdict.unconfirmed if account.organisation else Verdict.stated,
        signals=[f"the CV gives github.com/{handles.github}"],
        against=[AN_ORGANISATION] if account.organisation else [],
    )
    return [stated, *findings]


#: Said of an organisation account, wherever the finding came from.
AN_ORGANISATION = "a GitHub organisation is not a person's account"


def _verified(finding: Finding, account: GitHubProfile, handles: Handles) -> Finding:
    """The judge's finding for an account cvscan looked up itself, corrected by what it found."""
    if account.organisation:
        return _not_a_person(finding)
    if finding.verdict is Verdict.stated:
        return finding
    stated = f"the CV gives github.com/{handles.github}"
    return finding.model_copy(
        update={
            "verdict": Verdict.stated,
            "signals": [*finding.signals, stated] if stated not in finding.signals else finding.signals,
        }
    )


def _not_a_person(finding: Finding) -> Finding:
    """A finding demoted because the account behind it belongs to an organisation."""
    if finding.verdict is Verdict.unrelated:
        return finding
    return finding.model_copy(
        update={
            "verdict": Verdict.unconfirmed,
            "against": [*finding.against, AN_ORGANISATION]
            if AN_ORGANISATION not in finding.against
            else finding.against,
        }
    )


def _same_page(url: str) -> str:
    """A URL reduced to what makes it the same page, for telling one source from two.

    Case and a trailing slash are not differences a reader would recognise: `HTTPS://GitHub.com/JSmith`
    and `https://github.com/jsmith` are one account, and keeping both would show a reviewer the same
    profile twice and count it twice.
    """
    return " ".join((url or "").split()).rstrip("/").casefold()
