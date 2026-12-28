"""`cvscan erase`, `cvscan erasures` and `cvscan hold`: erasure on request and legal holds, on the server.

    cvscan erase ID... [--case CASE]... [--end-cases] [--conversation ID]... [--ref REF] [--yes]
    cvscan erasures list
    cvscan erasures reapply        after restoring a backup: erase again what was erased since
    cvscan erasures collect        delete managed files nothing refers to any more
    cvscan hold list [--all]
    cvscan hold place candidate|case ID "reason"
    cvscan hold release HOLD "reason"

The command line sees everything: it is how an erasure that touches a record hidden from every admin
(a conflict, a blind role) is completed. See docs/erasure.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..accounts import CLI
from ..store import Store
from ..store.erasure import ErasurePlan, ErasureRefused, PlanChanged, ReapplyFailed
from ..store.holds import HoldRefused
from ..store.journal import JournalError
from .common import DEFAULT_DB, DbOption, _existing, console, errors

erasures_app = typer.Typer(name="erasures", help="Erasures done, and finishing them.", no_args_is_help=True)
hold_app = typer.Typer(name="hold", help="Legal holds: what nothing may delete.", no_args_is_help=True)


def _show(plan: ErasurePlan) -> None:
    table = Table(title="In scope", show_lines=False)
    for column in ("", "What", "Name", "Units", "Why"):
        table.add_column(column)
    # Ids whole, never cropped: a suggestion is added with --include and its full id.
    table.add_column("Id", overflow="fold", no_wrap=False)
    for one in plan.records:
        mark = "erase" if one.chosen else "suggested"
        what = "record" if one.present else "data of a deleted record"
        name = f"{one.name} {one.email or ''}".strip()
        table.add_row(mark, what, name, ", ".join(one.units) or "-", one.reason, one.id)
    for case in plan.cases:
        mark = "minimise" if case.chosen else "suggested"
        table.add_row(mark, f"{case.state} case", case.title, case.unit_name or "-", case.reason, case.id)
    console.print(table)
    if plan.conversations:
        console.print(f"{plan.conversations} conversation(s) listing a chosen record are deleted with it.")
    for hit in plan.incidental:
        if hit.held:
            tail = f" (conversation {hit.id}: lists someone on legal hold, so it cannot be deleted)"
        else:
            tail = f" (conversation {hit.id}: --conversation {hit.id} deletes it)" if hit.id else ""
        console.print(f"[yellow]Mentioned elsewhere, not changed:[/] {hit.count} x {hit.kind} in {hit.where}{tail}")
    for path in plan.outside_files:
        console.print(f"[yellow]Their file outside the store, not deleted:[/] {path}")
    for hold in plan.holds:
        errors.print(f"[red]On legal hold ({hold.kind}, {hold.id}, since {hold.placed_at[:10]}): refused.[/]")


def erase_command(
    candidates: Annotated[list[str] | None, typer.Argument(help="Candidate ids (full) to erase.")] = None,
    case: Annotated[list[str] | None, typer.Option("--case", help="A case to minimise (repeatable).")] = None,
    take: Annotated[
        list[str] | None, typer.Option("--include", help="A suggested record or case to add (repeatable).")
    ] = None,
    end_cases: Annotated[bool, typer.Option("--end-cases", help="End the open cases in scope (no outcome).")] = False,
    conversation: Annotated[
        list[str] | None, typer.Option("--conversation", help="A conversation that mentions them, to delete too.")
    ] = None,
    ref: Annotated[str, typer.Option("--ref", help="Your reference for the request (no names).")] = "",
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask to confirm.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Erase people on request: their records, conversations and files; their cases are minimised."""
    store = _existing(db)
    chosen = list(candidates or [])
    cases = list(case or [])
    plan = store.erasure_plan(chosen, cases)
    suggested = {one.id for one in plan.records if not one.chosen} | {one.id for one in plan.cases if not one.chosen}
    for one in take or []:
        if one not in suggested:
            errors.print(f"[red]{one} is not among the suggestions.[/]")
            raise typer.Exit(1)
        (cases if any(c.id == one for c in plan.cases) else chosen).append(one)
    plan = store.erasure_plan(chosen, cases)
    if not plan.chosen_records and not plan.chosen_cases:
        errors.print("[red]Nothing by those ids to erase.[/]")
        raise typer.Exit(1)
    _show(plan)
    if plan.holds:
        raise typer.Exit(1)
    if plan.open_cases and not end_cases:
        errors.print(f"[red]{len(plan.open_cases)} open case(s) in scope: --end-cases ends them, with no outcome.[/]")
        raise typer.Exit(1)
    if not yes:
        typer.confirm("Erase this, for good?", abort=True)
    try:
        done = store.erase(
            candidate_ids=chosen,
            case_ids=cases,
            fingerprint=plan.fingerprint,
            end_cases=plan.open_cases if end_cases else [],
            conversations=list(conversation or []),
            request_ref=ref,
            actor=CLI,
        )
    except PlanChanged:
        errors.print("[red]Something changed while you read the plan. Run the command again.[/]")
        raise typer.Exit(1) from None
    except ErasureRefused as exc:
        errors.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    console.print(
        f"Erased {done.candidates} record(s), minimised {done.cases} case(s), deleted {done.conversations} "
        f"conversation(s). Erasure {done.id}."
    )
    if done.files_pending:
        console.print(f"[yellow]{done.files_pending} file(s) could not be deleted yet: `cvscan erasures collect`.[/]")
    if done.storage_pending:
        console.print("[yellow]The database was busy; freed pages are overwritten at the next quiet moment.[/]")
    for path in done.outside_files:
        console.print(f"[yellow]Delete by hand, outside cvscan:[/] {path}")


