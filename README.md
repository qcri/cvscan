<div align="center">

# cvscan

**Screen a pile of CVs the way a careful reviewer would, and show your working.**

Self-hosted · explainable scores · your own positions · CLI, REST API and web app · free to use, including at work

[![CI](https://github.com/qcri/cvscan/actions/workflows/ci.yml/badge.svg)](https://github.com/qcri/cvscan/actions/workflows/ci.yml)
[![Licence: PolyForm Shield](https://img.shields.io/badge/licence-PolyForm%20Shield-blue)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](pyproject.toml)
[![Any LLM](https://img.shields.io/badge/LLM-any%20OpenAI--compatible%2C%20Anthropic%2C%20Azure-green)](docs/configuration.md)

[Quick start](#quick-start) · [Features](#what-you-can-do) · [Docs](#documentation) · [Roadmap](#roadmap) · [Contributing](#contributing)

![cvscan in 25 seconds: shortlist for a position, open a candidate, describe a search in words, switch to the table](docs/images/demo.gif)

</div>

You have three hundred PDFs and one opening. cvscan reads every CV into a structured record,
scores education and experience with arithmetic you can check line by line, and shortlists the
people who fit each of *your* positions. It never hides a reason: every score has its breakdown,
every label says why it was given, and every claim found on the web comes with its source.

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
  leaves the machine.
- **Evidence over impressions.** Research a candidate's public record, then run a virtual
  interview whose every answer is graded against that evidence and folded away if it cannot stand.
- **Three ways in.** A web app for reviewers, a REST API for integrations, and a CLI for scripts.
  They all use the same library.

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

## Quick start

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

cvscan ships **no** university ranking, because the published ones are licensed. Without one,
every institution is unranked and the education score rests on degree and grades. If you hold a
ranking export, import it once: see [University rankings](docs/rankings.md).

Extraction accuracy by model: [docs/benchmark.md](docs/benchmark.md).

## How it works

```
PDF ──────────► text layer ──┐
                             ├─► LLM (schema) ──► ranking lookup ──► scoring ──► SQLite + FTS5 ──► CLI / REST / web
a description ──► web search ┘
```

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

- **Blind review:** hide names, photos, contact details and other identity cues while you review.
- **MCP server:** let Claude Code, Cursor, Codex and other agents search and question your candidates.
- **Live demo:** a read-only instance over the sample CVs.
- **Team accounts:** a sign-in for each person, notes on candidates, and a record of who changed what.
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

cvscan is source-available under the [PolyForm Shield License 1.0.0](LICENSE). You may use, change
and share it for **any purpose**, commercial ones included: a company or a recruitment agency may
screen its candidates with it. The one thing the licence does not allow is using cvscan to provide a
product that competes with it, such as selling or hosting a CV-screening product built on it. To ask
about that, write to [uabbas@hbku.edu.qa](mailto:uabbas@hbku.edu.qa).

The software comes as is, without any warranty, and the authors are not liable for any damages
arising from its use; see *No Liability* in the [licence](LICENSE). Screening decisions remain yours:
read [Responsible use](#responsible-use).

Copyright 2026 Ummar Abbas and the Qatar Computing Research Institute (QCRI), Hamad Bin Khalifa
University.
