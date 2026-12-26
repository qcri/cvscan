"""The chat agent and the two commands it shells out to: `chat`, `chats`, `websearch` and `query`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..chat import ChatSettings, ChatUnavailable, title_for

# Aliased: rich has a `Progress` of its own, which the ingest bar uses.
from ..chat import Progress as TurnProgress
from ..pipeline import answer as run_chat
from ..pipeline import nothing_came_back
from ..query import MOST_ROWS, QueryError, ask, schema, tabulated
from ..store import EVERYONE
from ..websearch import BRIDGE_ENV, MAX_RESULTS, SearchUnavailable, through_bridge
from ..websearch import render as render_results
from ..websearch import search as web_search
from .common import DEFAULT_DB, DbOption, _existing, _one, console, errors


def chat_command(
    question: Annotated[str, typer.Argument(help="What to ask about the candidates.")],
    who: Annotated[
        list[str] | None,
        typer.Option("--who", "-w", help="A candidate by id prefix, name or filename. Repeatable."),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option("--session", "-s", help="Continue this conversation instead of opening a new one."),
    ] = None,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Ask the chat agent a question about one or more CVs.

    The agent reads the candidates' records, and reaches for a shell, a Python script, the web or
    all three when the question needs them. A new conversation prints its id; pass it back with
    `--session` and the next question keeps this one's context.
    """
    store = _existing(db)
    settings = ChatSettings.from_env()
    if not settings.ready:
        errors.print(f"[red]{settings.why_not_ready()}[/]")
        raise typer.Exit(1)

    if session is not None:
        conversation = store.chat_session(session)
        if conversation is None:
            errors.print(f"[red]No conversation {session!r}. `cvscan chats` lists them.[/]")
            raise typer.Exit(1)
        if who:
            errors.print("[yellow]--who is ignored when continuing a conversation; it keeps its own candidates.[/]")
    else:
        candidates = [_one(store, needle) for needle in (who or [])]
        if not candidates:
            errors.print("[red]Name at least one candidate with --who, or continue one with --session.[/]")
            raise typer.Exit(1)
        conversation = store.start_chat([c.id for c in candidates], title_for(question), owner_id=None)
        console.print(f"[dim]conversation {conversation.id} · {', '.join(c.display_name for c in candidates)}[/]")

    # Printed as it happens rather than after: a turn that shells out, writes a script and fetches
    # a page takes tens of seconds, and a spinner on its own says only that cvscan is still alive.
    def show(progress: TurnProgress) -> None:
        if progress.step is not None:
            errors.print(f"  [dim]{progress.step}[/]")

    with console.status("thinking..."):
        try:
            reply = run_chat(store, conversation.id, question, settings=settings, watch=show)
        except ChatUnavailable as exc:
            errors.print(f"[red]{exc}[/]")
            raise typer.Exit(1) from exc
        except Exception as exc:  # the turn is stored; the reviewer still needs to see why
            errors.print(f"[red]The agent could not answer: {exc}[/]")
            raise typer.Exit(1) from exc
    console.print()
    # The same explanation the transcript keeps: a turn that filled the model's context should say
    # so here too, rather than leaving the reader with a shrug and a bare reason code.
    console.print(reply.text or f"[yellow]{nothing_came_back(reply.finish_reason)}[/]")
    if reply.text and reply.finish_reason and reply.finish_reason != "completed":
        errors.print(f"[yellow]finished as {reply.finish_reason}[/]")
    console.print(f'\n[dim]continue with: cvscan chat --session {conversation.id} "..."[/]')


def chats_command(
    db: DbOption = Path(DEFAULT_DB),
    show: Annotated[str | None, typer.Option("--show", help="Print one conversation in full.")] = None,
) -> None:
    """List chat conversations, or print one."""
    store = _existing(db)
    if show is not None:
        conversation = store.chat_session(show)
        if conversation is None:
            errors.print(f"[red]No conversation {show!r}.[/]")
            raise typer.Exit(1)
        names = [c.display_name for c in (store.get(cid) for cid in conversation.candidate_ids) if c]
        console.print(
            f"[bold]{conversation.title}[/]  [dim]{conversation.id} · {', '.join(names) or 'no candidates'}[/]"
        )
        for message in conversation.messages:
            speaker = "[cyan]you[/]" if message.role == "user" else "[green]agent[/]"
            console.print(f"\n{speaker} [dim]{message.created_at[:19].replace('T', ' ')}[/]")
            for step in message.steps:
                console.print(f"  [dim]{step}[/]")
            console.print(message.text)
        return

    sessions = store.chat_sessions(owner=EVERYONE)
    if not sessions:
        console.print('No conversations yet. `cvscan chat --who <name> "your question"` starts one.')
        return
    table = Table(box=None, pad_edge=False)
    table.add_column("id")
    table.add_column("updated")
    table.add_column("cvs", justify="right")
    table.add_column("title")
    for conversation in sessions:
        table.add_row(
            conversation.id,
            conversation.updated_at[:16].replace("T", " "),
            str(len(conversation.candidate_ids)),
            conversation.title,
        )
    console.print(table)
    console.print("[dim]`cvscan chats --show <id>` prints one.[/]")


def websearch_command(
    query: Annotated[str, typer.Argument(help="What to search for.")],
    results: Annotated[int, typer.Option("--results", "-n", help="How many sources to return.")] = MAX_RESULTS,
) -> None:
    """Search the web. Used by the chat agent, and useful on its own."""
    try:
        # The chat agent's copy of this command reaches cvscan's search bridge, which holds the key
        # the agent is deliberately not given; run from a terminal it searches directly.
        if bridge := os.environ.get(BRIDGE_ENV):
            console.print(through_bridge(bridge, query, results), markup=False, highlight=False)
            return
        found = web_search(query, max_results=results)
    except SearchUnavailable as exc:
        # To stderr and non-zero: the agent reads both, and an empty stdout must not read as
        # "nothing out there" when the truth is "could not look".
        errors.print(str(exc))
        raise typer.Exit(1) from exc
    console.print(render_results(query, found), markup=False, highlight=False)


def query_command(
    sql: Annotated[str, typer.Argument(help="One read-only SQL statement.")] = "",
    rows: Annotated[int, typer.Option("--rows", "-n", help="How many rows to print.")] = MOST_ROWS,
    show_schema: Annotated[
        bool, typer.Option("--schema", help="Print the tables and their columns, and stop.")
    ] = False,
    table: Annotated[list[str] | None, typer.Option("--table", help="With --schema, only these tables.")] = None,
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Ask the store a question in SQL. Used by the chat agent, and useful on its own.

    Read-only: the connection is opened that way, so a statement that would write is refused by
    SQLite rather than by a rule about how the statement is spelled.
    """
    # Deliberately not `_existing(db)`: opening a `Store` is how cvscan sets `journal_mode`, creates
    # the schema and runs an upgrade, and a command whose whole promise is that it cannot write must
    # not do any of that on the way in. `ask` and `schema` refuse a path that is not a database.
    store_at = db
    try:
        if show_schema:
            console.print(schema(store_at, tables=table or ()), markup=False, highlight=False)
            return
        if not sql.strip():
            errors.print("Nothing to run. Pass a SQL statement, or --schema to see what there is.")
            raise typer.Exit(2)
        console.print(tabulated(ask(sql, db=store_at, rows=rows)), markup=False, highlight=False)
    except QueryError as exc:
        # To stderr and non-zero, for the same reason `websearch` does it: an empty stdout must not
        # read as "no rows" when the truth is "that query does not run".
        errors.print(str(exc))
        raise typer.Exit(1) from exc
