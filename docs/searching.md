# Searching and filtering

## Filtering and search

Every extracted field is filterable, and free text searches the whole CV body via SQLite
FTS5 (prefix matching, `"quoted phrases"`, BM25 relevance weighted toward names).

```bash
cvscan search -q "arabic nlp"                       # free text
cvscan search --skill python --skill kubernetes     # all skills (--any-skill for any)
cvscan search --max-rank 50 --exclude-unranked      # top-50 institutions only
cvscan search --exclude-unranked                    # any institution the table knows
cvscan search --gpa-min 0.85 --gpa-max 0.95         # grade window
cvscan search --years-min 5 --years-max 12          # experience window
cvscan search --degree doctorate --language arabic --certification pmp
cvscan search --employer google --title "senior engineer" --current
cvscan search --location doha --email @example.org    # the candidate's own details
cvscan search --link github --publications-min 3
cvscan search --edu-min 80 --exp-min 70 --sort combined --json
cvscan search --skill python --limit 20 --offset 20            # paging
```

| Filter | Matches |
|---|---|
| `--university`, `--country`, `--degree`, `--skill`, `--language`, `--certification` | exact values, repeatable; every one listed must match (`--any-skill` relaxes skills) |
| `--max-rank`, `--exclude-unranked`, `--gpa-min/max`, `--years-min/max`, `--edu-min`, `--exp-min`, `--publications-min` | numeric bounds |
| `--employer`, `--title`, `--email`, `--phone`, `--location`, `--headline`, `--link` | case-insensitive substrings, folded for non-ASCII too (`öre` finds `Örebro`) |
| `--current` | has a role with no end date |
| `--in-field-only` | every qualifying degree is in computing |
| `--role` | a position's requirement and ranking, by its id in the [profiles file](positions.md#your-own-positions) |

The same filters exist on `GET /candidates` as query parameters, because both surfaces build the
same `SearchQuery`; the web app in `web/` filters through that endpoint.

`GET /candidates/{id}/pdf` serves the original document so a claim can be checked against the page
it came from. The file is served only when its SHA-256 still matches the candidate's id — a stored
source is just a path, and showing a different CV under someone's name would be worse than showing
none. An **uploaded** CV has no other copy — it is read from a temporary directory that is deleted
immediately — so the store keeps one next to the database, named by the candidate's id (which is
the PDF's hash), and deletes it with the candidate. Directory ingests are not copied: the file is
already where it was. Uploads therefore add their own size to the data directory; a few hundred KB
per CV.

The rows of a results table and its CSV export are built by `services.listing` (`table_rows`,
`to_csv`), so every client lists the same columns: name, institution, current or last employer,
rank, GPA, degree, tags, what earned *Featured*, the positions a candidate fits, h-index,
publications, the AI and leading years a research rung turns on, net years, the two scores, skills,
email and source.

## Describing the shortlist in a sentence

A shortlist can be described in words (`cvscan.interpret`):

> *a software or senior software engineer with experience in good companies*

The sentence becomes the ordinary filters — the position, the skills, the years, the exclusions —
which a reviewer can read, correct and undo one by one. Nothing it does is something you could not
have done by hand, which is what makes it safe to use. Neither the CLI nor the REST API offers it
yet.

**It tells you what it could not express.** The example above is the useful one: *good companies* is
not a field cvscan has — there is no measure of an employer's quality in the store. So it filters on
the rung and reports the rest:

> ⚠ Not filtered on — 'good companies': cvscan has no measure of an employer's quality

Inventing `employer = "Google"` would produce a plausible list that answers a question nobody asked.
A translator that quietly drops a clause is one you cannot rely on.

It is also given the store's **actual vocabulary** — the skills, employers, universities and tags
that exist — so "LLM experience" lands on a skill some candidate really has rather than one that
matches nobody and silently empties the list. And a sentence **narrows what you already had**
(`as_query` merges it over the filters already set): a tag set before typing is still set
afterwards, and a filter it had to replace is reported.

## Leaving out the kinds of engineer you are not hiring

A round for AI engineers draws network engineers, systems administrators, QHSE managers and telecom
planners, and a reviewer reading three hundred CVs spends most of that time deciding, one at a time,
that this one is not relevant. `cvscan focus` makes that decision once per candidate and stores it,
and the `exclude_fields` filter of `SearchQuery` then leaves out whole kinds at a stroke. `GET /facets`
counts each field (`fields_of_work`), because "exclude telecom" means nothing until you know whether
it costs you two candidates or sixty. Neither the CLI nor the REST API exposes this filter yet.

