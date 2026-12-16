# Research and the virtual interview

## Researching a candidate

A CV is one document, written by the person it is about. **Research** goes looking for what else is
public — the GitHub account their CV names, a LinkedIn profile, papers, news, a personal site — and
answers two questions: what does the record add, and *is it the same person*.

The second question is the point. "Ahmed Ali, software engineer" matches thousands of people, and a
dossier that quietly credited a stranger's repositories to a candidate would be worse than none. So
every source carries its own verdict and the reason for it:

| verdict | what it means |
|---|---|
| **stated** | the CV itself gives this account. Nothing was inferred. |
| **corroborated** | something beyond the name agrees — employer, university, city, field, a co-author, an institutional email. |
| **unconfirmed** | the name matches and nothing else does. Look before believing it. |

The judge is also asked to name the pages that are **not** the candidate — rejecting a namesake
explicitly is part of the work, and a search that quietly ignored them would be indistinguishable
from one that never looked. Those pages are not stored: a page about somebody else is not part of a
dossier about this person. Only the count is kept, so *"12 sources · 8 namesakes rejected"* reads
differently from *"12 sources"*.

A real run on one candidate kept twelve sources of twenty — a university staff page, a workshop paper
whose institutional email matched a post on the CV, a Wikidata entry with the same PhD — and rejected
eight namesakes: a Google Scholar profile for a different academic in another field, a paper by a
"Niaz Hussain **Soomro**", a LinkedIn IT professional in North Carolina, an unrelated GitHub account.
It also noted what the CV does not say: the GitHub account is three small repositories with no stars,
and the university's own page calls him Professor where the CV says Associate Professor.

Confidence is **capped by the evidence in code**, not left to the model: a pile of name matches
cannot add up to certainty however many there are, corroboration reaches 0.7, and only an identifier
the candidate's own CV states can go higher.

```bash
cvscan research amina                 # research, or show what was already found
cvscan research amina --refresh       # research again, keeping the old version too
cvscan research amina --versions      # every version, newest first
cvscan research amina --version 2     # one of them
cvscan research amina --delete 2      # delete that version; the others stay
```

Or over HTTP: `POST /candidates/{id}/research` runs it, `GET /candidates/{id}/research/versions`
lists the versions, and `DELETE /candidates/{id}/research/{version}` deletes one. A version an older
build wrote that no longer parses is listed as *"will not read"* rather than hidden — it is still a version you put
there, and still yours to delete.

**Nothing is looked up until you ask.** It spends search quota and reads about a real person, so it
is never part of ingest. **Every run is kept as its own version** rather than replacing the last: a
dossier is what the web said on one day, and last month's is not a mistake to be corrected. Delete
whichever versions you no longer want; the rest are untouched.

### What they have published

For a candidate whose CV names an ORCID that is theirs, the dossier carries their published
work as well. The identity rule is the one the h-index already uses and is not relaxed:
nothing is looked up by name, the ORCID comes off the CV, and the profile behind it has to be
named like the candidate — attributing somebody else's papers would be a worse mistake than
attributing their h-index.

It shows their **three most-cited works**, or their three most recent when nothing of theirs
has been cited yet, and says which of the two you are looking at — and says a third thing when
neither is true. If nothing is cited and the register will not answer for the newest either,
the works in hand came back ordered by a column that is entirely zero, which is no order at
all: they are shown as *some* of the candidate's work rather than relabelled as their latest,
because inventing a fact costs an early-career candidate more than admitting a gap does. Each carries what it takes
to judge it — the year, the venue, whether it is a peer-reviewed paper or a preprint, how many
authors and where the candidate stands among them — and a sentence on what the work actually
did. Then a reading of the body as a whole: `groundbreaking`, `significant`, `solid`,
`slight`, or `too-early`, with a few sentences on what they have accomplished and what it
contributes to their discipline.

The scale is calibrated on purpose. Most competent research is `solid` — that is what normal
science looks like, and a scale on which everyone is significant costs the credit to a
candidate who genuinely is. Citation counts are read against the age of the work and the
citing habits of the field, so forty citations on a paper from last year is not the same fact
as forty on one from 2011, and a small field is not compared with machine learning on raw
counts. `too-early` exists so a first-year researcher is not condemned for citations their
2026 preprints have not had time to collect.

Beside the papers, the register answers three questions a CV cannot be asked to answer about
itself: **the shape of the career** (output by year, and how much of it is recent — a record
that stopped in 2019 and one still running are different candidates, and a gap is the one
thing a CV is written to smooth over), **what the work is actually about** (a candidate
presenting as one kind of researcher whose published record is entirely in another field is
worth knowing before the interview), and **retractions**, which are rare, factual, and would
never appear among somebody's three most-cited papers.

Retractions are named, not just counted, and that is a fairness decision rather than a
completeness one. Two candidates in the sample corpus have them; all five of those papers are
2022–23 Hindawi journals, which is the mass special-issue withdrawal rather than anything
about the authors. A reviewer shown "4 retracted" infers misconduct. A reviewer shown four
titles from three journals in one eighteen-month window can see what actually happened, and
the judge is told to make that distinction and not to imply misconduct the record does not
show.

The same question is asked of the GitHub account: `last push` is the freshest push across
every repository they own, not just the starred ones, because the popular repository is
usually the old one and stars alone cannot tell a working account from an abandoned monument.

