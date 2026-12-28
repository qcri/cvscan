<div align="center">

# cvscan

**Screen a pile of CVs the way a careful reviewer would, and show your working.**

Self-hosted · explainable scores · your own positions · CLI, REST API and web app · open source (Apache 2.0)

[![CI](https://github.com/qcri/cvscan/actions/workflows/ci.yml/badge.svg)](https://github.com/qcri/cvscan/actions/workflows/ci.yml)
[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-blue)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](pyproject.toml)
[![Any LLM](https://img.shields.io/badge/LLM-any%20OpenAI--compatible%2C%20Anthropic%2C%20Azure-green)](docs/configuration.md)

**[Try the live demo](https://cvscan-2i75.onrender.com)** · [Quick start](#quick-start) · [Features](#what-you-can-do) · [Hiring as a team](#hire-as-a-team) · [Docs](#documentation) · [Roadmap](#roadmap) · [Contributing](#contributing)

![cvscan in 25 seconds: shortlist for a position, open a candidate, describe a search in words, switch to the table](docs/images/demo.gif)

</div>

You have three hundred PDFs and one opening. cvscan reads every CV into a structured record,
scores education and experience with arithmetic you can check line by line, and shortlists the
people who fit each of *your* positions. It never hides a reason: every score has its breakdown,
every label says why it was given, and every claim found on the web comes with its source. When a
panel takes it from there, cvscan runs the process too: hiring cases whose evaluators write
independently, blind to each other and to cvscan, until the stage's rule reveals everything at once.

> **cvscan helps people review CVs; it does not make hiring decisions.** Nobody is rejected: a
> shortlist orders and filters a list you can always see in full. Scores and warnings are for a
> person to check, and a warning is not proof of misconduct. See [Responsible use](#responsible-use).

## Why cvscan

- **Transparent, not a black box.** Scores are plain arithmetic over facts pulled from the CV
  (institution rank, degree, grades, years, seniority, continuity), with every deduction written
  out. The language model reads the CV; it does not decide the score.
- **Your positions, your rules.** Ladders, thresholds and ranking orders live in a JSON file you
  edit. Change it and the store rescores itself.
- **Works with any LLM.** From OpenAI and Anthropic to local models through Ollama or vLLM: any
  OpenAI-compatible endpoint, Anthropic's API, or Azure. See
  [Model providers](docs/configuration.md#model-providers).
- **Your data stays with you.** Self-hosted, with candidates' records in one SQLite file on your
  machine. CV text goes only to the model provider you configure, and with a local model it never
  leaves the machine. A few lookups send a name out, and you can switch each off: ingest asks
  [OpenAlex](https://openalex.org) for a researcher's h-index (`CVSCAN_LOOKUP_H_INDEX=0` stops it),
  and research, run only when you ask, searches the web, GitHub and OpenAlex.
- **Independent judgement, by design.** In a hiring case, each evaluator declares conflicts of
  interest first, then writes without seeing anyone else's view or cvscan's own until the stage
  reveals them together. Decisions come with a rationale, and every step is on the record.
- **Evidence over impressions.** Research a candidate's public record, then run a virtual
  interview whose every answer is graded against that evidence and folded away if it cannot stand.
- **Three ways in.** A web app for reviewers, a REST API for integrations, and a CLI for scripts.
  They all use the same library.

## How it compares

| | cvscan | Pasting CVs into a chat assistant | Keyword screening |
|---|---|---|---|
| **Why someone ranks where they do** | Every point itemised, from facts read from the CV | A paragraph you cannot check | Which keywords matched |
| **Same CV, same score** | Yes: arithmetic over the stored record | Varies from run to run | Yes |
| **The rules** | A positions file you edit, or a draft from your job ad | Whatever the prompt says | The product's settings |
| **Where CVs go** | Your machine, and the model provider you choose | The assistant's provider | The vendor's servers, usually |
| **Text hidden in a PDF to sway the screening** | Marked as hidden for the model, and flagged for a reviewer | Read as part of the CV | Depends on the product |
| **Cost** | Free (Apache 2.0) plus your model use, or nothing with a local model | A subscription or API use | A licence |

## What you can do

| | |
|---|---|
| **Shortlist for a position.** Pick a position and get the people who fit, ordered by its rule. *Featured* marks who deserves a closer look, and says why. You can shortlist for several positions at once, with "any" or "all". | ![A shortlist for one position](docs/images/list.png) |
| **Start from a job ad.** Paste it and a model drafts a position, quoting the ad for every rule. Check and edit it, rank with it, or save it beside your other positions. | |
| **Search the way you think.** Use full-text search over every CV, about twenty filters, or a sentence such as *"senior engineers with a doctorate, no telecom"*. cvscan reads the sentence into filters you can see and edit before anything changes. | ![Describe who you are looking for](docs/images/describe.png) |
| **Read one candidate properly.** The structured record, how each score was reached, the original PDF and every other document they sent. | ![A candidate's record](docs/images/detail.png) |
| **Investigate.** Research their publications, GitHub and the web, with every claim checked against its source and kept as versions. Then run a virtual interview for the position: simulated, graded against the evidence, and nobody is contacted. | ![Research and the virtual interview](docs/images/investigate.png) |
| **Work through a list.** Cards or a table, tags, bulk actions, "find similar", and CSV export. | ![The table view](docs/images/table.png) |
| **Bring in CVs.** Upload PDFs, scan a folder, or build a profile of a named person from a web search when you have no CV. Duplicates and non-CVs are recognised and reported. | ![The library](docs/images/library.png) |
| **Ask questions.** A chat agent answers questions about one candidate, a selection or the whole list, and links the people it names. | |

It works on a phone too: shortlists, records, tags and questions.

<p align="center"><img src="docs/images/phone.png" alt="The candidate list on a phone" width="300"></p>

## Hire as a team

Give each person their own account, and take candidates through your process in **hiring cases**:
a template's stages (an application review, a phone screen, an interview loop), each with its own
form, recommendation and rules for who reads what, when.

![A hiring case in under a minute: the coordinator opens the phone screen, an evaluator declares no conflict of interest and writes her evaluation without seeing anyone else's, and after the reveal the coordinator reads both and records the decision](docs/images/hiring.gif)

| | |
|---|---|
| **Run a case.** A coordinator opens a case from a template, assigns evaluators with deadlines, and opens each stage. Templates are edited as a form or as YAML, and published as numbered versions: a case keeps the version it started with, so candidates for one position can follow exactly the same procedure. | ![A hiring case and its stages](docs/images/case.png) |
| **Evaluate independently.** Before seeing the candidate, an evaluator says whether they have a conflict of interest. Then they write their own evaluation; a draft only they can read is saved as they go. Other evaluators' views, and cvscan's own assessment, stay hidden until the stage's rule says so. | ![Writing an evaluation](docs/images/evaluate.png) |
| **Reveal, discuss, decide.** When every evaluator has submitted (or a quorum is in and the coordinator closes the stage, or at a deadline), the evaluations appear side by side with a count of the recommendations. The decider records the outcome and a rationale that everyone on the stage can read. | ![A revealed stage with both evaluations](docs/images/reveal.png) |
| **Manage the team.** Admins invite people and pick their roles: a member sees only what they are asked to evaluate. People can also sign in with your institution's login (Microsoft Entra ID, Google Workspace, Okta, Keycloak or another OpenID Connect provider). Admins can split the CV database by department or lab, and every account change is kept in a history. | ![The People page](docs/images/people.png) |

Personal data has an end date too. When someone asks to be forgotten, an admin erases them: their
records, files and conversations go, and their hiring cases are minimised to scores, outcomes and
dates (pseudonymised, not anonymous). A legal hold stops every deletion while a complaint or appeal
is open. And once an admin sets retention periods, records, closed cases, research and
conversations go by themselves when their period is up. See [Accounts](docs/accounts.md),
[Hiring cases](docs/hiring.md), [Units](docs/units.md), [Erasure and legal holds](docs/erasure.md)
and [Data retention](docs/retention.md).

## Quick start

### Look first: the live demo

**[cvscan-2i75.onrender.com](https://cvscan-2i75.onrender.com)** is read-only, over the eight
fictional sample CVs, with interviews and conversations prepared in advance: no model runs there,
so buttons that would call one are switched off. After a quiet spell the first page can take about
a minute to wake.

### Try it in Docker, no API key needed

The repository ships eight synthetic CVs with their extractions already done, so you can see
everything before connecting a model.

```bash
git clone https://github.com/qcri/cvscan && cd cvscan
cp .env.example .env
docker compose run --rm api ingest /cvs --backend sidecar   # load the 8 sample CVs
docker compose up                                           # web app on :3000, API on :8000/docs
```

Open <http://localhost:3000>.

### Use it on your own CVs

Set a model provider in `.env` (OpenAI, Anthropic, Azure, or a local model through Ollama or vLLM;
see [Model providers](docs/configuration.md#model-providers)), point `CVSCAN_CVS_DIR` at your
folder of PDFs, and ingest:

```bash
docker compose run --rm api ingest /cvs
```

Or upload PDFs from the web app's **Library** page.

### Or from source

You need [uv](https://docs.astral.sh/uv/) and Python 3.12+; the web app also needs Node 20.9+.

```bash
uv sync
uv run cvscan ingest samples/ --backend sidecar     # the 8 samples, no key needed
uv run cvscan search --years-min 5                  # the CLI
uv run cvscan serve                                 # the REST API on :8000
cd web && npm ci && npm run dev                     # the web app on :3000
```

### A university ranking

cvscan ships the open [CWTS Leiden Ranking](https://open.leidenranking.com) (public domain, about
3,000 research universities), ordered by how many highly cited papers each publishes. It measures
research output only, not teaching or reputation. If you hold a QS or THE export, import it and it
replaces the bundled one: see [University rankings](docs/rankings.md).

How accurately each model reads a CV, measured on 20 synthetic CVs: [docs/benchmark.md](docs/benchmark.md).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img alt="How cvscan works: CV PDFs are read and checked for hidden text, a language model you choose fills a strict schema, plain Python scores it, SQLite stores it, and the web app, REST API and command line use it. Research, the virtual interview and chat run only on request." src="docs/images/architecture-light.svg">
</picture>

1. **Extract.** A language model fills a strict schema from the CV's text: degrees, roles with
   dates, skills, publications and contact details. Ingesting is idempotent, keyed by content
   hash.
2. **Score.** Pure Python, no model. Education comes from institution rank, degree level and
   grades; experience from net years, seniority and continuity. Every point is itemised.
3. **Shortlist.** Your positions file decides who fits where and in what order.
4. **Investigate** (optional, on demand). Web and bibliographic research, then a virtual interview
   graded against what was found.

The code is layered (interfaces → services → core), and CI enforces the layering. See
[Architecture](docs/architecture.md).

## Documentation

| | |
|---|---|
| [The web app](docs/web.md) | what it does, settings, sign-in |
| [Accounts](docs/accounts.md) | personal sign-in, single sign-on (OIDC), roles, invite links |
| [Hiring cases](docs/hiring.md) | templates, cases, assignments, conflicts of interest, blind evaluations, reveals, decisions, independence |
| [Units](docs/units.md) | departments, labs or teams, each with its own part of the CV database |
| [Erasure and legal holds](docs/erasure.md) | forgetting a person on request, minimised cases, holds that stop deletion |
| [Data retention](docs/retention.md) | periods after which records, cases, research and conversations go by themselves |
| [Configuration](docs/configuration.md) | model providers, extraction backends, every setting |
| [Ingesting CVs](docs/ingesting.md) | what is extracted, folders, attachments, people without a CV |
| [Scores, labels and tags](docs/scoring.md) | how each score is computed, Featured, the analysis paragraph |
| [Positions and shortlists](docs/positions.md) | the positions file, ladders, h-index bars, positions from a job ad |
| [University rankings](docs/rankings.md) | importing a ranking, how institution names are matched |
| [Extraction accuracy](docs/benchmark.md) | how accurately each model reads a CV, and how to measure your own |
| [Searching and filtering](docs/searching.md) | filters, search in words, similar candidates |
| [Research and interview](docs/research.md) | dossiers, publications, the frontier-lab bar, the virtual interview |
| [Asking about candidates](docs/chat.md) | the chat agent |
| [REST API](docs/api.md) · [Command line](docs/cli.md) | reference |
| [Architecture](docs/architecture.md) | how the code is organised |
| [Limits worth knowing](docs/limits.md) | what the scores are not, and how to use them fairly |
| [The public demo](docs/demo.md) | read-only mode, the prepared content, publishing it as a Hugging Face Space |

## Responsible use

cvscan ranks real people. Its scores are a transparent heuristic for **sorting and shortlisting**,
not a hiring decision: rank and grades correlate with opportunity as much as with ability, and a
career break is not a lack of skill. Read the breakdown before acting on a number, check a
dossier's sources before trusting its summary, and keep candidates' data inside the decision it was
collected for. Automated screening may be regulated where you operate, and you are responsible for
using it lawfully. CVs that hide text or address the model to game the screening are flagged rather
than believed; see [CVs that try to manipulate the model](docs/security-model.md), [Limits](docs/limits.md)
and [SECURITY.md](SECURITY.md).

## Roadmap

Next up, roughly in order. Each one welcomes help: comment on its issue before you start.

- **Identity-blind review:** hide names, photos, contact details and other identity cues while you review. (Hiring cases already keep evaluators blind to each other's views; this hides who the candidate is.)
- **MCP server:** let Claude Code, Cursor, Codex and other agents search and question your candidates.
- **Scanned CVs on any vision model:** send page images through OpenAI-compatible endpoints too, so a scan is readable without Anthropic or Azure ([benchmark](docs/benchmark.md)).
- **More languages:** CVs written in languages other than English, and translated interfaces.

## Contributing

cvscan is young and there is a lot of room to help, whether you write Python, TypeScript or docs,
or you screen CVs for a living and know what is missing.

- **Good places to start:**
  - importers for more ranking formats;
  - more model providers and extraction backends;
  - better handling of unusual CV layouts;
  - accessibility and translations in the web app;
  - clearer docs.
- **The bar:** a change is correct, explainable to the person being ranked, and tested. The whole
  suite runs offline in about a minute, because every model and web service is faked.
- **Getting set up** takes a few commands: [CONTRIBUTING.md](CONTRIBUTING.md) covers the dev setup,
  the checks CI runs, and how the code is layered.

Please read the [code of conduct](CODE_OF_CONDUCT.md), and report security problems privately as
[SECURITY.md](SECURITY.md) describes. Bug reports and feature ideas are welcome as
[issues](../../issues).

## Licence

cvscan is open source under the [Apache License 2.0](LICENSE). You may use, change and share it
for any purpose, commercial ones included, as long as you keep the licence and the [NOTICE](NOTICE)
file with it and say which files you changed.

The software comes as is, without any warranty, and the authors are not liable for any damages
arising from its use; see sections 7 and 8 of the [licence](LICENSE). Screening decisions remain
yours: read [Responsible use](#responsible-use).

Copyright 2026 Ummar Abbas and the Qatar Computing Research Institute (QCRI), Hamad Bin Khalifa
University.
