"""Running the service: `serve` starts the REST API, which the web app in `web/` talks to."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer

from .common import DEFAULT_DB, DbOption, console

DEFAULT_API_PORT = 8000
DEFAULT_API_HOST = "localhost"


def serve_command(
    db: DbOption = Path(DEFAULT_DB),
    port: Annotated[int, typer.Option(help="Port to serve on.")] = DEFAULT_API_PORT,
    host: Annotated[
        str,
        typer.Option(
            envvar="CVSCAN_API_HOST",
            help="Address to bind. Defaults to localhost; a container needs 0.0.0.0.",
        ),
    ] = DEFAULT_API_HOST,
    reload: Annotated[bool, typer.Option("--reload", help="Restart on source changes.")] = False,
) -> None:
    """Serve the REST API. Interactive docs at /docs."""
    import uvicorn

    os.environ["CVSCAN_DB"] = str(db)
    console.print(f"Serving cvscan on http://{host}:{port} (docs at /docs), database {db}")
    uvicorn.run("cvscan.api:app", host=host, port=port, reload=reload)
