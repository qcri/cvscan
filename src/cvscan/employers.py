"""Resolve employer names against the top-employer table.

The bundled table (`data/top_employers.tsv`) is an opinionated example -- big tech, frontier AI
labs, companies known for a hard technical interview -- meant to be replaced with your own.

The same problem as institutions, one size smaller: the table is a list of names rather than a
ranking, and the question is only "is this one of them?". Employer names on CVs carry corporate
suffixes, subsidiaries and divisions -- *Google LLC*, *Meta Platforms Ireland*, *AWS EMEA* -- so
matching is on normalized tokens rather than on the string, and a name that begins with a table
entry counts as that employer. Nothing here changes a score; it decides the Featured label, and an
unmatched employer is the safe failure.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

from rapidfuzz import fuzz, process

from . import profiles
from .rankings import normalize

#: Environment variable naming an employer table to use in place of the bundled one.
EMPLOYERS_ENV = profiles.EMPLOYERS_ENV

#: A typo should still match, a different company should not. Deliberately stricter than the
#: institution cutoffs: those disambiguate within one domain ("University of X" vs "X University"),
#: while these are short brand names where a few characters separate Sony from Sonos.
FUZZY_CUTOFF = 93.0

#: Words that can follow a company's name without changing which company it is: legal forms, and
#: what a division or a regional entity adds. They are what lets "Apple Inc." and "Amazon Web
#: Services EMEA SARL" match while keeping the one-word brands honest -- "Apple Leisure Group" is a
#: tour operator, "Square Enix" makes games, and "Fair Isaac Corporation" is not Meta's FAIR lab.
SUFFIX_WORDS = frozenset(
    {
        # Legal forms.
        "inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "co", "company", "corp",
        "corporation", "plc", "gmbh", "ag", "sa", "sas", "sarl", "bv", "nv", "ab", "oy", "oyj",
        "spa", "srl", "pte", "pty", "kk", "kg", "se", "com",
        # What a group, a research arm or a regional entity adds.
        "group", "holdings", "holding", "technologies", "technology", "labs", "laboratories",
        "research", "international", "global", "worldwide", "emea", "apac", "americas",
        "europe", "asia",
    }
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class EmployerTable:
    """Top employers by canonical name, with their aliases resolved to it."""

    #: normalized name or alias -> canonical name
    _by_key: dict[str, str]
    #: the same keys as token tuples, longest first, so "google deepmind" wins over "google"
    _prefixes: tuple[tuple[tuple[str, ...], str], ...]

    @classmethod
    def from_rows(cls, rows: list[tuple[str, tuple[str, ...]]]) -> EmployerTable:
        by_key: dict[str, str] = {}
        for name, aliases in rows:
            for key in (name, *aliases):
                by_key.setdefault(normalize(key), name)
        prefixes = sorted(
            ((tuple(key.split()), name) for key, name in by_key.items()),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )
        return cls(by_key, tuple(prefixes))

    @property
    def names(self) -> tuple[str, ...]:
        """The canonical names, de-duplicated, in table order."""
        return tuple(dict.fromkeys(self._by_key.values()))

    def match(self, employer: str) -> str | None:
        """The canonical employer `employer` refers to, or None.

        Three passes, in order of how much they assume: the whole name, then the leading words,
        which is what carries divisions and legal suffixes ("Amazon Web Services EMEA", "Apple
        Inc."), and finally a fuzzy comparison for misspellings.

        The leading-words pass is where the false positives would live, so a one-word entry only
        matches when what follows it is corporate noise: "Apple Inc." is Apple, "Apple Leisure
        Group" is a tour operator, and neither "Big Apple Media" nor "Fair Isaac Corporation" is
        anything of ours. A multi-word entry is distinctive enough on its own -- "Google Cloud
        Platform Ireland" is Google -- so it accepts whatever trails it. The cost is that an
        unlisted division of a one-word company ("Amazon Alexa") is not matched; the fix for that
        is an alias in the table, and a missed CV is the failure this table should prefer.
        """
        query = normalize(employer)
        if not query:
            return None
        if exact := self._by_key.get(query):
            return exact
        tokens = tuple(query.split())
        for prefix, name in self._prefixes:
            if tokens[: len(prefix)] != prefix:
                continue
            trailing = tokens[len(prefix) :]
            if len(prefix) > 1 or all(word in SUFFIX_WORDS for word in trailing):
                return name
        hit = process.extractOne(query, list(self._by_key), scorer=fuzz.token_sort_ratio, score_cutoff=FUZZY_CUTOFF)
        return self._by_key[hit[0]] if hit else None


def parse_table(text: str) -> list[tuple[str, tuple[str, ...]]]:
    rows: list[tuple[str, tuple[str, ...]]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        # rstrip only: a leading tab means the name field is empty, which is a broken line rather
        # than an employer called after its first alias.
        line = line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, _, alias_field = line.partition("\t")
        if not (name := name.strip()):
            raise ValueError(f"employers line {lineno}: no employer name")
        rows.append((name, tuple(a.strip() for a in alias_field.split("|") if a.strip())))
    return rows


def load_table(path: str | None = None, *, rule: profiles.Featured | None = None) -> EmployerTable:
    """Load the employer table, from `path`, `$CVSCAN_EMPLOYERS`, the Featured rule's `employers`
    (`rule`, else the profiles file's), or the bundled TSV, in that order.

    Keyed on what the environment resolved to for the same reason `rankings.load_table` is: keyed
    on the argument, a first call with no path would pin the bundled table for the process.
    """
    configured = (rule or profiles.FEATURED).employers
    return _load_resolved(path or os.environ.get(EMPLOYERS_ENV) or configured or None)


@lru_cache(maxsize=4)
def _load_resolved(source: str | None) -> EmployerTable:
    """Load and cache one employer table. `None` means the bundled one."""
    if source:
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = resources.files("cvscan.data").joinpath("top_employers.tsv").read_text(encoding="utf-8")
    return EmployerTable.from_rows(parse_table(text))
