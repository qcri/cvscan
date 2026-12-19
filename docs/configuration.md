# Configuration and model providers

Every setting is an environment variable; `.env.example` lists them all with a line on each.
Docker Compose reads them from `.env`.

## Model providers

cvscan works with any LLM: OpenAI, Anthropic, Azure, or a model running on your own machine through
Ollama, vLLM or LM Studio. Every model call it makes (reading a CV, the assessment paragraph, the
interview questions, research and search judgements) goes through one provider, chosen by these
settings:

| Setting | Meaning |
|---|---|
| `CVSCAN_PROVIDER` | `openai`, `anthropic`, `foundry` or `azure-openai`. Optional: see *How the provider is chosen* |
| `CVSCAN_MODEL` | The model to ask. Required for `openai`; the others have a default |
| `CVSCAN_LLM_BASE_URL` | `openai` only: the endpoint's root, the URL that `/chat/completions` hangs off |
| `CVSCAN_LLM_API_KEY` | `openai` only: its key (`OPENAI_API_KEY` also works). Leave unset for a local server |

### OpenAI

```bash
export CVSCAN_PROVIDER=openai
export OPENAI_API_KEY=sk-...
export CVSCAN_MODEL=gpt-5-mini
uv run cvscan ingest ~/Downloads/cvs/
```

### Ollama, on your own machine (no key)

```bash
ollama pull qwen3:14b                          # or any model you prefer
export CVSCAN_LLM_BASE_URL=http://localhost:11434/v1
export CVSCAN_MODEL=qwen3:14b
uv run cvscan ingest ~/Downloads/cvs/
```

The CVs never leave the machine (a researcher's name still goes to OpenAlex for their h-index
unless `CVSCAN_LOOKUP_H_INDEX=0`). From Docker Compose, the host is
`http://host.docker.internal:11434/v1` (compose maps that name on Linux too). On Linux, Ollama
listens only on `127.0.0.1` by default, which a container cannot reach, and ingest fails with
"Connection refused". Make it listen on Docker's bridge as well: for the usual systemd install,
`sudo systemctl edit ollama`, add these two lines, then `sudo systemctl restart ollama`:

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0"
```

That also opens port 11434 to your network, so block it at the firewall if the machine is
reachable from outside. Docker Desktop on macOS and Windows needs none of this. Each request to the
model is given ten minutes; without a GPU a 14B model can need longer than that for one CV, so
use a GPU or a smaller model there.

LM Studio (`http://localhost:1234/v1`), vLLM (`http://localhost:8000/v1`) and llama.cpp's server work the
same way.

### Any other OpenAI-compatible endpoint

OpenRouter, a LiteLLM proxy, Azure OpenAI's `/openai/v1` route, and Gemini, Mistral, DeepSeek or
Groq through their OpenAI-compatible APIs:

```bash
export CVSCAN_LLM_BASE_URL=https://openrouter.ai/api/v1
export CVSCAN_LLM_API_KEY=...
export CVSCAN_MODEL=google/gemini-3.1-pro-preview
```

### Anthropic

```bash
export ANTHROPIC_API_KEY=sk-ant-...            # or: ant auth login
# CVSCAN_MODEL defaults to claude-opus-5
```

Claude on Microsoft Foundry (Azure) is the same API on your own resource:

```bash
export ANTHROPIC_FOUNDRY_API_KEY=...
export CVSCAN_FOUNDRY_ENDPOINT=https://<resource>.services.ai.azure.com/anthropic
```

Any of `https://host`, `.../anthropic`, `.../anthropic/v1` or `.../anthropic/v1/messages` is
accepted, and `LLM_API_KEY` works as an alias for the key.

### Azure OpenAI, through the Responses API

```bash
export CVSCAN_PROVIDER=azure-openai
export CVSCAN_OPENAI_ENDPOINT=https://<resource>.services.ai.azure.com/openai/v1
export CVSCAN_OPENAI_API_KEY=...
export CVSCAN_MODEL=<your deployment name>     # defaults to gpt-6.1-sol
```

The endpoint and key default to the Foundry resource's own (`CVSCAN_FOUNDRY_ENDPOINT`,
`ANTHROPIC_FOUNDRY_API_KEY`), since one Azure resource serves both. Use this rather than the
`openai` provider when you need scanned CVs read: the Responses API takes PDFs.

### How the provider is chosen

`CVSCAN_PROVIDER` wins when set. Otherwise: `CVSCAN_LLM_BASE_URL` selects `openai`; a Foundry key
with no Anthropic key selects `foundry`; and anything else is `anthropic`.

### What each provider can do

| Provider | Reads scanned PDFs | Output schema enforced by the provider | Optional features |
|---|---|---|---|
| `openai` | No: the CV's text layer is sent | Tried (`response_format` with `json_schema`); if refused, stated in the prompt | `reasoning_effort`, dropped if refused |
| `anthropic` | Yes, as a document | Yes | prompt caching, `effort` |
| `foundry` | Yes, as a document | Not by default (see below) | prompt caching, `effort`, each dropped if refused |
| `azure-openai` | Yes, as an inline file | Never: stated in the prompt | reasoning effort |

