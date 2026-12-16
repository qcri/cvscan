"""Web search, for the questions a CV cannot answer on its own.

"Is this journal reputable?", "what does this company actually build?", "is this certification the
one people mean?" -- a reviewer asks those about a CV all the time, and the answer is on the web
rather than in the document. The chat agent reaches this through the `websearch` command on its
PATH: the harness ships a `web_search` tool, but every provider behind it wants a paid key, and a
command the agent can call is a seam any search backend fits behind.

[Tavily](https://tavily.com) is what cvscan calls: a free tier of a thousand searches a month, no
card, and results already condensed for a model to read rather than a page of HTML to parse.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logger = logging.getLogger(__name__)

#: Where the key lives. Named for the service rather than for cvscan, because it is that service's
#: key and a machine that already has one has it under this name.
API_KEY_ENV = "TAVILY_API_KEY"
ENDPOINT = "https://api.tavily.com/search"
TIMEOUT_SECONDS = 30.0
#: Enough to answer a question, few enough to read. The free tier bills one credit per search
#: whatever this is, so the limit is the agent's attention rather than the quota.
MAX_RESULTS = 5


@dataclass(frozen=True, slots=True)
class Result:
    """One source: what it is, where it is, and enough of it to judge whether to fetch the page."""

    title: str
    url: str
    snippet: str


#: Injected in tests, and the seam that keeps the rest of this module free of HTTP.
Fetcher = Callable[[str, dict, dict[str, str]], dict]


def post_json(url: str, payload: dict, headers: dict[str, str]) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


class SearchUnavailable(Exception):
    """No search is possible, and the caller should say why rather than answer emptily.

    Distinct from finding nothing: a query with no results is an answer, and a missing key or a
    refused request is not.
    """


def search(
    query: str,
    *,
    api_key: str | None = None,
    max_results: int = MAX_RESULTS,
    endpoint: str = ENDPOINT,
    fetch: Fetcher = post_json,
) -> list[Result]:
    """Search the web for `query`.

    Raises `SearchUnavailable` when there is no key to search with or the service refuses, so the
    difference between "nothing found" and "could not look" survives all the way to the agent --
    which would otherwise report an empty search as an empty world.
    """
    key = api_key if api_key is not None else os.environ.get(API_KEY_ENV) or ""
    if not key.strip():
        raise SearchUnavailable(f"No search key. Set {API_KEY_ENV} to search the web; tavily.com issues a free one.")
    payload = {"query": query, "max_results": max(1, min(max_results, 20)), "search_depth": "basic"}
    try:
        answer = fetch(endpoint, payload, {"Authorization": f"Bearer {key.strip()}"})
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        # The key is never in the message: this text reaches a model, a terminal and a log.
        logger.warning("web search failed: %s", exc)
        raise SearchUnavailable(f"The search service could not be reached: {exc}") from exc
    return [
        Result(
            title=str(row.get("title") or "").strip(),
            url=str(row.get("url") or "").strip(),
            snippet=" ".join(str(row.get("content") or "").split()),
        )
        for row in (answer.get("results") or [])
        if row.get("url")
    ]


#: Where the agent finds the bridge. Deliberately not named like a credential: the harness scrubs
#: key-shaped variables out of the agent's shell, which is exactly why the key is not there to pass.
BRIDGE_ENV = "CVSCAN_SEARCH_URL"


class SearchBridge:
    """A loopback endpoint that searches on the agent's behalf, keeping the key on this side.

    The harness strips credential-shaped variables from the shell it gives the agent -- a good rule,
    and one worth keeping rather than working around, because a CV is untrusted text and the agent
    reads it. So the agent gets the *capability* to search and never the key: `websearch` posts the
    query to this address, cvscan spends the credential, and the results come back as text.

    Bound to 127.0.0.1 on a port the operating system picks, with a single-use path nobody else on
    the machine can guess. The worst an agent can do with it is use up search quota.
    """

    def __init__(
        self,
        api_key: str,
        *,
        max_results: int = MAX_RESULTS,
        searcher: Callable[..., list[Result]] | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_results = max_results
        self._search = searcher or search
        self._path = "/" + secrets.token_urlsafe(24)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        if self._server is None:
            raise RuntimeError("the search bridge is not running")
        host, port = self._server.server_address[:2]
        # Typed as possibly bytes for a Unix socket; this server is bound to an IPv4 address.
        host = host.decode() if isinstance(host, bytes) else host
        return f"http://{host}:{port}{self._path}"

    def start(self) -> SearchBridge:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                if self.path != bridge._path:
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    asked = json.loads(self.rfile.read(length) or b"{}")
                    query = str(asked.get("query") or "").strip()
                    count = int(asked.get("max_results") or bridge._max_results)
                except (ValueError, json.JSONDecodeError):
                    self.send_error(400, 'expected {"query": ...}')
                    return
                if not query:
                    self.send_error(400, "empty query")
                    return
                try:
                    body = render(query, bridge._search(query, api_key=bridge._api_key, max_results=count))
                    status = 200
                except SearchUnavailable as exc:
                    body, status = str(exc), 503
                payload = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                """Quiet: this shares a terminal with the reviewer's own output."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="cvscan-search")
        self._thread.start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None

    def __enter__(self) -> SearchBridge:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.close()


def through_bridge(url: str, query: str, max_results: int = MAX_RESULTS, *, opener=urllib.request.urlopen) -> str:
    """Ask a `SearchBridge` for `query` and return what it says, rendered.

    Raises `SearchUnavailable` for the same reasons a direct search does, so the caller does not
    care which side of the bridge it is on.
    """
    request = urllib.request.Request(
        url,
        data=json.dumps({"query": query, "max_results": max_results}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise SearchUnavailable(exc.read().decode("utf-8", "replace").strip() or str(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SearchUnavailable(f"The search bridge could not be reached: {exc}") from exc


def render(query: str, results: list[Result]) -> str:
    """The results as text for whoever asked -- an agent reading stdout, or a person.

    Numbered, with the URL on its own line, because the next thing either of them does is fetch one.
    """
    if not results:
        return f'No results for "{query}".'
    lines = [f'{len(results)} result(s) for "{query}":', ""]
    for index, result in enumerate(results, start=1):
        lines.append(f"{index}. {result.title or result.url}")
        lines.append(f"   {result.url}")
        if result.snippet:
            lines.append(f"   {result.snippet}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
