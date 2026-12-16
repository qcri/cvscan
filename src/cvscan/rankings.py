"""Resolve institution names against the bundled world-ranking table.

Names on CVs are messy: abbreviations, missing words, campus suffixes, transliteration
differences. Resolution is two-pass fuzzy matching over the table's names and aliases,
with a deliberately high cutoff -- a wrong match distorts a candidate's score, so
"unmatched" is the safer failure.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

from rapidfuzz import fuzz, process

from .models import UniversityMatch

#: Same-country candidates need a lower score to win; a cross-country match needs more.
SAME_COUNTRY_CUTOFF = 84.0
GLOBAL_CUTOFF = 90.0

#: Words that say what *kind* of institution a name describes rather than which one. Removed
#: before the distinctive parts of two names are compared, because whole-string similarity is
#: dominated by the boilerplate: "University of Trento" and "University of Toronto" score 93 as
#: strings and 77 as "trento" against "toronto".
GENERIC_WORDS = frozenset(
    {
        # What kind of institution, in the languages the table and CVs actually use.
        "university", "universite", "universidad", "universidade", "universita", "universitat",
        "universiteit", "universitet", "universitas", "univ", "college", "institute", "institut",
        "instituto", "school", "escuela", "ecole", "academy", "akademie", "polytechnic",
        "politecnico", "hochschule", "faculty", "campus",
        # Words that qualify almost any institution.
        "national", "state", "federal", "royal", "international", "technical", "technological",
        "technology", "tech", "science", "sciences", "research", "studies", "advanced", "applied",
        # Connectives, in the languages above.
        "of", "the", "and", "for", "at", "in", "de", "del", "des", "du", "di", "da", "der", "den",
        "van", "von", "el", "al", "la", "le", "les", "e",
    }
)  # fmt: skip

#: The same words in a fixed order, for the fuzzy comparison in `_is_generic`.
GENERIC_LIST = tuple(sorted(GENERIC_WORDS))

#: How closely the distinctive words of two names must agree once the boilerplate is gone. Below
#: "Milan"/"Milano" (91), above "Trento"/"Toronto" (77): a spelling variant survives, a different
#: city does not.
DISTINCTIVE_CUTOFF = 88.0
#: Fuzzy candidates considered per lookup. A name whose closest neighbour is a different
#: institution can still resolve, instead of being lost to the one hit that was rejected.
FUZZY_CANDIDATES = 5

_TRANSLATION = str.maketrans({"&": " and ", "-": " ", "'": "", "\u2019": "", ".": " ", ",": " "})


@dataclass(frozen=True, slots=True)
class University:
    name: str
    country: str
    world_rank: int
    aliases: tuple[str, ...] = ()


def distinctive(name: str) -> tuple[str, ...]:
    """The words of an already-normalized name that say *which* institution it is."""
    return tuple(word for word in name.split() if not _is_generic(word))


@lru_cache(maxsize=8192)
def _is_generic(word: str) -> bool:
    """Whether a word says what *kind* of institution this is -- as written, or as misspelled.

    Fuzzy, because "Univeristy of Oxford" is a thing CVs actually say: read literally, that typo
    is a word Oxford's own entry does not have, and the guard below would reject an obvious match
    over it. Cached because a corpus of CVs repeats the same few hundred words endlessly.
    """
    if word in GENERIC_WORDS:
        return True
    return process.extractOne(word, GENERIC_LIST, scorer=fuzz.ratio, score_cutoff=DISTINCTIVE_CUTOFF) is not None


def agrees(query: str, candidate: str) -> bool:
    """Whether two normalized names agree on the words that distinguish them.

    The guard on fuzzy matching: two names can be 93% identical as strings and name different
    institutions on different continents, because "University of ..." is most of both.

    Symmetric, deliberately. Each side's distinctive words must be accounted for on the other, so
    an *incomplete* name cannot resolve to a more specific entry: "University of California" is
    Berkeley, Davis, Los Angeles or six others, and answering "Davis, #210" invents a fact about a
    candidate. The same reasoning rejects a name that is entirely boilerplate -- bare "Institute of
    Technology" once resolved to Georgia Tech's #47 -- unless the entry is boilerplate too, which
    only happens when both sides say exactly the same generic thing.
    """
    left, right = distinctive(query), distinctive(candidate)
    if not left or not right:
        return left == right
    return _covered_by(left, right) and _covered_by(right, left)


def _covered_by(words: tuple[str, ...], others: tuple[str, ...]) -> bool:
    """Whether every word has a close counterpart among `others`, spelling variants included."""
    return all(
        any(fuzz.ratio(word, other) >= DISTINCTIVE_CUTOFF for other in others)  #
        for word in words
    )


def normalize(name: str) -> str:
    """Fold a name to a comparable form: no diacritics, punctuation or casing."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.translate(_TRANSLATION).lower().split())


