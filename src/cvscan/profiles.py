"""The positions cvscan shortlists for, read from a JSON file the user can edit.

A *ladder* is a set of positions ordered lowest first -- "Software Engineer, Senior Software
Engineer, Principal Software Engineer" -- and a candidate sits on at most one rung of each: the
highest whose thresholds they exceed. A ladder can be closed to doctorate-holders, or open only to
them, which is how the shipped file keeps engineers and scientists apart.

The shipped file is `cvscan/data/profiles.json`. Point `CVSCAN_PROFILES` at a file of your own to
replace it. The file is read once, when cvscan starts, and checked thoroughly then: a file that
names one position twice, or puts an easier rung above a harder one, stops cvscan with a message
saying so rather than shortlisting by rules nobody wrote. A store scored under a different file is
rescored on its next open -- from the saved extractions, so it costs CPU and no model calls.

This module imports nothing else from cvscan, so every other module can import it.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

#: Environment variable naming a profiles file to use in place of the shipped one.
PROFILES_ENV = "CVSCAN_PROFILES"

#: What an id may look like: lower case, words joined by hyphens. Ids are stored with each
#: candidate and typed on the command line, so they are kept plain.
ID_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"


class Sort(StrEnum):
    relevance = "relevance"
    education = "education"
    experience = "experience"
    combined = "combined"
    years = "years"
    rank = "rank"
    name = "name"
    #: Two-level orders, for ranking within a band of experience where one score decides and the
    #: other breaks the tie.
    education_then_experience = "education-then-experience"
    experience_then_education = "experience-then-education"


#: Group names a chat picker shows beside the positions (`services.listing.candidate_groups`), which
#: a position's label may therefore not take.
RESERVED_LABELS = frozenset({"everyone", "featured", "no open position"})


class ProfilesError(ValueError):
    """The profiles file is missing, is not JSON, or describes positions that cannot work."""


class _Strict(BaseModel):
    # A misspelt key ("more_then") would otherwise be dropped in silence and its rule with it, and
    # an infinite threshold (1e309 overflows to one) would fingerprint the same as an unset one.
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


#: The measures a threshold can be set on, and how each reads in a sentence.
MEASURES: dict[str, str] = {
    "years": "net experience",
    "ai_years": "AI work",
    "leadership_years": "leading",
}


class Thresholds(_Strict):
    """What a candidate must have *more than* to reach a position. Unset means no requirement.

    Strictly more than, so a candidate exactly on a boundary keeps the rung below rather than being
    rounded up into this one.
    """

    years: float | None = Field(
        default=None, ge=0, description="Net years of experience: study-time work counts a tenth."
    )
    ai_years: float | None = Field(default=None, ge=0, description="Years whose work was artificial intelligence.")
    leadership_years: float | None = Field(default=None, ge=0, description="Years spent in a leading role.")

    def set(self) -> dict[str, float]:
        """The thresholds this position actually sets."""
        return {name: value for name in MEASURES if (value := getattr(self, name)) is not None}


class Position(_Strict):
    id: str = Field(pattern=ID_PATTERN, description="Stored with each candidate; keep it once candidates exist.")
    label: str = Field(min_length=1, description="How the position is written on cards, shortlists and prompts.")
    more_than: Thresholds = Field(default_factory=Thresholds)
    sort: Sort = Field(
        default=Sort.experience_then_education, description="How a shortlist for this position is ranked."
    )
    h_index_bar: int | None = Field(
        default=None,
        ge=0,
        description="The h-index expected at this rung. When set, a candidate here is Featured only "
        "with a known h-index at or above it, and cvscan looks one up on ORCID when the CV gives none.",
    )
    publications_bar: int | None = Field(
        default=None, ge=0, description="Publications expected at this rung; shown beside the count, decides nothing."
    )
    show_employer: bool = Field(default=True, description="Show where the candidate works on their card.")


class Ladder(_Strict):
    id: str = Field(pattern=ID_PATTERN)
    label: str = Field(min_length=1)
    doctorate: Literal["any", "excluded", "required"] = Field(
        default="any",
        description="'excluded': a finished doctorate of any kind closes the ladder. 'required': only "
        "a doctorate in computing or mathematics opens it. 'any': doctorates are not considered.",
    )
    research: bool = Field(
        default=False,
        description="Show the published record and the AI and leadership years on this ladder's candidates.",
    )
    positions: list[Position] = Field(min_length=1, description="Lowest first.")

    @model_validator(mode="after")
    def _rungs_climb(self) -> Ladder:
        first, *rest = self.positions
        if first.more_than.set():
            raise ValueError(
                f"ladder {self.id!r}: the first position, {first.id!r}, must set no thresholds -- "
                "it is where every candidate the ladder admits starts"
            )
        below = first
        for position in rest:
            needs = position.more_than.set()
            if not needs:
                raise ValueError(
                    f"ladder {self.id!r}: {position.id!r} sets no thresholds, so nobody would stop below it"
                )
            for measure, value in below.more_than.set().items():
                if needs.get(measure, -1.0) < value:
                    raise ValueError(
                        f"ladder {self.id!r}: {position.id!r} asks for less {measure} than {below.id!r} "
                        "below it; each position must ask for at least what the one below asks"
                    )
            below = position
        return self

    def band(self, position: Position) -> tuple[float | None, float | None] | None:
        """The net years this position covers, when years alone decide it, else None.

        `(lower, upper)`, lower exclusive and upper inclusive, `None` open-ended. A rung only has a
        band when it and the rung above it turn on years and nothing else: with another measure in
        play, someone with more years than the rung above asks for can still sit here.
        """
        index = self.positions.index(position)
        needs = position.more_than.set()
        if set(needs) - {"years"}:
            return None
        above = self.positions[index + 1] if index + 1 < len(self.positions) else None
        if above is not None and set(above.more_than.set()) != {"years"}:
            return None
        return needs.get("years"), above.more_than.years if above else None


@dataclass(frozen=True)
class Measures:
    """What the ladders read from a scored CV."""

    years: float
    ai_years: float
    leadership_years: float
    #: A finished doctorate of any subject.
    holds_doctorate: bool
    #: A doctorate in computing or mathematics.
    doctorate_in_field: bool


class Profiles(_Strict):
    ladders: list[Ladder] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_unique(self) -> Profiles:
        seen: set[str] = set()
        for ladder in self.ladders:
            for one in (ladder.id, *(position.id for position in ladder.positions)):
                if one in seen:
                    raise ValueError(f"the id {one!r} is used twice; every ladder and position needs its own")
                seen.add(one)
        # Labels too: a reviewer picks a position by its label, so two alike would be one choice,
        # and a label a picker already uses for a group of its own would be read as that group.
        labels: set[str] = set()
        for _, position in self.positions():
            label = position.label.strip().casefold()
            if label in RESERVED_LABELS:
                raise ValueError(f"the label {position.label!r} is one cvscan uses for a group of its own")
            if label in labels:
                raise ValueError(f"the label {position.label!r} is used twice; positions need labels of their own")
            labels.add(label)
        self.role_enum()
        return self

    def role_enum(self) -> type[StrEnum]:
        """One enum member per position, named after its id with hyphens as underscores."""
        members = {position.id.replace("-", "_"): position.id for _, position in self.positions()}
        try:
            # The functional API returns a class; typeshed types the call as an instance.
            return cast("type[StrEnum]", StrEnum("Role", members))
        except ValueError as exc:
            # Python reserves a few member names ("mro", for one) that an id may otherwise take.
            raise ValueError(f"a position id cannot be used as a name: {exc}") from exc

    def positions(self) -> Iterator[tuple[Ladder, Position]]:
        """Every position with its ladder, ladder by ladder, lowest first."""
        for ladder in self.ladders:
            for position in ladder.positions:
                yield ladder, position

    def fingerprint(self) -> str:
        """Changes whenever anything that decides a placement or a label changes."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]

    def place(self, measures: Measures) -> list[str]:
        """The id of the position the candidate reaches on each ladder that admits them."""
        placed = []
        for ladder in self.ladders:
            if ladder.doctorate == "excluded" and measures.holds_doctorate:
                continue
            if ladder.doctorate == "required" and not measures.doctorate_in_field:
                continue
            reached = ladder.positions[0]
            for position in ladder.positions[1:]:
                if all(getattr(measures, name) > value for name, value in position.more_than.set().items()):
                    reached = position
            placed.append(reached.id)
        return placed


def shipped_text() -> str:
    return resources.files("cvscan.data").joinpath("profiles.json").read_text(encoding="utf-8")


def parse_profiles(text: str, *, origin: str = "profiles file") -> Profiles:
    try:
        return Profiles.model_validate(json.loads(text))
    except json.JSONDecodeError as exc:
        raise ProfilesError(f"{origin} is not valid JSON: {exc}") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'file'}: {error['msg']}" for error in exc.errors()
        )
        raise ProfilesError(f"{origin} describes positions cvscan cannot use: {problems}") from exc


def load_profiles(path: str | Path | None = None) -> Profiles:
    """The profiles at `path`, else at `$CVSCAN_PROFILES`, else the shipped ones."""
    path = path or os.environ.get(PROFILES_ENV) or None
    if path is None:
        return parse_profiles(shipped_text(), origin="the shipped profiles.json")
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfilesError(f"cannot read the profiles file {path} ({PROFILES_ENV}): {exc}") from exc
    return parse_profiles(text, origin=f"the profiles file {path}")


#: The profiles in force, read once at startup.
PROFILES: Profiles = load_profiles()
