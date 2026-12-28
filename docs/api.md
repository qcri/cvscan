# REST API

`cvscan serve` (or `docker compose up api`) exposes the same store over HTTP, with
interactive docs at `/docs` and a schema at `/openapi.json`.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness and how many candidates are stored |
| `GET /candidates` | Filter and search — every CLI filter is a query parameter |
| `GET /candidates.csv`, `GET /table` | The same search as `GET /candidates`, as the spreadsheet's columns |
| `GET /candidates/{id}` | One candidate in full, with the score breakdown |
| `GET /candidates/{id}/pdf` | The document the record was extracted from |
| `DELETE /candidates/{id}` | Remove a candidate |
| `GET /candidates/{id}/documents` | What they sent besides the CV — never parsed |
| `GET /candidates/{id}/documents/{digest}` | Download one of them |
| `DELETE /candidates/{id}/documents/{digest}` | Detach one, without deleting the file |
| `GET /facets` | Filter vocabulary and ranges, for building a UI |
| `GET /positions`, `GET /fields-of-work`, `GET /scoring` | Each position with its rule, the fields of work, how the scores are built |
| `GET /employment` | Where each candidate works now, or last worked |
| `POST /interpret` | Read a sentence as filters, without applying them |
| `POST /positions/draft` | Draft a position from a job advert, every rule quoted from it and checked by a second model call, without saving or applying it. Rules not confirmed are in `left_out` with why; `verified` is false when the check could not run |
| `GET`/`POST /saved-positions`, `GET`/`PUT`/`DELETE /saved-positions/{id}` | Positions of your own, kept in the database |
| `GET /duplicates` | Candidates sharing an email address |
| `GET /institutions/resolve` | Resolve a name against the ranking table |
| `POST /ingest` | Upload PDFs (multipart) and ingest them |
| `POST /ingest/path` | Ingest PDFs already on the server, under `CVSCAN_CV_ROOT` |
| `POST /profiles` | Build a candidate from a description, by searching the public record |
| `POST /rescore` | Recompute rankings and scores from stored extractions |
| `POST /review` | Write the assessment and interview questions for candidates that lack them |
| `POST /scholar/lookup` | Fill in the h-index of candidates whose Featured label hangs on one |
| `GET /units/status`, `/units`, `/units/{id}/people`, `/unit-events`, … | [Units](units.md): turning them on, making and archiving units, grants, people, history |
| `GET`/`POST /candidates/{id}/units`, `POST /candidates/{id}/units/{unit}/archive` | A candidate's records in your units; add them to a unit or refer them; archive a record |
| `POST /erasures/plan`, `POST /erasures`, `GET /erasures`, `GET`/`POST /holds`, `POST /holds/{id}/release` | [Erasure and legal holds](erasure.md), admins only. A delete refused by a hold answers 409; a hold on something hidden from the admin is not listed and answers 403 to place or release |
| `GET`/`PUT /retention`, `GET`/`POST /retention/preview`, `POST /retention/run`, `GET /retention/runs` | [Data retention](retention.md), admins only. Counts, never names. `POST /retention/preview` says what unsaved periods would remove. A save and a run carry the `revision` they were made from and answer 409 if the periods changed since |
| `GET /capabilities` | Which of the optional features below this deployment has |
| `GET /candidates/{id}/similar` | Candidates like this one, with the reasons |
| `GET`/`POST`/`DELETE /embeddings` | How much of the corpus is embedded; embed the rest; forget it all |
| `GET /candidates/{id}/research` | The stored dossier, with its `reading` — never researches, so it costs nothing |
| `GET /candidates/{id}/research/versions` | Every version held, newest first |
| `POST /candidates/{id}/research` | Research the public record and keep it as a **new** version |
| `DELETE /candidates/{id}/research/{version}` | Delete one version; the others are left alone |
| `GET /candidates/{id}/interview`, `…/interview/versions` | The stored virtual interview, with why any answer was set aside; every version |
| `GET /candidates/{id}/interview/basis` | What a run now would be based on, and what it would have to be confirmed past |
| `POST /candidates/{id}/interview` | Run a virtual interview and keep it as a new version |
| `DELETE /candidates/{id}/interview/{version}` | Delete one version |
| `POST /chats` | Open a conversation about some candidates |
| `GET /chats`, `GET /chats/{id}` | Conversations, and one with its transcript |
| `PATCH`/`DELETE /chats/{id}` | Rename or delete a conversation |
| `POST /chats/{id}/messages` | Ask a question and wait for the answer |
| `POST /chats/{id}/messages/stream` | Ask, and watch the turn as server-sent events |

