"""Getting candidates into the store: `ingest` reads PDF CVs, `profile` builds one from a web search,
and `documents` attaches the non-CV papers a candidate sent.
"""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from ..accounts import CLI
from ..chat import ChatUnavailable
from ..extract import (
    DEFAULT_MAX_TOKENS,
    Backend,
    Effort,
    ExtractionError,
    build_extractor,
    without_sidecars,
)
from ..models import ROLE_LABELS, Candidate, SourcedFrom
from ..pdf import discover, document_at
from ..pipeline import (
    DEFAULT_WORKERS,
    IngestResult,
    attach_documents,
    ingest,
    unique_labels,
)
from ..services.errors import NotConfigured
from ..services.ingest import file_under
from ..services.profiles import profile_from_description
from ..services.profiles import unavailable as profile_unavailable
from ..services.settings import scholar_lookup
from ..sourcing import NothingFound
from ..store import UnitRefused
from ..workflow.units import RecordHow
from .common import DEFAULT_DB, DbOption, _existing, _ingest_progress, _one, _store, console, errors
from .units import find_unit

#: Outcomes in the order the summary reads them, worst last.
OUTCOMES = ("ingested", "unchanged", "duplicated in this batch", "not a CV", "failed")


def _outcome(result: IngestResult) -> str:
    if not result.ok:
        return "failed"
    if result.skipped is not None:
        return "not a CV"
    if result.duplicate_of is not None:
        # Not "unchanged": nothing about it was on file before this run. The user handed over the
        # same CV twice, which is worth saying plainly rather than filing under "already known".
        return "duplicated in this batch"
    return "unchanged" if result.unchanged else "ingested"


def _label_root(files: list[Path]) -> Path | None:
    """The folder to name discovered files from, so two `resume.pdf` are told apart.

    The deepest folder that contains all of them, which for one directory argument is the tree
    that was walked and for a single file is its own folder. None when the paths have nothing in
    common to be relative to (different drives, or a mix of absolute and relative), in which case
    repeats are numbered instead.
    """
    try:
        return Path(os.path.commonpath([file.parent for file in files]))
    except ValueError:
        return None


def _backend(value: str | Backend) -> Backend:
    """`--backend`, with the old name `claude` still accepted for `llm`."""
    if isinstance(value, Backend):
        return value
    try:
        return Backend(value.strip().casefold())
    except ValueError:
        raise typer.BadParameter(f"{value!r} is not one of auto, llm, sidecar") from None


