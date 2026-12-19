# University rankings

## The bundled ranking

cvscan ships one ranking, the only one we found that may be redistributed: the
[CWTS Leiden Ranking Open Edition 2026](https://open.leidenranking.com), whose data Leiden University
publishes under CC0 ([doi:10.5281/zenodo.23598718](https://doi.org/10.5281/zenodo.23598718)). It
covers 3,049 universities with substantial research output; anything else, a small teaching college
for instance, is *unmatched* and scores neutrally.

Leiden publishes indicators, not a single rank, so cvscan orders the universities by **P(top 10%)**:
how many of their papers are among the 10% most cited in their field and year, across all sciences,
2021–2024, core publications, fractional counting. Know what that measures before you rely on it:

- **Research output, and nothing else.** No teaching, selectivity or reputation. A strong teaching
  university with modest research ranks low or not at all.
- **Size counts.** A count rewards large universities: Harvard is first, the next eight are all
  large Chinese universities, Stanford is 10th, MIT 39th and Imperial 34th. In the score's coarse bands that
  is the difference between 90 and 100 points for institution, but rank also decides *Featured*
  by threshold: with `institution_rank: 25`, Stanford qualifies and MIT does not. Review your
  `featured` thresholds when you change ranking source.
- **Chosen by measuring, privately.** On one deployment's 368 real CVs, compared with a licensed
  QS 2027 table (figures you cannot reproduce from this repository, since both are private): 245 candidates' institutions resolved (QS: 209), the two orders agree with Spearman 0.70 on
  942 shared universities, and 13 education scores moved by more than 10 points. The share of papers
  in the top 10%, the size-independent alternative, agreed less (0.52) and moved 24, because it lifts
  universities with a few hundred papers into the top ten.

`scripts/leiden_ranking.py` rebuilds the order from Leiden's published Results file, so it can be
checked or redone for a later edition. It uses one period for every university and leaves out any
without a figure for it.

**Upgrading from 0.1.0.** Earlier versions shipped an empty table, so a deployment
without `CVSCAN_RANKINGS` scored every institution neutrally (50). It now scores those Leiden
lists, from 44 to 100, and Featured can change. Stored scores do not change by themselves: run
`cvscan rescore` once, so old and new CVs are scored on the same table. To keep the old neutral
behaviour, point `CVSCAN_RANKINGS` at a file holding only a comment line.

## Using a ranking you hold

The published world rankings (QS, THE, ARWU and others) are licensed to whoever downloads them, so
none can be redistributed here. If you hold an export, turn it into the table cvscan reads, keep it
outside the repository, and point `CVSCAN_RANKINGS` at it. It replaces the bundled table:

```bash
uv run python scripts/import_rankings.py "QS 2027.xlsx" \
    --source "QS World University Rankings 2027" \
    --out ~/.config/cvscan/university_ranks.tsv --db cvscan.db
export CVSCAN_RANKINGS=~/.config/cvscan/university_ranks.tsv
cvscan rescore --db cvscan.db        # re-derive stored scores from the new table, no model calls
```

With Docker Compose, put the file in `config/` (ignored by git, mounted at `/config`) and set
`CVSCAN_RANKINGS=/config/university_ranks.tsv` in `.env`. You can also write a table by hand: one
institution per line, `rank<TAB>name<TAB>country<TAB>aliases`, aliases separated by `|`.

What one deployment measured when it moved from a hand-built placeholder to an official export: on
299 real CVs the institutions that resolved at all went from 194 to 249 of 680 named, four
candidates' education scores moved by 10–15 points, and the Featured set changed by three. Ranks
that cannot be traced to a published edition are worse than none.

The importer reads `.xlsx` or CSV, finds the header row wherever the export buries it, finds the
rank, name and country columns whatever the edition calls them, reads ties (`=12`) and bands
(`501-510`, taking the lower bound), and skips and reports rows with no usable rank. Three details
earn their keep, each found by measuring the result rather than by reasoning about it:

- **The short forms come out of the names.** The exports write "Massachusetts Institute of Technology
  (MIT)" and "Ain Shams University in Cairo (ASU, Cairo)", so a bracketed fragment that looks like an
  acronym becomes an alias — `MIT`, `ASU`, `VIT` — while a bracketed *place* does not, or every CV
  mentioning Cairo would resolve to one university in it.
- **Campus names stay whole.** Truncating at the first comma looked tidy until it merged
  *University of California, Berkeley* with *Davis* and seven others. The full name is kept; the
  shortened form is added as an alias only where it belongs to exactly one institution.
- **Curated names are carried across**, from `cvscan/data/university_aliases.tsv` (which ships
  with cvscan: short forms and everyday names, no ranks) and from any table already at `--out`. A CV writes "University of Bonn" where QS writes
  "Rheinische Friedrich-Wilhelms-Universität Bonn", and QS names one row simply "KFUPM". So the
  curated names and aliases are matched onto the new rows three ways — by name, by
  distinctive words, and by short form — each requiring the same country and exactly one candidate,
  which is what stops "University of California" from being attached to nine campuses at once.

`--db` reports how the new table would resolve the institutions in your own store before you commit
to it, and `--dry-run` writes nothing. Nothing is fetched: the export is licensed to whoever
downloaded it, and the table is derived from it for that deployment's own use. Never commit it.

Institution names on CVs are messy, so lookup normalizes (diacritics, punctuation, casing) and
then fuzzy-matches names and aliases: exact hits first — inside the country the CV states, so `UVA`
resolves to Virginia or Amsterdam depending on where the candidate says they studied — then a fuzzy
pass with a lower bar inside a known country and a higher one globally.

Two guards keep a fuzzy match honest, because a wrong institution means a wrong rank on a real
person's score:

- **The distinctive words have to agree, both ways.** *University of Trento* and *University of
  Toronto* are 93% identical as strings — "University of" is most of both — so the comparison is
  repeated on what is left after the boilerplate is removed: `trento` against `toronto` scores 77
  and is rejected, while `milan` against `milano` scores 91 and is kept. Without this, one real CV
  had an Italian doctorate scored as Toronto's #22, and another had *Huazhong University of Science
  and Technology* (not in the table) credited with the #103 of *University of Science and Technology
  of China*. Because the check runs in both directions, an *incomplete* name cannot borrow a more
  specific entry's rank either: *University of California* is Berkeley, Davis, Los Angeles or six
  others, so it is unmatched rather than answered with one of them, and a bare *Institute of
  Technology* no longer resolves to Georgia Tech. A misspelling of a boilerplate word is still
  boilerplate, so *Univeristy of Oxford* resolves normally.
- **A country the table knows confines the guess.** If the CV says Italy and the table has Italian
  institutions, an Italian match or none — a guess from another continent contradicts the CV rather
  than answering it. An *exact* name still wins over a contradicting country field, and a country
  the table does not recognise (`U.S.A.`) never blocks a lookup.

The matcher stays deliberately conservative — `Washington University in St. Louis` returns
*unmatched* rather than silently scoring as *University of Washington*, and unmatched scores
*above* a known-poor rank. Check any name with `cvscan rank "IIT Delhi"`.
