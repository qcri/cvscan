# The web app

`web/` is cvscan's user interface: a Next.js app over the [REST API](api.md).

```bash
docker compose up web          # http://localhost:3000, with the API it needs
```

## What it does

The bar at the top holds **Candidates**, **Library** and **Conversations**. With
[accounts](accounts.md) on, staff and admins also see **Cases** ([hiring cases](hiring.md)) and
**People** (accounts, invite links, and the admin pages for [units](units.md),
[holds and erasures](erasure.md) and [data retention](retention.md)). A member sees none of these:
their home page lists the cases they are asked to take part in, most pressing first, and they open
only those. Everyone has **Your account**, for their password and their
[single sign-on](accounts.md#single-sign-on) login.

**Candidates** is the list.

- The position to shortlist for comes first. Pick one or several, and say whether a candidate has to
  fit any or all of them. A position sets the order: the order control then reads "Ordered by the
  position's rule", and the rule is one click away.
- Search covers the whole CV. Press `/` to jump to it.
- **Describe who you are looking for** takes a sentence and shows how it was read: "Read as…", with
  each filter it would set as a chip you can remove. It also lists what it could not turn into a
  filter, and which current filters it would replace. Nothing changes until you press Apply. This
  needs a model.
- **Filters** opens every other filter in one dialog, grouped as shortlist, scores, education,
  experience, research, location and contact, and text. Changes apply together. Applied filters show
  over the results as chips you can remove one by one.
- **Results** show as cards or as a table. The table can add the spreadsheet's columns. Pages hold
  25, 50 or 100 cards, and the table also offers 250. Results stay on screen while they refresh.
- **The field-of-work rule** leaves out CVs whose education scores zero, and a line says how many it
  left out, with **Show** to bring them back.
- **Selection**: tick candidates to tag them, untag them or ask about them. You can also pick the
  whole page, or every match of the list (tagging past the page asks you to confirm first).
- **The list's menu** downloads the page as CSV (`GET /candidates.csv`, the same columns the
  spreadsheet has always had), adds every match to a tag, and starts a conversation about the list.

**A candidate** opens over the list as a panel when you open them from it. Previous, Next and
"N of M" (also the `j` and `k` keys) follow the list's order across pages. A direct link, or a
phone, opens the same address (`/candidates/<id>`) as a full page. A candidate has four tabs:

- **Overview**: the analysis, education, experience, skills, contact details, the tags, and, for a
  profile built from the web, every page it was built from and what the search could not settle.
- **Scores**: each part of both scores out of its maximum, and how a grade is read.
- **Documents**: the CV itself (on a phone, a link to open it, plus the text cvscan read from it),
  and anything else the candidate sent. Only the file name is shown, never a path on the server.
- **Investigate**:
  - **Research**: what the public record says, with the publications checked against the
    register, the frontier-lab reading, GitHub and every source.
  - **The virtual interview**: a simulation, labelled as one, for a position you choose. It says
    beforehand what it would be based on. Answers that could not stand are folded away, each with
    the reason.
  - **The questions to ask them yourself.**

  Research and the interview run in the background and are kept as versions, which you can pick
  from or delete.
- **The toolbar**: Find similar (the list, scoped to people like them); **Delete** (the bin),
  which asks you to confirm by name and removes the record and cvscan's copy of the PDF but never
  the file in your CV folder; and the overflow menu (⋯), with Ask about this candidate, Start a
  hiring case and, for admins, legal holds and Erase on request.

**Library** is how CVs come in:

- Upload PDFs.
- Scan a folder on the server (labelled as server-side; hidden on phones).
- Build a profile from the web for a named person with no CV.

Each import reports what was added, what was already there, duplicates, files that were not CVs,
and failures. **What is in the library**, folded by default, holds the corpus statistics. Long jobs
run in the background. A small indicator in the top bar lists them, and a note appears when each
one finishes.

**Conversations** are questions put to the records of a fixed set of candidates: one person, a
selection or a whole list. The set is taken when the conversation starts, so later changes to the
list do not change who it is about. A conversation of more than 2,000 people takes the first 2,000
in the list's order, and says so. Answers stream in as the agent works and link the candidates they
name. Asking needs a chat model. Everything else works without one.

Every filter is in the URL, so a list can be bookmarked, shared and returned to with Back.

## How it is put together

