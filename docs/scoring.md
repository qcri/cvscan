# Scores, labels and tags

## Scores

Two scores per candidate, both 0–100, both a weighted sum of named components. Nothing is
a black box: `cvscan show <name>` prints each component's contribution and every place a
default stood in for missing data.

| Education (weight) | Experience (weight) |
|---|---|
| Institution world rank — 45% | **Net** years of experience — 55% |
| GPA, normalized to its scale — 35% | Highest seniority reached — 25% |
| Highest degree level — 20% | Continuity and recency — 20% |

- **Institution rank** maps to coarse bands (top 5 → 100, top 25 → 95, top 100 → 85, …),
  so an approximate rank is good enough.
- **GPA** scores 0 at 60% of scale and 100 at full marks.
- **Net experience** is the years figure everything uses — the score, the sort, the filters
  and the listings. Months worked *while enrolled* count at **10%**: holding a job through a
  degree is real, but it is not a year of full-time practice. Someone who worked full time
  through a four-year degree and then two years after it reports 2.4 net years, not 6. The
  gross figure and what the discount cost are stated in the breakdown, so the number is
  auditable rather than mysterious.
- **Years** saturate: the curve reaches ~78 at ten net years and ~90 at fifteen, so a 25-year
  veteran does not swamp everyone. Internships count at half weight — and an internship during
  a degree is discounted by both. Overlapping roles count once; end dates are inclusive, so a
  one-month role counts as one month. Roles whose dates cannot be used are excluded and the
  exclusion is stated in the breakdown.
- **A degree's dates are year-granular** on a CV ("2020–2023"), so a degree covers January of
  its start year through December of its end year. A June graduate who worked that autumn has
  those months treated as study-time. Correcting the sidecar's `end_year` fixes it.
- **Every derived value states the day it was derived for.** A candidate carries `scored_as_of`,
  and "is this role still held?" is answered against that date everywhere — the score, the
  `current_role_only` filter, the `currently_employed` flag and the "present" labels. The
  extraction underneath is never rewritten, so a rescore against a later date re-reads what the
  CV actually said. Changing a scoring rule bumps a version the store records, and a database
  written by an older build recomputes itself when it is next opened. What it does *not* do is
  follow the calendar on its own: a corpus left alone for a month keeps the years it was scored
  with, so someone who has since crossed a band or a rung boundary crosses it on the next
  `cvscan rescore` (or the next re-ingest), not at midnight.
- **Continuity** starts at 100, loses 20 with no current role, and loses up to 30 more for
  time beyond a year that no role or degree accounts for. A degree in progress cancels the
  no-current-role penalty, and time spent studying is not counted as an employment gap —
  a PhD between an internship and a first job is not unemployment.
- **Missing data gets a neutral default, never a zero** — a CV that omits its GPA scores
  above one reporting a poor GPA, and the substitution is stated in the breakdown. Grading
  omission as failure would rank candidates by how much they disclosed. For the same reason
  an institution missing from the ranking table scores *above* one known to rank 5000th:
  the table's coverage is not the candidate's fault.
- **No cherry-picking.** GPA comes from the highest degree that reports one, walking down
  only when a degree is silent — a strong grade from an earlier, easier programme cannot
  stand in for a missing one. Institution rank is the best across degrees at associate level
  or above, so an elite bachelor's still counts but a two-week certificate cannot lend an
  elite institution's rank to the score. The breakdown names which institution the rank came
  from and which degree the grade came from.

Weights live in `scoring.Weights` and are validated to sum to 1.0. After changing them (or
the ranking table), `cvscan rescore` recomputes every stored candidate without paying for
extraction again.

## When education counts for nothing

