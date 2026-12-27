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
#: Environment variable naming an employer table, which wins over the file's `featured.employers`.
EMPLOYERS_ENV = "CVSCAN_EMPLOYERS"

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


#: The defaults of the Featured rule, which reproduce what cvscan did before the rule was a setting.
FEATURED_RANK = 60
FEATURED_MORE_THAN_MONTHS = 12


class Featured(_Strict):
    """The Featured label: which CVs are marked to be read first, and whether any are.

    It changes no score. A CV is featured by any route that is on -- a qualifying degree from an
    institution ranked `institution_rank` or better, or more than `employer_more_than_months` at an
    employer in the employer table -- or, at a rung with an `h_index_bar`, by that bar alone. The
    defaults are cvscan's own rule; an organisation that wants none of it sets `enabled` to false.
    """

    enabled: bool = Field(
        default=True, description="False turns the label off everywhere: no CV is featured and nothing reads first."
    )
    institution_rank: int | None = Field(
        default=FEATURED_RANK,
        ge=1,
        description="A qualifying degree from an institution at this world rank or better features a CV. "
        "Null turns this route off.",
    )
    employer_more_than_months: int | None = Field(
        default=FEATURED_MORE_THAN_MONTHS,
        ge=0,
        description="More than this many months at one employer in the employer table, internships left out, "
        "features a CV. Null turns this route off.",
    )
    employers: str | None = Field(
        default=None,
        min_length=1,
        description="The employer table, in the format of the bundled one. A relative path is read from the "
        "folder of this file. CVSCAN_EMPLOYERS, when set, wins over it.",
    )

    def describe(self) -> str:
        """The rule in words, for a surface that says what earns the label."""
        if not self.enabled:
            return "turned off in the profiles file (featured.enabled)"
        routes = []
        if self.institution_rank is not None:
            routes.append(f"a qualifying degree from a world top-{self.institution_rank} institution")
        if self.employer_more_than_months is not None:
            routes.append(f"more than {self.employer_more_than_months} months at an employer in the employer table")
        said = " or ".join(routes) if routes else "no route but a position's h-index bar"
        return f"{said}; at a position with an h-index bar, that bar alone"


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
    featured_first: bool = Field(
        default=True,
        description="Read featured candidates first in this position's shortlist. False ranks by `sort` alone.",
    )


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
    featured: Featured = Field(default_factory=Featured, description="The Featured label's rule.")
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
        """Changes whenever anything that decides a placement or a label changes.

        Two settings are left out so that a file which does not use them fingerprints exactly as it
        did before they existed, and an existing store is not rescored for nothing: `featured` while
        it holds the defaults (it decides the stored label, so any other value is in), and every
        position's `featured_first`, which only orders a shortlist when it is read.
        """
        exclude: dict[str, object] = {"ladders": {"__all__": {"positions": {"__all__": {"featured_first"}}}}}
        if self.featured == Featured():
            exclude["featured"] = True
        return hashlib.sha256(self.model_dump_json(exclude=exclude).encode()).hexdigest()[:16]  # type: ignore[arg-type]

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


#: What a doctorate rule can say, for a ladder in the file and for a position of the reviewer's own.
Doctorate = Literal["any", "excluded", "required"]


def label_key(label: str) -> str:
    """A label as two are compared: spaces collapsed, case folded. One rule for every picker."""
    return " ".join(label.split()).casefold()


#: The longest job description a position is drafted from, in characters: a long advert is a few
#: thousand, and the whole of it goes to the model.
MOST_OF_A_JOB_DESCRIPTION = 20_000