def ingest_cmd(
    paths: Annotated[list[Path], typer.Argument(help="PDF files or directories to scan.")],
    db: DbOption = Path(DEFAULT_DB),
    backend: Annotated[
        Backend,
        typer.Option(
            "--backend",
            parser=_backend,
            metavar="[auto|llm|sidecar]",
            help="'auto' reuses a .cv.json sidecar when present and calls the model otherwise; "
            "'llm' always calls the model; 'sidecar' only reads sidecars and never calls one. "
            "'claude' is accepted as an old name for 'llm'.",
        ),
    ] = Backend.auto,
    model: Annotated[
        str, typer.Option(help="Model used for extraction; CVSCAN_MODEL, or the provider's own, when omitted.")
    ] = "",
    effort: Annotated[Effort, typer.Option(help="Reasoning effort.")] = Effort.medium,
    max_tokens: Annotated[
        int,
        typer.Option(
            help="Output token budget per CV. Raise it for long academic CVs, which can "
            "otherwise exhaust it and fail with a max_tokens error.",
        ),
    ] = DEFAULT_MAX_TOKENS,
    workers: Annotated[int, typer.Option(help="Concurrent extractions.")] = DEFAULT_WORKERS,
    force: Annotated[bool, typer.Option("--force", help="Re-extract files already in the database.")] = False,
    save_extractions: Annotated[
        bool, typer.Option("--save-extractions/--no-save-extractions", help="Write a .cv.json sidecar per CV.")
    ] = True,
    lookup_h_index: Annotated[
        bool,
        typer.Option(
            "--lookup-h-index/--no-lookup-h-index",
            help="Look up the h-index on OpenAlex, by the ORCID on the CV, for research candidates "
            "whose CV states none. It decides the Featured label on that ladder. Reaches the "
            "network; turn it off to stay offline.",
        ),
    ] = True,
    mailto: Annotated[
        str | None,
        typer.Option(envvar="CVSCAN_OPENALEX_MAILTO", help="Your address, which OpenAlex asks callers to send."),
    ] = None,
    unit: Annotated[
        str | None,
        typer.Option(help="With units on, the unit these CVs are for (its name or id): it gets a record of each."),
    ] = None,
) -> None:
    """Ingest one or more PDF CVs."""
    found = discover(list(paths))
    files = list(found.pdfs)
    if found.ignored:
        console.print(f"[dim]Ignoring {found.ignored} non-PDF file(s).[/]")
    if found.unreadable:
        # Not fatal -- the readable CVs are still worth ingesting -- but never silent: a folder
        # this process cannot open is usually the wrong user, and the CVs in it are missing.
        errors.print(f"[yellow]Could not read {found.unreadable} folder(s); anything inside them was skipped.[/]")
    if not files:
        errors.print("[yellow]No PDFs found.[/]")
        raise typer.Exit(1)

    extractor = build_extractor(
        backend, model=model, effort=effort.value, max_tokens=max_tokens, write_sidecars=save_extractions
    )
    if force and backend is Backend.auto:
        # `--force` means read this CV again, and a cached sidecar is the one thing that is not
        # reading it again: the extraction schema grows, and a run meant to pick up a new field
        # would otherwise reuse a file written before that field existed and quietly report
        # success. The sidecar is still *written*, so the next ordinary run reuses the new one.
        # `--backend sidecar` is unaffected: asking for the cache is asking for the cache.
        extractor = without_sidecars(extractor)

    store = _store(db)
    unit_id = ""
    if unit is not None:
        if not store.units_on():
            errors.print("[red]Units are off. `cvscan units on` turns them on.[/red]")
            raise typer.Exit(1)
        unit_id = find_unit(store, unit).id
    console.print(f"Ingesting {len(files)} PDF(s) into {db} via {backend.value}...")

    # One name per file, distinguishing `east/resume.pdf` from `west/resume.pdf`: a recursive
    # scan of a folder of applications repeats filenames, and so does an unlucky pair of arguments.
    labels = unique_labels([IngestResult(path=file) for file in files], relative_to=_label_root(files))

    def line(result: IngestResult) -> str:
        name = labels.get(result.path, result.path.name)
        if result.error:
            # Errors carry their own file reference so they stand alone for library callers.
            # The column already shows it, so strip whichever form the message used.
            detail = result.error.removeprefix(f"{result.path.name}: ").removeprefix(f"{result.path}: ")
            return f"  [red]fail[/] {name}: {detail}"
        if result.skipped is not None:
            return f"  [yellow]pass[/] {name} ({result.skipped})"
        if result.duplicate_of is not None:
            twin = labels.get(result.duplicate_of, result.duplicate_of.name)
            return f"  [dim]dup [/] {name} (same file as {twin})"
        if result.unchanged:
            return f"  [dim]skip[/] {name} (unchanged)"
        candidate = result.candidate
        # Every outcome that stores nothing returned above: a pass that is not an error, a skip, a
        # duplicate or unchanged put a candidate in the store.
        assert candidate is not None
        return (
            f"  [green]ok[/]   {name} -> {candidate.display_name} "
            f"(edu {candidate.education_score.total:.0f}, exp {candidate.experience_score.total:.0f})"
        )

    with _ingest_progress(len(files)) as bar:

        def report(result: IngestResult) -> None:
            bar.write(line(result), error=result.error is not None)
            bar.advance()

        results = ingest(
            files,
            store=store,
            extractor=extractor,
            workers=workers,
            force=force,
            # A research CV whose Featured label hangs on an h-index it does not state gets the
            # ORCID lookup here, rather than waiting for someone to remember `cvscan scholar`.
            lookup_scholar=scholar_lookup(wanted=lookup_h_index, mailto=mailto),
            on_result=report,
            unit=unit_id,
            # `--force` is how an operator reads a PDF erased on request again, deliberately.
            read_erased=force,
        )
    not_filed = False
    if unit_id:
        try:
            filed = file_under(store, results, unit_id, RecordHow.INGEST, actor=CLI)
            console.print(f"[dim]{filed} new record(s) in {unit}.[/]")
        except UnitRefused as exc:
            not_filed = True
            errors.print(f"[yellow]Read, but not filed: {exc} Use `cvscan units file` to file them.[/yellow]")

    counts = Counter(_outcome(r) for r in results)
    tally = ", ".join(f"{counts[key]} {key}" for key in OUTCOMES if counts[key])
    console.print(f"\n{tally or 'nothing to do'}. {store.count()} candidate(s) in {db}.")
    failed = counts["failed"]
    if failed or not_filed:
        raise typer.Exit(1)


