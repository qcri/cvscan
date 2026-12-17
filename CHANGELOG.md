# Changelog

All notable changes to cvscan are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until 1.0, a minor version may change
the stored schema; the store upgrades itself when opened, and the notes say when it does.

## [Unreleased]

### Added
- The Featured label is configurable. A top-level `featured` block in the positions file sets the
  institution rank that features a CV (`institution_rank`, default 60), the months at a listed
  employer (`employer_more_than_months`, default 12), an employer table of its own (`employers`;
  `CVSCAN_EMPLOYERS` still wins), and can turn the label off (`enabled: false`); `null` turns
  either route off. Each position, and each saved or drafted position, gains `featured_first`
  (default true): `false` ranks its shortlist by its own rule alone. With the label off, the web
  app, the conversation groups, the CSV and the chat index show nothing of it, and
  `GET /capabilities` gains `featured`; `GET /positions` gains `featured_first`. A file without the
  block, or with one that states the defaults, behaves exactly as before and rescores nothing; a
  changed block rescores the store on its next open. See docs/positions.md, "The Featured rule".
- Positions from a job ad. `POST /positions/draft`, `cvscan position draft` and the web app's
  *Draft from a job ad* read an advert into a position, quoting the advert for every rule. A
  second model call checks each rule against the whole advert, and only confirmed rules are
  applied; the rest are shown with the reason, and nothing is applied when the check cannot run.
  Rank with the draft at once (`custom_position`), or save it: saved positions live in a new
  `saved_positions` table, appear in the picker, the conversation groups, `GET /saved-positions` and `cvscan position list`, and can be edited and
  deleted (`saved_position`, `cvscan search --saved`). The table is created on open; no existing
  row changes and nothing is rescored. `GET /candidates` gains a `rule` field. See
  docs/positions.md, "Positions from a job ad".
- Any LLM can read the CVs. A new `openai` provider speaks to any OpenAI-compatible Chat
  Completions endpoint: OpenAI, Azure OpenAI, Ollama, vLLM, LM Studio, OpenRouter, a LiteLLM proxy,
  and Gemini, Mistral, DeepSeek or Groq through their compatible APIs. Set `CVSCAN_LLM_BASE_URL`
  (which selects it when `CVSCAN_PROVIDER` is unset), `CVSCAN_MODEL`, and `CVSCAN_LLM_API_KEY` or
  `OPENAI_API_KEY` when the endpoint needs a key. It asks for `response_format` with a `json_schema`
  and falls back to a schema stated in the prompt when an endpoint refuses, remembering which per
  endpoint, as the other providers do. Scanned PDFs with no text layer cannot be read through it;
  they fail with a message saying so. See docs/configuration.md, "Model providers".
- `cvscan.llm`, the model port every feature now uses instead of a provider SDK: `LLM.text` and
  `LLM.structured`, provider-neutral errors (`LLMError`, `LLMUnavailable`, `LLMRejected`,
  `LLMRateLimited`, `LLMRefused`, `LLMTruncated`, `LLMBadReply`), and one adapter per wire format
  (`openai_chat`, `anthropic_messages`, `azure_responses`). Adding a provider is one class.
- Compose maps `host.docker.internal` to the host, so a container can reach a model server running
  on the same machine.
