"""cvscan command line: ingest PDFs, then filter, search and inspect what was extracted.

The commands live in modules by area; this file owns the one Typer `app` and registers every
command on it. Registration is explicit and in one place because Typer lists commands in the order
they were added, and `cvscan --help` reads in the order below rather than module by module.

    common.py    the --db option, the consoles, opening the store, the progress bar
    ingest.py    ingest, profile, documents
    browse.py    search, show, stats, rank, remove, tag, untag, tags
    positions.py position draft, list, save, show, edit, delete
    scoring.py   rescore, review, focus, scholar
    research.py  research, interview, similar
    chat.py      chat, chats, websearch, query
    serve.py     serve
    admin.py     admin create, list, password
    units.py     units on, list, create, grant, file, history, ...
"""

from __future__ import annotations

import typer

from .admin import app as admin_app
from .browse import rank, remove, search, show, stats, tag_command, tags_command, untag_command
from .chat import chat_command, chats_command, query_command, websearch_command
from .erasure import erase_command, erasures_app, hold_app
from .ingest import documents_command, ingest_cmd, profile_command
from .positions import app as position_app
from .research import interview_command, research_command, similar_command
from .retention import retention_app
from .scoring import focus_command, rescore_cmd, review, scholar_command
from .serve import serve_command
from .units import app as units_app

app = typer.Typer(
    name="cvscan",
    help="Ingest PDF CVs, score education and experience, then filter and search.",
    no_args_is_help=True,
    add_completion=False,
)

#: Every command, in the order `cvscan --help` lists them.
COMMANDS = (
    ("ingest", ingest_cmd),
    ("profile", profile_command),
    ("search", search),
    ("show", show),
    ("stats", stats),
    ("rescore", rescore_cmd),
    ("review", review),
    ("rank", rank),
    ("remove", remove),
    ("tag", tag_command),
    ("untag", untag_command),
    ("tags", tags_command),
    ("chat", chat_command),
    ("similar", similar_command),
    ("documents", documents_command),
    ("interview", interview_command),
    ("research", research_command),
    ("chats", chats_command),
    ("websearch", websearch_command),
    ("focus", focus_command),
    ("query", query_command),
    ("scholar", scholar_command),
    ("serve", serve_command),
    ("erase", erase_command),
)
for name, command in COMMANDS:
    app.command(name=name)(command)
# A group of its own: `cvscan position draft|list|save|show|edit|delete`.
app.add_typer(position_app, name="position")
# `cvscan admin create|list|password`: the accounts that sign in to the web app.
app.add_typer(admin_app, name="admin")
# `cvscan units ...`: which part of the CV database each staff member uses.
app.add_typer(units_app, name="units")
# `cvscan erasures list|reapply|collect` and `cvscan hold list|place|release`: docs/erasure.md.
app.add_typer(erasures_app, name="erasures")
app.add_typer(hold_app, name="hold")
# `cvscan retention show|set|preview|run|runs`: docs/retention.md.
app.add_typer(retention_app, name="retention")

__all__ = ["app"]