@erasures_app.command("list")
def list_erasures(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Erasures done, newest first: counts and references only."""
    store = _existing(db)
    table = Table()
    for column in ("Id", "When", "By", "Reference", "Records", "Cases", "Conversations", "Pending"):
        table.add_column(column)
    for one in store.erasures():
        parts = [
            f"{one.files_pending} files" if one.files_pending else "",
            "storage" if one.storage_pending else "",
            "held back by a legal hold" if one.deferred else "",
        ]
        pending = ", ".join(part for part in parts if part)
        table.add_row(
            one.id,
            one.at[:16],
            one.actor_kind,
            one.request_ref,
            str(one.candidate_count),
            str(one.case_count),
            str(one.conversation_count),
            pending,
        )
    console.print(table)


@erasures_app.command("reapply")
def reapply(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Erase again what the journal says was erased: after restoring a backup, or after a crash."""
    store = _existing(db)
    try:
        done = store.reapply_erasures(actor=CLI)
    except ReapplyFailed as exc:
        # The rest were applied; this database is not to be served until these are.
        if exc.applied:
            console.print(f"{len(exc.applied)} erasure(s) applied again.")
        for erasure_id, why in exc.failed:
            errors.print(f"[red]Erasure {erasure_id} could not be applied: {type(why).__name__}: {why}[/]")
        errors.print("[red]Do not serve this database until `cvscan erasures reapply` finishes cleanly.[/]")
        raise typer.Exit(1) from None
    except JournalError as exc:
        errors.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    deferred = [one for one in done if one.deferred]
    console.print(f"{len(done)} erasure(s) applied again." if done else "Nothing to apply: the store is up to date.")
    if deferred:
        console.print(
            f"[yellow]{len(deferred)} of them left what a legal hold now covers; they finish when it is released "
            "(the API re-applies daily, or run this again).[/]"
        )


@erasures_app.command("collect")
def collect(db: DbOption = Path(DEFAULT_DB)) -> None:
    """Delete managed files (CV copies, documents, conversation files) nothing refers to any more."""
    store = _existing(db)
    done = store.settle_pending()
    console.print(f"{done.removed} file(s) deleted; {done.failed} could not be.")
    if done.deferred:
        console.print(f"{done.deferred} file(s) less than an hour old were left for the next pass.")
    if done.failed:
        raise typer.Exit(1)


@hold_app.command("list")
def list_holds(
    every: Annotated[bool, typer.Option("--all", help="Released holds too.")] = False,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Legal holds, newest first."""
    store = _existing(db)
    table = Table()
    for column in ("Id", "On", "Subject", "Placed", "Reason", "Released"):
        table.add_column(column)
    for hold in store.holds(active=None if every else True):
        released = f"{hold.released_at[:10]}: {hold.release_reason}" if hold.released_at else ""
        table.add_row(hold.id, hold.kind, hold.subject_id, hold.placed_at[:10], hold.reason, released)
    console.print(table)


def _held(store: Store, call) -> None:
    try:
        hold = call()
    except HoldRefused as exc:
        errors.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    console.print(f"Hold {hold.id}: {'active' if hold.active else 'released'}.")


@hold_app.command("place")
def place(
    kind: Annotated[str, typer.Argument(help="candidate or case.")],
    subject: Annotated[str, typer.Argument(help="The candidate's or the case's id.")],
    reason: Annotated[str, typer.Argument(help="Why: a complaint, an appeal, a legal request.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Place a legal hold: nothing it covers can be deleted, erased or expired until it is released."""
    if kind not in ("candidate", "case"):
        errors.print("[red]A hold is on a candidate or a case.[/]")
        raise typer.Exit(1)
    store = _existing(db)
    _held(store, lambda: store.place_hold(kind, subject, reason=reason, actor=CLI))  # type: ignore[arg-type]


@hold_app.command("release")
def release(
    hold: Annotated[str, typer.Argument(help="The hold's id (`cvscan hold list`).")],
    reason: Annotated[str, typer.Argument(help="Why it is released.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Release a legal hold."""
    store = _existing(db)
    _held(store, lambda: store.release_hold(hold, reason=reason, actor=CLI))
