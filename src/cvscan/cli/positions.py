"""`cvscan position`: draft a position from a job advert, and keep positions of one's own.

    cvscan position list                     every position, the file's and the saved, with counts
    cvscan position draft job.txt            read an advert into a position and print it
    cvscan position draft job.txt --json > p.json; edit it; cvscan position save p.json
    cvscan position show ID [--json]         one saved position
    cvscan position edit ID p.json           replace a saved position's rules
    cvscan position delete ID

The profiles file's positions are read-only here: edit the file for those (docs/positions.md).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel, ValidationError
from rich.markup import escape
from rich.table import Table

from ..drafting import Draft, DraftUnavailable
from ..models import POSITIONS, ROLE_LADDERS
from ..profiles import MOST_OF_A_JOB_DESCRIPTION, CustomPosition, Quote, SavedPosition
from ..search import ROLE_PRESETS, SearchQuery, describe_custom, for_custom, for_role
from ..services import positions as service
from .common import DEFAULT_DB, DbOption, _existing, _store, console, errors

app = typer.Typer(
    name="position",
    help="Draft a position from a job advert, and save, edit or delete positions of your own.",
    no_args_is_help=True,
)


class _PositionFile(BaseModel):
    """What `save` and `edit` read: a position, and optionally the quotes it was drafted from.

    `cvscan position draft --json` and `cvscan position show --json` both write this shape (with
    more keys, which are ignored), so either can be edited and read back.
    """

    position: CustomPosition
    evidence: list[Quote] | None = None
    job_description: str | None = None


def _read_text(path: Path) -> str:
    try:
        text = sys.stdin.read() if str(path) == "-" else path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        errors.print(f"[red]Cannot read[/] {escape(str(path))}: {escape(str(exc))}")
        raise typer.Exit(1) from None
    return text


def _read_position(path: Path) -> _PositionFile:
    text = _read_text(path)
    try:
        return _PositionFile.model_validate_json(text)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'file'}: {error['msg']}" for error in exc.errors()
        )
        errors.print(f"[red]{escape(str(path))} is not a position cvscan can use:[/] {escape(problems)}")
        raise typer.Exit(1) from None


def _print_position(position: CustomPosition, evidence: list[Quote], *, heading: str) -> None:
    quotes: dict[str, str] = {one.field: one.quote for one in evidence}
    console.print(f"[bold]{escape(position.label)}[/] [dim]{heading}[/]")
    if "label" in quotes:
        console.print(f"  [dim]title from the advert: “{escape(quotes['label'])}”[/]")
    rows: list[tuple[str, str, str | None]] = []
    if position.doctorate != "any":
        said = "a computing or mathematics doctorate" if position.doctorate == "required" else "no doctorate"
        rows.append(("doctorate", said, quotes.get("doctorate")))
    for name, value in position.more_than.set().items():
        rows.append((name, f"more than {value:g} years", quotes.get(name)))
    if not rows:
        console.print("  no requirements: everyone qualifies")
    for name, said, quote in rows:
        source = f"“{escape(quote)}”" if quote else "[yellow]set by hand, not from the advert[/]"
        console.print(f"  {name}: [bold]{escape(said)}[/]  [dim]{source}[/]")
    console.print(f"  [dim]rule: {escape(describe_custom(position))}[/]")


def draft_command(
    advert: Annotated[Path, typer.Argument(help="A text file holding the job advert, or - for standard input.")],
    save: Annotated[bool, typer.Option("--save", help="Save the draft as a position.")] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the draft as JSON, to edit and pass to `cvscan position save`.")
    ] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Read a job advert into a position: each requirement quoted from the advert. Needs a model."""
    text = _read_text(advert).strip()
    if not text:
        errors.print("[red]The advert is empty.[/]")
        raise typer.Exit(1)
    if len(text) > MOST_OF_A_JOB_DESCRIPTION:
        errors.print(f"[red]The advert is longer than {MOST_OF_A_JOB_DESCRIPTION:,} characters.[/] Trim it to the job.")
        raise typer.Exit(1)
    try:
        drafted = service.draft(text)
    except DraftUnavailable as exc:
        errors.print(f"[red]The advert could not be read:[/] {escape(str(exc))}")
        raise typer.Exit(1) from None
    if as_json:
        console.print_json(json.dumps({**drafted.model_dump(mode="json"), "job_description": text}))
    else:
        _print_draft(drafted)
    if save:
        saved = _save(_store(db), drafted.position, drafted.evidence, text)
        errors.print(f"Saved as [bold]{saved.id}[/]: `cvscan search --saved {saved.id}` shortlists for it.")


