"""Convert a published university ranking export into the table cvscan scores against.

    uv run python scripts/import_rankings.py qs-2026.csv --source "QS World University Rankings 2026" \
        --out ~/.config/cvscan/university_ranks.tsv
    export CVSCAN_RANKINGS=~/.config/cvscan/university_ranks.tsv

Reads the CSV or .xlsx an official export gives you, keeps the rank, name and country, carries
across the aliases curated in cvscan (`cvscan/data/university_aliases.tsv`) and in any table already
at `--out`, and writes the result in the ranking-table format. Nothing about
the ranking itself is invented here: a row without a usable rank, name or country is reported and
skipped rather than guessed at.

Bundling a licensed table in this repository would be redistribution, which is why this reads a
file you downloaded rather than fetching anything, and writes outside the package.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cvscan.rankings import (
    University,
    bundled_aliases,
    load_table,
    merge_aliases,
    normalize,
    parse_published_rank,
    parse_table,
    render_table,
)

#: What the exports call a country against the plain English name a CV is written with. The
#: country-scoped half of `rankings.lookup` compares these, so "United States of America" here
#: against "United States" on a CV would quietly lose every US institution its scoped match.
COUNTRY_NAMES: dict[str, str] = {
    "united states of america": "United States",
    "china (mainland)": "China",
    "hong kong sar, china": "Hong Kong",
    "macao sar, china": "Macau",
    "republic of korea": "South Korea",
    "iran (islamic republic of)": "Iran",
    "russian federation": "Russia",
    "syrian arab republic": "Syria",
    "venezuela (bolivarian republic of)": "Venezuela",
    "viet nam": "Vietnam",
    "czechia": "Czech Republic",
    "brunei darussalam": "Brunei",
    "state of palestine": "Palestine",
    "united republic of tanzania": "Tanzania",
}


def canonical_country(published: str) -> str:
    """The plain name for a country, so a CV saying "United States" matches this row.

    Table first, then a general rule for the shapes it does not list: drop a trailing
    parenthetical, and drop a ", China"-style suffix, which is how the exports mark territories.
    """
    cleaned = " ".join(published.split())
    if mapped := COUNTRY_NAMES.get(cleaned.lower()):
        return mapped
    if "(" in cleaned:
        cleaned = cleaned.split("(")[0].strip()
    return cleaned


#: A bracketed part of a published name, which is where the exports put short forms.
_BRACKETED = re.compile(r"\(([^)]*)\)")


def looks_like_an_acronym(text: str) -> bool:
    """Whether a fragment is a short form worth matching CVs against, rather than a place.

    "MIT", "VIT" and "ASU" are what a CV says; "Cairo" and "Paris" are where the campus is, and
    accepting those as aliases would resolve every CV mentioning a city to one university in it.
    Judged on shape -- short, no spaces, mostly capitals -- rather than on a list of cities.
    """
    stripped = text.strip()
    if not (1 < len(stripped) <= 12) or " " in stripped:
        return False
    letters = [character for character in stripped if character.isalpha()]
    return bool(letters) and sum(character.isupper() for character in letters) / len(letters) >= 0.6


def split_published_name(published: str) -> tuple[str, tuple[str, ...]]:
    """A published name split into the name to match on and the short forms hidden inside it.

    The exports write an institution two ways at once: "Massachusetts Institute of Technology
    (MIT)", "Ain Shams University in Cairo (ASU, Cairo)". The brackets hold the short form a CV
    actually uses, so it becomes an alias and the name keeps everything else -- including anything
    after a comma, because "University of California, Berkeley" and "University of California, Davis"
    are different universities and truncating either would merge them.
    """
    published = " ".join(published.split())
    aliases = [
        fragment.strip()
        for bracketed in _BRACKETED.findall(published)
        for fragment in bracketed.split(",")
        if looks_like_an_acronym(fragment)
    ]
    name = " ".join(_BRACKETED.sub(" ", published).split()).strip(" ,")
    if name != published:
        aliases.append(published)
    return name or published, tuple(dict.fromkeys(aliases))


def add_short_forms(rows: list[University]) -> list[University]:
    """The rows, each gaining the part of its name before the first comma as an alias.

    A CV writes "Manipal Academy of Higher Education" where the ranking writes "Manipal Academy of
    Higher Education, Manipal, Karnataka". Only where that shortened form belongs to one
    institution: it is "University of California" for nine campuses, and an alias pointing at
    whichever came first in the file would be a coin toss dressed up as a rank.
    """
    shortened = {index: uni.name.split(",")[0].strip() for index, uni in enumerate(rows)}
    counts = Counter(normalize(short) for short in shortened.values())
    return [
        University(
            name=uni.name,
            country=uni.country,
            world_rank=uni.world_rank,
            aliases=tuple(dict.fromkeys([*uni.aliases, shortened[index]]))
            if shortened[index] != uni.name and counts[normalize(shortened[index])] == 1
            else uni.aliases,
        )
        for index, uni in enumerate(rows)
    ]


#: Column headers the published exports use, lower-cased. Several spellings each, because QS, THE
#: and US News all name these differently and each changes its mind between editions.
COLUMNS: dict[str, tuple[str, ...]] = {
    "rank": ("rank", "rank 2026", "rank 2025", "world rank", "overall rank", "ranking", "rk", "2026 rank"),
    "name": ("institution", "institution name", "university", "name", "institution/university"),
    "country": ("country", "country/territory", "location", "country / territory", "region"),
}


def pick_columns(header: list[str]) -> dict[str, str]:
    """Which column in `header` holds the rank, the name and the country.

    Matched on a known spelling first, then on a header that merely contains the word, so an export
    with "Rank Display" or "Institution Name" still lands. A column that cannot be found is a
    failure with the header printed: guessing here would silently rank the wrong column.
    """
    lowered = {column.strip().lower(): column for column in header}
    found: dict[str, str] = {}
    for field, spellings in COLUMNS.items():
        for spelling in spellings:
            if spelling in lowered:
                found[field] = lowered[spelling]
                break
        else:
            loose = [raw for lower, raw in lowered.items() if field in lower]
            if not loose:
                raise SystemExit(f"No {field} column in this export. Columns are: {', '.join(header)}")
            found[field] = loose[0]
    return found


def read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """The header and data rows of an export, from a spreadsheet or a CSV.

    Spreadsheets arrive with title and note rows above the real header -- the QS export puts it on
    row 3 -- so the header is found by looking for the row that names a rank and an institution
    rather than by counting rows and hoping the next edition is laid out the same way.
    """
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        import openpyxl

        sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        grid = [
            ["" if cell is None else str(cell).strip() for cell in row] for row in sheet.iter_rows(values_only=True)
        ]
        for index, row in enumerate(grid):
            lowered = [cell.lower() for cell in row]
            if any(cell == "rank" for cell in lowered) and any(cell in {"name", "institution"} for cell in lowered):
                header = row
                return header, [dict(zip(header, values, strict=False)) for values in grid[index + 1 :]]
        raise SystemExit(f"No header row naming a rank and an institution in {path}")

    with path.open(encoding="utf-8-sig", newline="") as handle:
        # Sniffed, because exports arrive comma- and semicolon-separated depending on locale.
        sample = handle.read(8192)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        if not reader.fieldnames:
            raise SystemExit(f"{path} has no header row.")
        return list(reader.fieldnames), list(reader)


def read_export(path: Path) -> tuple[list[University], list[str]]:
    """The universities in a published export, and a line about each row that was skipped."""
    header, records = read_rows(path)
    columns = pick_columns(header)
    rows: list[University] = []
    skipped: list[str] = []
    for number, row in enumerate(records, start=2):
        rank = parse_published_rank((row.get(columns["rank"]) or "").strip())
        published_name = (row.get(columns["name"]) or "").strip()
        name, extra = split_published_name(published_name)
        country = canonical_country(row.get(columns["country"]) or "")
        if rank is None or not name or not country:
            skipped.append(
                f"row {number}: rank={row.get(columns['rank'])!r} name={published_name!r} country={country!r}"
            )
            continue
        rows.append(University(name=name, country=country, world_rank=rank, aliases=extra))
    return add_short_forms(rows), skipped


def coverage(rows: list[University], db: Path | None) -> list[str]:
    """How the new table would resolve the institutions actually in the store.

    The number that matters is not how many rows the export has, it is how many of *these*
    candidates stop scoring on the unranked default.
    """
    if db is None or not db.is_file():
        return []
    from cvscan.rankings import RankingTable
    from cvscan.store import Store

    table = RankingTable.from_rows(rows)
    current = load_table()
    counts: Counter[str] = Counter()
    gained: list[str] = []
    for candidate in Store(db).iter_candidates():
        for education in candidate.cv.education:
            was = current.lookup(education.institution, education.institution_country)
            now = table.lookup(education.institution, education.institution_country)
            counts["institutions"] += 1
            counts["matched now"] += bool(now.matched)
            counts["matched before"] += bool(was.matched)
            if now.matched and not was.matched and len(gained) < 10:
                gained.append(f"    + {education.institution} -> {now.matched_name} (#{now.world_rank})")
            if was.matched and not now.matched:
                counts["lost"] += 1
    report = [
        f"  institutions on CVs: {counts['institutions']}",
        f"  resolved before:     {counts['matched before']}",
        f"  resolved after:      {counts['matched now']}",
        f"  no longer resolved:  {counts['lost']}",
    ]
    return [*report, "  newly resolved:", *gained] if gained else report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("export", type=Path, help="CSV downloaded from the ranking's own site.")
    parser.add_argument("--source", required=True, help="Provenance line for the file header, e.g. 'QS ... 2026'.")
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Table to write; point CVSCAN_RANKINGS at it. If it exists, its aliases are kept too.",
    )
    parser.add_argument("--db", type=Path, default=None, help="Store to report coverage against.")
    parser.add_argument("--dry-run", action="store_true", help="Report and write nothing.")
    args = parser.parse_args()

    rows, skipped = read_export(args.export)
    if not rows:
        raise SystemExit(f"{args.export} yielded no usable rows.")
    existing = bundled_aliases() + (parse_table(args.out.read_text(encoding="utf-8")) if args.out.is_file() else [])
    merged = merge_aliases(rows, existing)

    duplicates = [name for name, count in Counter(normalize(u.name) for u in merged).items() if count > 1]
    curated = {normalize(uni.name) for uni in existing if uni.aliases}
    from_export = sum(1 for uni in rows if uni.aliases)
    carried = sum(1 for uni in merged if normalize(uni.name) in curated)
    print(f"{len(merged)} institutions, ranks {merged[0].world_rank}..{max(u.world_rank for u in merged)}")
    print(f"aliases: {from_export} from the export, {carried} carried over from the current table")
    if skipped:
        print(f"skipped {len(skipped)} row(s) with no usable rank, name or country:")
        for line in skipped[:5]:
            print(f"    {line}")
    if duplicates:
        print(f"warning: {len(duplicates)} name(s) appear twice; the first wins on lookup")
    for line in coverage(merged, args.db):
        print(line)

    if args.dry_run:
        print("dry run: nothing written")
        return
    args.out.write_text(render_table(merged, source=args.source), encoding="utf-8")
    print(f"wrote {args.out}")
    print("Now rescore so stored candidates use the new ranks: cvscan rescore --db <your db>")


if __name__ == "__main__":
    main()
