"""The per-candidate deep dives that reach the network or a model and are stored as versions:
`research`, `interview`, and `similar`, with the terminal renderers for dossiers and interviews.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from ..extract import ExtractionError
from ..interview import (
    NOT_A_TRANSCRIPT,
    Coverage,
    Interview,
    InterviewUnavailable,
)
from ..models import ROLE_LABELS, Candidate
from ..pipeline import similar_to
from ..research import (
    CLAIM_SAID,
    FIELD_LABEL,
    READING_NOTE,
    READS_AS,
    TRACK_LABELS,
    Dossier,
    FrontierFit,
    PublicationRecord,
    ResearchUnavailable,
    Track,
    describe,
    why_no_publications,
)
from ..search import Role
from ..services import interviews as interview_service
from ..services import research as research_service
from ..services.errors import (
    CandidateGone,
    NeedsConfirmation,
    NoneReadable,
    NotConfigured,
    VersionNotFound,
    VersionUnreadable,
)
from ..similar import EmbeddingUnavailable
from ..store import Store
from ..store.generation import StaleWork
from .common import DEFAULT_DB, DbOption, _existing, _one, console, errors


def similar_command(
    who: Annotated[str, typer.Argument(help="A candidate by id prefix, name or filename.")],
    limit: Annotated[int, typer.Option("--limit", "-n", help="How many to show.")] = 8,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Who else in the store is like this candidate.

    Matched on what they do rather than on how their CV reads: a profile card is built from each
    record -- field, toolkit, stage, sector, and cvscan's own analysis -- and compared as meaning,
    as shared skills, and as the shape of the career. The first run embeds the corpus; later ones
    embed only what has changed.
    """
    store = _existing(db)
    candidate = _one(store, who)
    with console.status(f"finding candidates like {candidate.display_name}...") as status:
        try:
            matches = similar_to(
                store,
                candidate,
                limit=limit,
                on_progress=lambda done, total: status.update(f"embedding {done}/{total}..."),
            ).matches
        except (EmbeddingUnavailable, StaleWork) as exc:
            errors.print(f"[red]{escape(str(exc))}[/]")
            raise typer.Exit(1) from exc
    if not matches:
        console.print(f"Nobody else in the store to compare {candidate.display_name} with.")
        raise typer.Exit(0)
    console.print(f"\n[bold]Like {escape(candidate.display_name)}[/]")
    for match in matches:
        other = match.candidate
        # Every rung they fit, not the first: a candidate who fits two would otherwise be headed
        # "Research Assistant" over a reason that says "both fit Scientist".
        rung = " / ".join(ROLE_LABELS[role] for role in other.fits_roles) or "no open position"
        console.print(
            f"\n  [bold]{escape(other.display_name)}[/] · {escape(rung)} · "
            f"{other.years_experience:.0f} yrs · {other.id[:8]}"
        )
        console.print(f"    {escape(match.why)}")
    console.print(f"\n[dim]open one with: cvscan show {matches[0].candidate.id[:8]}[/]")


