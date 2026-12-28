"""Recomputing what was derived from the CVs without re-extracting them: `rescore`, `review`, `focus`
and the ORCID lookups behind `scholar`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from ..extract import build_reviewer
from ..focus import FIELD_LABELS, FieldOfWork, Focus
from ..models import Candidate
from ..pipeline import (
    decide_fields,
    lookup_indexes,
    rescore,
)
from ..pipeline import review as run_review
from ..scholar import ScholarRecord
from ..scoring import Scorer
from ..services.settings import ScholarLookup, scholar_lookup
from ..store import Store
from .common import DEFAULT_DB, DbOption, _existing, _ingest_progress, console, errors


def rescore_cmd(
    db: DbOption = Path(DEFAULT_DB),
    lookup_h_index: Annotated[
        bool,
        typer.Option(
            "--lookup-h-index/--no-lookup-h-index",
            help="First look up the h-index of research candidates whose Featured label still hangs "
            "on one. Reaches the network; turn it off to stay offline.",
        ),
    ] = True,
    mailto: Annotated[
        str | None,
        typer.Option(envvar="CVSCAN_OPENALEX_MAILTO", help="Your address, which OpenAlex asks callers to send."),
    ] = None,
) -> None:
    """Re-run ranking lookup and scoring over stored CVs, without re-extracting."""
    store = _existing(db)
    count = rescore(store, Scorer())
    console.print(f"Rescored {count} candidate(s).")
    # After the rescore, not before: which candidates the research ladder applies to, and which bar
    # each of them is judged against, is what the rescore has just decided -- and asking first would
    # skip anyone this rescore moved onto that ladder or up a rung. Each record that lands rebuilds
    # its own candidate, so the labels settle here rather than waiting for the next rescore.
    if (lookup := scholar_lookup(wanted=lookup_h_index, mailto=mailto)) is not None:
        _look_up_indexes(store, lookup, only_missing=True)


def _look_up_indexes(store: Store, lookup: ScholarLookup, *, only_missing: bool) -> None:
    """Fill in h-indexes from the ORCIDs on the CVs, reporting each as it lands."""

    def report(candidate: Candidate, record: ScholarRecord | None) -> None:
        if record is None:
            console.print(f"  [yellow]?[/]    {candidate.display_name}: no ORCID here that OpenAlex knows")
        else:
            console.print(
                f"  [green]ok[/]   {candidate.display_name} -> h-index {record.h_index} via {record.source}, "
                f"{record.works} works [dim]({record.name}, {record.affiliation or 'no affiliation'})[/]"
            )

    tally = lookup_indexes(
        store,
        lookup,
        only_missing=only_missing,
        on_result=report,
    )
    console.print(
        f"{tally.looked_up} looked up, {tally.not_found} ORCID(s) unknown or not theirs, "
        f"{tally.no_orcid} with no ORCID on the CV."
        + (
            f" {tally.discarded} found but not kept: a record was removed while the pass ran; run it again."
            if tally.discarded
            else ""
        )
    )
    if tally.unreachable:
        # The counts above are of the candidates reached before it stopped, and the rest were never
        # asked about. Saying so is the difference between "this corpus has few published authors"
        # and "we did not get to look", which the numbers on their own cannot tell apart.
        errors.print(
            f"[yellow]Stopped early: {escape(tally.unreachable)}. The candidates after that point "
            f"were not checked -- run this again when the register is back.[/]"
        )


def review(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Write the assessment and interview questions for CVs that have none."""
    finish = build_reviewer()
    if finish is None:
        errors.print("[red]Reviews are disabled (CVSCAN_ANALYSIS=0).[/]")
        raise typer.Exit(1)
    written = run_review(_existing(db), finish)
    console.print(f"Reviewed {written} candidate(s).")


def focus_command(
    again: Annotated[
        bool, typer.Option("--again", help="Re-decide every candidate, not only the unjudged ones.")
    ] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Decide what kind of work each candidate does, so a shortlist can exclude the kinds it is not
    hiring for.

    One small call per candidate, over the record cvscan already extracted -- no PDF is reopened.
    Judged rather than matched on words: in this corpus most people with "network" or "cloud" in a
    job title also do machine learning, and a word list throws away the half worth reading.
    """
    store = _existing(db)
    waiting = len(store.unjudged_candidates()) if not again else None
    with _ingest_progress(waiting if waiting is not None else len(list(store.iter_candidates()))) as bar:

        def report(name: str, found: Focus | None) -> None:
            if found is None:
                bar.write(f"  [yellow]could not decide[/] {escape(name)}", error=True)
            else:
                bar.write(
                    f"  {escape(name)} -> [bold]{found.field.value}[/]{' · also AI' if found.also_ai else ''}",
                    error=False,
                )
            bar.advance()

        decided, failed = decide_fields(store, again=again, on_result=report)
    counts = store.focus_counts()
    console.print(f"\n{decided} decided, {failed} could not be.")
    for field_value, count in sorted(counts.items(), key=lambda pair: -pair[1]):
        console.print(f"  {count:>4}  {FIELD_LABELS.get(FieldOfWork(field_value), field_value)}")


def scholar_command(
    db: DbOption = Path(DEFAULT_DB),
    only_missing: Annotated[
        bool,
        typer.Option(
            "--only-missing/--all",
            help="Only ask about candidates whose Featured label still hangs on an index they do "
            "not have. `--all` re-checks every research candidate, as registers catch up.",
        ),
    ] = True,
    mailto: Annotated[
        str | None,
        typer.Option(envvar="CVSCAN_OPENALEX_MAILTO", help="Your address, which OpenAlex asks callers to send."),
    ] = None,
) -> None:
    """Look up publication records by the ORCIDs written on the CVs.

    Only by ORCID. Searching by name found twenty-five profiles for one candidate -- the one at his
    own university had an h-index of 1 against a real 18, and a namesake had 30 -- so a name is not
    enough to put a number on somebody's shortlist.
    """
    # Explicit: the deployment's CVSCAN_LOOKUP_H_INDEX does not turn off a command asked for by name.
    if (lookup := scholar_lookup(mailto=mailto, explicit=True)) is not None:
        _look_up_indexes(_existing(db), lookup, only_missing=only_missing)