#: How a tie reads in a terminal: the colour carries how much weight to put on a source.
TIE_COLOUR = {"described": "green", "corroborated": "green", "unconfirmed": "yellow", "rejected": "red"}


def profile_command(
    description: Annotated[
        str,
        typer.Argument(
            help="The person, in your own words: their name and whatever pins it down -- an "
            "employer, a university, a city, a link."
        ),
    ],
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Search again for a description already profiled, replacing it.")
    ] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Build a candidate from a description of a person, by searching the public record.

    For somebody who has not sent a CV: a referral, a name off a paper, a profile a reviewer was
    pointed at. An agent searches the web, and what it finds is composed into the same record
    cvscan reads off a CV -- scored, filterable and searchable like any other candidate, and
    marked on every surface as assembled from a search rather than read off a document.

    The description is the profile's identity: asking again with the same words shows what was
    already built, and `--refresh` searches afresh and replaces it.
    """
    if reason := profile_unavailable():
        # Before the store is opened, so a command that cannot run leaves no database file behind.
        errors.print(f"[red]{reason}[/]")
        raise typer.Exit(1)
    store = _store(db)
    with console.status("searching for them..."):
        try:
            made = profile_from_description(store, description, refresh=refresh)
        except NotConfigured as exc:  # pragma: no cover - checked above; the environment changed since
            errors.print(f"[red]{exc}[/]")
            raise typer.Exit(1) from None
        except NothingFound as exc:
            errors.print(f"[yellow]{escape(str(exc))}[/]")
            _print_what_was_seen(exc)
            raise typer.Exit(1) from exc
        except (ChatUnavailable, ExtractionError) as exc:
            errors.print(f"[red]Could not build a profile: {escape(str(exc))}[/]")
            raise typer.Exit(1) from exc
    candidate = made.candidate
    if made.already:
        console.print("[dim]Already profiled. `--refresh` searches again and replaces it.[/]")
        _print_profile(candidate)
        return
    _print_profile(candidate)
    console.print(f"\n[dim]{store.count()} candidate(s) in {db}.[/]")


def _print_what_was_seen(failure: NothingFound) -> None:
    """The sources a failed search did look at.

    A reviewer told only "nothing found" cannot tell a name nobody writes about from a name so
    common that every page was somebody else -- and those two call for different next steps.
    """
    record = failure.record
    if record is None or not record.sources:
        return
    errors.print(f"[dim]Looked at {len(record.sources)} page(s):[/]")
    for source in record.sources:
        colour = TIE_COLOUR.get(source.tie.value, "white")
        errors.print(f"  [{colour}]{source.tie.value}[/] {escape(source.title)} [dim]{escape(source.url)}[/]")


def _print_profile(candidate: Candidate) -> None:
    """A sourced profile: what it is, then what it rests on.

    Every string here came off a web page by way of a model, so it is escaped before rich sees it:
    a `[red]` on a hostile page would otherwise colour a reviewer's terminal, and a `[link=...]`
    would put somebody else's address in it.
    """
    sourced = candidate.sourced
    console.print(f"\n[bold]{escape(candidate.display_name)}[/]  [dim]{candidate.id[:12]}[/]")
    console.print("[yellow]Built from a web search. No CV was supplied.[/]")
    if sourced is None:  # pragma: no cover - only a record built elsewhere could reach this
        return
    console.print(
        f"[dim]{sourced.confidence:.0%} confident this is one person · {len(sourced.kept)} source(s) kept"
        f" · {sourced.namesakes_rejected} namesake(s) rejected[/]"
    )
    if sourced.anchors:
        console.print(f"[dim]searched against: {escape(', '.join(sourced.anchors))}[/]")
    console.print(
        f"\n[bold]Education score {candidate.education_score.total:.1f}[/]"
        f"   [bold]Experience score {candidate.experience_score.total:.1f}[/]"
        f"   [dim]{candidate.years_experience:.1f} yrs net experience"
        f" · fits {escape(' / '.join(ROLE_LABELS[r] for r in candidate.fits_roles))}[/]"
    )
    _print_sources(sourced)
    console.print(f"\n[dim]`cvscan show {candidate.id[:8]}` for the record itself.[/]")


def _print_sources(sourced: SourcedFrom) -> None:
    """Every page the profile rests on, including the ones ruled out as somebody else."""
    if sourced.sources:
        console.print("\n[bold]Sources[/]")
        for source in sourced.sources:
            colour = TIE_COLOUR.get(source.tie.value, "white")
            console.print(f"  [{colour}]{source.tie.value}[/] {escape(source.title)}")
            console.print(f"    [dim]{escape(source.url)}[/]")
            console.print(f"    [dim]{escape(source.says)}[/]")
            for signal in source.signals:
                console.print(f"    [dim]agrees: {escape(signal)}[/]")
            for against in source.against:
                console.print(f"    [dim]against: {escape(against)}[/]")
    if sourced.unsettled:
        console.print("\n[bold]Not settled[/]")
        for one in sourced.unsettled:
            console.print(f"  [yellow]-[/] {escape(one)}")


def documents_command(
    who: Annotated[str | None, typer.Argument(help="A candidate by id prefix, name or filename.")] = None,
    attach: Annotated[
        list[Path] | None, typer.Option("--attach", help="Folder to scan for documents beside each CV.")
    ] = None,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Everything a candidate sent that is not their CV: cover letters, references, transcripts.

    Held without being read. cvscan records that each document arrived and where it came from; no
    model sees it and nothing in it reaches a score. `--attach` walks a folder and attaches each
    non-CV PDF to the candidate whose CV shares its directory -- the only association cvscan will
    make, because a filename is not evidence of whose document it is.
    """
    store = _existing(db)
    if attach:
        result = attach_documents(attach, store=store)
        console.print(
            f"attached {result.attached}, already attached {result.already}"
            + (f", {result.moved} found at a new path" if result.moved else "")
            + (f", {result.ambiguous} in folders holding more than one CV" if result.ambiguous else "")
            + (f", {result.orphaned} with no CV beside them" if result.orphaned else "")
        )
        if result.vanished:
            errors.print(
                f"[yellow]{result.vanished} document(s) belong to candidates that were deleted while this ran. "
                f"They are attached to nothing; re-run this to place them if the candidates come back.[/]"
            )
        if result.linked:
            errors.print(
                f"[yellow]{result.linked} file(s) were a symlink or a second hard link, and were not attached. "
                f"A document served from such a path need not be a file anybody sent.[/]"
            )
        if result.unreadable_folders or result.unreadable_files:
            errors.print(
                f"[yellow]{result.unreadable_folders} folder(s) and {result.unreadable_files} file(s) could not "
                f"be read, so what is in them was never seen. That is a different problem from a candidate "
                f"sending nothing.[/]"
            )
        if result.unclaimed:
            errors.print(
                f"[yellow]{result.unclaimed} document(s) could not be attributed to anyone and were left "
                f"alone. Filing one applicant's references under another's record is the worse mistake.[/]"
            )
        if who is None:
            raise typer.Exit(0)
    if who is None:
        counts = store.document_counts()
        total = sum(counts.values())
        console.print(f"{total} document(s) attached across {len(counts)} candidate(s)")
        raise typer.Exit(0)
    candidate = _one(store, who)
    documents = store.documents_for(candidate.id)
    console.print(f"[bold]{escape(candidate.display_name)}[/] — {len(documents)} document(s), none of them read")
    for one in documents:
        # `stat`, not a read: listing what a candidate sent should not cost the whole folder.
        state = "" if document_at(one.source_path, one.bytes) is not None else " [yellow](cannot be read now)[/]"
        console.print(f"  {escape(one.filename)} · {one.size}{state}")
        console.print(f"    [dim]{escape(one.source_path)}[/]")
