"""What every command module shares: the database option, the consoles, opening the store, and the
progress bar the long batch commands print over.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskID, TextColumn, TimeRemainingColumn

from ..models import Candidate
from ..store import Store, StoreError, StoreNotFound

DEFAULT_DB = "cvscan.db"


console = Console()
errors = Console(stderr=True)


@dataclass(frozen=True, slots=True)
class _Bar:
    """A progress bar and the one way to print a line while it is running."""

    progress: Progress
    task: TaskID

    def advance(self) -> None:
        self.progress.advance(self.task)

    def write(self, line: str, *, error: bool) -> None:
        """Print one file's outcome without tearing the bar it prints over.

        A second Console writing to stderr goes straight to the terminal -- rich unwraps its own
        redirection proxy to avoid recursion -- which lands a failure on top of the bar. While the
        bar is live both streams are the same screen anyway, so its console is the right sink; with
        output piped there is no bar to protect and stderr keeps its meaning for failures.
        """
        if self.progress.console.is_terminal:
            self.progress.console.print(line)
        else:
            (errors if error else console).print(line)


@contextmanager
def _ingest_progress(total: int) -> Iterator[_Bar]:
    """A bar over the files discovered.

    Rich leaves the bar out of non-terminal output entirely, so piping `cvscan ingest` to a file
    still gives one line per CV and no control codes.
    """
    columns = (
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("files"),
        TimeRemainingColumn(),
    )
    with Progress(*columns, console=console, transient=True) as progress:
        yield _Bar(progress, progress.add_task("Extracting", total=total))


DbOption = Annotated[
    Path, typer.Option("--db", envvar="CVSCAN_DB", help="SQLite database file.", show_default=DEFAULT_DB)
]


def _store(db: Path) -> Store:
    """The database for ingestion, created if this is the first run."""
    try:
        return Store(db)
    except StoreError as exc:
        errors.print(f"[red]Cannot use[/] {db}: {exc}")
        raise typer.Exit(1) from None


def _existing(db: Path) -> Store:
    """The database for every command that reads: a missing file is the user's typo."""
    try:
        return Store(db, create=False)
    except StoreNotFound:
        errors.print(f"[red]No database at[/] {db}. Ingest some CVs first: [bold]cvscan ingest <path>[/]")
        raise typer.Exit(1) from None
    except StoreError as exc:
        errors.print(f"[red]Cannot use[/] {db}: {exc}")
        raise typer.Exit(1) from None


def _one(store: Store, who: str) -> Candidate:
    """The single candidate `who` names, or exit saying how many it matched."""
    matches = store.find(who)
    if len(matches) != 1:
        errors.print(f"[red]{who!r} matches {len(matches)} candidates; be more specific.[/]")
        raise typer.Exit(1)
    return matches[0]
