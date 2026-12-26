"""`cvscan admin`: the accounts that sign in to the web app.

    cvscan admin create --email you@example.org --name "Your Name"   the first admin (switches to accounts)
    cvscan admin list
    cvscan admin password you@example.org                            set a new password, ending all sessions
    cvscan admin history                                             who changed which account, and when

Everyone after the first admin joins by an invite link made in the web app, and a forgotten password
is normally fixed with a reset link from the People page; `password` here is for when no admin can
sign in. The password is asked
for at the prompt, or read from `CVSCAN_ADMIN_PASSWORD` for a scripted setup, never from an argument
(it would sit in the shell history and the process list).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..accounts import CLI, AccountRole, hash_password, password_problem
from ..store import EmailTaken
from .common import DEFAULT_DB, DbOption, _store, console, errors

app = typer.Typer(name="admin", help="Manage the accounts that sign in to the web app.", no_args_is_help=True)


def _new_password() -> str:
    password = os.environ.get("CVSCAN_ADMIN_PASSWORD") or typer.prompt(
        "Password", hide_input=True, confirmation_prompt=True
    )
    if problem := password_problem(password):
        errors.print(f"[red]{problem}[/red]")
        raise typer.Exit(2)
    return password


@app.command("create")
def create(
    email: Annotated[str, typer.Option(help="Their email; how they sign in.")],
    name: Annotated[str, typer.Option(help="Their name, as others will see it.")],
    role: Annotated[AccountRole, typer.Option(help="admin, staff or member.")] = AccountRole.ADMIN,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Make an account. The first one switches the install from the shared password to accounts."""
    store = _store(db)
    first = not store.has_accounts()
    if first and role is not AccountRole.ADMIN:
        errors.print("[red]The first account has to be an admin.[/red]")
        raise typer.Exit(2)
    try:
        user = store.add_user(email, name, role, hash_password(_new_password()), actor=CLI)
    except EmailTaken:
        errors.print(f"[red]{email} already has an account.[/red]")
        raise typer.Exit(1) from None
    console.print(f"Made {user.role.value} account for {user.email}.")
    if first:
        console.print(
            "This install now uses accounts: the web app asks for an email and password, and the "
            "shared CVSCAN_UI_PASSWORD no longer signs anyone in. Invite others from the People page."
        )


@app.command("list")
def list_accounts(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Everyone with an account."""
    table = Table("Email", "Name", "Role", "Active", "Since")
    for user in _store(db).users():
        table.add_row(user.email, user.name, user.role.value, "yes" if user.active else "no", user.created_at[:10])
    console.print(table)


@app.command("password")
def password(email: str, db: DbOption = Path(DEFAULT_DB)) -> None:
    """Set a new password for an account, ending every session it has."""
    store = _store(db)
    found = store.user_by_email(email)
    if found is None:
        errors.print(f"[red]No account for {email}.[/red]")
        raise typer.Exit(1)
    store.set_password(found[0].id, hash_password(_new_password()), actor=CLI)
    console.print(f"New password set for {found[0].email}; their sessions have ended.")


@app.command("history")
def history(
    limit: Annotated[int, typer.Option(help="How many changes, newest first.")] = 50,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Who changed which account, link or password, and when."""
    table = Table("When", "By", "What", "Whom", "Details")
    for event in _store(db).account_events(limit):
        by = event["actor_name"] or event["actor_kind"]
        whom = event["target_name"] or ""
        details = ", ".join(f"{key}: {value}" for key, value in event["detail"].items())
        table.add_row(str(event["at"])[:19].replace("T", " "), str(by), str(event["action"]), str(whom), details)
    console.print(table)
