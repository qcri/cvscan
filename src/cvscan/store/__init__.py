"""SQLite persistence.

`candidates.doc` holds the full `Candidate` JSON and is the source of truth for reads.
The scalar columns and the child tables are a materialized index over that JSON, written
in the same transaction, existing only so filters and free-text search can be pushed into
SQL. Nothing reads a field off the index that it could read off `doc`.

One `Store` class, assembled in `core` from a mixin per aggregate:

- `schema`, `migrations`: the DDL, the version markers, and upgrading an older file.
- `base`: the path, the scorer, and how a connection is opened.
- `maintenance`: the owed-rebuild guard, rescoring, re-indexing, the profiles-file check.
- `candidates`, `queries`: writing and reading candidates; search, duplicates and facets.
- `documents`: kept original PDFs and the other documents a candidate sent.
- `interviews`, `dossiers`, `judgements`, `vectors`, `tags`, `chats`, `positions`: one aggregate each.
- `records`, `errors`: the small values and the exceptions the store hands back.
"""

from .accounts import AccountOff, EmailTaken, LastAdmin, NoAdmin, UnitGone
from .base import LOCK_WAIT_SECONDS, MAX_PARAMETERS
from .chats import EVERYONE
from .core import Store
from .documents import MOST_A_CV_CAN_BE
from .errors import ProfilesMismatch, StoreError, StoreNotFound, StoreUnusable, StoreUpgradePending
from .identities import Flow, SsoRefused
from .positions import LabelTaken
from .records import Attachment, ChatMessage, ChatSession, Facets, InterviewSummary
from .schema import (
    ADDED_COLUMNS,
    NEEDS_SQLITE,
    PROFILES_KEY,
    RESCORING,
    RETIRED_COLUMNS,
    SCHEMA,
    SCHEMA_VERSION,
    SCORING_KEY,
)
from .units import Unit, UnitEvent, UnitRecord, UnitRefused
from .workflow import CaseNotFound, TemplateGone

__all__ = [
    "ADDED_COLUMNS",
    "EVERYONE",
    "LOCK_WAIT_SECONDS",
    "MAX_PARAMETERS",
    "MOST_A_CV_CAN_BE",
    "NEEDS_SQLITE",
    "PROFILES_KEY",
    "RESCORING",
    "RETIRED_COLUMNS",
    "SCHEMA",
    "SCHEMA_VERSION",
    "SCORING_KEY",
    "AccountOff",
    "Attachment",
    "CaseNotFound",
    "ChatMessage",
    "ChatSession",
    "EmailTaken",
    "Facets",
    "Flow",
    "InterviewSummary",
    "LabelTaken",
    "LastAdmin",
    "NoAdmin",
    "ProfilesMismatch",
    "SsoRefused",
    "Store",
    "StoreError",
    "StoreNotFound",
    "StoreUnusable",
    "StoreUpgradePending",
    "TemplateGone",
    "Unit",
    "UnitEvent",
    "UnitGone",
    "UnitRecord",
    "UnitRefused",
]