def interview_command(
    who: Annotated[str, typer.Argument(help="A candidate by id prefix, name or filename.")],
    role: Annotated[
        Role | None, typer.Option("--role", help="Position to interview for. Default is the rung they fit.")
    ] = None,
    refresh: Annotated[bool, typer.Option("--refresh", help="Interview again and keep the result.")] = False,
    version: Annotated[
        int | None, typer.Option("--version", "-v", help="Show this version instead of the newest.")
    ] = None,
    delete: Annotated[int | None, typer.Option("--delete", help="Delete this version and stop.")] = None,
    versions: Annotated[bool, typer.Option("--versions", help="List every version and stop.")] = False,
    anyway: Annotated[
        bool,
        typer.Option(
            "--anyway",
            help="Run even though stored research will not read, so an older dossier or the CV alone "
            "would be used. The interview records that it was run this way.",
        ),
    ] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """A virtual interview: the questions a frontier lab would ask, answered from the record.

    Nobody is contacted and nobody is asked anything. cvscan writes the questions for the position,
    answers them from what it has already gathered about this candidate, grades the evidence behind
    each answer and gives a verdict. Stored once computed, so asking again is free.
    """
    store = _existing(db)
    candidate = _one(store, who)
    if delete is not None:
        gone = store.forget_interview(candidate.id, delete)
        console.print(f"[dim]v{delete} {'deleted' if gone else 'was not there'}[/]")
        raise typer.Exit(0 if gone else 1)
    if versions:
        listed = interview_service.interview_versions(store, candidate.id)
        if not listed:
            console.print(f"No virtual interview with {candidate.display_name} yet. `cvscan interview {who}` runs one.")
            raise typer.Exit(0)
        console.print(f"[bold]{escape(candidate.display_name)}[/]")
        for number, one in listed:
            if one is not None:
                console.print(f"  {escape(one.described)}")
            else:
                console.print(f"  v{number} · will not read")
        raise typer.Exit(0)

    try:
        interview = interview_service.read_interview(store, candidate.id, version)
    except VersionUnreadable:
        errors.print(f"[red]Version {version} is stored but will not read. Delete it with `--delete {version}`.[/]")
        raise typer.Exit(1) from None
    except VersionNotFound:
        errors.print(f"[red]No version {version} for {escape(candidate.display_name)}.[/]")
        raise typer.Exit(1) from None
    except NoneReadable:
        # Every stored version is unreadable: a fresh run is the way forward, as it always was here.
        interview = None
    if interview is None or refresh:
        interview = _interview(store, candidate, role, anyway=anyway)
    else:
        interview = interview_service.with_notices(store, candidate.id, interview, newest=version is None)
    _print_interview(candidate, interview)


def _interview(store: Store, candidate: Candidate, role: Role | None, *, anyway: bool) -> Interview:
    """Run the interview, store it as the next version, and return it as stored, with its notices."""
    basis = interview_service.interview_basis(store, candidate.id)
    if basis.warning and not anyway:
        # Refused before the model calls, as the API refuses: three calls are spent on every run,
        # and a warning printed with the result arrives after they were spent.
        errors.print(f"[red]{escape(basis.warning)}[/]")
        errors.print("[red]Run with `--anyway` to interview from what does read; the interview will say so.[/]")
        raise typer.Exit(1)
    if basis.dossier is None or basis.warning:
        # Said before the model calls rather than after: an interview from an unresearched CV rests
        # on the one source here nobody has checked, and the operator can stop and research first.
        errors.print(f"[yellow]{escape(basis.warning or basis.told)}[/]")
    with console.status(f"interviewing {candidate.display_name}..."):
        try:
            return interview_service.run_interview(store, candidate, role, confirmed=anyway)
        except NeedsConfirmation as exc:  # pragma: no cover - the store changed between the two reads
            errors.print(f"[red]{escape(exc.warning)} Run with `--anyway`.[/]")
            raise typer.Exit(1) from exc
        except (InterviewUnavailable, ExtractionError) as exc:
            errors.print(f"[red]Could not interview {candidate.display_name}: {exc}[/]")
            raise typer.Exit(1) from exc
        except CandidateGone as exc:  # pragma: no cover - the candidate was read from this store a moment ago
            errors.print(f"[red]{candidate.display_name} is no longer in the store.[/]")
            raise typer.Exit(1) from exc
        except StaleWork as exc:
            errors.print(f"[red]{escape(str(exc))}[/]")
            raise typer.Exit(1) from exc


#: How a verdict reads in a terminal.
HIRING_COLOUR = {"hire": "green", "no-hire": "yellow", "cannot-judge": "white"}
#: And how far the record went on one question.
COVERAGE_COLOUR = {"from-the-record": "green", "partly": "white", "not-in-the-record": "yellow", "withdrawn": "red"}


def _print_interview(candidate: Candidate, interview: Interview) -> None:
    """The verdict, the standing warning, then every exchange under it."""
    tint = HIRING_COLOUR.get(interview.verdict.value, "white")
    console.print(f"\n[bold]{escape(candidate.display_name)}[/] — interviewed for {escape(interview.role_label)}")
    console.print(f"[{tint}]{interview.verdict.value.upper()}[/] · {escape(interview.covered)}")
    # Before a single exchange. A reviewer who reads this as a transcript has been told a real
    # applicant said things they never said, and in a terminal there is no panel to carry the point.
    console.print(f"[dim]{escape(NOT_A_TRANSCRIPT)}[/]")
    for notice in interview.notices:
        # What is true about reading it today -- superseded or unreadable research, a renamed record,
        # a run made anyway -- as the API and the panel say it.
        console.print(f"[yellow]note:[/] {escape(notice)}")
    if interview.because:
        console.print(f"\n{escape(interview.because)}")
    if interview.caveat:
        console.print(f"[yellow]{escape(interview.caveat)}[/]")
    for one in interview.exchanges:
        state = one.state
        covered = COVERAGE_COLOUR.get(state, "yellow")
        console.print(f"\n[bold]Q{one.number}[/] [{covered}]{state}[/] · {escape(one.mark.value)}")
        # Before the question itself. This is the artefact a reviewer might read out loud, and a
        # correction printed underneath a poisoned question arrives after they have read it.
        if one.false_premise:
            console.print(
                f"  [red]this question assumes what the record does not support:[/] {escape(one.false_premise)}"
            )
        elif not one.checked:
            # An unflagged question looks exactly like one that passed the premise screen, and this
            # is a question a reviewer may go and ask.
            console.print("  [dim]nothing checked this question's premise against the record[/]")
        console.print(f"  {escape(one.ask)}")
        if one.probes:
            console.print(f"  [dim]testing: {escape(one.probes)}[/]")
        if one.because:
            console.print(f"  [dim]asked because: {escape(one.because)}[/]")
        if one.beyond_its_sources:
            console.print(f"  [red]claims what the record does not support:[/] {escape(one.beyond_its_sources)}")
        if one.withdrawn_text:
            # Never in the voice it was written in. A terminal has no expander to fold it into, so
            # the label goes first and the prose is never italicised into a quotation.
            if one.beyond_its_sources:
                why = "the grader found a claim the evidence does not support"
            elif one.withdrawn:
                # Missing provenance, not absent evidence: saying more would overstate it against
                # the candidate on the strength of a formatting failure.
                why = "no source was named for this"
            elif one.covered is Coverage.not_in_the_record:
                why = "nothing in the record for this"
            else:
                why = "nothing checked this against its sources"
            console.print(f"  [dim]{why}; not shown as an answer. What cvscan wrote: {escape(one.withdrawn_text)}[/]")
        if one.answer:
            # Safe by construction -- `_only_standing_answers` empties this for anything unverified.
            console.print(f"  [italic]{escape(one.answer)}[/]")
        if one.sources:
            console.print(f"  [dim]drawn from: {escape(' · '.join(one.sources))}[/]")
        if one.note:
            console.print(f"  [dim]{escape(one.mark.value)} — {escape(one.note)}[/]")
    for missing in interview.unavailable:
        console.print(f"\n[yellow]not gathered[/] {escape(missing)}")


def research_command(
    who: Annotated[str, typer.Argument(help="A candidate by id prefix, name or filename.")],
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Research again and keep the result as a new version.")
    ] = False,
    version: Annotated[
        int | None, typer.Option("--version", "-v", help="Show this version instead of the newest.")
    ] = None,
    delete: Annotated[int | None, typer.Option("--delete", help="Delete this version and stop.")] = None,
    versions: Annotated[bool, typer.Option("--versions", help="List every version and stop.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """What the public record says about a candidate, and how sure cvscan is that it is them.

    Explicitly asked for, never automatic: it spends search quota and reads about a real person.
    Stored once computed, so asking again is free -- `--refresh` researches afresh and keeps both,
    because a dossier is what the web said on one day rather than a fact to be corrected.
    """
    store = _existing(db)
    candidate = _one(store, who)
    if delete is not None:
        gone = store.forget_research(candidate.id, delete)
        console.print(f"[dim]v{delete} {'deleted' if gone else 'was not there'}[/]")
        raise typer.Exit(0 if gone else 1)
    if versions:
        listed = research_service.research_versions(store, candidate.id)
        if not listed:
            console.print(f"No research on {candidate.display_name} yet. `cvscan research {who}` starts it.")
            raise typer.Exit(0)
        console.print(f"[bold]{escape(candidate.display_name)}[/]")
        for number, one in listed:
            console.print(f"  {escape(describe(one)) if one is not None else f'v{number} · will not read'}")
        raise typer.Exit(0)

    try:
        dossier = research_service.read_research(store, candidate.id, version)
    except VersionUnreadable:
        # Stored but unreadable is not the same as absent, and the reviewer can act on the first.
        errors.print(
            f"[red]Version {version} is stored but will not read as a dossier. Delete it with `--delete {version}`.[/]"
        )
        raise typer.Exit(1) from None
    except VersionNotFound:
        errors.print(f"[red]No version {version} for {escape(candidate.display_name)}.[/]")
        raise typer.Exit(1) from None
    except NoneReadable as exc:
        if not refresh:
            # Rows exist and none of them read. Researching would be a lookup nobody asked for, on a
            # candidate who already has versions -- so say what is there and let the reviewer choose.
            errors.print(
                f"[red]{escape(candidate.display_name)} has {len(exc.stored)} stored version(s), none of which "
                f"will read as a dossier: {', '.join(f'v{one}' for one in exc.stored)}. Delete them with "
                f"`--delete N`, or research afresh with `--refresh`.[/]"
            )
            raise typer.Exit(1) from None
        dossier = None
    if dossier is None or refresh:
        dossier = _research(store, candidate)
    # Counted after the work and over every stored version, readable or not: a version that will not
    # parse is still one a reviewer put there, and a count that omitted it would say otherwise.
    _print_dossier(candidate, dossier, kept=len(store.research_numbers(candidate.id)))


def _research(store: Store, candidate: Candidate) -> Dossier:
    """Do the research, store it as the next version, and return it as stored."""
    with console.status(f"researching {candidate.display_name}..."):
        try:
            return research_service.run_research(store, candidate)
        except NotConfigured as exc:
            errors.print(f"[red]{exc}[/]")
            raise typer.Exit(1) from None
        except (ResearchUnavailable, ExtractionError) as exc:
            errors.print(f"[red]Could not research {candidate.display_name}: {exc}[/]")
            raise typer.Exit(1) from exc
        except CandidateGone as exc:  # pragma: no cover - the candidate was read from this store a moment ago
            errors.print(f"[red]{candidate.display_name} is no longer in the store.[/]")
            raise typer.Exit(1) from exc
        except StaleWork as exc:
            errors.print(f"[red]{escape(str(exc))}[/]")
            raise typer.Exit(1) from exc


#: How a verdict reads in a terminal: the colour carries how much weight to put on the dossier.
VERDICT_COLOUR = {"stated": "green", "corroborated": "green", "unconfirmed": "yellow", "unrelated": "red"}


def _print_dossier(candidate: Candidate, dossier: Dossier, *, kept: int) -> None:
    """One dossier in the terminal.

    Every string that came from a web page, a CV or the model goes through `escape` first: rich reads
    square brackets as markup, so a `[red]` from a hostile page would colour a reviewer's terminal
    and a `[link=...]` would put somebody else's address in it. cvscan's own markup is written here
    and stays live; nobody else's does.
    """
    colour = VERDICT_COLOUR.get(dossier.identity.value, "white")
    console.print(f"\n[bold]{escape(candidate.display_name)}[/] · research v{dossier.version}")
    console.print(f"[{colour}]{dossier.identity.value}[/] · {dossier.confidence:.0%} confident · {dossier.counted}")
    if dossier.about_a_different_name(candidate.display_name):
        errors.print(
            f"[yellow]Researched as {escape(dossier.researched_as)}, and the record now reads "
            f"{escape(candidate.display_name)}: the identity judgement below was made about the "
            f"earlier name.[/]"
        )
    if dossier.summary:
        console.print(f"\n{escape(dossier.summary)}")
    for heading, lines in (("Adds", dossier.adds), ("Disagrees with the CV", dossier.contradicts)):
        if lines:
            console.print(f"\n[bold]{heading}[/]")
            for line in lines:
                console.print(f"  · {escape(line)}")
    if dossier.github:
        account = dossier.github
        spoken = ", ".join(escape(one) for one in account.languages[:3])
        alive = f" · last push {account.last_active[:10]}" if account.last_active else ""
        console.print(
            f"\n[bold]GitHub[/] {escape(account.url)} · {account.public_repos} repos · "
            f"{account.followers} followers{f' · {spoken}' if account.languages else ''}{alive}"
        )
        for repo in account.notable:
            language = f", {escape(repo.language)}" if repo.language else ""
            console.print(f"  · {escape(repo.name)} ({repo.stars}★{language}) {escape(repo.url)}")
    if dossier.frontier:
        _print_frontier(dossier.frontier)
    if dossier.publications:
        _print_publications(dossier.publications)
    elif absent := why_no_publications(candidate, dossier):
        console.print(f"\n[bold]Published work[/]\n[dim]{escape(absent)}[/]")
    if dossier.findings:
        console.print("\n[bold]Sources[/]")
        for one in dossier.findings:
            tint = VERDICT_COLOUR.get(one.verdict.value, "white")
            console.print(f"  [{tint}]{one.verdict.value:13s}[/] {one.kind:8s} {escape(one.url)}")
            console.print(f"                {escape(one.says)}")
            if one.signals:
                console.print(f"                [dim]because: {escape('; '.join(one.signals))}[/]")
    for missing in dossier.unavailable:
        errors.print(f"[yellow]{escape(missing)}[/]")
    console.print(f"\n[dim]{kept} version(s) kept · researched {dossier.computed_at[:16].replace('T', ' ')}[/]")
    console.print(f"[dim]again: cvscan research {candidate.id[:8]} --refresh · versions: --versions[/]")


#: How a standing reads in a terminal. A retraction is the only thing here loud enough to be red.
#: What the three works under it are, in a terminal's shorter phrasing of `research.CHOSEN_HEADING`.
CHOSEN_HEADING = {
    "citations": "Their most cited",
    "recency": "Their most recent, nothing cited yet",
    "unordered": "Some of their work, nothing cited and the register would not order it",
}

STANDING_COLOUR = {
    "groundbreaking": "bright_green",
    "significant": "green",
    "solid": "white",
    "slight": "yellow",
    "too-early": "cyan",
}


#: The colour each outcome of a claim is printed in. The words are `research.CLAIM_SAID`.
CLAIM_COLOUR = {
    "verified": "green",
    "probably": "green",
    "unconfirmed": "yellow",
    "not-found": "yellow",
    "unchecked": "dim",
}


def _print_claims(record: PublicationRecord) -> None:
    """What the CV claimed, and what the register made of each claim."""
    console.print(f"\n[dim]What this CV claims — {escape(record.checked)}[/]")
    for claim in record.claims:
        colour = CLAIM_COLOUR.get(claim.outcome, "white")
        said = CLAIM_SAID.get(claim.outcome, claim.outcome)
        console.print(f"\n  [{colour}]{said}[/] {escape(claim.title)}")
        if claim.described:
            console.print(f"    [dim]{escape(claim.described)}[/]")
        if claim.authors:
            console.print(f"    [dim]the register credits: {escape(', '.join(claim.authors[:5]))}[/]")


#: Green where a lab would take the call, amber where the evidence is thin. Follows the bands.
BAR_COLOUR = {9: "green", 8: "green", 7: "green", 6: "white", 5: "white", 4: "yellow", 3: "yellow"}


def _print_frontier(fit: FrontierFit) -> None:
    """How this candidate reads against a frontier AI lab's bar, and what the score rests on."""
    console.print("\n[bold]At a frontier AI lab[/]")
    if fit.unjudgeable:
        console.print(f"[dim]not scored — {escape(fit.unjudgeable)}[/]")
        return
    score = fit.score
    tint = BAR_COLOUR.get(score or 0, "green" if (score or 0) >= 10 else "yellow")
    said = f"[{tint}]{score if score is not None else '—'}/10[/] {escape(TRACK_LABELS.get(fit.fits.value, ''))}"
    both = " · ".join(
        f"{label} {value}/10"
        for label, value in (("scientist", fit.as_scientist), ("engineer", fit.as_engineer))
        if value is not None
    )
    console.print(f"{said}{f' · {both}' if both else ''}")
    if fit.band:
        console.print(f"[dim]{escape(fit.band)}[/]")
    if fit.verdict:
        console.print(escape(fit.verdict))
    for track, scored in ((Track.scientist, fit.as_scientist), (Track.engineer, fit.as_engineer)):
        # Only beside a number that exists: reasons for a judgement nobody made are worse than none.
        supporting = fit.evidence_for(track) if scored is not None else []
        if not supporting:
            continue
        console.print(f"[dim]what the score {TRACK_LABELS[track.value]} rests on[/]")
        for one in supporting:
            console.print(f"  · {escape(one.shows)}\n    [dim]{escape(one.source)}[/]")
    for gap in fit.gaps:
        console.print(f"  [yellow]gap[/] {escape(gap)}")


def _print_publications(record: PublicationRecord) -> None:
    """What the candidate has published, and what the model made of it."""
    doubt = record.doubted
    if doubt:
        # Before the heading and before the numbers: "1,883 citations · h-index 21" under somebody's
        # name is read as an achievement on sight, long before the sentence explaining whose.
        console.print("\n[bold]The record found under that ORCID[/]")
        errors.print(f"[yellow]{escape(doubt)}[/]")
        # And no standing beside it. A record that may not be theirs must not lend them the word
        # "significant"; the reading is still printed below, where it explains itself.
        console.print(f"[dim]{escape(record.counted)}[/]")
    elif not record.top:
        # Claims only: the register has no profile for them, so there is no body of work to rate.
        console.print("\n[bold]Published work[/]")
    else:
        colour = STANDING_COLOUR.get(record.standing.value, "white")
        console.print(f"\n[bold]Published work[/] · [{colour}]{record.standing.value}[/] · {escape(record.counted)}")
    if record.retracted:
        errors.print(f"[red]{escape(record.withdrawal)}, as the register has it:[/]")
        for work in record.retracted_works:
            errors.print(f"  [red]·[/] {work.year or 'undated'} · {escape(work.title)} · {escape(work.venue)}")
    if record.assessment or record.field_note or record.concerns:
        console.print(f"\n[dim]{READING_NOTE}[/]")
    if record.assessment:
        console.print(f"\n{escape(record.assessment)}")
    if record.field_note:
        console.print(f"\n[dim]{FIELD_LABEL} —[/] {escape(record.field_note)}")
    for concern in record.concerns:
        console.print(f"  [yellow]![/] {escape(concern)}")
    if record.claims:
        _print_claims(record)
    if not record.top:
        return
    console.print(f"\n[dim]{CHOSEN_HEADING.get(record.ranked_by, 'Their work')}:[/]")
    for work in record.top:
        console.print(f"\n  [bold]{escape(work.title)}[/]")
        console.print(f"  [dim]{escape(work.described)}[/]")
        if work.did:
            console.print(f"  [dim]{READS_AS}:[/] {escape(work.did)}")
        if work.doi:
            console.print(f"  [dim]{escape(work.doi)}[/]")
