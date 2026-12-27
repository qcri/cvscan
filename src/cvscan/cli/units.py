"""`cvscan units`: the departments, labs or teams of the institution, on the server.

    cvscan units on                               turn units on, for good (today's staff keep everything)
    cvscan units list [--archived]
    cvscan units create "Physics"
    cvscan units rename Physics "Physics and Astronomy"
    cvscan units archive Physics
    cvscan units grant Physics staff@example.org  let a staff member use the unit's CV database
    cvscan units revoke Physics staff@example.org
    cvscan units everything staff@example.org --on|--off
    cvscan units add Physics someone@example.org  list someone among the unit's people
    cvscan units remove Physics someone@example.org
    cvscan units people Physics
    cvscan units file Physics ID... | --unfiled   give the unit a record of candidates
    cvscan units history [Physics]

A unit is named by its name (any case) or its id. The web app's Admin page does the same; this is
for setting units up in bulk and for when nobody can sign in. See docs/hiring.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..accounts import CLI, AccountRole, normal_email
from ..store import Store, Unit, UnitRefused
from ..workflow.units import RecordHow
from .common import DEFAULT_DB, DbOption, _store, console, errors

app = typer.Typer(name="units", help="Units: who uses which part of the CV database.", no_args_is_help=True)


def find_unit(store: Store, named: str, *, archived: bool = False) -> Unit:
    """The unit with this id or name (any case); exits with a message when there is none."""
    _on(store)
    for unit in store.units(archived=True):
        if unit.id == named or unit.name.casefold() == named.strip().casefold():
            if unit.archived_at is not None and not archived:
                errors.print(f"[red]{unit.name} is archived.[/red]")
                raise typer.Exit(1)
            return unit
    errors.print(f"[red]No unit called {named!r}. `cvscan units list` shows them.[/red]")
    raise typer.Exit(1)


def _on(store: Store) -> None:
    if not store.units_on():
        errors.print("[red]Units are off. `cvscan units on` turns them on.[/red]")
        raise typer.Exit(1)


def _account(store: Store, email: str) -> str:
    found = store.user_by_email(normal_email(email))
    if found is None:
        errors.print(f"[red]No account has the email {email}.[/red]")
        raise typer.Exit(1)
    return found[0].id


def _refused(exc: UnitRefused) -> typer.Exit:
    errors.print(f"[red]{exc}[/red]")
    return typer.Exit(1)


@app.command("on")
def turn_on(
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask to confirm.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Turn units on. Cannot be undone. Staff of today keep the whole CV database."""
    store = _store(db)
    if store.units_on():
        console.print("Units are on already.")
        return
    if not yes:
        typer.confirm(
            "Turn units on? This cannot be undone. Staff made from now on see only the units they are granted.",
            abort=True,
        )
    kept = store.turn_units_on(actor=CLI)
    console.print(f"Units are on. {kept} staff member(s) keep the whole CV database.")


