# Architecture

cvscan is one Python package, `cvscan`, with two ways in (a command line and a REST API) over one
SQLite database; the web app in `web/` is a client of the API. This page is the map a contributor needs before changing it.

## Layers

Imports only go down. `uv run lint-imports` enforces it in CI (the contracts are in
`pyproject.toml`), and `tests/test_layers.py` checks that importing the store loads no module that
calls a model or the network.

| Layer | Modules | May use |
|---|---|---|
| **Interfaces** | `cli/`, `api/` | everything below |
| **Services** | `services/` | the features and the core |
| **Features** | `pipeline`, `extract`, `research/`, `interview/`, `scholar/` (network modules), `focus/classifier`, `similar`, `chat`, `sourcing`, `websearch`, `interpret` | the core, and each other |
| **Model port** | `llm/` (sits in the bottom layer, but is forbidden from importing anything else in `cvscan`, and the core is forbidden from importing it) | nothing in `cvscan` |
| **Core** | `models`, `profiles`, `scoring`, `rankings`, `employers`, `search`, `query`, `pdf`, `store/`, and every `*/models.py` (plus `scholar/names.py`) | the core only: no model calls, no network |

Every feature that asks a language model does it through `llm/`, never through a provider's SDK.
`llm.LLM` is one model on one endpoint with two calls, `text(...)` and `structured(Schema, ...)`,
and a family of errors (`LLMError`, with `LLMUnavailable`, `LLMRejected`, `LLMRateLimited`,
`LLMRefused`, `LLMTruncated`, `LLMBadReply`). Under it sits one adapter per wire format:
`openai_chat` (any OpenAI-compatible Chat Completions endpoint, over plain HTTP),
`anthropic_messages` (Anthropic's API and Claude on Foundry, through the `anthropic` SDK) and
`azure_responses` (Azure's Responses API). The logic every provider shares lives once in
`llm/core.py`: trying server-side schema enforcement and falling back to a schema stated in the
prompt, dropping optional features an endpoint refuses, remembering both per endpoint and model,
and validating replies. An adapter only translates a `Call` to its wire format and back, and maps
its failures onto the errors; adding a provider is one class and one branch in `llm/config.py`.
Each adapter is imported only when chosen, so a deployment loads only its own SDK.
`extract.ask_for` is the one-line way for a feature to get a typed answer, and turns every
`LLMError` into the `ExtractionError` the services already handle.
`tests/test_llm_equivalence.py` pins the exact HTTP requests sent under each provider setting
(`tests/equivalence/capture_requests.py` records them).

So a rule about people (a score, a placement, a filter) lives in the core and is the same whether
it is reached from the CLI or the API. A workflow the interfaces share (run an interview,
research a candidate, profile a person from a description, ingest an upload) is written once in
`services/`: it takes the store and plain arguments, returns domain objects and raises domain
exceptions (`services/errors.py`), and never prints, answers HTTP or draws a widget. Each interface
parses its input, calls the service, and words the result and its errors in its own way (exit codes,
status codes); steps a long run reports go through an optional `progress`
callback. A type the store needs from a feature lives in that
feature's `models.py`. The feature packages re-export their names lazily (`_lazy.py`), so
`from cvscan.research import Dossier` works without importing the research code itself.

## Data flow

1. **Ingest** (`pipeline`): find PDFs, read their text layer (`pdf`), extract a structured
   `ExtractedCV` with a model (`extract`; or read a `.cv.json` sidecar), score it (`scoring`, with
   `rankings`, `employers` and the positions file in `profiles`) and store it (`store`).
2. **Store** (`store/`): the extraction is the source of truth (`candidates.doc`); every score and
   index row is derived from it, so `rescore` and schema upgrades re-derive without model calls.
3. **Read** (`search`, `store/queries.py`): a `SearchQuery` compiles to SQL over the derived columns
   and FTS5.
4. **Enrich**, on request: research (`research/`, `scholar/`, `websearch`), the virtual interview
   (`interview/`), field of work (`focus/`), similarity (`similar`), chat (`chat`).

## Package map

```
src/cvscan/
  profiles.py    the positions file: schema, loader, placing a candidate on each ladder
  models.py      Pydantic models; also the extraction schema handed to the model
  pdf.py         content hash, page count, text layer, base64 for vision
  extract.py     structured extraction, the review paragraph and questions, ask_for, sidecar caching
  llm/           the model port: LLM, errors, provider adapters (openai_chat, anthropic_messages,
                 azure_responses) and provider/model resolution (config.py)
  rankings.py    ranking table loading and fuzzy institution matching
  employers.py   top-employer table loading and employer-name matching
  scoring.py     years of experience, education score, experience score
  store/         SQLite + FTS5; candidates.doc is the source of truth. One Store class,
                 assembled in core.py from a mixin per aggregate:
    schema.py      DDL, SCHEMA_VERSION, added and retired columns, meta keys
    migrations.py  upgrading a store written by an earlier build
    base.py        the connection, and what the mixins share
    maintenance.py owed rebuilds, rescore, reindex, the profiles-file check
    candidates.py  upsert, delete, reads, and the materialized index rows
    queries.py     name lookup, filtered search, duplicates, facets
    documents.py   kept original PDFs and supplied documents
    dossiers.py    research dossiers and publication (ORCID) records
    interviews.py, judgements.py, vectors.py, tags.py, chats.py   one aggregate each
    records.py, errors.py   small return values (and the chat UNTITLED name, the stored
                            Vector and its byte codec) and the exceptions
  search.py      filter model and the SQL it compiles to
  pipeline.py    ingest orchestration and rescoring
  research/      dossiers: what the public record says about a candidate
    models.py      the pure dossier types (no model calls, no network)
    text.py        sanitising and quoting strangers' text
    handles.py     identifiers the CV states (GitHub, LinkedIn, X, ORCID, sites)
    github.py      the GitHub account, and reconciling it with the findings
    web.py         web search queries and the identity judge
    evidence.py    the candidate's evidence as every judge is given it
    claims.py      publications the CV claims, checked against the register
    publications.py  the register's record and the judge's reading of it
    frontier.py    the frontier-lab bar: prompt, rubric, and its checks
    researcher.py  the Researcher that assembles a dossier
  interview/     the virtual interview, answered from the record
    models.py      the pure interview types (no model calls)
    prompts.py     the evidence block and the three calls' prompts
    checks.py      holding answers, grades and the verdict to the evidence
    notices.py     what is true about reading a stored interview today
    interviewer.py the Interviewer that runs the three calls
  focus/         what kind of engineer a candidate is
    models.py      FieldOfWork, the Focus judgement, the text it rests on (pure)
    classifier.py  the prompt and classify(), which asks a model
  scholar/       the publication record from OpenAlex, by ORCID only
    models.py      the record, works, career shape and claim types, and the errors (pure)
    names.py       whether two names are one person; ORCIDs in a text (pure)
    register.py    OpenAlex settings, the one request seam, reading its payloads
    works.py       the profile behind an ORCID, the works, the career shape
    claims.py      checking the publications a CV claims
    papers.py      reading an openly licensed paper's text
  similar.py     profile cards, embeddings and "who else is like this one"
  _lazy.py       the lazy re-exports that keep each package's models.py import-pure
  services/      the workflows the three interfaces share, written once
    errors.py      NotConfigured, CandidateGone, NeedsConfirmation, and the version-lookup misses
    interviews.py  what an interview would rest on, running one, reading and listing them, notices
    research.py    running research, reading and listing dossiers
    profiles.py    a candidate from a description of a person, by searching the public record
    ingest.py      ingesting uploaded files through a scratch directory
    settings.py    the OpenAlex lookup and address every ingest path uses
    listing.py     the results table and its CSV, the employer and research lines, chat groups
  cli/           Typer CLI; __init__.py registers every command on the one app, in help order
    common.py      the --db option, consoles, opening the store, the progress bar
    ingest.py      ingest, profile, documents
    browse.py      search, show, stats, rank, remove, tag, untag, tags
    scoring.py     rescore, review, focus, scholar
    research.py    research, interview, similar
    chat.py        chat, chats, websearch, query
    serve.py       serve
  api/           FastAPI REST service over the same store and filters
    main.py      the app: token check, /health, router inclusion
    deps.py      settings and the Depends providers tests and deployments override
    schemas.py   request and response models
    routes/      one module per resource: candidates, tags, ingest, research, documents,
                 interviews, similar, chat, scholar, capabilities, meta, views (positions with
                 their rules, employment lines, fields of work, scoring), words (POST /interpret)
                 and export (the table and its CSV)
```

`web/` beside `src/` is the Next.js front end (see [web.md](web.md)). It is a client of the REST
API only, through its own server-side proxy, and imports nothing from the Python package; its API
types are generated from the FastAPI schema.