The standing is a word for a reviewer to read beside the evidence it was drawn from, and
deliberately not a filter, a sort key or a score: nothing in cvscan ranks, gates or shortlists
on it. A one-word judgement of somebody's research is worth having next to the three papers it
was made from, and worth nothing as a number to sort three hundred people by.

It needs `TAVILY_API_KEY` for the web and a model to judge what it finds, so a sidecar-only
deployment (`CVSCAN_BACKEND=sidecar`, which never calls a model) reports research as unavailable
rather than offering a button that spends search quota to reach a knowable failure. A dossier already
stored stays readable and deletable either way — research that cannot *run* here is not research you
should lose. `GITHUB_TOKEN` is optional — a token with no permissions at
all lifts GitHub's rate limit from 60 requests an hour to 5000 — and when the limit is hit, the
dossier says so rather than reporting an empty account, because "no repositories" and "GitHub would
not answer" mean opposite things to a reviewer. An organisation account a CV links is reported as
one: it says something about the project, nothing about who the candidate is.

### At a frontier AI lab

A dossier ends with one question answered plainly: on this evidence, what would a lab building
frontier models make of them. Two numbers out of 10 — **as a scientist** and **as an engineer**,
because the same evidence does not read the same for the two jobs — the track the evidence fits,
the verdict itself, and the evidence each number rests on.

The bands are written down and shown beside the score, because a number without a rubric is a mood:
10 is *"work the lab's own staff read, cite and build on"*, 8 is *"a strong hire at a lab that turns
away most PhDs"*, 2 is *"no AI work in evidence; their strength is somewhere else, and may be real"*.
On the sample corpus the scores land where that rubric says they should — one 8, one 6, a pair of 5s,
and everybody else between 2 and 4 — rather than clustering on 7, which is what an unanchored scale
does to every candidate it is given.

Evidence is not decoration under the number, it is the reason a reviewer can disagree with it, so
the code enforces what the prompt asks for rather than trusting it. A strength with no source is
dropped. A strength is sanitised before it is judged non-empty, so a citation that renders as
nothing cannot count as one. Each score is checked against *its own* evidence — a scientist number
resting entirely on somebody's infrastructure work is the confusion two numbers exist to prevent —
and a score of 6 or more with nothing behind it carries *"cvscan asked for the evidence behind this
score and the judge gave none"* into its gaps. **Not scoring is a valid answer**: where cvscan could
not see enough, it says so instead of guessing a 6, because a 6 meaning "I do not know" reads exactly
like a 6 meaning "promising".

It runs for every researched candidate, publications or not — an engineer who has built things and
never written a paper is the case a publication record cannot answer, and refusing to judge them
would read as having found nothing. Everything quoted into that judgement — the CV, role summaries,
abstracts, repository descriptions, web pages — was written by somebody who wants the job, so each
block is fenced, the fence is named to the judge as the boundary, and `quoted()` defuses any fence
markers inside the text itself. An attempt to steer the score is reported in `gaps` rather than
silently ignored: a reviewer should know an application tried it.

## The virtual interview

The virtual interview (`cvscan interview`, `POST /candidates/{id}/interview`) runs cvscan against
itself. It writes up to ten questions a frontier AI lab would
put to this candidate for a named position — Research Assistant through Principal Scientist, defaulted
to the rung they fit and changeable — answers each one **from the evidence already gathered**, grades
what is behind each answer, and gives a verdict of **hire**, **no-hire** or **can't judge**.

**Nobody is contacted and nobody is asked anything.** The answers are what the CV, the publication
record, the checked claims, the repositories and the pages tied to this candidate support them
saying, each carrying the sources it was drawn from. That sentence appears above every interview on
every surface, because a page of questions and answers looks exactly like a transcript and a reviewer
who reads it as one has been told a real applicant said things they never said.

Three model calls, and the split is the point: a model that writes a question and answers it writes
questions it can answer, and one that answers and marks in the same breath marks its own writing.
Separating **ask → answer → grade** lets the grader check each answer against the sources it named
and against the same evidence it was drawn from — the only step in the pipeline that can catch an
answer for going past its record.

What is graded is therefore not a performance. `Coverage` (*from-the-record*, *partly*,
*not-in-the-record*) is a statement about **what cvscan knows**; `Mark` (*strong*, *adequate*, *thin*,
*unevidenced*) is a statement about **the evidence**. A question the record cannot speak to is a gap
in the corpus, never a candidate who answered badly — and three rules hold that line in code rather
than in a prompt:

- **An answer naming no source is not an answer.** It keeps its text, so you can see what was
  written, and is relabelled *not-in-the-record* with a note saying cvscan asked and nothing came.
- **Answers and grades are joined to questions by number**, never by order, so a short or shuffled
  reply cannot slide an answer under somebody else's question.
- **A verdict needs enough answered questions to mean anything.** Below half, it becomes *can't judge*
  whatever the grader concluded, with the grader's reasoning kept underneath. This matters most in
  the *no-hire* direction: a thin corpus is not a weak applicant, and that is the confusion that
  costs somebody an interview they should have had.

Every run is kept as its own version and any version can be deleted, like research. An interview run
before a candidate has been researched rests on their CV alone — `cvscan interview` says so before it
runs, and the stored interview says so afterwards.