@app.command("list")
def list_units(
    archived: Annotated[bool, typer.Option("--archived", help="Include archived units.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """The units, with how many candidates, staff and open cases each has."""
    store = _store(db)
    _on(store)
    counts = store.unit_counts()
    table = Table("Unit", "Records", "Staff", "People", "Open cases", "Id", title="Units")
    for unit in store.units(archived=archived):
        c = counts.get(unit.id, {"records": 0, "staff": 0, "members": 0, "open_cases": 0})
        name = unit.name + (" [dim](archived)[/dim]" if unit.archived_at else "")
        table.add_row(name, str(c["records"]), str(c["staff"]), str(c["members"]), str(c["open_cases"]), unit.id)
    console.print(table)


@app.command("create")
def create(name: Annotated[str, typer.Argument(help="The unit's name.")], db: DbOption = Path(DEFAULT_DB)) -> None:
    """Make a unit."""
    store = _store(db)
    try:
        unit = store.create_unit(name, actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"Made {unit.name} ({unit.id}).")


@app.command("rename")
def rename(unit: str, name: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """Rename a unit; its records, cases and grants stay."""
    store = _store(db)
    try:
        renamed = store.rename_unit(find_unit(store, unit).id, name, actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"Renamed to {renamed.name}.")


@app.command("archive")
def archive(unit: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """No new records, cases, templates or invites into it; its grants stop. Refused while it has open cases."""
    store = _store(db)
    try:
        done = store.archive_unit(find_unit(store, unit).id, actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"Archived {done.name}. Its records and closed cases are kept.")


@app.command("grant")
def grant(unit: str, email: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """Let a staff member use the unit's CV database."""
    store = _store(db)
    try:
        store.grant(find_unit(store, unit).id, _account(store, email), actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"{email} now uses {unit}'s CV database.")


@app.command("revoke")
def revoke(unit: str, email: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """Take the unit's CV database from a staff member."""
    store = _store(db)
    store.revoke(find_unit(store, unit, archived=True).id, _account(store, email), actor=CLI)
    console.print(f"{email} no longer uses {unit}'s CV database.")


@app.command("everything")
def everything(
    email: str,
    on: Annotated[bool, typer.Option("--on/--off", help="Give, or take, access to every unit's CV database.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Give or take a staff member's access to every unit."""
    store = _store(db)
    _on(store)
    try:
        store.set_everything(_account(store, email), on, actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"{email} {'now sees' if on else 'no longer sees'} every unit's CV database.")


@app.command("add")
def add(unit: str, email: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """List someone among the unit's people. Gives them no access."""
    store = _store(db)
    try:
        store.affiliate(find_unit(store, unit).id, _account(store, email), actor=CLI)
    except UnitRefused as exc:
        raise _refused(exc) from None
    console.print(f"{email} is among {unit}'s people.")


@app.command("remove")
def remove(unit: str, email: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """Take someone off the unit's people."""
    store = _store(db)
    store.unaffiliate(find_unit(store, unit, archived=True).id, _account(store, email), actor=CLI)
    console.print(f"{email} is no longer among {unit}'s people.")


@app.command("people")
def people(unit: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """The unit's staff and listed people."""
    store = _store(db)
    found = find_unit(store, unit, archived=True)
    # Grants stop counting once the unit is archived; admins and staff who see every unit use it anyway.
    granted = set() if found.archived_at else set(store.granted_to(found.id))
    members = set(store.unit_people(frozenset({found.id})).get(found.id, []))
    table = Table("Name", "Email", "Role", "Uses its CV database", "Listed", title=f"{found.name}: people")
    for user in store.users():
        if user.id in granted or user.id in members:
            table.add_row(
                user.name,
                user.email,
                user.role.value,
                "every unit"
                if user.role is AccountRole.ADMIN or (user.role is AccountRole.STAFF and user.all_units)
                else "yes"
                if user.id in granted
                else "",
                "yes" if user.id in members else "",
            )
    console.print(table)


@app.command("file")
def file_candidates(
    unit: str,
    ids: Annotated[list[str] | None, typer.Argument(help="Candidate ids.")] = None,
    unfiled: Annotated[
        bool, typer.Option("--unfiled", help="Every candidate no unit has a record of: the corpus from before units.")
    ] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Give the unit a record of candidates, so its staff see them."""
    store = _store(db)
    target = find_unit(store, unit)
    if bool(ids) == unfiled:
        errors.print("[red]Name candidate ids, or give --unfiled; not both.[/red]")
        raise typer.Exit(2)
    if unfiled:
        try:
            added = store.file_unfiled(target.id, actor=CLI)
        except UnitRefused as exc:
            raise _refused(exc) from None
        console.print(f"{target.name} has {added} new record(s).")
        return
    added = refused = 0
    for candidate_id in dict.fromkeys(ids or []):
        try:
            added += store.add_record(candidate_id, target.id, RecordHow.MANUAL, actor=CLI)
        except UnitRefused as exc:
            refused += 1
            errors.print(f"[yellow]{candidate_id}: {exc}[/yellow]")
    console.print(f"{target.name} has {added} new record(s).")
    if refused:
        raise typer.Exit(1)


@app.command("history")
def history(
    unit: Annotated[str | None, typer.Argument(help="One unit's history; every unit's when left out.")] = None,
    limit: Annotated[int, typer.Option(help="How many entries, newest first.")] = 50,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Who changed which unit, grant or record, and when."""
    store = _store(db)
    unit_id = find_unit(store, unit, archived=True).id if unit else None
    names = {one.id: one.name for one in store.units(archived=True)}
    people = {one.id: one.email for one in store.users()}
    table = Table("When", "Who", "What", "Unit", "Person", "Candidate", title="Unit history")
    for event in store.unit_events(unit_id, limit=limit):
        who = people.get(event.actor_id or "", event.actor_kind)
        table.add_row(
            event.at[:19].replace("T", " "),
            who,
            event.action,
            names.get(event.unit_id or "", ""),
            people.get(event.user_id or "", ""),
            event.candidate_id or "",
        )
    console.print(table)
