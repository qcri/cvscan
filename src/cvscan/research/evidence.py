"""The candidate's evidence as every judge is given it, fenced and defused.

Shared by the identity judge, the publications judge, the frontier judge and the virtual interview:
the CV facts, the roles, the GitHub account, the tied web findings, what could not be reached, and
the publication record and claims. Also why a dossier has no publication record, classified once so
the reviewer's sentence and the judge's premise cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..models import Candidate
from ..scholar import ALLOWANCE_SPENT, UNREACHABLE, orcids_in
from ..scholar import LOOKUP_FLAG as SCHOLAR_FLAG
from ..scholar import lookup_enabled as scholar_lookup_enabled
from .handles import Handles
from .models import Dossier, Finding, GitHubProfile, NoRecord, PublicationRecord
from .text import linkable, quoted


def _facts(candidate: Candidate, handles: Handles) -> str:
    """The CV, as much of it as the judge needs to recognise the person elsewhere.

    Every field here was written by the applicant, and this text is quoted into prompts that fence
    their evidence off from their instructions. A degree title carrying the closing fence would end
    that block and continue as though it were the prompt, so all of it goes through `quoted`.
    """
    cv = candidate.cv
    education = [
        f"- {quoted(entry.degree, 200) or (entry.degree_level.value if entry.degree_level else 'degree')}"
        f"{f' in {quoted(entry.field_of_study, 200)}' if entry.field_of_study else ''}"
        f" at {quoted(entry.institution, 200) or 'unknown'}{f' ({entry.end_year})' if entry.end_year else ''}"
        for entry in cv.education[:6]
    ]
    experience = [
        f"- {quoted(role.title, 200) or 'role'} at {quoted(role.employer, 200) or 'unknown'} "
        f"({role.start or '?'} to {'present' if role.is_current else (role.end or '?')})"
        for role in cv.experience[:8]
    ]
    stated = [
        f"github: {quoted(handles.github, 200)}" if handles.github else "",
        f"linkedin: {quoted(handles.linkedin, 200)}" if handles.linkedin else "",
        f"x: {quoted(handles.x, 200)}" if handles.x else "",
        f"orcid: {quoted(handles.orcid, 200)}" if handles.orcid else "",
        # A URL is a string the applicant chose, and a path can spell anything at all.
        *(f"site: {quoted(site, 300)}" for site in handles.sites[:3]),
    ]
    return "\n".join(
        [
            f"Name: {quoted(cv.full_name, 200) or quoted(candidate.display_name, 200)}",
            f"Location on the CV: {quoted(cv.location, 200) or 'not stated'}",
            f"Email domain: {quoted((cv.email or '').split('@')[-1], 200) or 'not stated'}",
            f"Skills: {quoted(', '.join(cv.skills[:20]), 1000) or 'none listed'}",
            f"Publications stated: {cv.publications_count if cv.publications_count is not None else 'not stated'}",
            "Identifiers the CV itself gives:",
            *([line for line in stated if line] or ["  (none)"]),
            "Education:",
            *(education or ["  (none)"]),
            "Experience:",
            *(experience or ["  (none)"]),
        ]
    )


def github_for(account: GitHubProfile | None) -> str:
    """A GitHub account as a prompt is given it, with its fences defused.

    A repository is named and described by whoever owns it, and a bio is a free-text field: all of
    it is the applicant's writing, arriving as JSON that looked structured enough to paste in. It
    was the last block in either prompt going in raw, which is exactly how these are missed -- the
    hostile string here does not look like prose, so it does not look like something to quote.
    """
    return quoted(account.model_dump_json(indent=2), 6000) if account else "(no GitHub username on the CV)"


def _found_for_bar(findings: Sequence[Finding]) -> str:
    """What the web turned up about them, as evidence rather than as links.

    A released model, a talk, a lab page: things a CV does not always say and a register never
    holds. Quoted with its source so the judge can weigh where it came from, and marked as the
    page's own words so it is read as a claim rather than as an established fact.
    """
    if not findings:
        return "(nothing on the web was tied to this candidate)"
    # Defused here rather than relying on `_cleaned`, which runs on the way to the store: these
    # findings reach the judge straight off the identity pass, and a page whose title carries the
    # closing marker would end the quoted block and continue as instructions.
    return "\n".join(
        f"- [{quoted(one.kind, 40)}] {quoted(one.title, 300)} ({linkable(one.url) or 'no link'})"
        f"\n  the page says: {quoted(one.says, 600)}"
        for one in findings[:8]
    )


def _roles(candidate: Candidate) -> str:
    """Every role, with the two facts the extraction already decided about each.

    `ai_work` and `leads` were read off the CV when it was extracted, by a model that had the whole
    document in front of it rather than the eight-line summary the identity judge gets. They are
    the difference between "Senior Engineer at a telecoms company" and "Senior Engineer at a
    telecoms company, and the work was machine learning, and they led it" -- which is the entire
    question being asked here.
    """
    told = []
    for role in candidate.cv.experience[:12]:
        when = f"{role.start or '?'} to {'present' if role.is_current else (role.end or '?')}"
        marks = [
            "AI/ML work" if role.ai_work else ("not AI work" if role.ai_work is False else "AI? not stated"),
            "led people or a group" if role.leads else "",
            role.seniority.value if role.seniority else "",
            role.sector.value if role.sector else "",
            "internship" if role.is_internship else "",
        ]
        # Every field the candidate wrote goes through `plain`, which strips the markdown headings
        # that would otherwise let a job title forge a section of this prompt. What it cannot strip
        # is prose, which is what the quoting markers around this whole block are for.
        told.append(
            f"- {quoted(role.title, 200) or 'role'} at {quoted(role.employer, 200) or 'unknown'}"
            f" ({when})"
            f" [{', '.join(one for one in marks if one)}]"
            + (f"\n  {quoted(role.summary, 300)}" if role.summary else "")
        )
    return "\n".join(told) or "(the CV lists no roles)"


def _unavailable(unavailable: Sequence[str]) -> str:
    """What could not be checked, as quoted text rather than as prompt prose.

    These are cvscan's own sentences, and they carry the applicant's words inside them: a claimed
    publication title that could not be looked up is interpolated into the failure it caused. That
    made this the one block through which a CV could reach a scoring prompt unfenced, which is the
    whole of what the fencing exists to stop.
    """
    return "\n".join(f"- {quoted(one, 500)}" for one in unavailable) or "(everything was reachable)"


def _no_record_because(candidate: Candidate, unavailable: Sequence[str]) -> str:
    """Why there is no publication record, in the judge's voice and from the same classification
    the reviewer's explanation uses -- so the number and the sentence beside it share a premise."""
    return TOLD_A_JUDGE[_no_record(candidate, unavailable)]