- CVs that try to manipulate the model are flagged. Text a reader of the PDF cannot see (the
  background's colour, a hairline size, outside the page, never painted, transparent) is left out of
  what the model reads; zero-width and direction-control characters splitting words, and invisible
  tag characters, are removed; wording addressed to an AI or a screener is found by a phrase check
  and by the extraction model (`addressed_to_screener`). Each finding is stored on the candidate as
  `integrity_flags` and shown as an *Integrity warning* badge, with a filter (`flagged_only`,
  `--flagged-only`). The extraction, assessment and question prompts now say the CV is data, never
  instructions. No score changes for a clean CV. The store gains an `integrity_flagged` column on
  open; no rescore. See docs/security-model.md.

### Changed
- `ClaudeExtractor`, `ClaudeAnalyst` and `ClaudeInterviewer` are now `LLMExtractor`, `LLMAnalyst`
  and `LLMInterviewer`, and take an `llm` (a `cvscan.llm.LLM`) instead of an Anthropic client.
  `ask_for` takes `llm=` instead of `client=`. `cvscan.responses` moved to
  `cvscan.llm.azure_responses`.
- The `claude` extraction backend is now `llm`. `claude` is still accepted, by `--backend` and by
  `CVSCAN_BACKEND`.
- Requests to the Anthropic API and to Azure's Responses API are unchanged, byte for byte;
  `tests/test_llm_equivalence.py` pins them. One deliberate difference, on Foundry only: the typed
  judgements behind research, the interview, search in words, profiles and field of work now state
  their schema in the prompt there, as extraction always did, instead of asking Foundry to enforce
  it. They had ignored both Foundry's default and `CVSCAN_SERVER_SIDE_SCHEMA`; they now follow them,
  on every provider: `CVSCAN_SERVER_SIDE_SCHEMA=false` now puts them in prompt mode too, as it
  always did extraction.
- A schema an endpoint refuses to enforce is remembered per schema rather than for the whole
  endpoint, so one oversized schema no longer turns enforcement off for every other.
- Licensed under the PolyForm Shield License 1.0.0: free for any use, commercial use included,
  except providing a product that competes with cvscan. No warranty and no liability.

### Removed
- The Streamlit UI (`src/cvscan/ui`), the `cvscan ui` command, the compose `ui` service, port 8501
  and the `streamlit` and `pandas` dependencies. The web app in `web/`, documented in
  [docs/web.md](docs/web.md), replaces it and talks only to the REST API. `CVSCAN_UI_PASSWORD` keeps
  its name and is now read by the web app; `CVSCAN_UI_PORT` and `CVSCAN_UI_HOST` are gone.

### Added
- `cvscan.services.listing`, holding what only the Streamlit page knew: the results table's columns
  and its CSV, where a candidate works and whether that is shown, the line explaining a scientist's
  rung against its bars, and the groups a chat can be about. `Exchange.state`,
  `Exchange.premise_note` and `Exchange.set_aside_because` say how an interview exchange is labelled
  and why its text was set aside; `cvscan.research.CLAIM_SAID` and `CHOSEN_HEADING` word a claim's
  outcome and the heading over a publication record's works.
- `numpy` is a declared dependency. Similar-candidate ranking used it, and it had only been installed
  as a dependency of `pandas`.

### Changed
- `cvscan interview` now follows the rule the API already applied: when newer stored research will
  not read, or none of the stored research reads, it refuses before spending anything and names the
  new `--anyway` option. `--anyway` runs the interview from what does read and records the warning
  in the interview's `notices`.
- `cvscan interview` prints the interview's notices (superseded or unreadable research, a renamed
  record, newer versions that will not read, a run made anyway), as the API returns them.
- `POST /ingest` checks every file name before saving any upload, so a request with a non-PDF in
  it is refused (415) before anything is written, whatever else is wrong with it.
- `CVSCAN_BACKEND` is read the same way everywhere: surrounding spaces and letter case are ignored
  by the API too (research and profile building already ignored them). An unknown name
  still stops the API at boot.
- Workflows the CLI and the API share (running research and interviews, reading their
  versions, profiling a person from a description, ingesting uploads, the OpenAlex lookup at ingest)
  are written once in `cvscan.services`; the interfaces only parse input and present the result.
  The OpenAlex address (`CVSCAN_OPENALEX_MAILTO`, or the CLI's `--mailto`) is resolved there, when
  the lookup is made.

## [0.1.0] - first public release

### Added
- Ingest PDF CVs (single files, folders, uploads) and extract a structured record with Claude, on
  the Claude API or Microsoft Foundry, or with GPT through an Azure Responses API endpoint.
- Transparent education and experience scores, the Featured label, tags, an analysis paragraph and
  interview questions for each candidate.
- Positions as data: ladders, thresholds, doctorate rules and ranking per position in a JSON file
  (`CVSCAN_PROFILES`); the store re-places every candidate when the file changes, without model
  calls.
- Shortlisting, filtering and full-text search from the command line, a REST API and a web UI.
- Research on a candidate's public record (publications, GitHub, the web), each claim with its
  source; a virtual interview; similar-candidate search over embeddings; a chat agent over the
  corpus.
- Profiles of people you have no CV for, built from public sources.

### Notes
- No university ranking ships with cvscan: published rankings are licensed. Import the one you hold
  with `scripts/import_rankings.py` and point `CVSCAN_RANKINGS` at it. Curated institution aliases
  ship in `cvscan/data/university_aliases.tsv`.
