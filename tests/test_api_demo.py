"""The public demo (`CVSCAN_DEMO=1`): reads are served, everything else is refused in one place.

The property that matters is deny-by-default, so it is tested over every route the app has rather
than over a list of the ones that exist today: a route added later is refused in a demo until it is
listed in `cvscan.api.demo.DEMO_READS`, and this file fails if the list names a route that is gone.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Route

from cvscan.api import (
    app,
    get_agent,
    get_embedder,
    get_extractor,
    get_researcher,
    get_settings,
    get_store,
)
from cvscan.api import routes as route_package
from cvscan.api.demo import DEMO_FLAG, DEMO_READS, REFUSAL, SCHEMA_PAGES, demo_enabled, listed
from cvscan.api.routes.positions import get_drafter
from cvscan.api.routes.words import get_reader
from cvscan.pipeline import embed_corpus
from cvscan.profiles import CustomPosition
from cvscan.scoring import Scorer
from cvscan.services import positions as positions_service
from cvscan.store import Store

from .conftest import TODAY, make_cv
from .test_api import a_dossier
from .test_interview import an_interviewer


class Explodes:
    """Stands in for every model, embedder and researcher: a demo read that reaches one fails loudly."""

    model = "precomputed"
    endpoint = "http://embeddings.invalid"
    configured = True

    def __getattr__(self, name: str):
        raise AssertionError(f"a demo read reached a model ({name})")

    def __call__(self, *args, **kwargs):
        raise AssertionError("a demo read called a model")


class Labelled:
    """What the demo's vectors were made with: the same labels as `Explodes`, a fixed vector each."""

    model = Explodes.model
    endpoint = Explodes.endpoint

    def __call__(self, texts):
        return [[1.0, float(index)] for index, _ in enumerate(texts)]


def every_route() -> set[tuple[str, str]]:
    """(method, path template) for every route the app serves: the app's own and each router's.

    Read from the route modules (`cvscan.api.routes`, each exposing `router`) rather than from a list
    here, so a new module or a new route on an old one is covered without editing this file.
    """
    found: set[tuple[str, str]] = set()
    routers = [app.router]
    for info in pkgutil.iter_modules(route_package.__path__):
        module = importlib.import_module(f"{route_package.__name__}.{info.name}")
        routers.append(module.router)
    for router in routers:
        for route in router.routes:
            if isinstance(route, APIRoute | Route):
                for method in route.methods or ():
                    found.add((method, route.path))
    return found


#: What each path parameter is in the seeded store, so a listed read finds what it reads.
SEEDED = {"candidate_id": "seed1", "version": "1", "session_id": "", "position_id": "lead", "digest": "x"}


def concrete(template: str, ids: dict[str, str]) -> str:
    """A real path for a template, with the seeded records' ids."""
    return re.sub(r"\{([^}]+)\}", lambda found: ids.get(found.group(1)) or "x", template)


def seed(store: Store) -> dict[str, str]:
    """Something of every kind the demo serves: candidates, tags, a dossier, an interview, a
    conversation, a saved position and vectors -- all made without a model."""
    scorer = Scorer(today=TODAY)
    for one in ("seed1", "seed2"):
        store.upsert(scorer.build(candidate_id=one, source_path=f"/cvs/{one}.pdf", cv=make_cv(), raw_text="resume"))
    store.add_tags("seed1", ["kept"])
    store.remember_research("seed1", a_dossier())
    candidate = store.get("seed1")
    assert candidate is not None
    store.remember_interview("seed1", an_interviewer().of(candidate))
    session = store.start_chat(["seed1", "seed2"], "About both", owner_id=None)
    store.add_chat_message(session.id, "user", "Who leads?")
    store.add_chat_message(session.id, "assistant", "Seed one.")
    positions_service.save_position(store, CustomPosition(label="Lead"))
    embed_corpus(store, embed=Labelled())
    return SEEDED | {"session_id": session.id}


@pytest.fixture(autouse=True)
def _isolate_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, demo: bool):
    monkeypatch.setenv(DEMO_FLAG, "1" if demo else "")
    get_settings.cache_clear()
    store = Store(tmp_path / "api.db")
    ids = seed(store)
    settings = get_settings()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_settings] = lambda: replace(settings, db=store.path, cv_root=tmp_path)
    if demo:
        explodes = Explodes()
        for model in (get_extractor, get_agent, get_researcher, get_embedder, get_drafter, get_reader):
            app.dependency_overrides[model] = lambda: explodes
    return TestClient(app), store, ids


@pytest.fixture
def demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client, store, ids = _client(tmp_path, monkeypatch, demo=True)
    with client:
        client.store = store  # type: ignore[attr-defined]
        client.ids = ids  # type: ignore[attr-defined]
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def normal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client, store, ids = _client(tmp_path, monkeypatch, demo=False)
    with client:
        client.store = store  # type: ignore[attr-defined]
        client.ids = ids  # type: ignore[attr-defined]
        yield client
    app.dependency_overrides.clear()