@dataclass(frozen=True, slots=True)
class RankingTable:
    universities: tuple[University, ...]
    #: normalized name or alias -> university
    _by_key: dict[str, University]
    #: normalized country -> the same mapping for institutions in that country, so a
    #: country-scoped lookup neither rescans every alias in the table nor answers with an
    #: institution somewhere else
    _by_country: dict[str, dict[str, University]]

    @classmethod
    def from_rows(cls, rows: list[University]) -> RankingTable:
        by_key: dict[str, University] = {}
        by_country: dict[str, dict[str, University]] = {}
        for uni in rows:
            for key in (uni.name, *uni.aliases):
                normalized = normalize(key)
                # Per country as well as globally: an abbreviation can belong to two
                # institutions ("UVA" is Virginia and Amsterdam), and then the country a CV
                # states is the only thing that separates them.
                by_country.setdefault(normalize(uni.country), {}).setdefault(normalized, uni)
                if normalized not in by_key:
                    by_key[normalized] = uni
        return cls(tuple(rows), by_key, by_country)

    @property
    def keys(self) -> list[str]:
        return list(self._by_key)

    def lookup(self, institution: str, country: str | None = None) -> UniversityMatch:
        """Best match for `institution`, or an unmatched result if nothing clears the cutoff."""
        query = normalize(institution)
        if not query:
            return UniversityMatch(query=institution)

        local = self._by_country.get(normalize(country)) if country else None
        # The country's own names first, so an ambiguous abbreviation resolves where the CV says
        # it studied rather than wherever the table happens to list it first.
        if local and (exact := local.get(query)):
            return self._match(institution, exact, 1.0)
        if exact := self._by_key.get(query):
            return self._match(institution, exact, 1.0)

        if local is not None:
            # The CV named a country this table knows about, so the answer is in it or nowhere:
            # a match somewhere else contradicts the CV, and "University of Trento, Italy"
            # resolving to the University of Toronto is a wrong rank on a real candidate.
            return self._best(query, list(local), SAME_COUNTRY_CUTOFF) or UniversityMatch(query=institution)

        return self._best(query, self.keys, GLOBAL_CUTOFF) or UniversityMatch(query=institution)

    def _best(self, query: str, keys: list[str], cutoff: float) -> UniversityMatch | None:
        # token_sort_ratio over WRatio: WRatio's partial/subset heuristics happily match
        # "Washington University in St. Louis" to "University of Washington".
        hits = process.extract(query, keys, scorer=fuzz.token_sort_ratio, score_cutoff=cutoff, limit=FUZZY_CANDIDATES)
        for key, score, _ in hits:
            if agrees(query, key):
                return self._match(query, self._by_key[key], score / 100.0)
        return None

    @staticmethod
    def _match(query: str, uni: University, confidence: float) -> UniversityMatch:
        return UniversityMatch(
            query=query,
            matched_name=uni.name,
            country=uni.country,
            world_rank=uni.world_rank,
            confidence=round(confidence, 3),
        )


def parse_table(text: str) -> list[University]:
    rows: list[University] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            raise ValueError(f"rankings line {lineno}: expected at least 3 tab-separated fields")
        rank, name, country = parts[0], parts[1].strip(), parts[2].strip()
        aliases = tuple(a.strip() for a in parts[3].split("|") if a.strip()) if len(parts) > 3 else ()
        rows.append(University(name=name, country=country, world_rank=int(rank), aliases=aliases))
    return rows


def parse_aliases(text: str) -> list[University]:
    """The bundled alias table: name, country and aliases per line, no rank (it is left at 0).

    Only `merge_aliases` reads it, to carry the curated short forms onto a freshly imported ranking.
    """
    rows: list[University] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.rstrip("\n").split("\t")
        if len(parts) != 3:
            raise ValueError(f"aliases line {lineno}: expected 3 tab-separated fields")
        name, country, aliases = (part.strip() for part in parts)
        rows.append(University(name, country, 0, tuple(a.strip() for a in aliases.split("|") if a.strip())))
    return rows


def bundled_aliases() -> list[University]:
    """The curated aliases shipped with cvscan."""
    return parse_aliases(resources.files("cvscan.data").joinpath("university_aliases.tsv").read_text(encoding="utf-8"))


#: Rank strings a published table actually contains: a tie ("=12"), a band ("501-510", with either
#: kind of dash), an open end ("1201+"), and the odd footnote marker.
_RANK_TEXT = re.compile(r"(\d+)")


def parse_published_rank(value: str) -> int | None:
    """The first number in a published rank cell, or None if there is no number in it.

    Bands take their lower bound: "501-510" means this institution is somewhere in that range, and
    the lower bound is the reading that does not penalise a candidate for the ranking's own
    imprecision. Ties keep their number -- "=12" is twelfth. Rows with no number at all (an
    unranked or reporter-only entry) are skipped by the caller rather than guessed at.
    """
    found = _RANK_TEXT.search(value or "")
    return int(found.group(1)) if found else None