Two gates zero the education score outright. A CV that fails either is marked **out of field**,
scores **zero** for education and is never [featured](#the-featured-label), with a note saying which
gate and why; `--in-field-only` (`?in_field_only=true`) drops them from a shortlist that should not
contain them.

1. **No computing-related degree.** At least one qualifying degree has to be in `computing` or
   `mathematics`.
2. **No industry experience.** *Every* role on the CV is academic — lecturer, postdoc, teaching or
   research assistant, PhD researcher. The opening is engineering work, and a career spent entirely
   inside a university has not shown the degrees applied to it. A single industry or government role
   clears it, and so does a single role the model could not place: that unplaced role is exactly
   where the evidence against an academic career would be, so it gets the same benefit of the doubt
   an unclassified degree gets above. A record extracted before roles carried a sector is therefore
   never zeroed by this.

The experience score is untouched by both: years worked are years worked. Only the credit for the
degrees goes.

One degree is enough: a computing bachelor's with an economics master's is in field, because a
second subject is a second subject and not a disqualification. The other degree is still named in
the breakdown — a reviewer wants to see it — it just does not zero the score.

The badge follows the *score*, not the gate, so a page of candidates reads consistently: whatever
zeroed it, an education that counts for nothing says **out of field**, and its tooltip is the
breakdown's own sentence. An academic-only CV also carries **academic only**, because the two causes
call for different second looks.

The model classifies each field of study into a family — `computing`, `engineering`,
`mathematics`, `science`, `business`, `humanities`, `other` — because "is Information Systems
computing?" is a question about meaning that a keyword list gets wrong in both directions.
What the families are *worth* is policy: `IN_FIELD_DISCIPLINES` in `scoring.py` is one set, and
today it holds `computing` and `mathematics`, so software engineering, AI, data science,
information systems, cybersecurity and computer engineering all pass, as does a maths degree, while
electrical engineering and physics do not. Add them to that set to admit them.

Two deliberate limits. Only degrees at associate level and above are held to the requirement — a
short business course alongside a computing degree is not a claim about what someone studied. And
a degree the extraction could not classify is never held against anyone; the breakdown says the
requirement was not checked.

## The Featured label

What earns the label is each organisation's call, so it is set in the positions file's `featured`
block ([The Featured rule](positions.md#the-featured-rule)), which can also turn it off entirely.
With no block, a CV is **featured** when either of two things is true:

- a qualifying degree from an institution in the **world top 60** (`institution_rank`), or
- **more than a year** (`employer_more_than_months`: 12) at an employer in the **top-employer table**
  (`src/cvscan/data/top_employers.tsv` unless replaced). The bundled table is an opinionated
  example — big tech, the frontier AI labs, and companies known for a hard technical interview —
  meant to be replaced with your own. An internship never counts, however long, and neither does a
  stint of a year or less: passing an interview is not the signal, the work holding up over time
  is. One employer's roles are merged first, so a promotion reads as one tenure rather than two
  short stints, and the reason states it — *"Google (3.2 yrs)"*.

Either route can be set to `null` to turn it off. On a rung with an `h_index_bar` the h-index is the
only route ([positions](positions.md#shortlisting-for-a-position)).

It changes no score, and it is never given to a CV that is [out of field](#when-education-counts-for-nothing) — the label exists to move a CV to the top of a shortlist, and a candidate who did not
study the field does not belong there on the strength of where they studied it. It does two things:
the label appears next to the name **stating what earned it** (*"★ featured · Stanford University
(#2), Cruise"*), and **shortlisting for a position reads featured candidates first** — within the position's band, and with the position's own ranking still
deciding the order inside the featured group and inside the rest. A position with
`featured_first: false` ranks by its own rule alone. Nobody is hidden by it; the
`--featured-only` flag (`?featured_only=true`) is there when you do want only those. Likewise
`--flagged-only` (`?flagged_only=true`) lists only the CVs carrying an integrity warning ([CVs that
try to manipulate the model](security-model.md)), which never changes a score.

The reasons are stated rather than reduced to a star, because this label moves a CV up the list:
"featured for Google" can be disagreed with, a star cannot. Both halves are data you can replace —
`CVSCAN_RANKINGS` for the institutions, and for the employers `featured.employers` in the positions
file or `CVSCAN_EMPLOYERS` (which wins), same format as the bundled files. The employer table is a
judgment call, not a ranking, and it is meant to be edited.

**When a change takes effect.** The label is worked out when a CV is scored and stored with it. A
changed `featured` block changes what the store records about the positions file, so the store
rescores itself the next time it is opened, from the saved extractions (CPU only, no model calls).
A block that states the defaults counts as none. Editing a ranking or employer table in place is not
seen: run `cvscan rescore`.

Both gates above override it: a CV whose education scores zero is never featured, whatever it says
about where the candidate studied or worked.

Employer names are resolved the way institutions are: normalized, then matched on the leading
words, so *Google LLC*, *DeepMind*, *AWS EMEA SARL* and *Huawei Technologies Co., Ltd.* all land on
their parent. A **one-word** entry only takes a following word when it is corporate noise (a legal
form, `Research`, `Labs`, `EMEA`), because otherwise *Apple Leisure Group* is Apple, *Square Enix*
is Block and *Fair Isaac Corporation* is Meta's FAIR lab — all four real companies, none of them
ours. The cost is that an unlisted division of a one-word company (*Amazon Alexa*) needs an alias
in the table; a missed CV is the failure this table should prefer. Internships count — passing the
bar is the signal, and it is the same bar. Adding the label to a store that predates it needs no
re-extraction: `cvscan rescore`, or just open the database, since the version bump recomputes it.

## The analysis paragraph

Each CV carries a paragraph written for whoever decides about an interview: what the person does,
what is strongest, and what to look at twice — experience outside software, recent roles that are
all management, education in another field, short tenures, unexplained gaps. It is `analysis` on
the extracted record (`cvscan show --json`, `GET /candidates/{id}`).

It is a **second model call with its own prompt**, so extraction stays a report of what the
document says and the two can change independently. The sidecar caches it with the extraction, so
re-ingesting costs nothing and a corpus whose sidecars predate the feature gains paragraphs on the
next ingest. A failed call leaves the extraction intact and is retried next time. Set
`CVSCAN_ANALYSIS=0` to skip it.

### Interview questions

Each record carries five questions to put to the candidate (`interview_questions`), written in a third
call that is given the assessment and the position their band places them in. They aim at what the
record leaves unsettled rather than what it already answers — a committee role with no matching
employment entry, whether a listed technology has ever run in production, why a rank has been held
since 2012, what a title recognised that the work did not.

A record ingested before these existed has nothing to re-read — an upload leaves no sidecar — so
`cvscan review` (`POST /review`) writes the assessment and the questions for stored candidates that
lack them, using the PDF the store kept. It does not re-extract: the stored extraction is the input,
so the pass costs one or two short calls per candidate and can be run again after a missing original
is uploaded.

## Tags

Everything else in the store is derived from the CV. **Tags are yours** — `shortlist`,
`phone screen`, `rejected`, `ask about the gap` — and they are the one thing here that no
re-extraction, rescore or re-index can touch.

```bash
cvscan tag "Amina Rahman" shortlist "phone screen"
cvscan untag "Amina Rahman" "phone screen"
cvscan tags                                  # every tag in use, with counts
cvscan search --tag shortlist                # any of the given tags
cvscan search --tag shortlist --tag hired --all-tags
cvscan search --untagged                     # what is left to triage
```

Tags show in a **Tags** column in the results table and its CSV (`services.listing`), and the tag
filter takes any of them, all of them, or the untagged. `GET /tags` lists the tags already in use,
so a client can offer them and a corpus does not sprout `shortlist`/`short-list`/`Shortlisted`.
Over HTTP: `POST /candidates/{id}/tags`, `DELETE /candidates/{id}/tags/{tag}`,
`GET /candidates/{id}/tags`, `GET /tags`, and `?tag=&tags_match=&untagged_only=` on the listing,
which also returns a `tags` map for the page it answered with.

Two deliberate choices. Tags live in their own table **without** the `ON DELETE CASCADE` every other
per-candidate table declares, because `_delete` runs as the first half of every upsert — a cascade
would throw a shortlist away the next time the CV was re-ingested; `Store.delete` clears them
explicitly instead. And they are matched case-insensitively while displayed as first spelled, so
`Shortlist` and `shortlist` are one tag everywhere, labelled the way whoever created it typed it.