class CustomPosition(_Strict):
    """A position of the reviewer's own, kept in the database rather than in the profiles file.

    The fields a file position decides a shortlist with, under the same names and rules: a label,
    the ladder's doctorate rule, the thresholds a candidate must exceed, and the order. Read against
    the measures every candidate already has stored, when a shortlist is asked for, so it places
    nobody and rescores nothing: adding, editing or deleting one leaves every stored score as it was.

    It stands alone rather than on a ladder, so it has no rung above it and no upper bound: "over
    five years" is everybody with more than five. The display settings of a rung (`h_index_bar`,
    `publications_bar`, `show_employer`, a ladder's `research`) are left out, because they are read
    off the rung a candidate is stored at, which a position of one's own never is.
    """

    label: str = Field(min_length=1, max_length=120, description="How the position is written in pickers and lists.")
    doctorate: Doctorate = Field(
        default="any",
        description="'excluded': a finished doctorate of any kind rules a candidate out. 'required': only "
        "a finished doctorate in computing or mathematics lets one in. 'any': doctorates are not considered.",
    )
    more_than: Thresholds = Field(default_factory=Thresholds)
    sort: Sort = Field(
        default=Sort.experience_then_education, description="How a shortlist for this position is ranked."
    )
    featured_first: bool = Field(
        default=True,
        description="Read featured candidates first in this position's shortlist. False ranks by `sort` alone.",
    )

    @model_validator(mode="after")
    def _a_real_order(self) -> CustomPosition:
        # Relevance ranks by search text, which a position does not carry.
        if self.sort is Sort.relevance:
            raise ValueError("a position cannot rank by relevance; it carries no search text")
        if not self.label.strip():
            raise ValueError("the label is blank")
        return self


class Quote(_Strict):
    """The words in a job description one part of a drafted position rests on."""

    field: Literal["label", "doctorate", "years", "ai_years", "leadership_years"] = Field(
        description="The part of the position this quote is for."
    )
    quote: str = Field(min_length=1, max_length=500, description="The job description's own words, verbatim.")


class SavedPosition(_Strict):
    """A position of one's own as the store keeps it: the rules, and the quotes they were drafted from."""

    id: str = Field(pattern=ID_PATTERN, description="Chosen by cvscan when it is saved, and kept after.")
    position: CustomPosition
    evidence: list[Quote] = Field(
        default_factory=list, description="The job description's words behind each part, when it was drafted."
    )
    job_description: str | None = Field(
        default=None, max_length=MOST_OF_A_JOB_DESCRIPTION, description="The job description it was drafted from."
    )
    unit_id: str = Field(
        default="",
        max_length=64,
        description="With units on, the unit the position is its own; '' for one saved install-wide.",
    )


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
    """The profiles at `path`, else at `$CVSCAN_PROFILES`, else the shipped ones.

    A relative `featured.employers` is resolved against the folder the file is in, so the file and
    its employer table can be kept and moved together.
    """
    path = path or os.environ.get(PROFILES_ENV) or None
    if path is None:
        origin = "the shipped profiles.json"
        profiles = parse_profiles(shipped_text(), origin=origin)
        return _with_employer_table(profiles, Path(__file__).parent / "data", origin)
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfilesError(f"cannot read the profiles file {path} ({PROFILES_ENV}): {exc}") from exc
    origin = f"the profiles file {path}"
    return _with_employer_table(parse_profiles(text, origin=origin), Path(path).parent, origin)


def _with_employer_table(profiles: Profiles, folder: Path, origin: str) -> Profiles:
    """`profiles` with a relative `featured.employers` resolved against `folder`, and checked."""
    table = profiles.featured.employers
    if table is None:
        return profiles
    if not Path(table).is_absolute():
        table = str((folder / table).resolve())
        profiles = profiles.model_copy(update={"featured": profiles.featured.model_copy(update={"employers": table})})
    if not os.environ.get(EMPLOYERS_ENV) and not Path(table).is_file():
        # Said now rather than at the first CV scored, which would fail every ingest one by one --
        # unless the environment names another table, which is the one that will be read.
        raise ProfilesError(f"{origin} names an employer table that is not a file: {table}")
    return profiles


#: The profiles in force, read once at startup.
PROFILES: Profiles = load_profiles()
#: Their Featured rule.
FEATURED: Featured = PROFILES.featured