def merge_aliases(rows: list[University], existing: list[University]) -> list[University]:
    """`rows` with the names and aliases curated in `existing` carried across.

    The published tables give an official name and a country, never "MIT" or "KFUPM" -- and those
    short forms are what CVs actually say. They are the accumulated work in the bundled file, so an
    import brings the ranks up to date without throwing them away.

    Two ways a curated row finds its match. By normalized name, which covers punctuation and casing
    drifting between editions. Then, for the rows left over, by *distinctive words*: a CV writes
    "University of Bonn" where the ranking writes "Rheinische Friedrich-Wilhelms-Universität Bonn",
    so a curated name whose distinctive words all appear in a published one is very likely the same
    institution, and its everyday name is worth keeping as an alias. Only when exactly one
    published row fits, which is what stops "University of California" from being attached to
    Berkeley, Davis and Los Angeles at once.
    """
    merged = [University(name=u.name, country=u.country, world_rank=u.world_rank, aliases=u.aliases) for u in rows]
    by_name = {normalize(uni.name): index for index, uni in enumerate(merged)}
    extra: dict[int, list[str]] = {}

    for old in existing:
        target = by_name.get(normalize(old.name))
        carried = [*old.aliases]
        if target is None:
            target = _sole_match(old, merged)
            if target is None:
                continue
            # The everyday name too, which is the whole point of this pass.
            carried.insert(0, old.name)
        extra.setdefault(target, []).extend(carried)

    return [
        University(
            name=uni.name,
            country=uni.country,
            world_rank=uni.world_rank,
            aliases=tuple(dict.fromkeys([*uni.aliases, *extra.get(index, ())])),
        )
        for index, uni in enumerate(merged)
    ]


def _sole_match(old: University, rows: list[University]) -> int | None:
    """The one published row `old` is plainly the same institution as, or None.

    Two readings of "plainly", because the rankings rename institutions in two directions. They add
    words a CV leaves out -- "National University of Sciences & Technology *Islamabad*" -- so a
    curated name whose every word appears in a published one fits. And they replace an everyday name
    with an official one -- "Rheinische Friedrich-Wilhelms-Universität Bonn" for "University of
    Bonn" -- so a curated name whose *distinctive* words all appear fits too, boilerplate aside.

    Both readings require the same country and exactly one candidate. Ambiguity is the whole danger
    here: "University of California" is a subset of Berkeley, Davis and six others, and attaching it
    to any one of them would invent a fact.
    """
    country = normalize(old.country)
    same_country = [(index, uni) for index, uni in enumerate(rows) if normalize(uni.country) == country]
    # An institution the ranking lists *by its acronym* -- QS names one row "KFUPM" -- is the same
    # one a CV writes out in full. Matched on the short forms each side already carries.
    short_forms = {normalize(alias) for alias in old.aliases} | {normalize(old.name)}
    named_by_short_form = [
        index
        for index, uni in same_country
        if normalize(uni.name) in short_forms or short_forms & {normalize(alias) for alias in uni.aliases}
    ]
    if len(named_by_short_form) == 1:
        return named_by_short_form[0]
    readings = (
        (set(normalize(old.name).split()), lambda uni: set(normalize(uni.name).split())),
        (set(distinctive(normalize(old.name))), lambda uni: set(distinctive(normalize(uni.name)))),
    )
    for wanted, published_words in readings:
        if not wanted:
            continue
        fits = [index for index, uni in same_country if wanted <= published_words(uni)]
        if len(fits) == 1:
            return fits[0]
    return None


def render_table(rows: list[University], *, source: str) -> str:
    """The rows as the bundled TSV, provenance first.

    The header is not decoration: the previous table said "approximate blended" and it took a
    reviewer asking to discover the scores rested on numbers nobody could source.
    """
    lines = [
        "# cvscan university ranking table.",
        "#",
        "# rank\tname\tcountry\taliases (pipe-separated)",
        "#",
        f"# Source: {source}",
        "# Ranks published as a band ('501-510') take the band's lower bound. Aliases are curated in",
        "# this repository, not part of the source, and are carried across by `rankings.merge_aliases`.",
        "# Replace this file, or point CVSCAN_RANKINGS at another in the same format.",
        "",
    ]
    for uni in sorted(rows, key=lambda u: (u.world_rank, u.name)):
        fields = [str(uni.world_rank), uni.name, uni.country]
        if uni.aliases:
            fields.append("|".join(uni.aliases))
        lines.append("\t".join(fields))
    return "\n".join(lines) + "\n"


def load_table(path: str | None = None) -> RankingTable:
    """Load the ranking table, from `path`, `$CVSCAN_RANKINGS`, or the bundled TSV.

    The environment is read here and the cache is keyed on what it resolved to, so pointing
    `CVSCAN_RANKINGS` somewhere new takes effect: keyed on the argument, a first call with no
    path would pin the bundled table for the life of the process.
    """
    return _load_resolved(path or os.environ.get("CVSCAN_RANKINGS") or None)


@lru_cache(maxsize=4)
def _load_resolved(source: str | None) -> RankingTable:
    """Load and cache one ranking table. `None` means the bundled one."""
    if source:
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = resources.files("cvscan.data").joinpath("university_ranks.tsv").read_text(encoding="utf-8")
    return RankingTable.from_rows(parse_table(text))
