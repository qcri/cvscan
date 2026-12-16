"""What the public record says about a candidate, and whether it is the same person.

A CV is one document, written by the person it is about. This module goes looking for what else is
public -- a GitHub account, a LinkedIn profile, papers, news, a personal site -- and hands a reviewer
two things: what the record adds, and how sure cvscan is that the record is about *this* candidate.

The second is the point. "Ahmed Ali, software engineer" matches thousands of people, and a dossier
that quietly attributed a stranger's repositories to a candidate would be worse than no dossier at
all. So every finding carries its own verdict and the signals behind it, an identifier the CV itself
states counts for more than a name that merely matches, and the whole dossier is a *judgement* a
reviewer can disagree with rather than a fact they have to trust.

Explicitly triggered, never on ingest: it spends search quota and reads about a real person, and
that should be somebody's decision. Persisted once computed, and versioned rather than overwritten --
a dossier is what the web said on one day, and last month's is not a mistake to be corrected.

The package is split by concern, and the types stand apart from everything that calls a model or
the network:

- `models` -- the pure data a dossier is made of (no model calls, no network, no store).
- `text` -- making strangers' text safe to store, show and quote into a prompt.
- `handles` -- the identifiers a CV states for itself.
- `github` -- the GitHub account the CV names, and its reconciliation with the findings.
- `web` -- the web search and the identity judge.
- `evidence` -- the candidate's evidence as every judge (and the virtual interview) is given it.
- `claims` -- the publications a CV claims, and checking them against the register.
- `publications` -- the register's record of their work and the judge's reading of it.
- `frontier` -- how they read against a frontier AI lab's hiring bar.
- `researcher` -- the `Researcher` that assembles a dossier, and whether research can run here.

Everything other modules import from `cvscan.research` is re-exported here, lazily: a name is loaded
from its submodule the first time it is asked for, so importing `cvscan.research.models` does not
import the modules that call a model or the network. A test that replaces a function must patch the
submodule that looks it up, not this package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .._lazy import exports

if TYPE_CHECKING:
    from .claims import Checked, ClaimsReader, check_claims, claimed_by
    from .evidence import (
        CLAIMS_UNREAD,
        TOLD_A_JUDGE,
        TOLD_A_REVIEWER,
        _claims_for_bar,
        _facts,
        _found_for_bar,
        _no_record_because,
        _published_for_bar,
        _roles,
        _unavailable,
        github_for,
        why_no_publications,
    )
    from .frontier import BAR_PROMPT, BAR_SYSTEM, NOTHING_SAID, UNSUPPORTED, BarJudge, _committed
    from .github import GITHUB_TOKEN_ENV, github_profile
    from .handles import Handles, _personal_sites, handles_in
    from .models import (
        BANDS,
        CHOSEN_HEADING,
        CLAIM_SAID,
        FIELD_LABEL,
        READING_NOTE,
        READS_AS,
        SUMMARY_FIELDS,
        TRACK_LABELS,
        VERDICT_WEIGHT,
        Attribution,
        ClaimCheck,
        ClaimedPublications,
        ClaimedWork,
        Dossier,
        Evidence,
        Finding,
        FrontierFit,
        GitHubProfile,
        Judgement,
        NoRecord,
        PublicationJudgement,
        PublicationRecord,
        Repository,
        ResearchUnavailable,
        SourceKind,
        Standing,
        Track,
        Verdict,
        Work,
        WorkNote,
        describe,
        stamp,
    )
    from .publications import (
        PUBLICATIONS_PROMPT,
        PUBLICATIONS_SYSTEM,
        PublicationsJudge,
        _only_claims,
        _profile_facts,
        assess,
    )
    from .researcher import Researcher, chosen_model, lookup_enabled, why_not_ready
    from .text import linkable, plain, quoted
    from .web import (
        MAX_QUERIES,
        PROMPT,
        SYSTEM_PROMPT,
        Judge,
        Search,
        _confidence,
        _default_search,
        _identity,
        _searched,
        queries_for,
    )


__all__ = [
    "BANDS",
    "BAR_PROMPT",
    "BAR_SYSTEM",
    "CHOSEN_HEADING",
    "CLAIMS_UNREAD",
    "CLAIM_SAID",
    "FIELD_LABEL",
    "GITHUB_TOKEN_ENV",
    "MAX_QUERIES",
    "NOTHING_SAID",
    "PROMPT",
    "PUBLICATIONS_PROMPT",
    "PUBLICATIONS_SYSTEM",
    "READING_NOTE",
    "READS_AS",
    "SUMMARY_FIELDS",
    "SYSTEM_PROMPT",
    "TOLD_A_JUDGE",
    "TOLD_A_REVIEWER",
    "TRACK_LABELS",
    "UNSUPPORTED",
    "VERDICT_WEIGHT",
    "Attribution",
    "BarJudge",
    "Checked",
    "ClaimCheck",
    "ClaimedPublications",
    "ClaimedWork",
    "ClaimsReader",
    "Dossier",
    "Evidence",
    "Finding",
    "FrontierFit",
    "GitHubProfile",
    "Handles",
    "Judge",
    "Judgement",
    "NoRecord",
    "PublicationJudgement",
    "PublicationRecord",
    "PublicationsJudge",
    "Repository",
    "ResearchUnavailable",
    "Researcher",
    "Search",
    "SourceKind",
    "Standing",
    "Track",
    "Verdict",
    "Work",
    "WorkNote",
    "_claims_for_bar",
    "_committed",
    "_confidence",
    "_default_search",
    "_facts",
    "_found_for_bar",
    "_identity",
    "_no_record_because",
    "_only_claims",
    "_personal_sites",
    "_profile_facts",
    "_published_for_bar",
    "_roles",
    "_searched",
    "_unavailable",
    "assess",
    "check_claims",
    "chosen_model",
    "claimed_by",
    "describe",
    "github_for",
    "github_profile",
    "handles_in",
    "linkable",
    "lookup_enabled",
    "plain",
    "queries_for",
    "quoted",
    "stamp",
    "why_no_publications",
    "why_not_ready",
]

__getattr__, __dir__ = exports(
    __name__,
    {
        "claims": (
            "Checked",
            "ClaimsReader",
            "check_claims",
            "claimed_by",
        ),
        "evidence": (
            "CLAIMS_UNREAD",
            "TOLD_A_JUDGE",
            "TOLD_A_REVIEWER",
            "_claims_for_bar",
            "_facts",
            "_found_for_bar",
            "_no_record_because",
            "_published_for_bar",
            "_roles",
            "_unavailable",
            "github_for",
            "why_no_publications",
        ),
        "frontier": (
            "BAR_PROMPT",
            "BAR_SYSTEM",
            "NOTHING_SAID",
            "UNSUPPORTED",
            "BarJudge",
            "_committed",
        ),
        "github": (
            "GITHUB_TOKEN_ENV",
            "github_profile",
        ),
        "handles": (
            "Handles",
            "_personal_sites",
            "handles_in",
        ),
        "models": (
            "BANDS",
            "CHOSEN_HEADING",
            "CLAIM_SAID",
            "FIELD_LABEL",
            "READING_NOTE",
            "READS_AS",
            "SUMMARY_FIELDS",
            "TRACK_LABELS",
            "VERDICT_WEIGHT",
            "Attribution",
            "ClaimCheck",
            "ClaimedPublications",
            "ClaimedWork",
            "Dossier",
            "Evidence",
            "Finding",
            "FrontierFit",
            "GitHubProfile",
            "Judgement",
            "NoRecord",
            "PublicationJudgement",
            "PublicationRecord",
            "Repository",
            "ResearchUnavailable",
            "SourceKind",
            "Standing",
            "Track",
            "Verdict",
            "Work",
            "WorkNote",
            "describe",
            "stamp",
        ),
        "publications": (
            "PUBLICATIONS_PROMPT",
            "PUBLICATIONS_SYSTEM",
            "PublicationsJudge",
            "_only_claims",
            "_profile_facts",
            "assess",
        ),
        "researcher": (
            "Researcher",
            "chosen_model",
            "lookup_enabled",
            "why_not_ready",
        ),
        "text": (
            "linkable",
            "plain",
            "quoted",
        ),
        "web": (
            "MAX_QUERIES",
            "PROMPT",
            "SYSTEM_PROMPT",
            "Judge",
            "Search",
            "_confidence",
            "_default_search",
            "_identity",
            "_searched",
            "queries_for",
        ),
    },
)
