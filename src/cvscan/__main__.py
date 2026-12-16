"""`python -m cvscan` -- the same CLI as the `cvscan` command.

The chat agent's `websearch` shim runs cvscan this way: it execs the interpreter cvscan is already
running under, so the command can never resolve to a different install than the one that wrote it.
"""

from .cli import app

app()