```sh
cvscan focus              # decide the unjudged ones
cvscan focus --again      # re-decide everybody
```

One judgement per candidate, from a short vocabulary: AI and machine learning, software, data,
infrastructure and cloud, networking and telecom, IT support, security, hardware and embedded, other
engineering, something else. Read from the **record** — the headline, the roles, the skills, the
assessment paragraph — so no PDF is reopened and a whole corpus costs one small call each.

**Why a judgement and not a word list.** In this corpus fifty-six candidates have "network",
"telecom", "infrastructure" or "cloud" somewhere in their job titles, and **twenty-six of them also
do machine learning** — an "RF Engineer & Data Analyst seeking a position in AI", an "AI researcher
specializing in deep learning for medical image diagnosis". A rule written against those words
throws away half the group, and it is the half worth reading. What someone's work *is* cannot be
decided by which words appear in it.

So the judgement carries two things a word list has no room for. Every one has **its reason**, which
is how you disagree with it:

> *A decade of .NET/ASP.NET, Web API, React, microservices and Kafka across courier, FMCG and media
> employers; LLM API integration and spaCy appear only in side projects as consumed tools.*

And a candidate whose field is something else but whose CV shows real machine-learning work — a
degree, a paper, a role that built models — is marked **also AI** and **survives the exclusion**.
Across the whole corpus that rescue keeps 11 of the 24 people in those three fields. Set
`keep_also_ai` off for the strict version.

Two things the filter will not do. It never hides a candidate **nobody has judged yet**: a CV
ingested this morning stays in the list until a pass reaches it, because "not classified" and
"excluded" are different facts. And nothing is excluded until you ask — the vocabulary is cvscan's
judgement, and a shortlist that silently drops whole kinds of engineer on cvscan's say-so is not one
you could defend.

## Candidates like this one

A reviewer who has found somebody good wants the others like them. `cvscan similar` and
`GET /candidates/{id}/similar` answer that.

"Like" is not textual resemblance — two CVs written from the same Word template look far more alike
than two careers do — so nothing embeds the raw document. Each candidate gets a **profile card**
built from the record cvscan already extracted and scored:

```
Role: Associate Professor
Fits: Scientist
Field: computing
Sector: academia
Stage: a long career, fifteen years or more, highest degree doctorate
Skills: Python, NumPy, scikit-learn, PyTorch, Keras, OpenCV, MATLAB, ...
Has some published work and has led teams.
An academic computer scientist with a PhD from Leicester (2012) and two decades of ...
```

Employers appear as their **sector**, not by name: for "another one like this", where somebody worked
is mostly incidental while what the place does is the signal. Years appear as **words** — an
embedding has no idea that 8 and 9 are close and 8 and 18 are not, so the arithmetic is done
elsewhere.

The score has three parts, because embeddings are bad at exactly what a reviewer checks first:

| part | weight | what it catches |
|---|---|---|
| **meaning** | 0.60 | "computational linguist" is "NLP researcher" — the thing no keyword search can do |
| **shared skills** | 0.25 | the toolkit, literally: PyTorch, Kubernetes. Skills that most of the corpus claims are ignored, since sharing one says nothing |
| **shape of the career** | 0.15 | same rung or one apart, same discipline, comparable years, same degree |

Every result carries its reasons, because a list of names with a number beside them is not something
a reviewer can act on:

```bash
cvscan similar arijo
```
```
Like Niaz Hussain Arijo

  Hayfa Blaiech Cherif · Scientist · 11 yrs · 4c8e21aa
    9 shared skills: NumPy, SciPy, scikit-learn, pandas, Matplotlib · both fit Scientist ·
    both studied computing · both hold a doctorate
```

The first search embeds the store — about 30 seconds for 300 CVs — and every later one takes under a
second, because a vector is recomputed only when that candidate's profile card actually changes. A
change of embedding model invalidates all of them, since vectors from two models do not live in the
same space and comparing them would rank confident nonsense.

It needs an OpenAI-shaped `/v1/embeddings` service: set `CVSCAN_EMBED_URL` and `CVSCAN_EMBED_MODEL`
(and `CVSCAN_EMBED_API_KEY` if it asks for one). Without them this feature says it is not
configured and everything else works. Choose a multilingual model if your CVs are not all in
English.
