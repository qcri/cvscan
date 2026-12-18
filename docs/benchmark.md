# Extraction accuracy by model

cvscan's scores are only as good as the fields a language model reads off each CV. This page
measures that reading: every CV in a synthetic set is extracted by each model three times and
compared with a hand-written reference on the fields that cvscan's scores and filters depend on
(listed under [Method](#method)). The script is
[`scripts/benchmark.py`](../scripts/benchmark.py); the raw extractions behind every number are in
[`benchmarks/results/raw/`](../benchmarks/results/raw/).

## Results

19 CVs with a text layer plus one image-only CV, three runs per model. Each cell is the mean ± the
sample standard deviation over the three runs.

| Metric | gpt-6.1-sol | claude-opus-5 | gemini-3.1-pro | gemini-3-flash | gemini-3.1-flash-lite |
|---|---|---|---|---|---|
| Name, exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.5% ± 6.1 |
| Email, exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 91.2% ± 3.0 |
| Phone, digits exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.5% ± 6.1 |
| Education entries, precision | 100.0% ± 0.0 | 100.0% ± 0.0 | 92.9% ± 0.0 | 92.9% ± 0.0 | 83.4% ± 4.0 |
| Education entries, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 92.9% ± 0.0 | 92.9% ± 0.0 | 77.4% ± 2.1 |
| Education: institution, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Education: degree level, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.4% ± 0.0 | 96.4% ± 0.0 | 97.4% ± 2.2 |
| Education: start and end years, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.4% ± 0.0 | 96.4% ± 0.0 | 86.0% ± 5.7 |
| Education: in progress / not a degree, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Experience entries, precision | 98.0% ± 0.0 | 100.0% ± 0.0 | 98.0% ± 0.0 | 100.0% ± 0.0 | 88.5% ± 6.3 |
| Experience entries, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 82.0% ± 7.2 |
| Experience: employer, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Experience: title, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 97.8% ± 2.3 |
| Experience: start and end dates, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 90.7% ± 4.3 |
| Seniority agrees with reference (judgement) | 96.0% ± 0.0 | 96.7% ± 1.2 | 94.7% ± 2.3 | 94.7% ± 1.2 | 96.5% ± 2.3 |
| Skills, precision | 75.7% ± 3.1 | 99.5% ± 0.9 | 100.0% ± 0.0 | 99.2% ± 0.8 | 100.0% ± 0.0 |
| Skills, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.0% ± 6.9 |
| Years of experience, mean abs. error | 0.01 ± 0.01 | 0.00 ± 0.00 | 0.02 ± 0.00 | 0.00 ± 0.00 | 1.26 ± 0.90 |
| Education score, mean abs. difference | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 1.07 ± 0.20 |
| Experience score, mean abs. difference | 0.10 ± 0.01 | 0.06 ± 0.05 | 0.08 ± 0.05 | 0.36 ± 0.20 | 6.08 ± 4.41 |
| Failed extractions (of CVs × runs) | 0 / 57 | 0 / 57 | 0 / 57 | 0 / 57 | 2 / 57 |
| Latency per attempt, median s | 15.5 | 14.5 | 25.9 | 7.1 | 9.8 |
| Tokens per attempt, mean in / out (attempts counted) | 5,276 / 984 (57) | 6,930 / 1,218 (57) | 4,796 / 2,278 (57) | 4,796 / 1,045 (57) | 5,390 / 1,918 (56) |
| Image-only PDF: completed / name right / roles right | 3/3 runs; 3/3; 6/6 | 3/3 runs; 3/3; 6/6 | 0/3 runs; 0/3; 0/6 | 0/3 runs; 0/3; 0/6 | 0/3 runs; 0/3; 0/6 |

Run on 16 December 2026 with cvscan's own extraction prompt and schema at the default reasoning effort
(`medium`), no sidecars, the ranking table empty. Gemini models were reached through an
OpenAI-compatible gateway, GPT through Azure's Responses API, Claude through Microsoft Foundry.

What the numbers say:

- **GPT-6.1 (cvscan's live provider) and Claude Opus 5 get every name, contact, degree and role
  right on the compared fields** on all 19 text CVs, in all three runs; GPT also lists Owen McAllister's bootcamp as
  a job as well as a course, one extra role per run (the 98% experience precision). What separates
  them is skills: about a
  quarter of the skills GPT lists are not in the CV's Skills section but taken from the rest of
  the page ("Demand forecasting", "Observability", "Payments"). They are not invented, but they
  are not what the reference lists, so they cost precision. Claude stays with the Skills section.
- **Gemini 3.1 Pro and Gemini 3 Flash make one systematic error**, in every run: they read a
  Scottish "MA (Hons) History" as a master's degree (in Scotland it is an undergraduate degree),
  and they give the 12-week bootcamp beside it a start year the page does not print. Both are on
  one CV (`owen_mcallister`), which is why education precision and recall are 92.9% rather than
  100%. GPT and Claude get both right. Gemini 3.1 Pro, like GPT, also lists the bootcamp as a job
  (98% experience precision); Gemini 3 Flash does not. Otherwise these two are as accurate as GPT
  and Claude; Gemini 3 Flash is the fastest model tested.
- **Gemini 3.1 Flash-Lite is not accurate enough to score with.** It often leaves end dates
  empty, so a finished role reads as undated (the years error and the 6-point experience-score
  error come from this), sometimes drops a whole section, and twice wrote until it hit the
  16,000-token budget (on the two-column and the grouped-skills CV).
- **The image-only CV** is read only through providers whose adapters send the PDF itself (Azure
  and Foundry). In all three runs both got its name, email, phone, degree, both roles and all six
  skills right (GPT listed five skills more, from the rest of the page), with no difference in
  years or scores. cvscan's OpenAI-compatible adapter sends text only, so the Gemini models never
  saw it -- a limit of the adapter, not a measurement of those models.
- **Seniority**, a judgement, differs from the reference on 1 role in 20 to 30 for every model.
  For GPT, Claude and Gemini 3.1 Pro, the experience-score difference comes from one such
  judgement on `amina_rahman` (1.75 points, in two or three of the runs; see the reference check)
  plus, for GPT and Gemini Pro, the extra bootcamp role (0.32 points). Gemini 3 Flash's larger
  0.36 comes mostly from reading the lecturer on `helen_park` as less senior in two runs.

## Method

**The CVs.** 20 synthetic CVs: the 8 in [`samples/`](../samples/) and 12 in
[`benchmarks/cvs/`](../benchmarks/cvs/), written to be harder than the samples:

| CV | What makes it hard |
|---|---|
| `lena_hoffmann` | German section headings, `MM/YYYY` dates, "heute" for an ongoing role |
| `camille_durand` | French throughout, French month names, the same employer twice (internship, then job) |
| `tomas_rivera` | two columns whose text interleaves line by line in the PDF's text layer |
| `helen_park` | academic CV: year-only dates, a publication list, teaching and grants sections |
| `owen_mcallister` | career changer: a Scottish MA (an undergraduate degree), then a bootcamp that is not a degree |
| `nadia_kowalski` | two long unexplained gaps between roles |
| `rafael_costa` | overlapping roles: a full-time job, a part-time lectureship and freelance work at once |
| `aisha_bello` | image-only PDF (a scan): no text layer at all |
| `kenji_watanabe` | month names, three promotions at one employer, a certification |
| `maya_goldberg` | student: degree in progress ("expected 2027"), a co-op, an internship, a current TA role |
| `samuel_mensah` | experience and education laid out as tables, dates in the first column |
| `ingrid_solberg` | abbreviations ("Sr.", "Univ. of Oslo") and skills grouped under category labels |

The candidates, their contact details and their career histories are synthetic. The universities
are real, because cvscan looks institutions up by name; so are the technologies and
certifications, and, in the 8 samples, some employers (Monzo, Optiver, Dell, ...). The 12 new CVs
use invented employers. `benchmarks/make_cvs.py` writes each new CV's reference by hand as the
record a careful reader would produce, then renders the PDF from it. A test checks that the saved
reference is exactly the generator's, and that the name, email, phone, every employer, title and
date range, every degree, institution and year range, and the Skills line are printed on the page
as the reference has them (dates and abbreviated institutions in the page's own format). Judgement
fields -- seniority, discipline, sector -- are the most defensible reading, not printed facts; the
image-only CV was checked by eye. The 8 samples'
references are the `.cv.json` sidecars the quick start loads; they were checked by hand against their
PDFs (see [Reference check](#reference-check)).

**Extraction.** Each CV goes through `LLMExtractor` exactly as `cvscan ingest --backend llm` sends
it: the PDF's text layer, or for a scanned PDF the file itself to a provider that reads PDFs. No
sidecar is read or written, and the analysis paragraph is not requested. Up to four CVs per model
are in flight at once.

**Comparison.** Mechanical, with no model judging another model's output, so an error is counted
as one. Only the fields below are compared: a degree's written name, field of study, grade and
honours, a role's location and summary, languages, certifications and links are not checked
directly (grade, discipline and seniority reach the score rows):

- **Name and email**: exact after folding case and whitespace. **Phone**: the same digits.
- **Education and experience entries** are first paired, reference to extraction, one to one. A
  pair is allowed only if its anchor agrees (the institution, or the employer) or every other
  compared field does, so two unrelated entries are never paired. Among allowed pairings the one
  chosen maximises fully correct pairs, then pairs, then agreeing fields, and it is found exactly
  rather than greedily, so it does not depend on the order either side lists its entries. An
  entry counts as **correct** only if every compared field is right: institution, degree level,
  start and end year, and status (in progress or finished, a degree or not, such as a bootcamp)
  for education; employer, title, and start and end for experience. **Precision** is correct
  entries over extracted entries, **recall** correct entries over reference entries, summed over
  all CVs (micro-averaged). The per-field rows show which field was wrong on the paired entries.
  Ties between equally good pairings are broken by a fixed order of the entries' content, so every
  number is the same whatever order either side lists its entries in.
- **Dates** are compared exactly as `YYYY-MM` or `YYYY`; `present`, `current` and a missing end on
  a role flagged current are one value. A month invented for a year-only date, a start year the
  page never shows, or an end date on a role also flagged current, is an error.
- **Names** of institutions, employers and titles are folded before comparison: accents, case and
  punctuation removed, a leading "The" dropped, and a short list of unambiguous abbreviations
  expanded (`Sr.` → senior, `Univ.` → university, and a few more). Institutions and employers
  also lose a parenthesised aside ("(NTNU)"), and employers a trailing legal form (`GmbH`, `AG`,
  `SAS`, `AS`, `Ltd`, ...). Titles keep `+`, `#` and parenthesised words, so "C++ Developer" is
  not "C# Developer". Then an explicit alias list applies: cvscan's curated university aliases (`MIT`), less any alias two
  universities share, and [`benchmarks/aliases.json`](../benchmarks/aliases.json), which holds only
  genuine synonyms. There is no fuzzy matching: "Universidade de Sao Paolo" is not "Universidade de
  São Paulo".
- **Skills** are folded to letters, digits, `+` and `#` ("Node.js" = "NodeJS", "C++" ≠ "C"), then
  resolved through the same alias list (`RAG` = "Retrieval-Augmented Generation"), and compared as
  sets. The reference lists the CV's Skills section and nothing else. The 12 new CVs name no
  technology outside it; the samples sometimes do (Amina Rahman's "AWS Certified Machine Learning"
  certification, while AWS is not in her skills). A model that also lists skills or topics from the
  rest of the page ("Demand forecasting", "AWS") loses precision: read skills precision as "stays
  with what the CV lists as skills", and recall as "found them all".
- **Seniority** is a judgement, not something printed on the page, so it is reported as agreement
  with the reference's reading, over the roles that were paired, rather than accuracy.
- **Years and scores** are computed by cvscan's own scoring from the reference and from the
  extraction, as of 1 December 2026, and the absolute difference averaged over CVs. This is the
  error a reader of the scores actually sees, and it folds in judgement fields (seniority, a
  degree's discipline, a grade's fraction) that the field rows do not.
- **A failed extraction** stays in as an empty record: it costs recall, the name and contact rows
  and the year and score errors. Dropping it would score a model only on the CVs it managed to
  read. An empty record has no entries to pair, so it does not move precision or the per-field
  rows, which describe what was read; the failed-extraction row says how many there were.
- **Latency and tokens** are per attempt, failed attempts included: a model that fails slowly has
  still spent the time. That includes an attempt retried after a network error (kept as
  `<cv>.attempt-<n>.json` beside the result, counted in latency, not in accuracy). Tokens are as the provider reported them; the count of attempts that
  reported any is in brackets.
- **The image-only CV** row says, over three runs, how many extractions completed, how many had the
  name right, and how many of its roles were right.
- **The image-only CV** is reported on its own row and kept out of the averages: a text-only
  provider cannot read it by design, and averaging it in would penalise the provider rather than
  the model.

**Variance.** Each model extracts the whole set three times. Every metric is computed per run;
the table shows the mean and the sample standard deviation across the three. A standard deviation
of zero means three identical results, not a precise estimate. A metric undefined in some run (a
precision with nothing extracted) is marked with the number of runs it covers.

**Completeness.** Every saved extraction records the provider, model, effort, token budget, a hash
of the endpoint that served it (the URL itself is not published), and hashes of the PDF and of the
prompt and schema. A result made from another version of a CV or the prompt is re-extracted rather
than reused; a label already used by another model, endpoint or setting is refused; a column whose
results come from more than one setup, or from another model than the one named, is reported as
incomplete; and
the script will not write a report with any extraction missing unless `--partial` is given, in
which case the report says so at the top.

## Reference check

The references are the ground truth, so they were checked by hand against the text of every PDF.
**Nothing in `samples/` was changed**; these are reported for the maintainers to decide on:

- The `samples/*.cv.json` sidecars are **not** what `scripts/make_samples.py` writes. They are an
  earlier model's extraction of the PDFs, refreshed by hand when the organisations were renamed.
  On every field this benchmark compares they agree with the PDFs, with these exceptions in
  judgement and presentation:
  - `amina_rahman`: "Senior Research Scientist" has seniority `lead`; the generator says `senior`,
    and so do all four accurate models in most runs. This one judgement is a 1.75-point
    experience-score difference and most of the top models' remaining experience-score error.
  - `fatima_zahra_alaoui`: the freelance "Web Developer" role is `mid`; the generator says
    `junior`, and Claude and Gemini 3.1 Pro mostly read it as `junior` too. The institution carries
    accents ("Institut Spécialisé ... Appliquée") that the PDF does not print; harmless here,
    because names are compared without accents.
  - `priya_venkatesan`: `gpa_raw` is "GPA 8.6/10" rather than "8.6/10" as written after the label.
  - `daniel_okafor`: the PDF prints "GPA First Class Honours | First Class Honours", a renderer
    quirk of `make_samples.py` (the classification is both the grade and the honours).
  - `sector`, `leads` and `ai_work` were added to the 8 sidecars after these runs, each role's
    value being the majority of the 15 extractions here (true only with 8 or more votes for true).
    None of the three is scored here, but cvscan's research scoring reads them.
- The new references in `benchmarks/cvs/` were corrected four times after the first run, each a
  mistake in the reference rather than in a model, and the affected CVs re-extracted where the
  page changed:
  - `owen_mcallister`: the bootcamp's start year was 2021, but the page prints only "2021"; it is
    now unknown, as the benchmark's own rule about years the page does not show requires.
  - `ingrid_solberg`: a role summary mentioned Linux, which is not in the Skills section; a model
    listing it would have lost precision for reading the page correctly. The word is gone.
  - `kenji_watanabe`: "Team Leadership" was in the skills, but the schema excludes soft skills. It
    is now "Spanner".
  - `helen_park`: the lecturer role was seniority `mid`, while the same reference says she leads a
    research group (`leads=True`, four PhD students). GPT, Claude and Gemini 3.1 Pro read it as
    `lead` in every run, and `lead` is the consistent reading, so the reference now says so.
- Three genuine synonyms were added to `benchmarks/aliases.json` after the first run, when the
  outputs showed them: "Apache Airflow", "Apache Kafka" and "Apache Spark" for the plain names.
- One GPT request timed out on the Azure side after 600 seconds. It was re-run, and the failed
  attempt is kept beside the result as `raw/gpt-6.1-sol/run1/lena_hoffmann.attempt-1.json`: it
  counts in GPT's latency, not in its accuracy. That was the only retry; every failure in the table
  is a model's own.

## Limits

- **Small and synthetic.** 19 readable CVs holding 50 roles, 28 degrees and 125 skills: one
  entry is 2 to 4 points of precision or recall, so a difference of a few points between two
  models is one or two entries, and three runs cannot tell such models apart. The CVs are
  cleaner than real ones -- generated PDFs, one page, consistent formatting. Accuracy on real CVs
  is not measured here and is likely lower.
- **Mostly English, Latin script.** Two CVs use French or German headings; none is in Arabic,
  Chinese or another script, and none mixes languages on one line.
- **Not the scoring.** This measures whether fields are read correctly, not whether the scores
  are a good way to rank people: see [Limits worth knowing](limits.md).
- **One prompt, one effort.** Every model gets cvscan's prompt at `medium` effort. A model might
  do better with its own prompt or more reasoning; the numbers are for cvscan as it ships.
- **A gateway in the way.** Latency includes the gateway or Azure in between, at the time of the
  run, with up to four requests in flight. Treat it as a rough ordering, not a service level.
- **Tokens, not cost.** Tokens are what each provider reported. Prices change and differ by
  contract, so no cost is computed.

## Reproduce it

One command, from a checkout, with each provider configured as in [Configuration](configuration.md):

```bash
CVSCAN_LLM_BASE_URL=https://your-gateway/v1 CVSCAN_LLM_API_KEY=... \
uv run python scripts/benchmark.py --runs 3 \
  --model openai=gemini-3.1-pro-preview@gemini-3.1-pro \
  --model azure-openai=gpt-6.1-sol \
  --model foundry=claude-opus-5
```

It writes `benchmarks/results/results.json` (every metric, per-CV rows, failures with their
messages) and `benchmarks/results/results.md` (the table above), and saves each extraction under
`benchmarks/results/raw/<model>/run<k>/`. A saved extraction is reused, so an interrupted run
resumes where it stopped; `--fresh` re-extracts. `--report-only` rebuilds the tables from the saved
extractions without calling any model, which is how to check the numbers here; name the models with `--model` to keep their column order. Unset
`CVSCAN_RANKINGS` to score against the same empty ranking table as this page.

## Add a model

A model is `provider=model`, with an optional `@label` for its column:

- anything behind an OpenAI-compatible endpoint (OpenAI, Ollama, vLLM, LM Studio, OpenRouter, a
  LiteLLM proxy, a gateway): `--model openai=llama3.1:70b`, with `CVSCAN_LLM_BASE_URL` (and
  `CVSCAN_LLM_API_KEY` if it needs one) pointing at it;
- Claude: `--model anthropic=claude-opus-5`, or `foundry=...` on Microsoft Foundry;
- GPT on Azure: `--model azure-openai=<deployment>`.

Models sharing one provider share its settings, so two OpenAI-compatible endpoints need two runs
with different `CVSCAN_LLM_BASE_URL`; the saved extractions of both are combined by
`--report-only`. To add a CV, put a PDF and its hand-checked `<name>.pdf.cv.json` in
`benchmarks/cvs/` (or extend `benchmarks/make_cvs.py`) — only synthetic CVs, never a real
candidate's.

The comparison code is tested in `tests/test_benchmark.py`, including a whole run against a faked
model; CI never calls a real one.
