"""Units: the departments, labs or teams of the one institution an install serves.

A unit scopes which candidates a staff member's CV database holds (through the unit's records of
them), the unit's own annotations on them (tags, saved positions, the documents that came with its
applications), and which cases they may open. Units never confer authority over a case: that is
still a part in it. See docs/design/hiring-workflow.md, "Step 4b design: units".

`Reach` is what one person's CV database spans. Pure: the store works it out, this says what it
means, and every query reads it the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .cases import Case

#: The unit key of what was written install-wide: before units, or by install-wide staff.
INSTALL_WIDE = ""


class RecordHow(StrEnum):
    """How a candidate came to be in a unit."""

    UPLOAD = "upload"
    INGEST = "ingest"
    SOURCED = "sourced"
    POSITION = "position"
    REFERRAL = "referral"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class Reach:
    """The units one person's CV database spans.

    `units` None: every candidate and every unit's annotations -- install-wide staff, admins, the
    service, an install without units. A set: only candidates with an unarchived record in one of
    those units, and only those units' tags, positions and documents. An empty set is a staff member
    with no grant: an empty CV database, never a wider one.
    """

    units: frozenset[str] | None = None

    @property
    def everything(self) -> bool:
        return self.units is None

    def candidates_sql(self, column: str = "c.id") -> tuple[str, list[str]]:
        """A condition keeping the candidates in reach, for a WHERE clause; ("", []) for everything."""
        if self.units is None:
            return "", []
        if not self.units:
            return "0", []
        units = sorted(self.units)
        return (
            f"{column} IN (SELECT cu.candidate_id FROM candidate_units cu "
            f"WHERE cu.archived_at IS NULL AND cu.unit_id IN ({','.join('?' * len(units))}))",
            units,
        )

    @property
    def seen(self) -> frozenset[str] | None:
        """The units whose annotations this person reads (None: all of them). What was written
        install-wide (before units, or by install-wide staff) is the institution's: everyone who
        can see the candidate reads it."""
        return None if self.units is None else self.units | {INSTALL_WIDE}

    @property
    def editable(self) -> frozenset[str] | None:
        """The units whose annotations this person changes (None: all of them). Never the
        install-wide ones for scoped staff: those are the institution's."""
        return self.units

    def holds(self, unit_id: str) -> bool:
        return self.units is None or unit_id in self.units

    def covers_case(self, case: Case) -> bool:
        """Whether a case is among this person's units' cases. One opened install-wide or before
        units belongs to install-wide staff only."""
        return self.units is None or (bool(case.unit_id) and case.unit_id in self.units)


EVERYTHING = Reach()


def unit_name(raw: str) -> str:
    """A unit's name as stored: trimmed, inner whitespace collapsed. Refused when blank or long."""
    name = " ".join(raw.split())
    if not name:
        raise ValueError("A unit needs a name.")
    if len(name) > 80:
        raise ValueError("A unit's name is at most 80 characters.")
    return name
