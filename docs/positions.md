# Positions and shortlists

## Shortlisting for a position

The positions are not written into the code: they are read from a JSON file, the **positions
file**, which is where an organisation's hiring policy lives. The one cvscan ships —
[`src/cvscan/data/profiles.json`](../src/cvscan/data/profiles.json) — is an **example**: the two
hiring ladders of one research lab, described below so you can see what a positions file can
express. Replace it with your own ladders, and your own [Featured rule](#the-featured-rule), before
you shortlist anybody: see [Your own positions](#your-own-positions).

In the example, the two ladders are **exclusive**: a doctorate closes the engineering posts and opens the
research ones. So a shortlist for Software Engineer never surfaces a PhD, and the research
shortlists are where a doctorate is read.

A doctorate the candidate is still *doing* is neither. Nineteen CVs in a real corpus of 300 list one
in progress — one starting in 2026 — and reading those as doctorates tagged every one of them
Scientist and hid them from every engineering shortlist. So both ladders ask for a finished degree,
and the shortlist filter reads the same flag the position tag does. Searching by degree is separate:
`--degree doctorate` is a question about the degree on the CV, and still finds them.

One consequence worth knowing: a doctorate in neither computing nor mathematics fits **no
position** — not an engineer this process hires, and not a scientist either. On a real corpus of
300 that was 22 candidates, almost all with engineering doctorates. They stay in the store, still
findable without a position and by any filter, and they are shown as fitting *no open position*
rather than with a blank where a position would be.

| Position | Requirement | Ranked by |
|---|---|---|
| Research Assistant | **no doctorate**, up to 4 net years | featured, then education, then experience |
| Software Engineer | **no doctorate**, over 4 up to 10 | featured, then experience, then education |
| Senior Software Engineer | **no doctorate**, over 10 up to 15 | featured, then experience, then education |
| Principal Software Engineer | **no doctorate**, over 15 | featured, then experience, then education |
| Scientist | **computing or mathematics doctorate** | featured, then education, then experience |
| Senior Scientist | that doctorate, **over 7 years of AI work** | featured, then education, then experience |
| Principal Scientist | that doctorate, **over 10 years of AI work and over 5 leading** | featured, then education, then experience |

**The two ladders are not two sets of year bands.** An engineering level is a span of net
experience, so every candidate has exactly one. A research rung is not: above the first one it asks
what the years were spent *on*. Over seven years of artificial intelligence makes a Senior
Scientist; over ten of it *and* more than five in a leading post — lead, manager, director or
executive — makes a Principal, because that rung is a research lead and ten years of AI alone is
only half of it. Anything less, or the same years spent on other parts of computer science, is a
Scientist: the doctorate is the entry ticket, so the first rung is what a fresh PhD is for, and a
twenty-year systems career with a CS doctorate sits there too.

Both conditions are read strictly — *more than* seven, *more than* five — so a candidate exactly on
a boundary keeps the rung below rather than being rounded up into one. Whether a role was AI work is
decided per role by the extraction, from the role's own words, because "Research Scientist, protein
folding with transformers" is AI work and "Software Engineer, ML platform" may not be, and a keyword
list would answer that confidently and wrongly. A role the document does not settle counts as *not*
AI: the rung asks for evidence of ten years of it, and an unread role is not evidence. Whether a
role was a *leading* one is asked the same way, per role, rather than inferred from its seniority —
the titles on these CVs do not line up with a seniority ladder, since a Professor holding a chair
and supervising six doctoral students leads a research group while "Lead Engineer" can be an
individual contributor, and that is exactly the boundary the five-year gate is decided at. One rule
and no fallback: a role whose CV does not settle the question counts as not leading, including on a
record extracted before the flag existed — two rules answering one question would let a CV draw its
years from whichever was kinder to each role, and a record that old carries no AI flag either, which
already places it on the first rung.

The two numbers behind a rung are shown beside it — `cvscan show` prints them, and the research
summary (`services.listing.research_summary`) leads with them: *"Principal Scientist — 13.0 yrs of
AI work, 13.0 leading"*.
A rung a reviewer cannot check is a rung they have to trust.

**The two ladders measure years differently, deliberately.** Engineering counts *net* years,
discounting months that ran alongside a degree to a tenth. Research years count every month worked:
a doctorate's years *are* the research career, not a distraction from it, and the AI and leading
years are counted the same way. Measured the engineering way, a real candidate with 58 publications
and 13.7 years in labs came out at 4.7 net years. Where the two figures differ both are worth
showing — "4.7 net yrs · 13.7 research yrs" — so a tag never rests on a number the reader cannot
see. A month is one month however many roles cover it, and a month only an internship covers
counts at half, so "years of AI work" and "years of experience" are the same kind of number.
Mathematics counts as
the field alongside computing — a maths PhD doing machine learning is a research scientist by any
reading — and a doctorate the extraction could not classify does not open the ladder, because the
gate needs the field established rather than merely unrefuted.

Two consequences of the science track, both deliberate:

- **An academic career no longer zeroes a doctor's education.** The [all-academic gate](scoring.md#when-education-counts-for-nothing) exists for engineering posts; firing it on a CS PhD would hide exactly the people a research post is looking for. That the ladder *prefers* some industry exposure is said in the breakdown — "No industry role on the CV, which the science ladder prefers alongside the research" — rather than scored.
- **On the research ladder, the h-index decides the Featured label** — and is required for it.
  A candidate the ladder applies to is featured only if their h-index is known and has reached the
  bar for their own rung; not on where the doctorate was taken, not on a publication count, and not
  at all when no index can be had. Volume is what a CV says about itself; the index is the one
  measure of how the work was received, so a research post that cannot see it is not looking at a
  featured candidate. Judged against the candidate's own rung, because 12 papers is strong three
  years past a doctorate and thin for a Principal:

  | | Scientist | Senior Scientist | Principal Scientist |
  |---|---|---|---|
  | h-index at least (**required**) | 10 | 20 | 30 |
  | publications, for reference | 10 | 25 | 50 |

  Both figures are on display, not merely implied by a badge: both are columns in the results table
  and its CSV, `cvscan show` prints them against the bars for the candidate's own rung, and the
  research summary says the same in one line — *"Principal Scientist — 13.0 yrs of AI work, 13.0
  leading · h-index 18 (bar 30) · 40 publications (bar 50)"*. The gap is the useful part, because a
  missed bar says nothing on the badge.

  The reason names the bar it cleared — *"h-index 24 (Senior Scientist bar: 20)"* — and any
  institution or employer worth reading first is listed after it. In a real corpus of 301, **32 of
  the 35 research candidates stated a publication count and 5 an h-index**, which is why the index is
  *looked up* rather than merely read: an ingest that puts a CV on the research ladder without one
  asks OpenAlex about the ORCID written on that CV (see [h-index lookup](#looking-up-an-h-index)),
  and a candidate with no index from either source is not featured. Neither figure is ever estimated,
  and `--h-index-min` / `?h_index_min=` filter on whichever index is in force.

  The publication count is still shown against its bar, since it says how the
  record reads — it just cannot earn the label. It counts **published, accepted and in-press work
  only**: anything the CV marks submitted, under review or in preparation is left out, because work
  that may never appear is not a publication. A paper whose status the CV does not state is counted,
  since a CV listing papers plainly is listing published ones.

Featured is the [label above](scoring.md#the-featured-label): by default a top-60 institution or a
top-tier employer. It leads every position's order and filters nobody out — unless the position sets
`featured_first: false`, or the positions file [turns the label off](#the-featured-rule).

```bash
cvscan search --role senior-software-engineer
curl "localhost:8000/candidates?role=research-assistant"
```

The bands meet without overlapping — the lower bound of each is exclusive — so a candidate with
exactly ten net years appears under Software Engineer and nowhere else. Choosing a position
(`--role`, `?role=`) replaces the experience filters and the sort with its own, and `cvscan search`
states the rule it applied rather than leaving you to infer it.

From **Software Engineer** upwards, **where the candidate works** is shown beside the university —
*Cruise*, or *Cruise (last)* for a role that ended — in the **Employer** column of the results table
and its CSV (`services.listing.shown_employment`). Internships never stand in for it, and Research Assistants do not
show it: at that level the question a reviewer is asking is what someone studied, and the answer
would usually be a teaching assistantship. A role still held wins over any finished one; among
finished roles the latest end date wins; and a CV with no usable dates falls back to the first
non-internship role it lists, since CVs are written newest first.

Every candidate also **carries the position each ladder places them at**, whether or not you are
shortlisting: an indigo tag beside the name, a `Fits` column in the table, a line in `cvscan show`,
and `fits_roles` on the API.

### Your own positions

Copy `src/cvscan/data/profiles.json`, edit it, and point `CVSCAN_PROFILES` at the copy (in Docker,
a path inside the container, such as `/cvs/profiles.json`). The file is a list of **ladders**, each
a list of **positions**, lowest first:

```json
{
  "ladders": [
    {
      "id": "data",
      "label": "Data",
      "doctorate": "any",
      "positions": [
        {"id": "junior-analyst", "label": "Junior Analyst", "sort": "education-then-experience", "show_employer": false},
        {"id": "analyst", "label": "Analyst", "more_than": {"years": 3}},
        {"id": "lead-analyst", "label": "Lead Analyst", "more_than": {"years": 8, "leadership_years": 2}}
      ]
    }
  ]
}
```

A candidate is placed on **each ladder that admits them**, at the highest position whose thresholds
they all exceed. Strictly exceed: with `"years": 3`, exactly three years stays on the rung below.

| Ladder field | Meaning |
|---|---|
| `id`, `label` | A short id (lower case, hyphens) and the name shown. |
| `doctorate` | `"any"` (default): not considered. `"excluded"`: a finished doctorate of any subject closes the ladder. `"required"`: only a finished doctorate in computing or mathematics opens it. |
| `research` | `true` to show the published record and the AI and leading years on this ladder's candidates. Default `false`. |
| `positions` | Lowest first. |

| Position field | Meaning |
|---|---|
| `id`, `label` | As for a ladder. The id is stored with each candidate and used by `--role` and `?role=`, so keep it once candidates exist. Ids are unique across the whole file. |
| `more_than` | Thresholds, any of `years` (net years of experience), `ai_years` (years of AI work), `leadership_years` (years in a leading role). The first position sets none. Every later one sets at least one, and asks for at least what the one below asks. |
| `sort` | How its shortlist is ranked: `experience-then-education` (default), `education-then-experience`, `combined`, `education`, `experience`, `years`, `rank`, `name`. Featured candidates come first unless `featured_first` is `false`. |
| `featured_first` | Read featured candidates first in this position's shortlist, with `sort` deciding the order inside each group. Default `true`; `false` ranks by `sort` alone. Read when a shortlist is asked for, so changing it rescores nothing. |
| `h_index_bar` | Optional. Where set, a candidate at this rung is Featured only with an h-index at or above it, and ingest [looks one up](#looking-up-an-h-index) when the CV gives none. |
| `publications_bar` | Optional. Shown beside the candidate's publication count; it decides nothing. |
| `show_employer` | Show where the candidate works beside where they studied (`services.listing.shows_employment`). Default `true`. |

### The Featured rule

The positions file may also carry a top-level `featured` block, beside `ladders`, saying what earns
the [Featured label](scoring.md#the-featured-label). Leave it out and cvscan applies the defaults
below, which are its long-standing rule:

```json
{
  "featured": {
    "enabled": true,
    "institution_rank": 60,
    "employer_more_than_months": 12,
    "employers": "top_employers.tsv"
  },
  "ladders": [ ... ]
}
```

| Featured field | Meaning |
|---|---|
| `enabled` | `false` turns the label off everywhere: no candidate is featured, no shortlist reads anyone first, and the web app shows no Featured badge, filter, column, group or "featured first" wording (it asks `GET /capabilities`). `cvscan search --featured-only` is refused and hidden. Default `true`. |
| `institution_rank` | A qualifying degree from an institution at this world rank or better features a CV. `null` turns this route off. Default `60`. |
| `employer_more_than_months` | More than this many months at one employer in the employer table, internships left out and that employer's roles merged, features a CV. `null` turns this route off. Default `12`. |
| `employers` | Optional. The employer table, in the format of the bundled [`top_employers.tsv`](../src/cvscan/data/top_employers.tsv). A relative path is read from the folder the positions file is in; a file that is not there stops cvscan at startup. `CVSCAN_EMPLOYERS`, when set, wins over it. |

A rung's `h_index_bar` is the third route, and on such a rung the only one: it is set per position,
so it stays on when both routes above are `null`, and goes only with `enabled: false` or by removing
the bar. The bundled employer table is an opinionated example (big tech, frontier AI labs, companies
known for a hard technical interview), meant to be replaced with the employers your organisation
reads first, or emptied by setting `employer_more_than_months` to `null`.

**A changed rule rescores the store,** the same way a changed position does: the label is worked out
when a CV is scored and stored with it, and the `featured` block is part of what the store records
about the file. A block that states the defaults counts as no block, so adding one that changes
nothing rescores nothing. Two things the store cannot see: `featured_first`, which is read when a
shortlist is asked for and needs no rescore, and the *contents* of the employer table, so after
editing the table in place run `cvscan rescore` (as with `CVSCAN_EMPLOYERS` and `CVSCAN_RANKINGS`).

A position decided by years alone, with a rung above it also decided by years alone, filters as a
band of years. Any other position filters on the rung stored for each
candidate.

cvscan checks the file when it starts and refuses one it cannot use, saying why: a misspelt key,
an id used twice, or a rung that asks for less than the one below it. The file decides who is
placed where, but not what the extraction reads. "Doctorate in the field", "AI work" and "leading"
mean what they mean everywhere else in cvscan.

**Changing the file rescores the store.** The store records which file its positions came from. The
next time it is opened under a different one, every candidate is placed again from their saved
extraction. That costs CPU time and no model calls. Every surface that shares a database (the API and
the CLI) must use the same file, or each will keep re-placing the candidates the other one
placed.

### Positions from a job ad

Most hiring starts from an advert. Paste one (the web app's **Draft from a job ad**, or
`cvscan position draft job.txt`) and a model drafts a position from it. You see the draft as
fields you can edit, rank the list with it straight away, and save it if you want to keep it.

A drafted position has the fields a file position decides a shortlist with, under the same names:

| Field | Meaning |
|---|---|
| `label` | The name shown in the picker. |
| `doctorate` | `"any"`, `"excluded"` or `"required"`, exactly as for a ladder: `"required"` means a finished doctorate in computing or mathematics. |
| `more_than` | Any of `years`, `ai_years`, `leadership_years`. Strictly more than, as on a ladder, so "5+ years" drafts as `"years": 5` and someone with exactly five stays out. Edit it to 4.9 if that matters to you. |
| `sort` | How its shortlist is ranked. |
| `featured_first` | Read featured candidates first, as for a file position. Default `true`, which is what a position saved before the setting existed reads as. The editor shows it as *Featured candidates first*, and hides it when the label is turned off. Drafting from an ad never sets it. |

It stands alone rather than on a ladder, so there is no rung above it and no upper bound: "over
five years" includes everyone with more. The rung display settings (`h_index_bar`,
`publications_bar`, `show_employer`, `research`) are not part of it. Those are read off the rung a
candidate is stored at, and a position of your own places nobody.

**Every rule is quoted from the ad, then checked.** A draft takes two model calls. The first
reads the ad and returns each rule with the ad's own words for it. cvscan then checks those words
mechanically: the quote must be in the ad (spacing, case and typography aside), the rule's number
must be written in the quote ("twenty-five" never becomes 5), and the value must be one a position
can hold. The quote shown is always the ad's own text. The second call is a verifier. It sees the
whole ad and every rule that passed, with its quote and line, and says for each whether the ad
*requires* it (not a preference, a "nice to have" or an alternative), whether it is a minimum (not
a ceiling or a range), whether the ad negates it, whether the value matches, and whether the field
is right (AI work, leading people, or net experience). Only a rule it confirms is applied. Every
other rule stays unset and is shown under its field with its quote and the one-line reason, so
you can set it by hand if you disagree.

If the verifier cannot run (the model is down, times out, or answers for no rule), nothing is
applied. The draft says so, and every rule read is shown unchecked under its field. Nothing is
filled in: a rule the ad does not state stays unset. Editing a drafted rule detaches its quote,
since the ad no longer says it, and replacing a saved position's ad keeps only the quotes the new
ad still holds.

Most of an ad is skills, duties and preferences, which a position cannot hold. Those are listed
back under *not applied*, so you know the position covers part of the ad. Any skill the ad names
that some CV also lists is offered as a one-click skill filter. `scripts/eval_drafting.py` runs a
set of tricky ad phrasings against the configured model and prints what each became. It calls a
real model, so it is not part of the test suite.

**Saved positions live in the database**, next to the file's. They appear in the position picker,
as groups in Conversations, in `GET /saved-positions` and in `cvscan position list`, and can be
edited and deleted. The file's positions stay read-only: edit the file for those.

A saved position is read against the figures already stored for every candidate (net years, AI
years, years leading, the doctorate flags) when a shortlist asks for it. So saving, editing or
deleting one changes no candidate's placement or score and triggers no rescore. Its id is made
from its label when it is first saved and does not change after, so a bookmarked shortlist still
works after a rename. A label already used by a file position, a group (*Everyone*, *Featured*,
*No open position*) or another saved position is refused.

```bash
cvscan position draft job.txt                  # print the draft, with each rule's quote
cvscan position draft job.txt --json > p.json  # edit p.json, then:
cvscan position save p.json
cvscan search --saved senior-nlp-engineer
cvscan position edit senior-nlp-engineer p.json
cvscan position delete senior-nlp-engineer
curl "localhost:8000/candidates?saved_position=senior-nlp-engineer"
curl --get localhost:8000/candidates --data-urlencode 'custom_position={"label":"X","more_than":{"years":4}}'
```

Drafting needs a model (see [configuration](configuration.md)). A deployment that calls none
(`CVSCAN_BACKEND=sidecar`) can still save and use positions written by hand.

### Looking up an h-index

Nine of three hundred CVs stated an h-index — five of the thirty-five candidates the research ladder
applies to; the lookup below took that to twelve. Since the Featured label on that ladder is
decided by that number, the tool looks it up rather than shrugging: **by ORCID only**, against
[OpenAlex](https://openalex.org) (free, no key, no account).

Only by ORCID, and that is the whole design. Searching by name found twenty-five profiles for one
candidate — the one at his own university had an h-index of 1 against a real 18, and a namesake sat
there with 30. A wrong h-index on a real person's shortlist is worse than a missing one. An ORCID
carries a checksum, so finding one in a CV is a fact rather than a guess, and the query filters on
the identifier: the answer is the right person or nobody.

**And the profile has to be named like the candidate.** A CV is not the only place an ORCID appears
on it — a publication list carries coauthors' and a reference section carries a supervisor's — so a
returned profile is only accepted if it shares two words with the candidate's name, or one where the
register answers with a single word or initials ("S. A. Dar", "M. Al Sayed"). Two, because "Sara
Khan" is not "Imran Khan" on a corpus where Khan, Ali and Ahmed are the commonest surnames there
are, and the relaxation is one-sided: a CV name the extraction cut down to "Khan" is still held to
two words, or it would take the first coauthor of that surname. Accents fold, so do Latin letters
that carry no combining mark (Ł, Ø, Þ, ß); every dash and apostrophe shape a PDF font might carry is
normalized, and a compound name counts both split and joined, so "Al-Sayed", "Al Sayed" and "Alsayed"
are one name and so are "Mi Na Park" and "Mi-Na Park". A two-letter part is read as the name part it
usually is rather than a droppable initial, so "Li Wei" does not match a coauthor called "Wei Zhang";
names built only of short words ("Li He", "Ng An", a two-character CJK name) have to agree word for
word; and a CV with no name extracted gets no lookup at all, since with nothing to compare the
identifier would be taken on trust. If *two* ORCIDs on
one page could both be the candidate's, none is used — two plausible answers is no answer, and the
alternative is letting the order they happen to appear in decide whose h-index goes on a shortlist.

The higher of the two figures wins where both exist, since **an h-index only grows** — a CV written
two years ago understates a number the register has caught up with, and a register that has not
indexed a recent paper understates the CV. A candidate whose own figure sits below their bar is
therefore still looked up, because a request might settle it.

It happens in two places:

- **As a CV is ingested**, for a candidate the research ladder applies to whose CV states no index.
  `--no-lookup-h-index` turns it off, as does `CVSCAN_LOOKUP_H_INDEX=0` for the API and the
  container (there are no flags to pass those). The candidate is still stored when the lookup finds
  nothing — they are simply not featured.
- **After a rescore**, since a rescore is what decides which candidates the ladder applies to and
  which bar each is judged against; `cvscan rescore --no-lookup-h-index` skips it.
- **`cvscan scholar`**, which backfills a corpus ingested before this existed, or re-checks one as
  registers catch up. `--all` re-asks about every research candidate, not only those still short of
  their bar.

The candidate's own claim always wins where they made one, and the display says which is which:
*"h-index 8 (OpenAlex)"* beside the figure, *"h-index 24 via OpenAlex (Senior Scientist bar: 20)"* in the
featured reason. `CVSCAN_OPENALEX_MAILTO` identifies your deployment to OpenAlex, which asks callers
to for the faster pool.

**OpenAlex meters its API.** Since February 2026 every caller has a daily allowance of credits,
reset at midnight UTC. Measured against the live API on 2026-08-30, without a key: the allowance is
1000 credits; a filtered list query is billed and a single-entity lookup (`/authors/orcid:X`) is
served even with nothing left, so cvscan asks for every author it already has an identifier for that
way. The tariff has moved once already -- list queries were billed 10 credits earlier the same day
and 1 by the evening -- so treat the numbers as the register's business and the request count as
ours: reading an author's works once, rather than once per question, is what keeps a batch inside
any of these. A free key raises the allowance to 100,000; get one from
[openalex.org](https://openalex.org) and set `CVSCAN_OPENALEX_KEY`. Run out and the dossiers of the
rest say *"OpenAlex's daily allowance is spent; it resets in about 12h"* rather than reporting the
candidate as unpublished.
