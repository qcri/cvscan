"""A candidate built from a description of a person nobody has sent a CV for."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..chat import Watch
from ..models import Candidate
from ..sourcing import build as build_profile
from ..sourcing import profile_id
from ..sourcing import unavailable as why_no_profile
from ..store import Store
from .errors import NotConfigured


def unavailable() -> str:
    """Why a profile cannot be built on this deployment, or "" when it can.

    For an interface that wants to refuse before doing anything else -- the CLI, before it creates a
    database file for a command that cannot run. `profile_from_description` checks it again.
    """
    return why_no_profile()


@dataclass(frozen=True, slots=True)
class Profiled:
    candidate: Candidate
    #: True when the description had been profiled before and the stored record was returned
    #: without searching.
    already: bool = False


def profile_from_description(
    store: Store,
    description: str,
    *,
    refresh: bool = False,
    watch: Watch | None = None,
    phase: Callable[[str], None] | None = None,
) -> Profiled:
    """Search the public record for the person described, store the candidate it supports.

    The description is the profile's identity, so one already profiled is returned from the store
    unless `refresh`, which searches afresh and replaces it. `watch` sees each agent step and `phase`
    each change of stage, for an interface that shows them.

    Raises `NotConfigured` when sourcing cannot run here; `NothingFound`, `ChatUnavailable` and
    `ExtractionError` pass through.
    """
    if reason := unavailable():
        raise NotConfigured(reason)
    if not refresh and (already := store.get(profile_id(description))) is not None:
        return Profiled(already, already=True)
    candidate = build_profile(description, watch=watch, phase=phase)
    store.upsert(candidate)
    return Profiled(candidate)