**PDFs.** A CV with a text layer is sent as text to every provider; that is almost every CV.
A scanned CV has none. `anthropic`, `foundry` and `azure-openai` read the pages themselves; through
`openai` a scanned CV fails with a message saying so, rather than being stored as a candidate with
nothing in it. Run such files through OCR first (for example `ocrmypdf scan.pdf scan.pdf`), or
use one of the other three providers for them.

**Schemas.** Where the provider enforces the output schema, a reply always matches it. Where it
does not, the schema is written into the prompt and the reply is parsed and validated here; a reply
that does not validate is a per-file error, never a guessed record. A rejection is learned per
endpoint, model and schema and remembered for the life of the process, so it is paid once. The
first request to an endpoint is also serialized, so a batch of workers cannot each rediscover the
same rejection in parallel.

Foundry rejects the CV schema with *"Schema is too complex."* or *"Grammar compilation timed
out."*, and discovering that costs about two minutes before the 400 arrives, so it is not tried
there. `CVSCAN_SERVER_SIDE_SCHEMA=true` tries it anyway (on a deployment that supports it, or on
an OpenAI-compatible endpoint), and `false` forces prompt mode everywhere. Measured on one Foundry
deployment: eight real CVs through `POST /ingest` in **about 20 seconds** on a cold process, versus
a three-minute stall on the first request back when the schema probe still ran.

**Local models.** Extraction is a long, structured task. A small model will often return a reply
that does not validate; such a file fails and is reported, and the rest of the batch goes on. Try a
handful of your own CVs before a whole folder, and check a few records against their PDFs.

### The chat agent and embeddings

Two features have their own endpoint settings, and both already speak the OpenAI API, so they work
with any OpenAI-compatible endpoint, a local one included:

- **The chat agent** (`CVSCAN_CHAT_BASE_URL`, `CVSCAN_CHAT_API_KEY`, `CVSCAN_CHAT_MODEL`; see
  [Asking about candidates](chat.md)). It needs a model that calls tools. It requires a key to be
  set, so for a local server with none give it any placeholder, such as `local`.
- **Similar candidates** (`CVSCAN_EMBED_URL`, `CVSCAN_EMBED_MODEL`, `CVSCAN_EMBED_API_KEY`): any
  `/v1/embeddings` service, e.g. `http://localhost:11434/v1` with `nomic-embed-text` on Ollama.

### Adding a provider

A provider is one adapter class in `src/cvscan/llm/` and one line in `llm/config.py`; see the
package's docstring and [Architecture](architecture.md).

## Extraction backends

`--backend` controls where structured data comes from (`CVSCAN_BACKEND` sets it for the API, and
compose forwards it):

| Backend | Behavior |
|---|---|
| `auto` (default) | Reads `<file>.pdf.cv.json` when it exists, otherwise calls the model and writes one |
| `llm` | Always calls the model (`claude`, its old name, is still accepted) |
| `sidecar` | Only reads sidecars; never touches the network. Uploads are refused under this setting — an uploaded PDF has no sidecar to read — so use `ingest`/`POST /ingest/path` instead |

Sidecars make re-ingestion free, let you hand-correct a bad extraction (edit the JSON and
re-ingest), and let the samples — and the whole test suite — run without credentials. They
are plain `ExtractedCV` JSON, validated on load.

Sidecars are keyed by path while de-duplication is keyed by content, so if two byte-identical
PDFs sit in a batch and only one has a sidecar, the pair is still extracted once and both
report that one file's outcome. The error names which file it came from. An unreadable sidecar
(bad permissions, say) is a cache miss rather than a failure: the CV is extracted instead.

Uploads have no path to be keyed by — they are processed in a temporary directory that is
deleted straight after — so a candidate that arrived by upload records its origin as
`upload:<filename>` rather than a path that no longer exists, and the PDF itself is kept in
`<database>-originals/` so the record can still be checked against the document. Two files uploaded under the same
name are both ingested; the store tells them apart by content, and the upload report numbers
them.

A database from an earlier build is upgraded in place when it is opened: missing tables and
columns are added, and every stored extraction is re-indexed into them, so a filter on a field
that did not exist at ingest time still finds the candidates already in the store. Completion is
recorded only once the re-index finishes, so an upgrade cut short by a crash or a restart is
retried on the next open rather than skipped because the schema already looks current.

`rescore` (`cvscan rescore`, `POST /rescore`) recomputes everything derived from a stored
extraction — scores, ranking matches, and the index rows the filters read — without calling the
model again. Run it after changing the ranking table or the scoring weights, and after upgrading
to a build that changed how extractions are interpreted: the stored extraction is the input, so
nothing has to be re-extracted.
