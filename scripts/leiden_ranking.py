"""Order the CWTS Leiden Ranking Open Edition's universities into a rank list cvscan can import.

    uv run --with openpyxl python scripts/leiden_ranking.py \
        "CWTS Leiden Ranking Open Edition 2026 - Results.xlsx" --out leiden.csv
    uv run python scripts/import_rankings.py leiden.csv \
        --source "CWTS Leiden Ranking Open Edition 2026 ..." --out src/cvscan/data/university_ranks.tsv

The Open Edition (https://open.leidenranking.com, data CC0 on Zenodo, doi:10.5281/zenodo.23598718)
publishes indicators, not a single rank. cvscan's bundled table orders the universities by
**P(top 10%)**: the number of their publications among the 10% most cited in their field and year,
in all sciences, over the latest four-year period, core publications only, fractional counting.

The indicator was chosen by comparing both orders with a licensed QS 2027 table on one private
deployment (docs/rankings.md); those figures rest on private CVs and a licensed table, so they
cannot be reproduced from this repository. It measures research output and nothing else: no
teaching, reputation or selectivity. Large research universities rank higher than in QS, small
elite ones lower.

The file is large (about 680 MB) and openpyxl streams it in about twenty minutes.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

FIELD = "All sciences"
INDICATOR = "P_top_10"


def read_rows(path: Path) -> dict[str, dict[str, tuple[str, str, float | None]]]:
    """(name, country, P(top 10%)) by period, then by ROR ID, for all sciences, core, fractional."""
    import openpyxl  # only this script needs it

    workbook = openpyxl.load_workbook(path, read_only=True)
    by_period: dict[str, dict[str, tuple[str, str, float | None]]] = {}
    for sheet in workbook.worksheets:
        rows = sheet.iter_rows(values_only=True)
        header = next(rows, None)
        if not header or "ROR_ID" not in header:
            continue  # the explanation sheet
        col = {name: i for i, name in enumerate(header)}
        for row in rows:
            if row[col["Field"]] != FIELD or row[col["Core_pubs_only"]] != 1 or row[col["Frac_counting"]] != 1:
                continue
            value = row[col[INDICATOR]]
            by_period.setdefault(row[col["Period"]], {})[row[col["ROR_ID"]]] = (
                row[col["University"]],
                row[col["Country"]],
                None if value is None else float(value),
            )
    return by_period


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path, help="The Open Edition's Results.xlsx.")
    parser.add_argument("--out", type=Path, required=True, help="CSV for scripts/import_rankings.py.")
    args = parser.parse_args()

    by_period = read_rows(args.results)
    # One period for everyone: a university missing from it is left out, never ranked on an older
    # period's figure, which would compare four years of papers against a different four.
    period = max(by_period)
    rows = by_period[period]
    missing = sorted(name for name, _, value in rows.values() if value is None)
    absent = {ror for earlier in by_period.values() for ror in earlier} - set(rows)
    if missing or absent:
        note = f"left out: {len(missing)} with no {INDICATOR} in {period}, {len(absent)} absent from it"
        print(note, file=sys.stderr)
    ordered = sorted(
        ((name, country, value) for name, country, value in rows.values() if value is not None),
        key=lambda row: (-row[2], row[0]),
    )
    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Rank", "Institution", "Country"])
        for rank, (name, country, _) in enumerate(ordered, 1):
            writer.writerow([rank, name, country])
    print(f"{len(ordered)} universities, period {period}", file=sys.stderr)


if __name__ == "__main__":
    main()
