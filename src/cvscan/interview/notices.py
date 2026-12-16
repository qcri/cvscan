"""What is true about reading a stored interview today: renamed records, superseded or unreadable
research, and newer versions that will not read.
"""

from __future__ import annotations

from collections.abc import Sequence

from .models import Interview

#: Why a candidate has no dossier to interview from. `research_for` returns None for two entirely
#: different reasons, and only one of them is about the candidate: a reviewer told "not researched"
#: when the truth is "researched, and the row will not read" goes off and researches nobody, while
#: the version that needs deleting sits there.
NOT_RESEARCHED = (
    "This candidate has not been researched, so the answers rest on their CV alone -- no publication "
    "record, no repositories, nothing corroborated from the web."
)
RESEARCH_UNREADABLE = (
    "This candidate has been researched, but none of the stored versions will read, so the answers "
    "rest on their CV alone. Delete the unreadable version(s) and research again -- this is a fact "
    "about the stored file and not about the candidate."
)


def read_time_notices(
    interview: Interview,
    *,
    dossier_version: int = 0,
    unreadable_interviews: Sequence[int] = (),
    unreadable_research: str = "",
    named_now: str = "",
) -> list[str]:
    """Everything true about reading this interview today, for whichever surface is showing it.

    One function because the alternative was two: the API had these and the panel rebuilt a subset
    inline, so a notice stored on the document -- "this was run anyway against superseded research"
    -- travelled over the API and vanished on the page a reviewer actually reads.
    """
    notices = list(interview.notices)
    if named_now and interview.interviewed_as and interview.interviewed_as != named_now:
        notices.append(
            f"this was run as \u201c{interview.interviewed_as}\u201d and the record now reads "
            f"\u201c{named_now}\u201d; run another before relying on it"
        )
    if unreadable_research:
        notices.append(unreadable_research)
    if dossier_version > interview.from_research:
        built = (
            f"built from research v{interview.from_research}"
            if interview.from_research
            else "run before this candidate had been researched at all"
        )
        notices.append(
            f"this interview was {built}, and research v{dossier_version} is now stored; "
            "run another to use what it found"
        )
    # Only versions that will not read. Passing every stored number meant a reviewer deliberately
    # opening an older version was told the readable newer ones "nobody can see".
    if skipped := [one for one in unreadable_interviews if one > interview.version]:
        notices.append(
            f"this is version {interview.version}; "
            f"version(s) {', '.join(str(one) for one in sorted(skipped))} are stored but will not read, "
            "so a newer interview exists that nobody can see. Delete them or run another."
        )
    # Once each, in the order they were added. A run that recorded "this was run anyway against
    # superseded research" onto the document meets the same sentence recomputed from live state,
    # and a warning printed twice reads like two problems.
    return list(dict.fromkeys(notices))


def why_no_dossier(stored_versions: int) -> str:
    """Which of the two it is, from the number of versions the store holds."""
    return RESEARCH_UNREADABLE if stored_versions else NOT_RESEARCHED


def newer_research_unreadable(using: int, stored: Sequence[int]) -> str:
    """Said when a newer dossier exists and will not parse, so an older one was used instead.

    The silent fallback is the problem. Every "not-in-the-record" below is then answered against
    research that has since been superseded, and a reviewer reading those gaps as current is
    reading a state that no longer exists -- with nothing on the page to suggest otherwise.
    """
    newer = [one for one in stored if one > using]
    if not newer:
        return ""
    listed = ", ".join(f"v{one}" for one in sorted(newer))
    return (
        f"this interview used research v{using}, and the newer {listed} will not read. "
        "Delete the unreadable version(s) and research again before trusting the gaps below."
    )
