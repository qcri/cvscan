"""Build the public demo's database from the sample CVs, once, on a machine that holds model keys.

The demo itself calls no model (`CVSCAN_DEMO=1`), so everything a visitor reads that a model wrote --
saved positions drafted from a job advert, virtual interviews, conversations, the kinds of work, the
vectors behind "similar candidates" -- is made here and shipped in the database. Ingest needs no
model: every sample has its `.cv.json` extraction beside it.

Everything goes through the REST API in-process, the way a reviewer would make it, so the demo shows
exactly what the product produces. Run it inside the project's container, which has the chat
runtime, and with the samples mounted where the demo image will have them (`/app/samples`) -- the
database records each CV's path, and the demo serves the PDF from there. docs/demo.md has the
command. Only the synthetic samples are ever sent to a model.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CONTENT = HERE / "demo-content"

#: What the stored vectors are labelled with. The demo image sets CVSCAN_EMBED_MODEL and
#: CVSCAN_EMBED_URL to exactly these (see the Dockerfile), so it reads the vectors as current and
#: ranks with them; it never calls the address, which does not resolve (`.invalid`, RFC 2606).
EMBED_MODEL_LABEL = "precomputed-demo-vectors"
EMBED_ENDPOINT_LABEL = "http://embeddings.invalid/v1/embeddings"

#: Job adverts drafted into saved positions. (A second, for an Arabic NLP research post, drafted to
#: no rule at all -- "Anyone" -- and was left out rather than shown.)
ADVERTS = ["platform-lead.txt"]
#: Who gets a virtual interview, by name, for the position they fit.
INTERVIEWS = ["Amina Rahman", "Daniel Okafor", "Marcus Bell"]
#: Conversations: who they are about, and the questions asked in order. One about a single
#: candidate shows on that candidate's profile; one about several shows on the Chat page.
CONVERSATIONS: list[tuple[list[str], list[str]]] = [
    (
        ["Daniel Okafor", "Marcus Bell", "Youssef Haddad"],
        [
            "Which of these three would you put forward to lead a platform team of four, and why? "
            "Answer from their records only.",
            "Marcus took a career break from 2019 to 2021. What in his record says whether his "
            "infrastructure skills are current?",
        ],
    ),
    (
        ["Amina Rahman"],
        [
            "What evidence does her CV give of research output, beyond her job titles?",
        ],
    ),
]
#: Tags a reviewer might have added, so the tag filter has something to show.
TAGS = {
    "Daniel Okafor": ["phone screen"],
    "Amina Rahman": ["shortlist"],
    "Marcus Bell": ["shortlist", "phone screen"],
}


def check(response: Any, what: str) -> Any:
    if response.status_code >= 300:
        sys.exit(f"{what}: HTTP {response.status_code}: {response.text[:500]}")
    return response.json()


class Labelled:
    """The configured embedder, storing its vectors under the demo's labels instead of its own."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.model = EMBED_MODEL_LABEL
        self.endpoint = EMBED_ENDPOINT_LABEL

    def __call__(self, texts: Any) -> Any:
        return self.inner(texts)


def build(out: Path, samples: Path, *, embed: bool, fields: bool) -> None:
    db = out / "cvscan.db"
    if db.exists():
        sys.exit(f"{db} exists; build into an empty directory")
    out.mkdir(parents=True, exist_ok=True)
    os.environ |= {
        "CVSCAN_DB": str(db),
        "CVSCAN_CV_ROOT": str(samples),
        # The samples state no ORCID worth looking up, and the demo must not depend on OpenAlex.
        "CVSCAN_LOOKUP_H_INDEX": "0",
    }

    from fastapi.testclient import TestClient

    from cvscan.api import app, get_embedder
    from cvscan.similar import Embedder

    with TestClient(app) as api:
        ingested = check(api.post("/ingest/path", params={"path": "."}), "ingest")
        print(f"ingested {ingested['ingested']} sample CVs (from their .cv.json sidecars)")
        people = {one["display_name"]: one["id"] for one in check(api.get("/candidates"), "list")["items"]}

        if fields:
            # `cvscan focus`, first so everything after reads the decided kinds of work. Not an API
            # route, so through the pipeline the CLI uses.
            from cvscan.pipeline import decide_fields
            from cvscan.store import Store

            decided, failed = decide_fields(Store(db))
            print(f"kinds of work: {decided} decided, {failed} could not")

        for name, tags in TAGS.items():
            check(api.post(f"/candidates/{people[name]}/tags", json={"tags": tags}), f"tag {name}")

        for advert in ADVERTS:
            text = (CONTENT / advert).read_text()
            draft = check(api.post("/positions/draft", json={"job_description": text}), f"draft {advert}")
            saved = check(
                api.post(
                    "/saved-positions",
                    json={"position": draft["position"], "evidence": draft["evidence"], "job_description": text},
                ),
                f"save {advert}",
            )
            print(f"saved position {saved['id']}: {saved['rule']}")

        for name in INTERVIEWS:
            made = check(api.post(f"/candidates/{people[name]}/interview"), f"interview {name}")
            print(f"interviewed {name}: {len(made.get('exchanges') or [])} exchanges")

        for about, questions in CONVERSATIONS:
            session = check(api.post("/chats", json={"candidate_ids": [people[n] for n in about]}), "chat")
            for question in questions:
                check(api.post(f"/chats/{session['id']}/messages", json={"question": question}), "ask")
            print(f"conversation about {', '.join(about)}: {len(questions)} question(s)")

        if embed:
            real = Embedder.from_env()
            if not real.configured:
                sys.exit("--embed needs CVSCAN_EMBED_URL and CVSCAN_EMBED_MODEL")
            app.dependency_overrides[get_embedder] = lambda: Labelled(real)
            run = check(api.post("/embeddings"), "embed")
            app.dependency_overrides.clear()
            print(f"embedded {run['computed']} of {run['candidates']} CVs")

    # One self-contained file: the write-ahead log folded in, free pages dropped.
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("PRAGMA journal_mode=DELETE")
    connection = sqlite3.connect(db)
    connection.execute("VACUUM")
    connection.close()
    print(f"wrote {db} ({db.stat().st_size // 1024} KB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="Empty directory to write cvscan.db into.")
    parser.add_argument(
        "--samples", type=Path, default=Path("/app/samples"), help="The sample CVs, where the demo image has them."
    )
    parser.add_argument("--no-embed", action="store_true", help="Skip the vectors behind similar candidates.")
    parser.add_argument("--no-fields", action="store_true", help="Skip deciding each candidate's kind of work.")
    args = parser.parse_args()
    build(args.out.resolve(), args.samples.resolve(), embed=not args.no_embed, fields=not args.no_fields)


if __name__ == "__main__":
    main()
