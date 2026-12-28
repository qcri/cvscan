"""`cvscan retention`: periods after which personal data goes by itself (docs/retention.md).

    cvscan retention show                       the periods, and when the last runs were
    cvscan retention set records=365 chats=90   set periods (days, keep, or unset); the rest stay
    cvscan retention preview                    what a run now would remove, and what stays and why
    cvscan retention run [--dry-run]            run it now: for cron or a systemd timer
    cvscan retention runs                       past runs and their counts

The command line is the canonical runner; the API also runs it once a day.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..accounts import CLI
from ..store.retention import KIND_LABELS, SETTING_HELP, SETTINGS, Period, Preview, RetentionRefused
from .common import DEFAULT_DB, DbOption, _existing, console, errors

retention_app = typer.Typer(name="retention", help="Retention periods and the sweep.", no_args_is_help=True)


def _period(value: Period) -> str:
    if value is None:
        return "not set"
    return "keep" if value == "keep" else f"{value} days"


@retention_app.command("show")
def show(db: DbOption = Path(DEFAULT_DB)) -> None:
    """The retention periods: what each covers, and how long it is kept."""
    store = _existing(db)
    policy = store.retention_policy()
    table = Table(title=f"Retention (revision {policy.revision})")
    for column in ("Setting", "Period", "What it covers"):
        table.add_column(column)
    for name in SETTINGS:
        table.add_row(name, _period(policy.periods.get(name)), SETTING_HELP[name])
    console.print(table)
    if not policy.set_up:
        console.print(
            "[yellow]Retention has not been set up: nothing is removed by it but lapsed sign-ins and invites.[/]"
        )


@retention_app.command("set")
def set_periods(
    periods: Annotated[list[str], typer.Argument(help="name=days, name=keep or name=unset; e.g. records=365")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Set retention periods. Settings not named keep their value."""
    store = _existing(db)
    merged: dict[str, object] = {}
    for one in periods:
        name, _, value = one.partition("=")
        if not value:
            errors.print(f"[red]{one}: write it as name=days, name=keep or name=unset.[/]")
            raise typer.Exit(2)
        merged[name] = None if value == "unset" else "keep" if value == "keep" else _days(value)
    try:
        # Merged over what is stored inside the write, so another admin's change in between stays.
        saved = store.set_retention_policy(merged, actor=CLI, merge=True)
    except RetentionRefused as exc:
        errors.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    console.print(f"Saved (revision {saved.revision}).")


def _days(value: str) -> object:
    return int(value) if value.isdigit() else value  # anything else is refused by the store, with why


def _print(preview: Preview) -> None:
    if not preview.policy.set_up:
        console.print("[yellow]Retention has not been set up: only lapsed sessions and invites go.[/]")
    if not preview.groups:
        console.print("Nothing is due.")
        return
    table = Table(title=f"Due as of {preview.at[:16]}")
    for column in ("What", "Unit", "Goes", "Stays, and why"):
        table.add_column(column)
    for group in preview.groups:
        stays = "; ".join(f"{count}: {why}" for why, count in sorted(group.protected.items()))
        table.add_row(KIND_LABELS.get(group.kind, group.kind), group.unit_id or "-", str(group.due), stays or "-")
    console.print(table)


@retention_app.command("preview")
def preview(db: DbOption = Path(DEFAULT_DB)) -> None:
    """What a run now would remove, and what stays and why. Changes nothing."""
    _print(_existing(db).retention_preview())


@retention_app.command("run")
def run(
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Only say what would go.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Run the sweep now. For cron or a systemd timer; the API also runs it daily."""
    store = _existing(db)
    if dry_run:
        _print(store.retention_preview())
        return
    record = store.run_retention(actor=CLI, trigger="cli")
    if isinstance(record, Preview):  # not reached: only a dry run returns a preview
        return
    for name, count in sorted(record.counts.items()):
        console.print(f"{KIND_LABELS.get(name, name)}: {count}")
    if record.error:
        # Removed what it lists, and stopped: cron sees a failure, and the next run does the rest.
        errors.print(f"[red]The run stopped: {record.error}.[/] " + ("Removed the above." if record.counts else ""))
        raise typer.Exit(1)
    if not record.counts:
        console.print("Nothing was due.")


@retention_app.command("runs")
def runs(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Past runs, newest first."""
    table = Table()
    for column in ("Started", "How", "Revision", "Removed", "Error"):
        table.add_column(column)
    for one in _existing(db).retention_runs():
        removed = ", ".join(f"{name} {count}" for name, count in sorted(one.counts.items())) or "nothing"
        table.add_row(one.started_at[:16], one.trigger, str(one.revision), removed, one.error or "")
    console.print(table)