The browser talks only to the Next.js server. A route handler, `/api/backend/*`, forwards each
request to the API and streams the answer back unbuffered (PDFs, and the chat's event stream),
adding the API token on the way. The token never reaches the browser, so `CVSCAN_API_TOKEN` can be
set on the API without handing it to everyone who opens the page.

Anything worded or judged is the library's, served by the API rather than re-derived in the
browser, so the CLI, the API and the app say the same thing:

| What | Where it comes from |
|---|---|
| Each position's rule in words | `GET /positions` |
| Where each candidate works | `GET /employment` |
| Fields of work | `GET /fields-of-work` |
| How scores are built | `GET /scoring` |
| A sentence read as filters | `POST /interpret` |
| The spreadsheet's rows | `GET /table`, `GET /candidates.csv` |
| A dossier's lines (claims, standing, the frontier reading) | the `reading` on `GET /candidates/{id}/research` |
| Why an interview answer was set aside | `set_aside` on `GET /candidates/{id}/interview` |
| What an interview would be based on | `GET /candidates/{id}/interview/basis` |
| Who an answer names | `mentions` on `GET /chats/{id}` |

## Settings

| Variable | Read by | Meaning |
|---|---|---|
| `CVSCAN_API_URL` | web | Where the API is. Default `http://127.0.0.1:8000`; compose sets `http://api:8000`. |
| `CVSCAN_API_TOKEN` | web, API | The API's shared secret. The web app sends it; browsers never see it. |
| `CVSCAN_UI_PASSWORD` | web | Ask for this password before showing anything. Unset, the app is open. Ignored once the install uses [accounts](accounts.md). |
| `CVSCAN_WEB_SECRET` | web | Signs the session cookie. Required with a password: 16+ random characters, e.g. `openssl rand -hex 32`. |
| `CVSCAN_WEB_ORIGIN` | web | Where people open the app, e.g. `https://cvscan.example.org` (comma-separated for several). Changes are accepted only from these origins. Unset, the request's own scheme and `Host` are the origin. |
| `CVSCAN_TRUST_PROXY` | web | `1` to take the origin from `X-Forwarded-Proto` and `X-Forwarded-Host`. Only behind a proxy that sets them, since a client can send them too. |
| `CVSCAN_WEB_PORT` | compose | Host port for the web app. Default 3000. |
| `CVSCAN_ERASURE_JOURNAL` | API, CLI | Folder of the [erasure journal](erasure.md#erasures-survive-restores-and-crashes). Default: the database's path plus `-erasures`; compose sets `/erasures`, a volume of its own. Back it up apart from the database. |
| `CVSCAN_FRAME_ANCESTORS` | web build | Origins, space-separated, allowed to show the app in a frame. Read when the app is *built*. Unset, only the app itself may (`X-Frame-Options: SAMEORIGIN`); the demo image sets `https://huggingface.co`. |
| `NEXT_PUBLIC_CVSCAN_DEMO` | web build | `1` builds the app for the public demo, so its banner and read-only controls show from the first paint. Without it the app learns it is a demo from `GET /capabilities`. The demo image sets it. |

With a password set, signing in sets an httpOnly, SameSite=Lax cookie that lasts seven days. It is
also Secure over HTTPS. Every page and the API proxy refuse a browser without it, and a session that
expires sends the browser back to sign in. A password without a secret is refused rather than run
with a guessable key. Without a password the app is open, which is only safe on loopback: compose
binds it to `127.0.0.1` unless `CVSCAN_BIND` says otherwise.

Whether or not a password is set, a change (POST, PUT, PATCH or DELETE) is accepted only from the
app's own pages. The browser's `Origin` header (or `Referer` without one) must be exactly the app's
origin: scheme, host and port. That origin is one of `CVSCAN_WEB_ORIGIN`'s when it is set. Without
it, it is the request's own scheme and `Host`, or the proxy's `X-Forwarded-Proto` and
`X-Forwarded-Host` with `CVSCAN_TRUST_PROXY=1`. Behind a proxy that ends TLS, set one of the two:
otherwise the app sees `http` while browsers send an `https` origin, and every change is refused. Anything else gets 403, so another site's
page cannot start research or tag candidates through a visitor's browser. A client that sends
neither header (a script, not a browser) is let through: it could call the API directly anyway.

Sign-in attempts are limited before the password is compared. After five failures from one address,
each further failure doubles that address's wait, up to 15 minutes. Past 50 failures from all
addresses together, the whole deployment backs off the same way, up to five minutes, and only four
attempts are compared at once. A refused attempt gets 429 with `Retry-After`. The counts live in
the web app's memory: it runs as one Node process, and a restart forgets them. A deployment with
several replicas should rate-limit `POST /api/session` at its reverse proxy, since each replica
counts on its own.

## Running it from source

```bash
uv run cvscan serve                    # the API on :8000
cd web && npm ci && npm run dev        # the app on :3000, reading CVSCAN_API_URL
```

See [CONTRIBUTING](../CONTRIBUTING.md#front-end) for the checks and tests.
