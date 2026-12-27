"""Positions of the reviewer's own: drafted from a job advert, saved, edited, deleted, shortlisted for.

The profiles file's positions are read-only here; these sit beside them. A saved one is chosen by
its id, which cvscan allocates from its label when it is first saved and never changes after, so a
bookmarked shortlist keeps working when the position is renamed.
"""

from __future__ import annotations

import re
import secrets
from collections import Counter
from collections.abc import Sequence

from ..drafting import Draft, Drafter, draft_position
from ..models import ROLE_LABELS, Role
from ..profiles import RESERVED_LABELS, CustomPosition, Quote, SavedPosition, label_key
from ..search import SearchQuery, for_custom
from ..store import LabelTaken, Store, UnitGone
from .errors import ServiceError


class PositionNotFound(ServiceError):
    """No saved position has this id. File positions are not saved positions."""

    def __init__(self, position_id: str) -> None:
        super().__init__(f"no saved position {position_id!r}")
        self.position_id = position_id


class PositionConflict(ServiceError):
    """The label cannot be used: it is a file position's, a group's, or another saved position's."""


def draft(advert: str, *, drafter: Drafter | None = None) -> Draft:
    """A position read from an advert. Nothing is saved. `DraftUnavailable` when the model gave nothing."""
    return draft_position(advert, drafter=drafter)


def _slug(label: str) -> str:
    words = re.findall(r"[a-z0-9]+", label.casefold())
    slug = "-".join(words)[:60].strip("-")
    if not slug:
        return "position"
    return slug if slug[0].isalpha() else f"p-{slug}"


def _check_label(label: str) -> None:
    """Refuse a label someone would read as one of cvscan's own. One saved position's label against
    another's is the store's to check, inside the write (`LabelTaken`): a unit's position may not
    share a label with the unit's others or with an install-wide one -- its staff see both; an
    install-wide one with nobody's, as everyone sees it."""
    folded = label_key(label)
    if folded in {label_key(one) for one in RESERVED_LABELS}:
        raise PositionConflict(f"the label {label!r} is one cvscan uses for a group of its own; choose another")
    if folded in {label_key(one) for one in ROLE_LABELS.values()}:
        raise PositionConflict(f"the label {label!r} is a position in the profiles file; choose another")


def save_position(
    store: Store,
    position: CustomPosition,
    *,
    evidence: Sequence[Quote] = (),
    job_description: str | None = None,
    unit: str = "",
) -> SavedPosition:
    """Save a new position for `unit` ('' install-wide) under an id made from its label.
    `PositionConflict` for a label in use."""
    _check_label(position.label)
    taken = {role.value for role in Role}
    # A unit's position gets an id of its own: a plain slug that came out "-2" because another unit
    # took the plain one would tell this unit that a position of that name exists elsewhere.
    base = _slug(position.label) + (f"-{secrets.token_hex(3)}" if unit else "")
    for attempt in range(1, 1000):
        position_id = base if attempt == 1 else f"{base}-{attempt}"
        if position_id in taken:
            continue
        saved = SavedPosition(
            id=position_id, position=position, evidence=list(evidence), job_description=job_description, unit_id=unit
        )
        try:
            if store.add_saved_position(saved):
                return saved
        except LabelTaken as exc:
            raise PositionConflict(
                f"a saved position is already called {position.label!r}; choose another label"
            ) from exc
        except UnitGone as exc:
            raise PositionConflict("that unit was archived meanwhile; choose another") from exc
    raise PositionConflict(f"no free id for {position.label!r}")  # pragma: no cover - a thousand alike


def update_position(
    store: Store,
    position_id: str,
    position: CustomPosition,
    *,
    evidence: Sequence[Quote] | None = None,
    job_description: str | None = None,
    seen: frozenset[str] | None = None,
) -> SavedPosition:
    """Replace a saved position's rules, keeping its id and unit, and its quotes and advert unless
    given new ones. `seen`: the units whose positions the editor may change."""
    current = find_position(store, position_id, seen)
    _check_label(position.label)
    advert = job_description if job_description is not None else current.job_description
    saved = SavedPosition(
        id=position_id,
        position=position,
        evidence=list(_still_said(current, position, advert) if evidence is None else evidence),
        job_description=advert,
        unit_id=current.unit_id,
    )
    try:
        written = store.update_saved_position(saved, seen)
    except LabelTaken as exc:
        raise PositionConflict(f"a saved position is already called {position.label!r}; choose another label") from exc
    if not written:
        raise PositionNotFound(position_id)
    return saved


def _still_said(current: SavedPosition, position: CustomPosition, advert: str | None) -> list[Quote]:
    """The quotes that still stand behind an edited position: those whose part it did not change,
    and that are still in the advert it is kept with.

    A quote is evidence for the value it was drafted with. "5+ years" kept beside a threshold since
    edited to 20 would read as the advert asking for 20.
    """

    def value(of: CustomPosition, part: str) -> object:
        if part == "label":
            return label_key(of.label)
        if part == "doctorate":
            return of.doctorate
        return getattr(of.more_than, part)

    return [
        one
        for one in current.evidence
        if value(current.position, one.field) == value(position, one.field) and (advert is None or one.quote in advert)
    ]


def find_position(store: Store, position_id: str, seen: frozenset[str] | None = None) -> SavedPosition:
    """`PositionNotFound` too for another unit's: it is not there for the asker."""
    if (saved := store.saved_position(position_id, seen)) is None:
        raise PositionNotFound(position_id)
    return saved


def delete_position(store: Store, position_id: str, seen: frozenset[str] | None = None) -> None:
    if not store.delete_saved_position(position_id, seen):
        raise PositionNotFound(position_id)


def shortlist(store: Store, query: SearchQuery, position_id: str, seen: frozenset[str] | None = None) -> SearchQuery:
    """`query` shortlisted for a saved position. `PositionNotFound` for an id nobody saved."""
    return for_custom(query, find_position(store, position_id, seen).position)


def saved_groups(store: Store) -> dict[str, list[str]]:
    """Each saved position's label with the ids of everyone it would shortlist, for picking who a chat
    is about. Only positions somebody fits, as the file positions' groups are. Two units may each
    have a position of one label; both are kept, each named with its unit. For the assistant, which
    only people who see every unit may use: every position, matched against every candidate."""
    positions = store.saved_positions()
    count = Counter(label_key(saved.position.label) for saved in positions)
    groups: dict[str, list[str]] = {}
    for saved in positions:
        ids = [one.id for one in store.search(for_custom(SearchQuery(), saved.position))]
        if not ids:
            continue
        label = saved.position.label
        if count[label_key(label)] > 1:
            unit = store.unit(saved.unit_id) if saved.unit_id else None
            label = f"{label} ({unit.name if unit else 'every unit'})"
        groups[label] = ids
    return groups
