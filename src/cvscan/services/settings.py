"""Configuration every interface reads the same way.

The extraction backend is read by `cvscan.extract.configured_backend` (the features need it too, and
they sit below this layer). What lives here is the wiring the interfaces used to spell out three
times: whether ingest looks a CV's ORCID up on OpenAlex, and with which address.
"""

from __future__ import annotations

import functools
from collections.abc import Callable

from ..scholar import ScholarRecord, identifying_address, lookup_enabled
from ..scholar import for_text as scholar_for_text

#: What `pipeline.ingest` and `pipeline.lookup_indexes` call for one CV's text and name.
ScholarLookup = Callable[[str, str | None], ScholarRecord | None]


def openalex_mailto(override: str | None = None) -> str:
    """The address sent to OpenAlex: an explicit override (the CLI's `--mailto`), else
    `CVSCAN_OPENALEX_MAILTO` read now, else the placeholder."""
    return (override or "").strip() or identifying_address()


def scholar_lookup(*, wanted: bool = True, mailto: str | None = None, explicit: bool = False) -> ScholarLookup | None:
    """The ORCID lookup ingest and rescore hand to the pipeline, or None when it must not run.

    None when the caller turned it off (`wanted`, the CLI's `--no-lookup-h-index`) or the deployment
    did (`CVSCAN_LOOKUP_H_INDEX=0`). `explicit` is for a command whose whole purpose is the lookup
    (`cvscan scholar`): the operator asked for exactly this, so the deployment flag does not apply.
    The address is resolved here, per call, so every interface sends the same one.
    """
    if not (wanted and (explicit or lookup_enabled())):
        return None
    return functools.partial(scholar_for_text, mailto=openalex_mailto(mailto))