```bash
curl "localhost:8000/candidates?max_world_rank=100&years_min=5&include_unranked=false"
curl "localhost:8000/candidates?q=arabic%20nlp"
curl "localhost:8000/candidates?skill=kubernetes&skill=python&skills_match=all"
curl "localhost:8000/candidates?degree=doctorate&gpa_min=0.9&sort=education&limit=10&offset=0"
curl -X POST localhost:8000/ingest -F "files=@cv.pdf;type=application/pdf"
curl -X POST "localhost:8000/ingest/path?path=batch-2026"      # relative to CVSCAN_CV_ROOT
curl -X POST localhost:8000/profiles -H 'content-type: application/json' \
     -d '{"description":"Layla Haddad, computer vision lead at Careem, PhD from EPFL"}'
curl -X POST localhost:8000/positions/draft -H 'content-type: application/json' \
     -d "{\"job_description\": $(jq -Rs . < job.txt)}"
curl "localhost:8000/candidates?saved_position=senior-nlp-engineer"
curl "localhost:8000/candidates/$id/similar?limit=5"
curl -X POST localhost:8000/candidates/$id/research      # spends search quota; a new version
curl -X POST localhost:8000/chats -d '{"candidate_ids":["$id"]}' -H 'content-type: application/json'
curl -N -X POST localhost:8000/chats/$id/messages/stream -d '{"question":"Would they fit?"}' \
     -H 'content-type: application/json'
```

`GET /candidates/{id}/pdf` serves bytes only when their SHA-256 is the candidate's id — which
is where the id comes from — so it can hand back exactly one document per candidate and never
another, whatever a stored `source_path` has come to point at since. The bytes sent are the
same ones that were hashed, taken in a single pass, so a file rewritten between the check and
the send cannot be substituted for the one that was checked.

`GET /candidates` returns `{total, limit, offset, items}` — `total` counts every match, so a
client can page without losing the result size. The full CV text is omitted from responses
(it is large and rarely wanted); ask for it with `GET /candidates/{id}?include_text=true`.

Filters are validated by the schema, so a bad value is a `422` naming the field rather than
an empty result set. `POST /ingest/path` requires an explicit path, resolves it inside
`CVSCAN_CV_ROOT`, and refuses anything that escapes — including symlinks, since the check is
made after resolution. Uploads are capped at `CVSCAN_MAX_UPLOAD_MB` (32 by default) and a
refused one leaves nothing on disk.

### The slow routes, and the ones that spend

Four routes do real work while the connection is held: ingest, research (a minute or two),
`POST /profiles` (an agent over the web and then a model over what it found, so a minute or
two as well) and a chat turn (tens of seconds). A chat turn can be watched instead of waited for: the
`/stream` route emits `text` and `step` events as the agent writes and works, then exactly
one `answer` or `error` event to end it, with `:` comment lines as a heartbeat so an idle
proxy does not close a thinking turn. The turn finishes and is recorded even if the client
hangs up; progress for a client that has stopped reading is dropped rather than buffered.

One turn at a time per conversation, claimed in the store so it holds across all four
surfaces: a second question while one is being answered gets `409`. Without it two turns
interleave into a transcript holding both branches and a resume pointer following only one,
and the next question continues a conversation that never happened.

`GET /candidates/{id}/similar` never embeds, and has no flag that makes it — a GET that
spends money and writes to the store is not a GET, whatever a prefetching browser or a
retrying proxy might think. It ranks on the vectors already held and reports `pending`, the
candidates it could not see properly. `POST /embeddings` fills those in, and `GET /embeddings`
says how much of the corpus is current. So a client warms once and searches many times.