def _print_draft(drafted: Draft) -> None:
    _print_position(drafted.position, drafted.evidence, heading="(draft: check it before you use it)")
    if not drafted.verified:
        console.print("\n[bold yellow]The rules could not be checked, so none is applied.[/] Set them by hand.")
    if drafted.left_out:
        console.print("\n[bold]Read but not applied[/]")
        for left in drafted.left_out:
            quote = f"  [dim]“{escape(left.quote)}”[/]" if left.quote else ""
            console.print(f"  - {left.field}: {escape(left.rule)} -- {escape(left.reason)}{quote}")
    if drafted.not_applied:
        console.print("\n[bold]In the advert, but not something a position can hold[/] [dim](not applied)[/]")
        for one in drafted.not_applied:
            console.print(f"  - {escape(one)}")
        if drafted.not_applied_more:
            console.print(f"  [dim]and {drafted.not_applied_more} more[/]")
    if drafted.skills:
        named = escape(", ".join(drafted.skills))
        console.print(f"\n[bold]Skills named[/] [dim](`cvscan search --skill` narrows by these)[/]: {named}")
    if drafted.problems:
        console.print("\n[bold yellow]Not used[/]")
        for one in drafted.problems:
            console.print(f"  - {escape(one)}")


def _save(store, position: CustomPosition, evidence: list[Quote], job_description: str | None) -> SavedPosition:
    try:
        return service.save_position(store, position, evidence=evidence, job_description=job_description)
    except service.PositionConflict as exc:
        errors.print(f"[red]Not saved:[/] {escape(str(exc))}.")
        raise typer.Exit(1) from None


def save_command(
    file: Annotated[Path, typer.Argument(help="A position as JSON, e.g. from `cvscan position draft --json`.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Save a position from a JSON file."""
    read = _read_position(file)
    saved = _save(_store(db), read.position, read.evidence or [], read.job_description)
    console.print(f"Saved [bold]{escape(saved.position.label)}[/] as [bold]{saved.id}[/].")


def edit_command(
    position_id: Annotated[str, typer.Argument(metavar="ID", help="The saved position's id.")],
    file: Annotated[Path, typer.Argument(help="The position's new rules, as JSON (`cvscan position show ID --json`).")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Replace a saved position's rules. Its id stays."""
    read = _read_position(file)
    try:
        saved = service.update_position(
            _existing(db), position_id, read.position, evidence=read.evidence, job_description=read.job_description
        )
    except (service.PositionNotFound, service.PositionConflict) as exc:
        errors.print(f"[red]Not changed:[/] {escape(str(exc))}.")
        raise typer.Exit(1) from None
    console.print(f"Updated [bold]{saved.id}[/].")
    _print_position(saved.position, saved.evidence, heading=f"({saved.id})")


def show_command(
    position_id: Annotated[str, typer.Argument(metavar="ID", help="The saved position's id.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print it as JSON, to edit.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Print one saved position."""
    try:
        saved = service.find_position(_existing(db), position_id)
    except service.PositionNotFound as exc:
        errors.print(f"[red]{escape(str(exc))}.[/]")
        raise typer.Exit(1) from None
    if as_json:
        console.print_json(saved.model_dump_json())
        return
    _print_position(saved.position, saved.evidence, heading=f"({saved.id})")


def delete_command(
    position_id: Annotated[str, typer.Argument(metavar="ID", help="The saved position's id.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Delete a saved position. No candidate is changed."""
    try:
        service.delete_position(_existing(db), position_id)
    except service.PositionNotFound as exc:
        errors.print(f"[red]{escape(str(exc))}.[/]")
        raise typer.Exit(1) from None
    console.print(f"Deleted {position_id}.")


def list_command(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Every position: the profiles file's, then the saved ones, each with how many candidates fit."""
    store = _existing(db)
    table = Table(box=None, pad_edge=False)
    for column in ("position", "id", "from", "cvs", "rule"):
        table.add_column(column, justify="right" if column == "cvs" else "left")
    for role, position in POSITIONS.items():
        count = store.count_matching(for_role(SearchQuery(), role))
        source = f"file · {ROLE_LADDERS[role].label}"
        table.add_row(escape(position.label), role.value, source, str(count), escape(ROLE_PRESETS[role].describe()))
    for saved in store.saved_positions():
        count = store.count_matching(for_custom(SearchQuery(), saved.position))
        table.add_row(
            escape(saved.position.label), saved.id, "saved", str(count), escape(describe_custom(saved.position))
        )
    console.print(table)


for _name, _command in (
    ("list", list_command),
    ("draft", draft_command),
    ("save", save_command),
    ("show", show_command),
    ("edit", edit_command),
    ("delete", delete_command),
):
    app.command(name=_name)(_command)