class TestTheFlag:
    @pytest.mark.parametrize("value", ["1", "true", "YES", " on "])
    def test_on(self, monkeypatch, value):
        monkeypatch.setenv(DEMO_FLAG, value)
        assert demo_enabled() is True

    @pytest.mark.parametrize("value", ["", "0", "false", "No", "off"])
    def test_off(self, monkeypatch, value):
        monkeypatch.setenv(DEMO_FLAG, value)
        assert demo_enabled() is False

    def test_unset_is_off(self, monkeypatch):
        monkeypatch.delenv(DEMO_FLAG, raising=False)
        assert demo_enabled() is False

    def test_a_typo_refuses_to_boot_rather_than_leaving_writes_on(self, monkeypatch, tmp_path):
        monkeypatch.setenv(DEMO_FLAG, "ture")
        get_settings.cache_clear()
        with pytest.raises(ValueError, match=DEMO_FLAG), TestClient(app):
            pass  # pragma: no cover - the context manager raises on entry


class TestDenyByDefault:
    def test_every_listed_read_is_a_get_route_that_exists(self):
        """A stale entry would allow a path nothing serves today and something might serve tomorrow."""
        gets = {path for method, path in every_route() if method == "GET"}
        assert gets >= DEMO_READS, sorted(DEMO_READS - gets)

    def test_every_route_but_the_listed_reads_is_refused(self, demo):
        """Over every route the app has, so a route added later without a decision is covered."""
        routes = every_route()
        assert len(routes) > 50, "the route enumeration found too few routes to mean anything"
        refused = served = 0
        for method, template in sorted(routes):
            response = demo.request(method, concrete(template, demo.ids))
            if method == "GET" and (template in DEMO_READS or template in SCHEMA_PAGES):
                assert response.status_code != 403, (method, template, response.text)
                served += 1
            else:
                assert response.status_code == 403, (method, template, response.status_code)
                if method != "HEAD":  # a HEAD answer has no body
                    assert response.json() == {"detail": REFUSAL}
                refused += 1
        assert served == len(DEMO_READS) + len(SCHEMA_PAGES)
        assert refused > 25

    def test_a_plain_route_or_a_mount_added_later_is_refused(self, demo):
        """The route check is a FastAPI dependency, which a plain Starlette route or a mount never
        passes through; the middleware refuses those itself, the schema pages apart."""
        from starlette.responses import PlainTextResponse
        from starlette.routing import Host, Mount, Route

        def handler(request):  # pragma: no cover - refused before it runs
            raise AssertionError("an unlisted plain route ran in the demo")

        before = list(app.router.routes)
        app.router.routes.append(Route("/plain-probe", handler))
        app.router.routes.append(Mount("/mounted-probe", app=PlainTextResponse("mounted")))
        # Behind the real schema pages in routing order, but refused before routing all the same.
        app.router.routes.append(Mount("/docs", app=PlainTextResponse("mounted at a schema page")))
        app.router.routes.append(Host("probe.example", app=PlainTextResponse("host-routed")))
        try:
            assert demo.get("/plain-probe").status_code == 403
            assert demo.get("/mounted-probe/anything").status_code == 403
            assert demo.get("/docs/mutate").status_code == 403
            assert demo.get("/candidates", headers={"host": "probe.example"}).status_code == 403
            assert demo.get("/openapi.json").status_code == 200
        finally:
            app.router.routes[:] = before

    def test_a_websocket_added_later_is_refused(self, demo):
        from starlette.routing import Mount, WebSocketRoute
        from starlette.websockets import WebSocketDisconnect

        async def handler(websocket):  # pragma: no cover - refused before it runs
            raise AssertionError("a websocket ran in the demo")

        before = list(app.router.routes)
        app.router.routes.append(WebSocketRoute("/ws-probe", handler))
        app.router.routes.append(Mount("/ws-mounted", routes=[WebSocketRoute("/in", handler)]))
        try:
            for path in ("/ws-probe", "/ws-mounted/in"):
                with pytest.raises(WebSocketDisconnect), demo.websocket_connect(path) as socket:
                    socket.receive_text()  # pragma: no cover - closed before it opens
        finally:
            app.router.routes[:] = before

    def test_the_route_modules_hold_only_fastapi_routes(self):
        """Each router's routes reach the app as FastAPI routes, behind the route check."""
        for info in pkgutil.iter_modules(route_package.__path__):
            module = importlib.import_module(f"{route_package.__name__}.{info.name}")
            assert all(isinstance(route, APIRoute) for route in module.router.routes), info.name

    def test_the_listed_reads_serve_what_is_stored_without_reaching_a_model(self, demo):
        """Every model, embedder and researcher explodes when touched (see `Explodes`), so a listed
        read that called one would fail here rather than make a quiet request out of the demo."""
        missing = {"/candidates/{candidate_id}/pdf", "/candidates/{candidate_id}/documents/{digest}"}
        for template in sorted(DEMO_READS):
            response = demo.get(concrete(template, demo.ids), params={"name": "MIT", "id": "seed1"})
            expected = 404 if template in missing else 200
            assert response.status_code == expected, (template, response.status_code, response.text)

    def test_what_was_prepared_reads_in_full(self, demo):
        assert demo.get("/candidates/seed1/research").json()["version"] == 1
        assert demo.get("/candidates/seed1/interview").json()["exchanges"]
        chat = demo.get(f"/chats/{demo.ids['session_id']}").json()
        assert [one["text"] for one in chat["messages"]] == ["Who leads?", "Seed one."]
        assert [one["id"] for one in demo.get("/saved-positions").json()] == ["lead"]
        similar = demo.get("/candidates/seed1/similar").json()
        assert similar["pending"] == 0
        assert [one["candidate"]["id"] for one in similar["matches"]] == ["seed2"]

    def test_a_new_route_shaped_like_a_listed_one_is_refused(self, demo):
        """Checked on the route selected, not the path's shape: `/chats/{session_id}` is listed, and a
        later `/chats/{session_id}/export` or one with a path converter is not."""
        probe = APIRouter()

        @probe.get("/chats/{session_id}/export")
        def export(session_id: str) -> dict[str, str]:  # pragma: no cover - refused before it runs
            raise AssertionError("an unlisted route ran in the demo")

        @probe.get("/demo-probe/{rest:path}")
        def anything(rest: str) -> dict[str, str]:  # pragma: no cover - refused before it runs
            raise AssertionError("an unlisted route ran in the demo")

        before = list(app.router.routes)
        app.include_router(probe)
        try:
            assert demo.get(f"/chats/{demo.ids['session_id']}/export").status_code == 403
            assert demo.get("/demo-probe/candidates").status_code == 403
        finally:
            app.router.routes[:] = before

    def test_a_refused_write_changes_nothing(self, demo):
        assert demo.delete("/candidates/seed1").status_code == 403
        assert demo.post("/candidates/seed1/tags", json={"tags": ["new"]}).status_code == 403
        assert demo.delete("/candidates/seed1/tags/kept").status_code == 403
        assert demo.store.get("seed1") is not None
        assert demo.store.tags_for("seed1") == ["kept"]

    def test_an_upload_is_refused_before_its_body_is_read(self, demo):
        response = demo.post("/ingest", files={"files": ("cv.pdf", b"%PDF-1.4 not really", "application/pdf")})
        assert response.status_code == 403

    @pytest.mark.parametrize("path", ["/candidates/seed1/tags/kept", "/nothing-here", "/admin"])
    def test_a_path_no_listed_route_serves_is_not_served(self, demo, path):
        assert demo.get(path).status_code in {403, 404, 405}

    @pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "PUT", "PATCH", "TRACE"])
    def test_only_get_is_a_read(self, demo, method):
        assert demo.request(method, "/candidates").status_code == 403

    def test_the_list_is_of_reads(self):
        assert listed("GET", "/candidates") and not listed("POST", "/candidates")
        assert not listed("GET", "/candidates/{candidate_id}/research/{version}")


class TestWhatTheDemoServes:
    def test_the_store_reads(self, demo):
        assert sorted(one["id"] for one in demo.get("/candidates").json()["items"]) == ["seed1", "seed2"]
        assert demo.get("/candidates/seed1").json()["id"] == "seed1"
        assert demo.get("/candidates/seed1/tags").json()["tags"] == ["kept"]
        assert demo.get("/health").json()["status"] == "ok"

    def test_capabilities_say_demo_and_turn_off_everything_that_runs(self, demo):
        body = demo.get("/capabilities").json()
        assert body["demo"] is True
        for name in (
            "extraction",
            "reviews",
            "server_side_ingest",
            "chat",
            "research",
            "web_search",
            "embeddings",
            "interview",
            "scholar",
        ):
            assert body[name] == {"ready": False, "detail": REFUSAL}, name
        assert "ready" in body["featured"]


class TestDefaultModeIsUnchanged:
    def test_capabilities_say_not_demo(self, normal):
        assert normal.get("/capabilities").json()["demo"] is False

    def test_writes_are_served(self, normal):
        assert normal.post("/candidates/seed1/tags", json={"tags": ["new"]}).status_code == 200
        assert normal.delete("/candidates/seed1").status_code == 200
        assert normal.store.get("seed1") is None