`POST /profiles` returns an ordinary candidate carrying `sourced` — the description it was
built from, what it was searched against, every page it rests on with its tie to this person,
and what could not be settled. `from_search` on the record is the short form of that, and a
client showing candidates should read it: this one has no document behind it, and
`GET /candidates/{id}/pdf` says so rather than reporting a missing file. A description already
profiled is served from the store with `200` and spends nothing; `refresh` searches afresh.

`POST /candidates/{id}/research` keeps a **new version** on every call rather than overwriting — a dossier is what the web said on
one day, not a fact to be corrected. `GET` serves what is stored and costs nothing.

`POST /scholar/lookup` stops the moment the register stops answering rather than asking
about the rest: a register that is down says nothing about any candidate, and a tally counting
those as "no record found" would report that nobody in the corpus has ever published. It
answers `502` when nothing was learned, and names where it stopped in `stopped` when some of
the pass had already landed. An ingest is deliberately not held to that rule — it is about the
CV in front of it, and lands without an h-index for the backfill to fill in later.

Optional features answer `409` with the sentence that names what is missing rather than
failing obscurely (`TAVILY_API_KEY` for research, `CVSCAN_CHAT_BASE_URL` for chat), and a
service that is configured but unreachable answers `502`. `GET /capabilities` reports all
of it up front, which is what a client should ask before offering somebody a button. It also says
whether the Featured label is on (`featured`): when the positions file turns it off, no candidate
is featured, `featured_only` matches nobody, and a client shows no badge, filter or "featured
first". `GET /positions` carries each position's `featured_first`.

Slow work that a removal overtook -- research, a virtual interview, an embedding pass, a chat
answer, started before an erasure or a delete landed -- saves nothing and answers `409` with
"The store changed while this ran ... run it again". It is not a `404`: the candidate it was about
may still be there. The h-index pass reports such lookups as `discarded`.

### Authentication

cvscan needs SQLite 3.35 or newer (March 2021), which is what lets a research version be
allocated by the statement that stores it and a chat message be appended only while its turn
still holds the conversation. An older one is refused at startup rather than part-way through
a request.

Set `CVSCAN_API_TOKEN` and every request must carry it as `Authorization: Bearer <token>`
(or `X-API-Token`); `/health` and the schema pages stay open so health checks and `/docs`
keep working. On its own it is one shared secret — enough to keep a service holding candidates'
contact details off the open network. For people with their own sign-in and roles, see
[Accounts](accounts.md): a request then carries `X-Cvscan-Session`, and a script sends the token
with `X-Cvscan-Via: service` to act as the service.

[Single sign-on](accounts.md#single-sign-on) goes through the web app, which carries the browser:
`POST /auth/sso/start` returns the provider's URL and a binding for the browser's cookie, and
`POST /auth/sso/finish` takes the code, state and binding and answers with a session, or 400 with
`{"detail": {"code": …}}` from a fixed set. `GET /me/sso` and `DELETE /me/sso/{id}` are your own
logins; `GET /identities` and `DELETE /users/{user_id}/identities/{id}` are an admin's.

With [units](units.md) on, the upload, `/ingest/path`, `/profiles`, tag, saved-position,
template and case requests take a `unit_id` (empty for install-wide). Staff granted only some
units may leave it out when they have one unit; with several, the answer is 422 and lists them.
A candidate outside the asker's units answers 404, and a whole-database job answers 403.

Set `CVSCAN_DEMO=1` for the public read-only demo: every request but a read of a listed route
answers 403, and `GET /capabilities` reports `demo: true`. See [the public demo](demo.md).

Unset, the API is open, so compose binds it to `127.0.0.1`. It can delete candidates and spend money on extraction, research and chat, so
put an authenticating reverse proxy in front before setting `CVSCAN_BIND` to anything wider.
Setting `CVSCAN_CV_ROOT` to an empty value disables server-side path ingest entirely,
leaving upload as the only way in.