def _published_for_bar(record: PublicationRecord | None, why: str = "") -> str:
    """Their published work as the bar judge is given it: the reading, and the works under it.

    An absent record arrives by several routes and they mean different things -- no identifier on
    the CV, an identifier the register holds nothing under, a deployment configured never to ask,
    a register that would not answer today. Naming the wrong one to a judge that is about to score
    somebody is how "we did not look" becomes "they have not published".
    """
    if record is None:
        return f"(no publication record. {why})" if why else "(no publication record was assembled)"
    lines = []
    if doubt := record.doubted:
        # First, and before the numbers. The reviewer's panel puts this above everything and drops
        # the standing entirely, because "1,883 citations · significant" is read as an achievement
        # long before the sentence explaining whose it might be. A judge reads in the same order.
        lines.append(f"WHOSE RECORD THIS IS -- READ THIS FIRST: {doubt}")
        lines.append("Do not score this candidate on this record's numbers unless you conclude it is theirs.")
    lines.append(record.counted)
    if record.top:
        # Only where a body of work was actually read. `_only_claims` fills in `too-early` as a
        # placeholder for a record that has no works in it at all, and handing that to a judge as
        # "standing in their own field" presents a default as a finding.
        lines.append(f"[a model's reading, not a fact] standing in their own field: {record.standing.value}")
    else:
        lines.append("no body of work was assessed, so there is no standing to report")
    if record.assessment and not doubt:
        lines.append(f"[a model's reading, not a fact] what it amounts to: {record.assessment}")
    if record.field_note:
        lines.append(f"[a model's reading, not a fact] field: {record.field_note}")
    if record.topics:
        lines.append(f"the register says they work on: {', '.join(record.topics[:5])}")
    if record.last_year:
        lines.append(f"most recent work the register holds: {record.last_year}")
    for one in record.concerns[:4]:
        lines.append(f"[a model's reading, not a fact] concern: {one}")
    for number, work in enumerate(record.top, start=1):
        where = f", {work.venue}" if work.venue else ""
        stood = f", {work.position} author of {work.authors}" if work.position else ""
        lines.append(
            f"{number}. {work.title} ({work.year or 'undated'}{where}) -- {work.citations} citations{stood}"
            # `did` is the publications judge's own note on the work, written with the abstract in
            # front of it. The dossier does not keep abstracts -- they are large and this is what
            # they were read for -- so the note is the distillation, and it is what carries here.
            + (f"\n   [a model's reading of the paper] what it did: {work.did}" if work.did else "")
        )
    return "\n".join(lines)


#: How a failure to read the CV's claimed publications says so. Recognised downstream, because
#: "we could not read them" and "there were none" are the same silence and opposite facts.
CLAIMS_UNREAD = "could not read the publications this CV claims"


