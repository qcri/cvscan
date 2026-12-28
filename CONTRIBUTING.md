# Contributing to cvscan

Thank you for helping. cvscan ranks real people, so the bar for a change is that it is correct,
explainable to the person it ranks, and tested. This guide gets you from a clone to a merged pull
request.

## Set up

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later.

```bash
git clone <your fork>
cd cvscan
uv sync --all-extras          # the package, its dev tools, and the optional chat agent
uv run pre-commit install     # ruff on every commit (optional, recommended)
```

Try it on the bundled samples, which need no API key:

```bash
uv run cvscan ingest samples/ --backend sidecar --db /tmp/demo.db
uv run cvscan search --db /tmp/demo.db
uv run cvscan serve --db /tmp/demo.db     # REST API, docs at http://localhost:8000/docs
```

## The checks a pull request must pass

```bash
uv run ruff check . && uv run ruff format --check .   # lint and format
uv run mypy                                           # types
uv run lint-imports                                   # the layering rules below
uv run pytest                                         # ~2000 tests, about a minute, in parallel
```

CI runs the same commands on Python 3.12 and 3.13, builds the wheel and the Docker image. The test
suite needs no network and no credentials: every model, search engine and bibliographic service is
faked. A test that reaches the network is a bug. `uv run pytest -n 0` runs it in one process, which
is easier to debug.

mypy runs clean and must stay so, and every function in `models`, `profiles`, `scoring`, `search`,
`store` and `services` is annotated (`disallow_untyped_defs`). A `# type: ignore[code]` is for a
checker or stub that is wrong, never for a type that is inconvenient, and carries a comment saying
why.

## Front end

The web app lives in `web/` (Next.js, TypeScript, Tailwind, shadcn/ui, TanStack Query). You need
Node 20.9 or newer.

```bash
uv run cvscan ingest samples/ --backend sidecar --db /tmp/demo.db
uv run cvscan serve --db /tmp/demo.db          # the API on :8000
cd web
npm ci
npm run dev                                    # http://localhost:3000, talking to :8000
```

Set `CVSCAN_API_URL` if the API is elsewhere. The checks CI runs, from `web/`:

```bash
npm run lint             # ESLint and Prettier (npm run format fixes formatting)
npm run typecheck
npm run api:types:check  # the committed API types match the Python API
npm test                 # unit tests (Vitest)
npm run build
npx playwright install chromium && npm run e2e   # end to end, against a real API on the samples
```

The API types in `src/lib/api/schema.ts` are generated: after changing a route or a schema, run
`npm run api:types` and commit the result. The end-to-end tests start the API on a throwaway
database ingested from `samples/` and two production builds of the app, so run `npm run build`
first. `SCREENSHOTS_DIR=/tmp/shots npm run e2e -- screenshots` also saves screenshots of each
screen at desktop and phone widths, for design review.

The README's pictures and demos are recorded from the synthetic samples, so they never show a real
person, and can be made again after a change to the screens they show:

```bash
npm run demo           # docs/images/demo.gif: shortlist, a candidate, search in words, the table
npm run hiring-media   # docs/images/hiring.gif and case, evaluate, reveal, people.png: a hiring case
README_IMAGES_DIR=/tmp/raw npm run e2e -- readme   # the other README pictures, at 2x
```

`npm run hiring-media` signs in as a fictional team (`e2e/seed_team.py`, everyone on
example.org) and takes one candidate through the engineering loop template.

## How the code is organised

See [docs/architecture.md](docs/architecture.md) for the full map. In short, there are three layers,
and imports only go down:

1. **Interfaces**: `cli/` (Typer) and `api/` (FastAPI), with `services/` beneath them holding the
   workflows both share. They parse input and present results; they do not hold business rules.
   The web app in `web/` is a client of the API.
2. **Features**: extraction, research, interview, similarity, chat, sourcing, the ingest pipeline.
   These call language models and the network.
3. **Core**: `models`, `profiles`, `scoring`, `rankings`, `employers`, `search`, `store`, and the
   `models` module of each feature package. Pure data and computation plus SQLite: no model calls,
   no network.

`uv run lint-imports` enforces this. If a core module needs a type from a feature, the type belongs
in that feature's `models` module.

## Making a change

- **Open an issue first** for anything larger than a fix, so the approach can be agreed before you
  write it.
- **Keep pull requests focused.** One change, with its tests and docs.
- **Write the test first** where you can, and name it for the behaviour, as the existing tests do:
  `test_an_upload_does_not_hold_up_every_other_request`, not `test_ingest_2`.
- **Explain why in comments**, not what. The code says what it does; a comment earns its place by
  saying why it does it that way, or what goes wrong otherwise.
- **Scores and labels are user-visible decisions about people.** A change to scoring, the Featured
  label, positions or extraction needs its effect on real-looking outputs in the pull request: run
  the samples (or your own corpus) before and after and say what moved and why. Bump
  `SCORING_VERSION` in `scoring.py` so existing stores re-derive their scores.
- **Stored data must survive upgrades.** A new column or table goes through `store/schema.py` and
  `store/migrations.py` with a `SCHEMA_VERSION` bump and a test that opens a store written by the
  previous version.
- **Prompts and model schemas are code.** A change to a prompt or to a pydantic model sent to a
  model changes behaviour; say what you measured.
- **User-visible changes** go in `CHANGELOG.md` under *Unreleased*, and in the docs.

## Never commit

- Real CVs, or anybody's personal data, including in tests and issues. Make synthetic ones:
  `scripts/make_samples.py` shows how.
- Secrets. `.env` is ignored; keep it that way.
- Licensed data, such as a university ranking export. `config/` is ignored for this reason.

## Licence

cvscan is licensed under the [Apache License 2.0](LICENSE). As section 5 of the licence says, a
contribution you submit is licensed under the same terms, unless you state otherwise.
