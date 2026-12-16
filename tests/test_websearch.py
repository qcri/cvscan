"""Searching the web for the chat agent, and the bridge that keeps the key away from it.

Nothing here reaches the network: the HTTP call is a seam, and the bridge is exercised over real
loopback sockets with a scripted search behind it.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from cvscan.websearch import (
    API_KEY_ENV,
    ENDPOINT,
    Result,
    SearchBridge,
    SearchUnavailable,
    render,
    search,
    through_bridge,
)

PAYLOAD = {
    "results": [
        {"title": "Monzo - Wikipedia", "url": "https://en.wikipedia.org/wiki/Monzo", "content": "A British   bank."},
        {"title": "Monzo", "url": "https://monzo.com", "content": "Banking app."},
    ]
}


class TestSearching:
    def test_it_asks_the_service_and_reads_the_results(self):
        asked = {}

        def fetch(url, payload, headers):
            asked.update(url=url, payload=payload, headers=headers)
            return PAYLOAD

        results = search("monzo", api_key="tvly-x", fetch=fetch)
        assert asked["url"] == ENDPOINT
        assert asked["payload"]["query"] == "monzo"
        assert asked["headers"]["Authorization"] == "Bearer tvly-x"
        assert results[0] == Result(
            title="Monzo - Wikipedia", url="https://en.wikipedia.org/wiki/Monzo", snippet="A British bank."
        )

    def test_no_key_is_a_refusal_that_names_the_variable(self, monkeypatch):
        """The agent must be able to tell "could not look" from "nothing out there"."""
        monkeypatch.delenv(API_KEY_ENV, raising=False)
        with pytest.raises(SearchUnavailable) as raised:
            search("monzo", fetch=lambda *args: PAYLOAD)
        assert API_KEY_ENV in str(raised.value)

    def test_a_key_in_the_environment_is_enough(self, monkeypatch):
        monkeypatch.setenv(API_KEY_ENV, "tvly-env")
        assert search("monzo", fetch=lambda *args: PAYLOAD)

    def test_a_service_that_cannot_be_reached_is_a_refusal_not_an_empty_result(self):
        def fetch(*args):
            raise urllib.error.URLError("network down")

        with pytest.raises(SearchUnavailable):
            search("monzo", api_key="tvly-x", fetch=fetch)

    def test_the_key_never_appears_in_the_message(self):
        """This text reaches a model, a terminal and a log."""

        def fetch(*args):
            raise urllib.error.URLError("boom")

        with pytest.raises(SearchUnavailable) as raised:
            search("monzo", api_key="tvly-secret", fetch=fetch)
        assert "tvly-secret" not in str(raised.value)

    def test_a_result_without_a_url_is_not_a_source(self):
        answer = {"results": [{"title": "no link", "content": "x"}, PAYLOAD["results"][0]]}
        assert len(search("monzo", api_key="k", fetch=lambda *args: answer)) == 1

    def test_the_result_count_stays_within_what_the_service_accepts(self):
        asked = {}

        def fetch(url, payload, headers):
            asked.update(payload)
            return PAYLOAD

        search("monzo", api_key="k", max_results=500, fetch=fetch)
        assert asked["max_results"] == 20
        search("monzo", api_key="k", max_results=0, fetch=fetch)
        assert asked["max_results"] == 1


class TestRendering:
    def test_every_result_shows_its_url_on_its_own_line(self):
        """The next thing the reader does is fetch one."""
        text = render("monzo", search("monzo", api_key="k", fetch=lambda *args: PAYLOAD))
        assert "1. Monzo - Wikipedia" in text
        assert "   https://en.wikipedia.org/wiki/Monzo" in text

    def test_finding_nothing_says_so(self):
        assert render("nothing at all", []) == 'No results for "nothing at all".'


class TestTheBridge:
    """The agent gets the capability to search; cvscan keeps the credential."""

    def test_it_searches_on_the_agents_behalf(self):
        def scripted(query, *, api_key, max_results):
            assert api_key == "tvly-x"  # held here, never passed onward
            return [Result(title=f"about {query}", url="https://example.org", snippet="")]

        with SearchBridge("tvly-x", searcher=scripted) as bridge:
            text = through_bridge(bridge.url, "monzo")
        assert "about monzo" in text and "https://example.org" in text

    def test_it_listens_on_loopback_only(self):
        with SearchBridge("tvly-x", searcher=lambda *a, **k: []) as bridge:
            assert bridge.url.startswith("http://127.0.0.1:")

    def test_another_path_on_the_same_port_is_not_the_bridge(self):
        """The path is the whole authorization: anything else on this machine gets nothing."""
        with SearchBridge("tvly-x", searcher=lambda *a, **k: []) as bridge:
            host = bridge.url.rsplit("/", 1)[0]
            with pytest.raises(SearchUnavailable):
                through_bridge(f"{host}/guessed", "monzo")

    def test_a_refused_search_comes_back_as_a_refusal(self):
        def unavailable(*args, **kwargs):
            raise SearchUnavailable("No search key.")

        with SearchBridge("", searcher=unavailable) as bridge, pytest.raises(SearchUnavailable) as raised:
            through_bridge(bridge.url, "monzo")
        assert "No search key" in str(raised.value)

    def test_an_empty_query_is_rejected(self):
        with SearchBridge("tvly-x", searcher=lambda *a, **k: []) as bridge, pytest.raises(SearchUnavailable):
            through_bridge(bridge.url, "   ")

    def test_a_closed_bridge_answers_nobody(self):
        bridge = SearchBridge("tvly-x", searcher=lambda *a, **k: []).start()
        url = bridge.url
        bridge.close()
        with pytest.raises(SearchUnavailable):
            through_bridge(url, "monzo")

    def test_the_key_is_not_in_what_crosses_the_wire(self):
        """The point of the bridge: a CV is untrusted text, and the agent reads it."""
        seen = []

        def scripted(query, *, api_key, max_results):
            return [Result(title="t", url="https://example.org", snippet="")]

        original = urllib.request.urlopen

        def watching(request, **kwargs):
            seen.append(request.data or b"")
            return original(request, **kwargs)

        with SearchBridge("tvly-secret", searcher=scripted) as bridge:
            text = through_bridge(bridge.url, "monzo", opener=watching)
        assert b"tvly-secret" not in b"".join(seen)
        assert "tvly-secret" not in text
        assert json.loads(seen[0])["query"] == "monzo"