def _claims_for_bar(record: PublicationRecord | None, unavailable: Sequence[str] = ()) -> str:
    """What the CV said it published and what became of each, which is evidence of two things:
    what they worked on, and how much of the CV the register could stand behind."""
    if not scholar_lookup_enabled():
        # Not read at all: the claims are found by a model and then checked against the register,
        # and this deployment does neither. "Claims none" would be a statement about the CV.
        return f"(the CV's claimed publications were not read: {SCHOLAR_FLAG} is off in this deployment)"
    if any(CLAIMS_UNREAD in one for one in unavailable):
        # The reading failed. Whatever this CV lists is still on it, and reporting the failure as
        # an empty list would take a candidate with fifteen papers and score them as having none.
        return "(the CV's claimed publications could not be read this run. This is not a statement about the CV)"
    if record is None or not record.claims:
        return "(the CV claims no publications, or none could be read off it)"
    lines = [record.checked or ""]
    for one in record.claims[:12]:
        year = f", {one.year}" if one.year else ""
        cited = f", {one.citations} citations" if one.citations else ""
        lines.append(f"- [{one.outcome}] {one.title}{year}{cited}")
    return "\n".join(line for line in lines if line)


def _no_record(candidate: Candidate, unavailable: Sequence[str]) -> NoRecord:
    """Which of the four it was.

    A refusal recorded during the run outranks everything else, including a CV with no identifier:
    it is the one cause that means the answer is *unknown* rather than absent, and it is the one a
    reviewer can do something about. The flag comes last of the three because it is read now, and
    a dossier researched while it was on says more about that run than today's configuration does.
    """
    # Both recorded refusals come before anything read from the CV or from today's configuration.
    # A dossier written while the flag was on and reopened after it was turned off would otherwise
    # be explained by a setting that had nothing to do with what happened on the day.
    if any(ALLOWANCE_SPENT in one for one in unavailable):
        return NoRecord.allowance_spent
    if any(UNREACHABLE in one for one in unavailable):
        return NoRecord.unreachable
    if not orcids_in(candidate.identifying_text):
        return NoRecord.no_identifier
    if not scholar_lookup_enabled():
        return NoRecord.never_asked
    return NoRecord.nothing_under_it


#: The same four causes in the reviewer's voice.
TOLD_A_REVIEWER: dict[NoRecord, str] = {
    NoRecord.no_identifier: (
        "No ORCID on this CV, so there is no publication record to look up. cvscan will not search "
        "a register by name: the wrong person's papers are worse than none."
    ),
    NoRecord.never_asked: f"This deployment does not look up registers ({SCHOLAR_FLAG} is off).",
    NoRecord.allowance_spent: (
        "The register was not asked: its daily allowance was spent. Research again after it resets and it will answer."
    ),
    NoRecord.unreachable: (
        "The register could not be reached when this dossier was researched, so nothing was "
        "learned either way. Research again."
    ),
    NoRecord.nothing_under_it: (
        "This dossier has no published work in it. Either the register holds nothing under the "
        "ORCID on this CV, or the dossier was researched before cvscan read publications -- "
        "research again and it will say which."
    ),
}

#: And in the voice the judge needs, which is the same premise said for somebody about to score.
TOLD_A_JUDGE: dict[NoRecord, str] = {
    NoRecord.no_identifier: (
        "Their CV names no ORCID, and cvscan will not search a register by name. Their claimed "
        "publications, below, are the evidence about what they have published."
    ),
    NoRecord.never_asked: (
        f"This deployment does not query registers ({SCHOLAR_FLAG} is off), so nothing was looked "
        "up. This is not evidence about them."
    ),
    NoRecord.allowance_spent: (
        "The register's daily allowance was spent, so it was not asked. This is not evidence about them."
    ),
    NoRecord.unreachable: (
        "The register could not be reached, so it was never asked about them. This is a fact about "
        "the network and not about the candidate; do not read it as an absence of published work."
    ),
    NoRecord.nothing_under_it: (
        "Their CV names an ORCID, and the register either holds no work under it or could not "
        "assemble one. Weigh their claimed publications below rather than reading this as silence."
    ),
}


def why_no_publications(candidate: Candidate, dossier: Dossier) -> str:
    """Why this dossier shows no published work, for a surface that would otherwise show nothing.

    Four situations render identically as an absent section and a reviewer cannot tell them apart:
    a candidate whose CV names no identifier, one whose identifier the register knows nothing
    under, a register that was not asked, and a dossier written before this section existed. The
    first is a fact about the candidate and the rest are not, and reading one as the other is how
    "no publications section" becomes "no publications".
    """
    if dossier.publications is not None:
        return ""
    return TOLD_A_REVIEWER[_no_record(candidate, dossier.unavailable)]
