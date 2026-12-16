"""REST API over the same store, filters and scoring the CLI uses; the web app in `web/` talks to it.

Every filter is a query parameter that maps onto one `SearchQuery` field, so the surfaces
cannot drift apart: there is one filter model and one SQL compiler behind them.

Run it with `cvscan serve`, or `uvicorn cvscan.api:app`. Interactive docs at `/docs`.

The package: `main` builds the service, `deps` holds settings and the `Depends` providers, `schemas`
the request and response models, and `routes/` one module per resource.
"""

from .deps import (
    Settings,
    get_agent,
    get_chat_settings,
    get_embedder,
    get_extractor,
    get_researcher,
    get_settings,
    get_store,
)
from .main import app

__all__ = [
    "Settings",
    "app",
    "get_agent",
    "get_chat_settings",
    "get_embedder",
    "get_extractor",
    "get_researcher",
    "get_settings",
    "get_store",
]
