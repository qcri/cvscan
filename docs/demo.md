# The public demo

Live at **<https://cvscan-2i75.onrender.com>**, on Render's free plan: after 15 minutes without
visitors it sleeps, and the first visit then takes about a minute.

A read-only cvscan over the eight fictional CVs in `samples/`, meant to be published to anyone, for
example on Render's free tier or as a Hugging Face Space. Visitors can browse, filter, shortlist, compare and read everything
that was prepared, but they cannot change anything, and the demo never calls a model. It holds no
model key, so it costs nothing to run and cannot be abused to spend money.

## What demo mode does

`CVSCAN_DEMO=1` puts the API into demo mode. The API then serves only a `GET` of a route listed in
`DEMO_READS` (`src/cvscan/api/demo.py`), plus the schema pages (`/docs`, `/redoc`, `/openapi.json`),
which describe the shape of the data and never any of it. Everything else that reaches a route gets
**403**; a path no route serves still gets the usual 404 or 405. Three checks in
`src/cvscan/api/main.py` enforce this:

- `refuse_in_demo`, a middleware, refuses every method but `GET` before routing, so no request body
  is ever read. It also refuses a `GET` that a plain route, a mount or a host route would answer, since those
  never pass through the next check.
- `refuse_unlisted_reads`, an app-wide dependency, refuses a `GET` unless the route it was actually
  routed to is on the list.
- `RefuseWebSocketsInDemo` closes every WebSocket before it opens.

The list is an allow-list, so a route added later is refused in the demo until someone adds it.
`tests/test_api_demo.py` checks this over every route the app has.

- Refused: ingest, rescore, review, profiles, tags, deletes, saved-position writes, drafting,
  `/interpret`, chat (starting, renaming, deleting, asking), research and interview runs, computing
  or forgetting embeddings, and the scholar lookup.
- Served: every read of the store, including stored research, interviews, conversations, saved
  positions and similar candidates. Similar candidates are ranked on stored vectors; no vector is
  computed.
- `GET /capabilities` reports `demo: true`, and every feature that would change the store or call a
  model reports `ready: false` with the same sentence the refusals give.
- An unknown value such as `CVSCAN_DEMO=ture` stops the API from starting. A typo must not leave
  writes switched on.

The web app reads `demo` from `/capabilities`. In the demo it:

- shows a "Demo · sample CVs" banner on every page;
- hides upload, tagging, deletes, saving positions, asking questions and running research or
  interviews;
- puts a short note where those controls were, linking to the quick start.

The web app learns about the demo from `/capabilities`, so for a moment after the first load it can
show a control the API will refuse. The demo image avoids that by building the web app with
`NEXT_PUBLIC_CVSCAN_DEMO=1`, so the demo shows from the first paint.

The CLI ignores the flag. It is an operator's tool on their own machine.

## What is prepared, and how to prepare it again

`deploy/huggingface/build_demo_db.py` builds `deploy/huggingface/demo.db`. It does this through the
REST API in-process, so the demo shows exactly what the product produces:

| Prepared | How | Calls a model |
|---|---|---|
| The 8 candidates, their assessments and interview questions | `POST /ingest/path` from the `.cv.json` sidecars | no |
| Kind of work for each candidate | `cvscan focus` (the pipeline's `decide_fields`) | yes |
| A saved position, drafted from the job advert in `deploy/huggingface/demo-content/` | `POST /positions/draft`, `POST /saved-positions` | yes |
| Virtual interviews of Amina Rahman, Daniel Okafor and Marcus Bell | `POST /candidates/{id}/interview` | yes |
| A conversation about three candidates and one about Amina Rahman | `POST /chats`, `POST /chats/{id}/messages` | yes (chat model) |
| Vectors for similar candidates | `POST /embeddings` | yes (embedding service) |
| A few tags | `POST /candidates/{id}/tags` | no |

Research is left out. It searches the web for the person, and for fictional people it can only find
nothing, or real people who share a name.

The vectors are stored under neutral labels (`precomputed-demo-vectors`, at an `.invalid` address)
instead of the real service's name and address. The demo image sets `CVSCAN_EMBED_MODEL` and
`CVSCAN_EMBED_URL` to the same labels, so it treats the stored vectors as current. Because the
address never resolves, nothing internal is published and no call could succeed even if one were
attempted.

To build it again, run the script in the project's own image, which has the chat runtime. Mount the
samples where the demo image keeps them (`/app/samples`), because the database records each CV's
path. Pass the model settings from your `.env` by name, and nothing else. In particular, leave out
`TAVILY_API_KEY`, so the chat agent answers from the records and not from the web.

```sh
docker build -t cvscan --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" .   # can write the temp dirs
out=$(mktemp -d) && samples=$(mktemp -d) && cp samples/* "$samples"
( set -a; . ./.env; set +a
  docker run --rm \
    -e CVSCAN_PROVIDER -e CVSCAN_MODEL -e ANTHROPIC_FOUNDRY_API_KEY -e CVSCAN_FOUNDRY_ENDPOINT \
    -e CVSCAN_CHAT_BASE_URL -e CVSCAN_CHAT_API_KEY -e CVSCAN_CHAT_MODEL -e CVSCAN_CHAT_API \
    -e CVSCAN_EMBED_URL -e CVSCAN_EMBED_MODEL -e CVSCAN_EMBED_API_KEY \
    -v "$samples:/app/samples" -v "$PWD/deploy/huggingface:/build:ro" -v "$out:/out" \
    --entrypoint python cvscan /build/build_demo_db.py --out /out )
cp "$out/cvscan.db" deploy/huggingface/demo.db && rm -rf "$out" "$samples"
```

Use the provider variables your `.env` has; the ones above are an example. `--no-embed` skips the
vectors and `--no-fields` skips the kinds of work. Model output differs from run to run, so read the
result in the demo before you commit it. The committed `demo.db` is the content that was reviewed.

## Running the demo image locally

```sh
docker build -f deploy/huggingface/Dockerfile -t cvscan-demo .
docker run --rm -p 7860:7860 cvscan-demo     # http://localhost:7860
```

This is a single container. The API runs on loopback (port 8000 inside the container), and the web
app serves port 7860 and proxies to the API. At start-up the database is copied to `/tmp`, so a
read-only filesystem is fine. The container runs as uid 1000.

## Publishing it on Render (free)

Publishing is an outward-facing step. Do it only once the owner has approved it.

Render's free web services run a Docker image built from a public repository. `render.yaml` at the
root of the repository describes the demo: the same image as above, on the free plan, with Render
routing to port 7860 and checking `/api/backend/health`. A free service sleeps after 15 minutes
without visitors; the first visit after that waits about a minute while it wakes. The demo needs
about 130 MB of the free plan's 512 MB.

1. Sign in at [render.com](https://render.com) (a GitHub sign-in is fine).
2. Either:
   - **Blueprint** (redeploys on every push to `main`): **New → Blueprint**, connect the
     repository, and Render reads `render.yaml`. Connecting a repository in an organisation needs
     Render's GitHub app installed there, which an organisation owner may have to approve.
   - **Public repository** (no GitHub app): **New → Web Service → Public Git Repository**, paste the
     repository URL, and set Language **Docker**, Branch `main`, Dockerfile Path
     `./deploy/huggingface/Dockerfile`, Docker Build Context Directory `.`, Instance Type **Free**,
     Health Check Path `/api/backend/health`, and one environment variable, `PORT` = `7860`. This
     form does not redeploy on push: use **Manual Deploy** after a change.
3. Render builds the image and starts it at `https://<service-name>.onrender.com`. Open it and check
   the banner, a candidate, an interview and a conversation.

Add no secrets or variables beyond `PORT`, and never a model key.

## Publishing it as a Hugging Face Space

Docker Spaces need a paid plan (PRO for a personal account, Team or Enterprise for an organisation);
only static Spaces are free.

Publishing is an outward-facing step. Do it only once the owner has approved it.

1. On huggingface.co, create a Space: **New → Space**, Space SDK **Docker**, a blank template,
   hardware **CPU basic**, and the visibility you want.
2. Stage the files the Space needs from a clean checkout of the commit you want to publish:

   ```sh
   deploy/huggingface/stage.sh /tmp/cvscan-space
   ```

   This puts the demo's `Dockerfile` at the root, together with the Space card as `README.md`
   (`deploy/huggingface/space-README.md`: `sdk: docker`, `app_port: 7860`, licence and description),
   the sources, the samples and `demo.db`.
3. Upload the files with the Hub CLI (`pip install -U huggingface_hub`, then `hf auth login` with a
   token that can write to the Space):

   ```sh
   hf upload <owner>/<space> /tmp/cvscan-space . --repo-type=space
   ```

   The CLI stores the binary files (the PDFs and `demo.db`) the way the Hub requires. A plain
   `git push` would need Git LFS or Xet for them.
4. The Space builds the image and starts it. Open it and check the banner, a candidate, an
   interview and a conversation.

To update the Space, stage again from the new commit and upload again. To change what is prepared,
rebuild `demo.db` first (see above).

The Space needs no secrets or variables. Do not add a model key to it: the demo refuses model calls
whatever it holds, and a key it does not need is only a key to leak.
