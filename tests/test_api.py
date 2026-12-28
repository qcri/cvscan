"""REST API tests. Extraction is stubbed, so nothing here needs credentials."""

from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from cvscan.api import (
    app,
    get_agent,
    get_chat_settings,
    get_embedder,
    get_extractor,
    get_researcher,
    get_settings,
    get_store,
)
from cvscan.api.access import Principal
from cvscan.api.routes import chat as chat_routes
from cvscan.chat import UNTITLED, Answer, ChatSettings, Progress, Step
from cvscan.extract import ExtractionError
from cvscan.models import DegreeLevel, DocumentKind, ExtractedCV, Role, Seniority
from cvscan.pdf import PdfDocument
from cvscan.research import Dossier, Finding, ResearchUnavailable, Verdict
from cvscan.scoring import Scorer
from cvscan.services import profiles as profiles_service
from cvscan.similar import EmbeddingUnavailable
from cvscan.store import Store, StoreError

from .conftest import TODAY, make_cv, make_education, make_role
from .test_chat import FakeAgent


@dataclass
class StubExtractor:
    """Returns a CV per filename stem; raises for stems in `failures`."""

    by_stem: dict[str, ExtractedCV] = field(default_factory=dict)
    failures: set[str] = field(default_factory=set)
    seen: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return "stub"

    def extract(self, doc: PdfDocument) -> ExtractedCV:
        self.seen.append(doc.path.stem)
        if doc.path.stem in self.failures:
            raise ExtractionError(f"{doc.path.name}: stub failure")
        return self.by_stem.get(doc.path.stem, make_cv(full_name=doc.path.stem))


def write_pdf(path: Path, name: str) -> Path:
    pdf = canvas.Canvas(str(path))
    for offset, line in enumerate(
        [
            f"{name} - curriculum vitae",
            "Massachusetts Institute of Technology, BSc Computer Science, 2018",
            "Experience: Software Engineer at Acme, 2019 to 2024, data pipelines and tooling.",
            "Skills: Python, SQL, Postgres, Docker, Kubernetes. Languages: English.",
            "Additional detail so the page clears the sparse-text-layer threshold.",
        ]
    ):
        pdf.drawString(40, 800 - offset * 18, line)
    pdf.save()
    return path


@pytest.fixture
def extractor() -> StubExtractor:
    return StubExtractor()


@pytest.fixture
def cv_root(tmp_path: Path) -> Path:
    root = tmp_path / "cvs"
    root.mkdir()
    return root


@pytest.fixture(autouse=True)
def _isolate_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Settings are cached for the process, and the lifespan reads the real environment.

    Without this, one test's environment leaks into every later boot, and the default
    `CVSCAN_DB` would leave a database in whatever directory the suite ran from.
    """
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(tmp_path: Path, extractor: StubExtractor, cv_root: Path) -> TestClient:
    store = Store(tmp_path / "api.db")
    settings = get_settings()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_extractor] = lambda: extractor
    app.dependency_overrides[get_settings] = lambda: replace(
        settings, db=store.path, cv_root=cv_root.resolve(), max_upload_bytes=1024 * 1024
    )
    with TestClient(app) as test_client:
        test_client.store = store  # type: ignore[attr-defined]
        yield test_client
    app.dependency_overrides.clear()


def seed(client: TestClient, **overrides) -> str:
    """Put one candidate in the store directly, bypassing extraction."""
    candidate_id = overrides.pop("candidate_id", "seed1")
    candidate = Scorer(today=TODAY).build(
        candidate_id=candidate_id,
        source_path=f"/cvs/{candidate_id}.pdf",
        cv=make_cv(**overrides),
        raw_text=overrides.get("raw_text", "resume body about kubernetes and arabic nlp"),
    )
    client.store.upsert(candidate)  # type: ignore[attr-defined]
    return candidate_id


class TestStartup:
    """A bad deployment should fail the boot, not look live and fail every request."""

    def test_an_unknown_effort_refuses_to_start(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "cvscan.db"))
        monkeypatch.setenv("CVSCAN_EFFORT", "medum")
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="not a valid Effort"), TestClient(app):
            pass  # pragma: no cover - the context manager raises on entry

    def test_a_database_under_a_missing_directory_refuses_to_start(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "nope" / "cvscan.db"))
        monkeypatch.delenv("CVSCAN_EFFORT", raising=False)
        get_settings.cache_clear()
        with pytest.raises(StoreError, match="does not exist"), TestClient(app):
            pass  # pragma: no cover - the context manager raises on entry


class TestHealth:
    def test_reports_status_and_size(self, client):
        seed(client)
        body = client.get("/health").json()
        assert body["status"] == "ok"
        assert body["candidates"] == 1


class TestSearch:
    def test_empty_store_returns_an_empty_page(self, client):
        body = client.get("/candidates").json()
        assert body == {
            "total": 0,
            "limit": 50,
            "offset": 0,
            "items": [],
            "tags": {},
            "rule": None,
            "hidden_for_you": 0,
        }

    def test_returns_scored_candidates(self, client):
        seed(client, full_name="Amina Rahman")
        body = client.get("/candidates").json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["cv"]["full_name"] == "Amina Rahman"
        assert item["education_score"]["total"] > 0
        assert item["best_world_rank"] == 2  # MIT, from the default education fixture

    def test_an_explicit_sort_survives_a_text_query(self, client):
        """ "Filter by text, order by score" is a real request; it used to be overridden."""
        seed(client, candidate_id="strong", full_name="Strong Scores", raw_text="kubernetes")
        seed(client, candidate_id="weak", full_name="Weak Scores", education=[], raw_text="kubernetes kubernetes")
        body = client.get("/candidates", params={"q": "kubernetes", "sort": "combined"}).json()
        assert [item["id"] for item in body["items"]] == ["strong", "weak"]

    def test_a_text_query_ranks_by_relevance_when_no_sort_is_asked_for(self, client):
        seed(client, candidate_id="strong", full_name="Strong Scores", raw_text="kubernetes")
        seed(client, candidate_id="weak", full_name="Weak Scores", education=[], raw_text="kubernetes kubernetes")
        body = client.get("/candidates", params={"q": "kubernetes"}).json()
        assert {item["id"] for item in body["items"]} == {"strong", "weak"}
        assert body["items"][0]["id"] == "weak"  # the denser match, not the better candidate

    def test_filters_on_details_the_readme_promises(self, client):
        """The claim is that every extracted field is filterable; these are the rest of them."""
        seed(
            client,
            candidate_id="northwind",
            email="amina@northwind.example",
            location="Doha, Qatar",
            headline="Arabic NLP",
            certifications=["PMP"],
            links=["https://github.com/amina"],
            publications_count=9,
        )
        seed(
            client,
            candidate_id="other",
            email="marcus@example.com",
            location="Austin",
            certifications=[],
            links=[],
            publications_count=None,
        )
        for params in (
            {"email": "@northwind.example"},
            {"location": "Qatar"},
            {"headline": "Arabic"},
            {"certification": "PMP"},
            {"link": "github"},
            {"publications_min": 5},
        ):
            body = client.get("/candidates", params=params).json()
            assert [item["id"] for item in body["items"]] == ["northwind"], params

    def test_the_cv_text_is_not_shipped_in_listings(self, client):
        seed(client)
        assert "raw_text" not in client.get("/candidates").json()["items"][0]

    def test_free_text_filters(self, client):
        seed(client, candidate_id="a1", raw_text="expert in kubernetes and arabic nlp")
        seed(client, candidate_id="a2", raw_text="frontend developer, react and css")
        assert client.get("/candidates", params={"q": "kubernetes"}).json()["total"] == 1
        assert client.get("/candidates", params={"q": "haskell"}).json()["total"] == 0

    def test_skill_filters_all_and_any(self, client):
        seed(client, candidate_id="both", skills=["Python", "Go"])
        seed(client, candidate_id="one", skills=["Python"])
        both = {"skill": ["python", "go"]}
        assert client.get("/candidates", params={**both, "skills_match": "all"}).json()["total"] == 1
        assert client.get("/candidates", params={**both, "skills_match": "any"}).json()["total"] == 2

    def test_numeric_and_enum_filters(self, client):
        seed(
            client,
            candidate_id="phd",
            education=[make_education(degree_level=DegreeLevel.doctorate, gpa_value=3.9, gpa_scale=4.0)],
            experience=[make_role(start="2010-01", end=None, is_current=True)],
        )
        seed(
            client,
            candidate_id="grad",
            education=[make_education(degree_level=DegreeLevel.bachelors, gpa_value=2.5, gpa_scale=4.0)],
            experience=[make_role(start="2024-01", end="2025-01")],
        )
        assert client.get("/candidates", params={"degree": "doctorate"}).json()["total"] == 1
        assert client.get("/candidates", params={"gpa_min": 0.9}).json()["total"] == 1
        assert client.get("/candidates", params={"years_min": 8}).json()["total"] == 1
        assert client.get("/candidates", params={"current_role_only": True}).json()["total"] == 1

    def test_rank_filter_can_exclude_unranked(self, client):
        seed(client, candidate_id="ranked", education=[make_education(institution="MIT")])
        seed(
            client,
            candidate_id="unranked",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
        )
        assert client.get("/candidates", params={"include_unranked": False}).json()["total"] == 1
        assert client.get("/candidates", params={"max_world_rank": 10}).json()["total"] == 2

    def test_paging_reports_the_full_total(self, client):
        for index in range(5):
            seed(client, candidate_id=f"a{index}")
        body = client.get("/candidates", params={"limit": 2, "offset": 2}).json()
        assert body["total"] == 5
        assert len(body["items"]) == 2
        assert body["offset"] == 2

    def test_sorting(self, client):
        seed(client, candidate_id="low", education=[make_education(institution="Nowhere Institute")])
        seed(client, candidate_id="high", education=[make_education(institution="MIT")])
        ids = [c["id"] for c in client.get("/candidates", params={"sort": "education"}).json()["items"]]
        assert ids == ["high", "low"]

    @pytest.mark.parametrize(
        ("params", "status"),
        [
            ({"limit": -1}, 422),
            ({"limit": 10_000}, 422),
            ({"offset": -1}, 422),
            ({"gpa_min": 2}, 422),
            ({"degree": "phd"}, 422),
            ({"sort": "sideways"}, 422),
            ({"skills_match": "some"}, 422),
            ({"max_world_rank": 0}, 422),
        ],
    )
    def test_invalid_parameters_are_rejected(self, client, params, status):
        assert client.get("/candidates", params=params).status_code == status

    def test_a_blank_filter_is_not_a_filter(self, client):
        seed(client)
        assert client.get("/candidates", params={"employer": "   ", "skill": "  "}).json()["total"] == 1


class TestOneCandidate:
    def test_fetch_by_id(self, client):
        seed(client, candidate_id="abc", full_name="Amina Rahman")
        body = client.get("/candidates/abc").json()
        assert body["cv"]["full_name"] == "Amina Rahman"
        assert body["raw_text"] == ""  # omitted unless asked for

    def test_text_on_request(self, client):
        seed(client, candidate_id="abc", raw_text="the whole cv")
        assert client.get("/candidates/abc", params={"include_text": True}).json()["raw_text"]

    def test_unknown_id_is_404(self, client):
        assert client.get("/candidates/nope").status_code == 404

    def test_delete(self, client):
        seed(client, candidate_id="abc")
        assert client.delete("/candidates/abc").json() == {"deleted": "abc"}
        assert client.get("/candidates/abc").status_code == 404
        assert client.delete("/candidates/abc").status_code == 404


class TestMeta:
    def test_facets(self, client):
        seed(client, candidate_id="a1", skills=["Python"], languages=["Arabic"])
        body = client.get("/facets").json()
        assert body["total"] == 1
        assert ["Massachusetts Institute of Technology", 1] in body["institutions"]
        assert ["Python", 1] in body["skills"]

    def test_facets_report_no_rank_range_when_nothing_is_ranked(self, client):
        seed(client, education=[make_education(institution="Nowhere Institute", institution_country=None)])
        assert client.get("/facets").json()["world_ranks"] is None

    def test_duplicates(self, client):
        seed(client, candidate_id="v1", full_name="Amina Rahman", email="a@example.com")
        seed(client, candidate_id="v2", full_name="Amina R.", email="A@Example.com")
        body = client.get("/duplicates").json()
        assert len(body) == 1
        assert sorted(body[0]["names"]) == ["Amina R.", "Amina Rahman"]

    def test_institution_resolution(self, client):
        hit = client.get("/institutions/resolve", params={"name": "IIT Delhi"}).json()
        assert hit["matched_name"] == "Indian Institute of Technology Delhi"
        # The rank comes from whichever edition is bundled, so this asserts the resolution.
        assert isinstance(hit["world_rank"], int)
        miss = client.get("/institutions/resolve", params={"name": "Nowhere Polytechnic"}).json()
        assert miss["matched_name"] is None

    def test_openapi_documents_every_route(self, client):
        paths = client.get("/openapi.json").json()["paths"]
        assert {"/health", "/candidates", "/candidates/{candidate_id}", "/facets", "/ingest", "/rescore"} <= set(paths)


class TestUploadIngest:
    def test_a_batch_that_creates_nothing_is_200_not_201(self, client, tmp_path):
        """201 Created has to mean something was created."""
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        payload = {"files": ("a.pdf", pdf.read_bytes(), "application/pdf")}
        assert client.post("/ingest", files=payload).status_code == 201
        again = client.post("/ingest", files=payload)
        assert again.status_code == 200
        assert again.json()["unchanged"] == 1

    def test_two_uploads_sharing_a_filename_are_both_ingested(self, client, tmp_path):
        """Both land in one scratch directory: writing them under one name loses the first."""
        first = write_pdf(tmp_path / "one.pdf", "Alice Adams")
        second = write_pdf(tmp_path / "two.pdf", "Bruno Bell")
        body = client.post(
            "/ingest",
            files=[
                ("files", ("resume.pdf", first.read_bytes(), "application/pdf")),
                ("files", ("resume.pdf", second.read_bytes(), "application/pdf")),
            ],
        ).json()
        assert body["ingested"] == 2
        assert body["failed"] == 0
        # Two candidates, not one: identity is content, and these two files differ.
        assert len({f["candidate_id"] for f in body["files"]}) == 2

    def test_an_uploads_recorded_source_is_marked_as_one(self, client, tmp_path):
        """The temp directory it was processed in is gone, so the path must not be stored."""
        pdf = write_pdf(tmp_path / "cv.pdf", "Cora Chen")
        body = client.post("/ingest", files={"files": ("cora.pdf", pdf.read_bytes(), "application/pdf")}).json()
        candidate = client.get(f"/candidates/{body['files'][0]['candidate_id']}").json()
        assert candidate["source_path"] == "upload:cora.pdf"

    def test_a_document_uploaded_with_a_cv_is_attached_and_kept(self, client, tmp_path, extractor):
        """The batch is the folder. And the file has to outlive the request: an upload is read from
        a scratch directory that is deleted as the response is written, so what is kept is the
        store's own copy rather than a record pointing into a directory that is already gone."""
        from cvscan.models import DocumentKind

        extractor.by_stem["cover_letter"] = make_cv(document_kind=DocumentKind.cover_letter)
        cv = write_pdf(tmp_path / "cv.pdf", "Cora Chen")
        letter = write_pdf(tmp_path / "cover_letter.pdf", "Dear hiring manager")
        body = client.post(
            "/ingest",
            files=[
                ("files", ("cora.pdf", cv.read_bytes(), "application/pdf")),
                ("files", ("cover_letter.pdf", letter.read_bytes(), "application/pdf")),
            ],
        ).json()
        candidate_id = next(one["candidate_id"] for one in body["files"] if one.get("candidate_id"))
        listed = client.get(f"/candidates/{candidate_id}/documents").json()
        assert [one["filename"] for one in listed] == ["cover_letter.pdf"]
        assert listed[0]["present"] is True, "the scratch directory is gone; the kept copy is not"
        served = client.get(f"/candidates/{candidate_id}/documents/{listed[0]['digest']}")
        assert served.status_code == 200
        assert served.content == letter.read_bytes()

    def test_two_cvs_uploaded_together_leave_the_documents_alone(self, client, tmp_path, extractor):
        """Two CVs in one batch is as ambiguous as two in one directory, and filing one applicant's
        references under the other is the worse mistake either way."""
        from cvscan.models import DocumentKind

        extractor.by_stem["cover_letter"] = make_cv(document_kind=DocumentKind.cover_letter)
        first = write_pdf(tmp_path / "one.pdf", "Cora Chen")
        second = write_pdf(tmp_path / "two.pdf", "Dana Diaz")
        letter = write_pdf(tmp_path / "cover_letter.pdf", "Dear hiring manager")
        body = client.post(
            "/ingest",
            files=[
                ("files", ("one.pdf", first.read_bytes(), "application/pdf")),
                ("files", ("two.pdf", second.read_bytes(), "application/pdf")),
                ("files", ("cover_letter.pdf", letter.read_bytes(), "application/pdf")),
            ],
        ).json()
        for one in body["files"]:
            if one.get("candidate_id"):
                assert client.get(f"/candidates/{one['candidate_id']}/documents").json() == []

    def test_an_oversized_upload_is_refused(self, client):
        """One request must not be able to fill the server's temp space."""
        response = client.post("/ingest", files={"files": ("big.pdf", b"x" * (2 * 1024 * 1024), "application/pdf")})
        assert response.status_code == 413
        assert "upload limit" in response.json()["detail"]

    def test_uploads_are_ingested_and_scored(self, client, tmp_path, extractor):
        pdf = write_pdf(tmp_path / "amina.pdf", "Amina Rahman")
        with pdf.open("rb") as handle:
            response = client.post("/ingest", files={"files": ("amina.pdf", handle, "application/pdf")})
        assert response.status_code == 201
        body = response.json()
        assert body["ingested"] == 1
        assert body["files"][0]["status"] == "ingested"
        assert body["files"][0]["education_score"] > 0
        assert extractor.seen == ["amina"]
        assert client.get("/candidates").json()["total"] == 1

    def test_several_files_at_once(self, client, tmp_path):
        uploads = []
        for name in ("a", "b"):
            path = write_pdf(tmp_path / f"{name}.pdf", name)
            uploads.append(("files", (path.name, path.read_bytes(), "application/pdf")))
        body = client.post("/ingest", files=uploads).json()
        assert body["ingested"] == 2
        assert body["total_in_store"] == 2

    def test_reuploading_the_same_bytes_is_unchanged(self, client, tmp_path, extractor):
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        payload = {"files": ("a.pdf", pdf.read_bytes(), "application/pdf")}
        client.post("/ingest", files=payload)
        body = client.post("/ingest", files=payload).json()
        assert body["unchanged"] == 1
        assert extractor.seen == ["a"]  # not extracted twice

    def test_a_failing_extraction_is_reported_per_file(self, client, tmp_path, extractor):
        extractor.failures.add("bad")
        uploads = []
        for name in ("good", "bad"):
            path = write_pdf(tmp_path / f"{name}.pdf", name)
            uploads.append(("files", (path.name, path.read_bytes(), "application/pdf")))
        body = client.post("/ingest", files=uploads).json()
        assert body["ingested"] == 1
        assert body["failed"] == 1
        assert any("stub failure" in (f["error"] or "") for f in body["files"])

    def test_two_identical_uploads_in_one_request_are_marked_duplicate(self, client, tmp_path):
        """ "Already in the store" would be a lie about a file the caller just sent twice."""
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        data = pdf.read_bytes()
        body = client.post(
            "/ingest",
            files=[
                ("files", ("first.pdf", data, "application/pdf")),
                ("files", ("second.pdf", data, "application/pdf")),
            ],
        ).json()
        statuses = {f["filename"]: (f["status"], f["duplicate_of"]) for f in body["files"]}
        assert statuses["first.pdf"] == ("ingested", None)
        assert statuses["second.pdf"] == ("duplicate", "first.pdf")
        assert body["ingested"] == 1

    def test_uploads_are_refused_when_the_deployment_is_sidecar_only(self, client, tmp_path):
        """Sidecar-only means never calling the model, and an upload has no sidecar."""
        from dataclasses import replace as replace_settings

        from cvscan.extract import Backend

        current = get_settings.__wrapped__() if hasattr(get_settings, "__wrapped__") else get_settings()
        app.dependency_overrides[get_settings] = lambda: replace_settings(
            current, db=client.store.path, backend=Backend.sidecar
        )
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        response = client.post("/ingest", files={"files": ("a.pdf", pdf.read_bytes(), "application/pdf")})
        assert response.status_code == 409
        assert "sidecars only" in response.json()["detail"]

    def test_a_non_pdf_upload_is_refused(self, client):
        response = client.post("/ingest", files={"files": ("notes.txt", b"hello", "text/plain")})
        assert response.status_code == 415

    def test_a_corrupt_pdf_is_reported_not_crashed(self, client):
        response = client.post("/ingest", files={"files": ("broken.pdf", b"not a pdf at all", "application/pdf")})
        assert response.status_code == 200  # nothing was created
        assert response.json()["failed"] == 1

    def test_an_upload_error_does_not_leak_the_servers_scratch_path(self, client):
        """The caller uploaded `broken.pdf`; where the server put it is not their business."""
        body = client.post("/ingest", files={"files": ("broken.pdf", b"not a pdf", "application/pdf")}).json()
        error = body["files"][0]["error"]
        assert error.startswith("broken.pdf:")
        assert "cvscan-upload-" not in error
        assert tempfile.gettempdir() not in error

    def test_a_traversing_filename_is_reduced_to_its_basename(self, client, tmp_path):
        pdf = write_pdf(tmp_path / "ok.pdf", "OK")
        body = client.post("/ingest", files={"files": ("../../evil.pdf", pdf.read_bytes(), "application/pdf")}).json()
        assert body["files"][0]["filename"] == "evil.pdf"
        assert not Path("/evil.pdf").exists()

    def test_uploads_do_not_leave_files_behind(self, client, tmp_path, monkeypatch):
        # A temp directory of this test's own: the shared one also holds other workers' uploads.
        scratch = tmp_path / "tmp"
        scratch.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(scratch))
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        client.post("/ingest", files={"files": ("a.pdf", pdf.read_bytes(), "application/pdf")})
        assert not list(scratch.glob("cvscan-upload-*"))

    def test_an_upload_does_not_hold_up_every_other_request(self):
        """Extraction takes minutes. Run on the event loop it would stall every request, /health
        included; a plain function runs in the worker pool instead."""
        import inspect

        from cvscan.api.routes.ingest import ingest_uploads

        assert not inspect.iscoroutinefunction(ingest_uploads)


class TestFeatured:
    def test_the_label_and_its_reasons_are_in_the_candidate_json(self, client, cv_root):
        write_pdf(cv_root / "a.pdf", "A")
        client.post("/ingest/path", params={"path": "."})
        body = client.get("/candidates").json()
        candidate = body["items"][0]
        assert candidate["featured"] is True
        assert candidate["featured_for"] == ["Massachusetts Institute of Technology (#2)"]

    def test_featured_only_filters_the_listing(self, client, cv_root, extractor):
        write_pdf(cv_root / "top.pdf", "Top")
        write_pdf(cv_root / "plain.pdf", "Plain")
        extractor.by_stem["plain"] = make_cv(
            full_name="Ordinary Person",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme")],
        )
        client.post("/ingest/path", params={"path": "."})
        assert client.get("/candidates").json()["total"] == 2
        featured = client.get("/candidates", params={"featured_only": True}).json()
        assert [c["cv"]["full_name"] for c in featured["items"]] == ["top"]

    def test_a_position_reads_featured_candidates_first(self, client, cv_root, extractor):
        """Same band, weaker scores, but featured: it must come first."""
        write_pdf(cv_root / "featured.pdf", "Featured")
        write_pdf(cv_root / "stronger.pdf", "Stronger")
        years = {"start": "2019-01", "end": "2024-01"}
        extractor.by_stem["featured"] = make_cv(
            full_name="Featured Person",
            education=[make_education(institution="Nowhere Institute", institution_country=None, gpa_value=2.0)],
            experience=[make_role(employer="Google", seniority=Seniority.junior, **years)],
        )
        extractor.by_stem["stronger"] = make_cv(
            full_name="Stronger Person",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme", seniority=Seniority.lead, **years)],
        )
        client.post("/ingest/path", params={"path": "."})
        listed = client.get("/candidates", params={"role": Role.software_engineer.value}).json()
        assert [c["cv"]["full_name"] for c in listed["items"]] == ["Featured Person", "Stronger Person"]


class TestTokenGate:
    """Once a token is set, everything but liveness and the schema needs it."""

    @pytest.fixture
    def guarded(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CVSCAN_API_TOKEN", "s3cret-token")
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()

    def test_without_a_token_the_data_is_refused(self, client, guarded):
        response = client.get("/candidates")
        assert response.status_code == 401
        assert "Bearer" in response.headers["www-authenticate"]

    def test_a_bearer_token_is_accepted(self, client, guarded):
        response = client.get("/candidates", headers={"Authorization": "Bearer s3cret-token"})
        assert response.status_code == 200

    def test_the_header_form_is_accepted_too(self, client, guarded):
        """For a curl in a hurry, and for clients that reserve Authorization for a proxy."""
        assert client.get("/candidates", headers={"X-API-Token": "s3cret-token"}).status_code == 200

    def test_a_wrong_token_is_refused(self, client, guarded):
        assert client.get("/candidates", headers={"Authorization": "Bearer wrong"}).status_code == 401

    def test_a_prefix_of_the_token_is_refused(self, client, guarded):
        """The comparison is constant-time, and it is also not a prefix match."""
        assert client.get("/candidates", headers={"Authorization": "Bearer s3cret"}).status_code == 401

    def test_writes_are_refused_as_well_as_reads(self, client, guarded):
        assert client.delete("/candidates/whatever").status_code == 401
        assert client.post("/rescore").status_code == 401
        assert client.post("/candidates/whatever/tags", json={"tags": ["x"]}).status_code == 401

    def test_health_stays_open_so_the_container_check_keeps_working(self, client, guarded):
        assert client.get("/health").status_code == 200

    def test_the_schema_stays_open_so_the_docs_still_load(self, client, guarded):
        """The schema describes the shape of the data, never any of it."""
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/docs").status_code == 200

    def test_nothing_is_required_when_no_token_is_configured(self, client):
        assert client.get("/candidates").status_code == 200


class TestTags:
    """Tagging over HTTP: the reviewer's own labels, beside the records rather than inside them."""

    def _stored(self, client, cv_root, name: str = "a") -> str:
        write_pdf(cv_root / f"{name}.pdf", name)
        client.post("/ingest/path", params={"path": f"{name}.pdf"})
        return client.get("/candidates").json()["items"][0]["id"]

    def test_a_candidate_can_be_tagged_and_read_back(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        body = client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist", "phone screen"]}).json()
        assert body == {"candidate_id": candidate_id, "tags": ["phone screen", "shortlist"]}
        assert client.get(f"/candidates/{candidate_id}/tags").json()["tags"] == ["phone screen", "shortlist"]

    def test_one_tag_can_be_removed(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist", "rejected"]})
        body = client.delete(f"/candidates/{candidate_id}/tags/Shortlist").json()
        assert body["tags"] == ["rejected"]

    def test_tagging_an_unknown_candidate_is_404(self, client, cv_root):
        assert client.post("/candidates/nope/tags", json={"tags": ["x"]}).status_code == 404
        assert client.get("/candidates/nope/tags").status_code == 404
        assert client.delete("/candidates/nope/tags/x").status_code == 404

    def test_the_listing_carries_the_tags_for_its_page(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist"]})
        body = client.get("/candidates").json()
        assert body["tags"] == {candidate_id: ["shortlist"]}

    def test_filtering_by_tag(self, client, cv_root):
        first = self._stored(client, cv_root, "a")
        write_pdf(cv_root / "b.pdf", "b")
        client.post("/ingest/path", params={"path": "b.pdf"})
        client.post(f"/candidates/{first}/tags", json={"tags": ["shortlist"]})

        tagged = client.get("/candidates", params={"tag": "shortlist"}).json()
        assert [c["id"] for c in tagged["items"]] == [first]
        untagged = client.get("/candidates", params={"untagged_only": True}).json()
        assert first not in [c["id"] for c in untagged["items"]]
        assert untagged["total"] == 1

    def test_any_of_several_tags(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist"]})
        params = [("tag", "shortlist"), ("tag", "rejected")]
        assert client.get("/candidates", params=params).json()["total"] == 1
        assert client.get("/candidates", params=[*params, ("tags_match", "all")]).json()["total"] == 0

    def test_the_tag_list_counts_candidates(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist"]})
        assert client.get("/tags").json() == [{"tag": "shortlist", "candidates": 1}]

    def test_deleting_a_candidate_takes_its_tags_out_of_the_list(self, client, cv_root):
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist"]})
        client.delete(f"/candidates/{candidate_id}")
        assert client.get("/tags").json() == []

    def test_tags_outlive_re_ingesting_the_cv(self, client, cv_root):
        """Re-extraction rewrites the record; the reviewer's decision about it is not part of that."""
        candidate_id = self._stored(client, cv_root)
        client.post(f"/candidates/{candidate_id}/tags", json={"tags": ["shortlist"]})
        client.post("/ingest/path", params={"path": "a.pdf", "force": True})
        assert client.get(f"/candidates/{candidate_id}/tags").json()["tags"] == ["shortlist"]


class TestPathIngest:
    def test_ingests_a_directory_inside_the_root(self, client, cv_root):
        write_pdf(cv_root / "a.pdf", "A")
        write_pdf(cv_root / "b.pdf", "B")
        response = client.post("/ingest/path", params={"path": "."})
        assert response.status_code == 201
        assert response.json()["ingested"] == 2

    def test_the_path_is_required(self, client, cv_root):
        """No default: an accidental call must not ingest, and pay for, the whole tree."""
        assert client.post("/ingest/path").status_code == 422
        assert client.post("/ingest/path", params={"path": ""}).status_code == 422

    def test_ingests_a_single_file(self, client, cv_root):
        write_pdf(cv_root / "a.pdf", "A")
        body = client.post("/ingest/path", params={"path": "a.pdf"}).json()
        assert body["ingested"] == 1

    @pytest.mark.parametrize("path", ["../secrets", "../../etc", "/etc", "a/../../..", "../"])
    def test_paths_outside_the_root_are_refused(self, client, cv_root, path):
        """Without the containment check this endpoint would read the server's filesystem."""
        response = client.post("/ingest/path", params={"path": path})
        assert response.status_code in {400, 404}
        assert "outside" in response.json()["detail"] or "not found" in response.json()["detail"]

    def test_a_missing_path_is_404(self, client, cv_root):
        assert client.post("/ingest/path", params={"path": "nope"}).status_code == 404

    def test_two_subfolders_holding_the_same_filename_stay_distinguishable(self, client, cv_root):
        """`east/resume.pdf` and `west/resume.pdf` are two candidates, not one ambiguous row."""
        for branch, person in (("east", "Amina Rahman"), ("west", "Bruno Bell")):
            (cv_root / branch).mkdir()
            write_pdf(cv_root / branch / "resume.pdf", person)
        body = client.post("/ingest/path", params={"path": "."}).json()
        assert body["ingested"] == 2
        assert sorted(f["filename"] for f in body["files"]) == ["east/resume.pdf", "west/resume.pdf"]

    def test_a_duplicate_is_counted_apart_from_an_already_known_file(self, client, tmp_path):
        """ "unchanged: 1" for a CV the store had never seen is a wrong answer to a summary read."""
        pdf = write_pdf(tmp_path / "a.pdf", "Amina Rahman")
        body = client.post(
            "/ingest",
            files=[
                ("files", ("resume.pdf", pdf.read_bytes(), "application/pdf")),
                ("files", ("copy.pdf", pdf.read_bytes(), "application/pdf")),
            ],
        ).json()
        assert (body["ingested"], body["duplicate"], body["unchanged"]) == (1, 1, 0)
        # Sending it again is the case `unchanged` is for.
        again = client.post("/ingest", files={"files": ("resume.pdf", pdf.read_bytes(), "application/pdf")}).json()
        assert (again["ingested"], again["duplicate"], again["unchanged"]) == (0, 0, 1)

    def test_a_duplicate_names_the_file_it_duplicates_by_its_path(self, client, cv_root):
        """Identical bytes under two names: the report has to say which path won."""
        for branch in ("east", "west"):
            (cv_root / branch).mkdir()
        pdf = write_pdf(cv_root / "east" / "resume.pdf", "Amina Rahman")
        (cv_root / "west" / "resume.pdf").write_bytes(pdf.read_bytes())
        body = client.post("/ingest/path", params={"path": "."}).json()
        duplicate = next(f for f in body["files"] if f["status"] == "duplicate")
        primary = next(f for f in body["files"] if f["status"] == "ingested")
        assert {duplicate["filename"], primary["filename"]} == {"east/resume.pdf", "west/resume.pdf"}
        assert duplicate["duplicate_of"] == primary["filename"]

    def test_a_scanned_file_is_named_from_the_cv_root_not_the_requested_path(self, client, cv_root):
        """The name a caller gets back is one they can make the next request with."""
        (cv_root / "batch-3").mkdir()
        write_pdf(cv_root / "batch-3" / "a.pdf", "A")
        body = client.post("/ingest/path", params={"path": "batch-3"}).json()
        assert [f["filename"] for f in body["files"]] == ["batch-3/a.pdf"]

    def test_two_uploads_under_one_name_are_numbered(self, client, tmp_path):
        """Uploads have no path worth showing, so the repeats are numbered in upload order."""
        one = write_pdf(tmp_path / "one.pdf", "Amina Rahman")
        two = write_pdf(tmp_path / "two.pdf", "Bruno Bell")
        body = client.post(
            "/ingest",
            files=[
                ("files", ("resume.pdf", one.read_bytes(), "application/pdf")),
                ("files", ("resume.pdf", two.read_bytes(), "application/pdf")),
            ],
        ).json()
        assert [f["filename"] for f in body["files"]] == ["resume.pdf (1)", "resume.pdf (2)"]

    def test_an_unreadable_folder_is_reported_rather_than_passed_over(self, client, cv_root):
        """A caller told only about the files that worked would believe the corpus is complete."""
        write_pdf(cv_root / "readable.pdf", "Readable")
        blocked = cv_root / "blocked"
        blocked.mkdir()
        write_pdf(blocked / "hidden.pdf", "Hidden")
        (cv_root / "notes.txt").write_text("x")
        blocked.chmod(0o000)
        try:
            body = client.post("/ingest/path", params={"path": "."}).json()
        finally:
            blocked.chmod(0o755)
        assert body["ingested"] == 1
        assert body["unreadable"] == 1
        assert body["ignored"] == 1
        assert [f["filename"] for f in body["files"]] == ["readable.pdf"]

    def test_nothing_unreadable_is_reported_for_an_ordinary_tree(self, client, cv_root):
        write_pdf(cv_root / "a.pdf", "A")
        body = client.post("/ingest/path", params={"path": "."}).json()
        assert (body["unreadable"], body["ignored"]) == (0, 0)

    def test_an_upload_reports_no_discovery_counts(self, client, tmp_path):
        """Uploads are named files, not a walk: there is nothing to have ignored."""
        pdf = write_pdf(tmp_path / "a.pdf", "A")
        body = client.post("/ingest", files={"files": ("a.pdf", pdf.read_bytes(), "application/pdf")}).json()
        assert (body["unreadable"], body["ignored"]) == (0, 0)

    def test_a_directory_with_no_pdfs_is_404(self, client, cv_root):
        (cv_root / "empty").mkdir()
        response = client.post("/ingest/path", params={"path": "empty"})
        assert response.status_code == 404
        # Nothing was passed over, so nothing to explain beyond "there are no PDFs".
        assert response.json()["detail"] == "no PDFs under empty"

    def test_finding_nothing_says_what_was_passed_over(self, client, cv_root):
        """ "No PDFs", "your CVs are .docx" and "I may not read that folder" need different fixes."""
        (cv_root / "resume.docx").write_text("x")
        (cv_root / "notes.txt").write_text("x")
        blocked = cv_root / "blocked"
        blocked.mkdir()
        write_pdf(blocked / "hidden.pdf", "Hidden")
        blocked.chmod(0o000)
        try:
            detail = client.post("/ingest/path", params={"path": "."}).json()["detail"]
        finally:
            blocked.chmod(0o755)
        assert "2 file(s) there are not PDFs" in detail
        assert "1 folder(s) could not be read" in detail

    def test_a_cover_letter_is_reported_as_skipped_with_its_reason(self, client, cv_root, extractor):
        write_pdf(cv_root / "cv.pdf", "CV")
        write_pdf(cv_root / "letter.pdf", "Letter")
        extractor.by_stem["letter"] = make_cv(
            full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter
        )
        body = client.post("/ingest/path", params={"path": "."}).json()
        assert (body["ingested"], body["skipped"], body["failed"]) == (1, 1, 0)
        skipped = next(f for f in body["files"] if f["filename"] == "letter.pdf")
        assert skipped["status"] == "skipped"
        assert skipped["reason"] == "a cover letter"
        # A skip is not a failure: the caller must not see an error to retry.
        assert skipped["error"] is None and skipped["candidate_id"] is None


class TestRescore:
    def test_rescores_stored_candidates(self, client):
        seed(client, candidate_id="a1")
        seed(client, candidate_id="a2")
        assert client.post("/rescore").json() == {"rescored": 2}


# ------------------------------------------------------------------ research, similar, chat


@dataclass
class StubResearcher:
    """Researches without a network: answers from a script, or raises."""

    dossier: Dossier | None = None
    error: Exception | None = None
    seen: list[str] = field(default_factory=list)

    def about(self, candidate) -> Dossier:
        self.seen.append(candidate.id)
        if self.error is not None:
            raise self.error
        return (self.dossier or a_dossier()).model_copy(
            update={"candidate_id": candidate.id, "researched_as": candidate.display_name}
        )


def a_dossier(**overrides) -> Dossier:
    fields = {
        "candidate_id": "seed1",
        "identity": Verdict.corroborated,
        "confidence": 0.9,
        "summary": "Works on retrieval systems.",
        "findings": [
            Finding(
                kind="paper",
                url="https://example.org/a",
                title="A talk",
                says="Spoke about retrieval at a workshop.",
                verdict=Verdict.corroborated,
            )
        ],
        "rejected": 2,
    } | overrides
    return Dossier(**fields)


@dataclass
class FakeEmbedder:
    """Vectors without a network: one axis per word, so texts that share words score close."""

    model: str = "fake-embed"
    endpoint: str = "http://fake.invalid/v1/embeddings"
    error: Exception | None = None
    #: Texts per call, so a test can see what was recomputed and what was served from the store.
    calls: list[int] = field(default_factory=list)

    AXES = ("python", "kubernetes", "arabic", "nlp", "engineer", "scientist")

    def __call__(self, texts):
        if self.error is not None:
            raise self.error
        self.calls.append(len(texts))
        # A constant axis so no vector is all zeros, which has no direction to compare.
        return [[1.0, *(float(text.casefold().count(axis)) for axis in self.AXES)] for text in texts]


@pytest.fixture
def researcher(client: TestClient) -> StubResearcher:
    stub = StubResearcher()
    app.dependency_overrides[get_researcher] = lambda: stub
    return stub


@pytest.fixture
def embedder(client: TestClient) -> FakeEmbedder:
    fake = FakeEmbedder()
    app.dependency_overrides[get_embedder] = lambda: fake
    return fake


@pytest.fixture
def agent(client: TestClient) -> FakeAgent:
    fake = FakeAgent()
    app.dependency_overrides[get_agent] = lambda: fake
    app.dependency_overrides[get_chat_settings] = lambda: ChatSettings(
        base_url="http://chat.invalid/v1", api_key="k", model="test-model"
    )
    return fake


@pytest.fixture
def researchable(monkeypatch: pytest.MonkeyPatch) -> None:
    """An environment where research is configured: a search key, and a backend that calls a model."""
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.delenv("CVSCAN_BACKEND", raising=False)


def test_research_is_not_run_by_reading_it(client: TestClient, researcher: StubResearcher) -> None:
    seed(client)
    reply = client.get("/candidates/seed1/research")
    assert reply.status_code == 404
    assert "POST to this path" in reply.json()["detail"]
    assert researcher.seen == []


def test_research_keeps_every_version_and_serves_the_newest(
    client: TestClient, researcher: StubResearcher, researchable: None
) -> None:
    seed(client)
    first = client.post("/candidates/seed1/research")
    assert first.status_code == 201
    assert first.json()["version"] == 1

    researcher.dossier = a_dossier(confidence=0.4, identity=Verdict.unconfirmed)
    second = client.post("/candidates/seed1/research")
    assert second.json()["version"] == 2

    newest = client.get("/candidates/seed1/research").json()
    assert (newest["version"], newest["confidence"]) == (2, 0.4)
    # The earlier judgement is still readable: a dossier is what the web said on one day.
    assert client.get("/candidates/seed1/research", params={"version": 1}).json()["confidence"] == 0.9

    listed = client.get("/candidates/seed1/research/versions").json()
    assert [one["version"] for one in listed] == [2, 1]
    assert [one["identity"] for one in listed] == ["unconfirmed", "corroborated"]
    assert listed[0]["rejected"] == 2 and listed[0]["readable"] is True


def test_research_version_that_is_not_there(client: TestClient, researcher: StubResearcher) -> None:
    seed(client)
    assert client.get("/candidates/seed1/research", params={"version": 7}).status_code == 404
    assert client.delete("/candidates/seed1/research/7").status_code == 404


def test_research_deletes_only_the_version_named(
    client: TestClient, researcher: StubResearcher, researchable: None
) -> None:
    seed(client)
    client.post("/candidates/seed1/research")
    client.post("/candidates/seed1/research")
    assert client.delete("/candidates/seed1/research/1").json() == {"candidate_id": "seed1", "deleted": 1}
    assert [one["version"] for one in client.get("/candidates/seed1/research/versions").json()] == [2]


def test_research_says_what_is_missing_rather_than_failing(client: TestClient, monkeypatch) -> None:
    seed(client)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    reply = client.post("/candidates/seed1/research")
    assert reply.status_code == 409
    assert "TAVILY_API_KEY" in reply.json()["detail"]


def test_research_reports_an_upstream_failure(
    client: TestClient, researcher: StubResearcher, researchable: None
) -> None:
    seed(client)
    researcher.error = ResearchUnavailable("the search service is rate limiting")
    reply = client.post("/candidates/seed1/research")
    assert reply.status_code == 502
    assert "rate limiting" in reply.json()["detail"]


def test_research_needs_a_candidate(client: TestClient, researcher: StubResearcher, researchable: None) -> None:
    assert client.post("/candidates/nobody/research").status_code == 404
    assert client.get("/candidates/nobody/research").status_code == 404
    assert client.get("/candidates/nobody/research/versions").status_code == 404


def test_similar_answers_with_reasons_and_no_cv_text(client: TestClient, embedder: FakeEmbedder) -> None:
    seed(client, full_name="Amina Rahman", skills=["Python", "NLP", "Arabic"])
    seed(client, candidate_id="seed2", full_name="Bilal Haddad", skills=["Python", "NLP", "Arabic"])
    seed(client, candidate_id="seed3", full_name="Cara Nunes", skills=["Kubernetes"])

    client.post("/embeddings")
    body = client.get("/candidates/seed1/similar", params={"limit": 2}).json()
    assert body["candidate_id"] == "seed1"
    names = [one["candidate"]["cv"]["full_name"] for one in body["matches"]]
    assert names[0] == "Bilal Haddad"
    assert "seed1" not in [one["candidate"]["id"] for one in body["matches"]]
    top = body["matches"][0]
    assert top["shared_skills"] and top["why"]
    assert "raw_text" not in top["candidate"], "a neighbour list ships no more CV text than a search does"


def test_embedding_computes_what_is_missing_and_no_more(client: TestClient, embedder: FakeEmbedder) -> None:
    seed(client)
    seed(client, candidate_id="seed2")
    client.post("/embeddings")
    assert sum(embedder.calls) == 2
    client.post("/embeddings")
    assert sum(embedder.calls) == 2, "warming a corpus that is already current must compute nothing"

    seed(client, candidate_id="seed3")
    client.post("/embeddings")
    assert sum(embedder.calls) == 3, "only the new candidate needed a vector"


def test_similar_computes_nothing_unless_it_is_asked_to(client: TestClient, embedder: FakeEmbedder) -> None:
    """A GET that spends money and writes vectors is not a GET: a prefetching browser or a retrying
    proxy would do it by reading the page. It still answers -- on skills and the shape of the career
    -- and says how much of the corpus it could not see."""
    seed(client, skills=["Python", "NLP"])
    seed(client, candidate_id="seed2", skills=["Python", "NLP"])
    body = client.get("/candidates/seed1/similar").json()
    assert embedder.calls == [], "reading must not embed"
    assert client.get("/embeddings").json()["missing"] == 2, "and must not write"
    assert body["pending"] == 2
    assert client.get("/candidates/seed1/similar", params={"embed": True}).json()["pending"] == 2, (
        "there is no opt-in that makes a GET spend money; POST /embeddings is the way"
    )
    assert embedder.calls == []
    assert [one["candidate"]["id"] for one in body["matches"]] == ["seed2"]
    assert body["matches"][0]["meaning"] == 0.0, "no vector, so the meaning part is missing"
    assert body["matches"][0]["shared_skills"], "and the rest of the score still ranks them"

    client.post("/embeddings")
    assert client.get("/candidates/seed1/similar").json()["pending"] == 0


def test_warming_reports_an_embedding_service_that_is_down(client: TestClient, embedder: FakeEmbedder) -> None:
    seed(client)
    seed(client, candidate_id="seed2")
    embedder.error = EmbeddingUnavailable("could not reach the embedding service")
    reply = client.post("/embeddings")
    assert reply.status_code == 502
    assert "could not reach" in reply.json()["detail"]


def test_similar_needs_a_candidate(client: TestClient, embedder: FakeEmbedder) -> None:
    assert client.get("/candidates/nobody/similar").status_code == 404


def test_embeddings_can_be_warmed_reported_and_forgotten(client: TestClient, embedder: FakeEmbedder) -> None:
    seed(client)
    seed(client, candidate_id="seed2")
    before = client.get("/embeddings").json()
    assert (before["candidates"], before["embedded"], before["missing"]) == (2, 0, 2)
    assert before["model"] == "fake-embed"

    warmed = client.post("/embeddings").json()
    assert (warmed["computed"], warmed["candidates"]) == (2, 2)
    after = client.get("/embeddings").json()
    assert (after["embedded"], after["missing"], after["stale"]) == (2, 0, 0)
    assert after["dimensions"] == 7

    # Nothing to do the second time; the corpus is current.
    assert client.post("/embeddings").json()["computed"] == 0
    assert client.delete("/embeddings").json() == {"forgotten": 2}
    assert client.get("/embeddings").json()["missing"] == 2


def test_embeddings_go_stale_when_the_record_changes(client: TestClient, embedder: FakeEmbedder) -> None:
    seed(client, full_name="Amina Rahman")
    client.post("/embeddings")
    seed(client, full_name="Amina Rahman", skills=["Rust", "Go"])  # re-ingested with a different record
    status = client.get("/embeddings").json()
    assert (status["stale"], status["missing"]) == (1, 0)


def test_chat_opens_only_about_candidates_that_exist(client: TestClient, agent: FakeAgent) -> None:
    seed(client)
    reply = client.post("/chats", json={"candidate_ids": ["seed1", "ghost"]})
    assert reply.status_code == 404
    assert "ghost" in reply.json()["detail"]
    assert client.post("/chats", json={"candidate_ids": []}).status_code == 422

    opened = client.post("/chats", json={"candidate_ids": ["seed1"]})
    assert opened.status_code == 201
    assert opened.json()["title"] == UNTITLED
    assert opened.json()["candidate_ids"] == ["seed1"]


def test_chat_answers_records_and_links_who_it_named(client: TestClient, agent: FakeAgent) -> None:
    seed(client, full_name="Amina Rahman")
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    agent.replies = [
        Answer(
            text="Amina Rahman has shipped retrieval systems.",
            harness_session_id="dsh-1",
            finish_reason="completed",
            steps=[Step("bash", "ls records")],
        )
    ]
    answered = client.post(f"/chats/{session}/messages", json={"question": "What has she shipped?"}).json()
    assert answered["ok"] is True
    assert answered["mentions"] == ["seed1"]
    assert answered["steps"] == [{"tool": "bash", "detail": "ls records"}]

    transcript = client.get(f"/chats/{session}").json()
    assert [one["role"] for one in transcript["messages"]] == ["user", "assistant"]
    # Opened over HTTP there was no question to name it after; its first one names it.
    assert transcript["title"] == "What has she shipped?"


def test_chat_keeps_a_title_it_was_given(client: TestClient, agent: FakeAgent) -> None:
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"], "title": "Backend shortlist"}).json()["id"]
    client.post(f"/chats/{session}/messages", json={"question": "Who is strongest?"})
    assert client.get(f"/chats/{session}").json()["title"] == "Backend shortlist"


def test_chat_lists_renames_and_deletes(client: TestClient, agent: FakeAgent) -> None:
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"], "title": "First"}).json()["id"]
    assert [one["id"] for one in client.get("/chats").json()] == [session]
    assert client.get("/chats").json()[0]["messages"] == [], "a listing is a list, not every transcript"

    assert client.patch(f"/chats/{session}", json={"title": "Renamed"}).json()["title"] == "Renamed"
    assert client.delete(f"/chats/{session}").json() == {"deleted": session}
    assert client.get("/chats").json() == []
    assert client.delete(f"/chats/{session}").status_code == 404


def test_chat_refuses_a_question_it_cannot_answer(client: TestClient) -> None:
    seed(client)
    app.dependency_overrides[get_chat_settings] = lambda: ChatSettings()
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    reply = client.post(f"/chats/{session}/messages", json={"question": "Anything?"})
    assert reply.status_code == 409
    assert "CVSCAN_CHAT_BASE_URL" in reply.json()["detail"]


def test_chat_reports_a_turn_that_failed(client: TestClient, agent: FakeAgent) -> None:
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]

    def die(*args, **kwargs):
        raise RuntimeError("the runtime went away")

    agent.ask = die
    reply = client.post(f"/chats/{session}/messages", json={"question": "Anything?"})
    assert reply.status_code == 502
    assert "the runtime went away" in reply.json()["detail"]
    # The exchange is still on file: a reviewer needs to see what they asked and what happened.
    assert len(client.get(f"/chats/{session}").json()["messages"]) == 2


def test_chat_unknown_session(client: TestClient, agent: FakeAgent) -> None:
    assert client.get("/chats/nope").status_code == 404
    assert client.post("/chats/nope/messages", json={"question": "Hi"}).status_code == 404
    assert client.patch("/chats/nope", json={"title": "x"}).status_code == 404


def test_chat_streams_the_turn_as_it_happens(client: TestClient, agent: FakeAgent) -> None:
    seed(client, full_name="Amina Rahman")
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    agent.replies = [
        Answer(
            text="Amina Rahman fits.",
            harness_session_id="dsh-1",
            finish_reason="completed",
            steps=[Step("bash", "ls")],
        )
    ]
    with client.stream("POST", f"/chats/{session}/messages/stream", json={"question": "Does she fit?"}) as reply:
        assert reply.headers["content-type"].startswith("text/event-stream")
        body = "".join(reply.iter_text())

    events = [line[len("event: ") :] for line in body.splitlines() if line.startswith("event: ")]
    assert events[0] == "step"
    assert "text" in events
    assert events[-1] == "answer", "exactly one terminal event, and it ends the stream"
    assert '"tool": "bash"' in body
    final = json.loads(body.rsplit("data: ", 1)[1])
    assert final["text"] == "Amina Rahman fits."
    assert final["mentions"] == ["seed1"]


def test_chat_stream_reports_a_failure_as_an_event(client: TestClient, agent: FakeAgent) -> None:
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]

    def die(*args, **kwargs):
        raise RuntimeError("the runtime went away")

    agent.ask = die
    with client.stream("POST", f"/chats/{session}/messages/stream", json={"question": "Anything?"}) as reply:
        # The stream itself succeeded; what failed was the turn, which is what the event says.
        assert reply.status_code == 200
        body = "".join(reply.iter_text())
    assert body.strip().startswith("event: error")
    assert "the runtime went away" in body


def test_scholar_lookup_can_be_turned_off(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVSCAN_LOOKUP_H_INDEX", "0")
    reply = client.post("/scholar/lookup")
    assert reply.status_code == 409
    assert "CVSCAN_LOOKUP_H_INDEX" in reply.json()["detail"]


def test_scholar_lookup_reports_the_tally_it_was_given(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The pass itself is `pipeline.lookup_indexes`, tested there; this is the route's own contract:
    that it runs the pass the caller asked for and reports every number it came back with."""
    from cvscan.pipeline import LookupTally

    monkeypatch.setenv("CVSCAN_LOOKUP_H_INDEX", "1")
    asked: list[bool] = []

    def pass_over(store, lookup, *, only_missing: bool, on_result=None) -> LookupTally:
        asked.append(only_missing)
        return LookupTally(looked_up=3, no_orcid=11, not_found=1, discarded=2)

    monkeypatch.setattr("cvscan.api.routes.scholar.lookup_indexes", pass_over)
    assert client.post("/scholar/lookup").json() == {
        "looked_up": 3,
        "no_orcid": 11,
        "not_found": 1,
        "discarded": 2,
        "stopped": None,
    }
    assert client.post("/scholar/lookup", params={"only_missing": False}).status_code == 200
    assert asked == [True, False]


def test_a_register_that_is_down_is_not_a_corpus_without_publications(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counts alone cannot say it: "nobody here has published" and "OpenAlex did not answer"
    would both read as a 200 full of not-founds, and only one of them is about the candidates."""
    from cvscan.pipeline import LookupTally

    monkeypatch.setenv("CVSCAN_LOOKUP_H_INDEX", "1")
    tally = LookupTally(looked_up=0, no_orcid=4, not_found=0, unreachable="could not reach OpenAlex")
    monkeypatch.setattr("cvscan.api.routes.scholar.lookup_indexes", lambda *a, **k: tally)
    reply = client.post("/scholar/lookup")
    assert reply.status_code == 502
    assert "could not reach OpenAlex" in reply.json()["detail"]

    # But a pass that learned something before the register went away is a partial success, and
    # says where it stopped rather than throwing away what it did apply.
    partial = LookupTally(looked_up=2, no_orcid=4, not_found=1, unreachable="could not reach OpenAlex")
    monkeypatch.setattr("cvscan.api.routes.scholar.lookup_indexes", lambda *a, **k: partial)
    body = client.post("/scholar/lookup").json()
    assert (body["looked_up"], body["stopped"]) == (2, "could not reach OpenAlex")


def test_capabilities_says_what_is_configured(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setenv("CVSCAN_LOOKUP_H_INDEX", "0")
    body = client.get("/capabilities").json()
    assert body["research"]["ready"] is False
    assert "TAVILY_API_KEY" in body["research"]["detail"]
    assert body["web_search"]["ready"] is False
    assert body["scholar"]["ready"] is False
    assert body["chat"]["ready"] is False
    assert "CVSCAN_CHAT_BASE_URL" in body["chat"]["detail"]
    # The store's own settings, which this deployment does have.
    assert body["server_side_ingest"]["ready"] is True
    assert body["extraction"]["ready"] is True


def test_a_second_turn_cannot_fork_a_conversation(client: TestClient, agent: FakeAgent) -> None:
    """A turn is not one write -- it reads the transcript, writes the question, spends a minute with
    the agent, then writes the answer and moves the pointer at the harness thread. Two at once leave
    a transcript holding both branches and a pointer following one, so the next question continues a
    conversation that never happened. The second caller is told to wait instead."""
    import threading

    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    holding, release = threading.Event(), threading.Event()

    def slow_ask(question, *, harness_session_id=None, watch=None):
        holding.set()
        release.wait(timeout=10)
        return Answer(text="done", harness_session_id="dsh-1", finish_reason="completed")

    agent.ask = slow_ask
    first: list[int] = []
    turn = threading.Thread(
        target=lambda: first.append(client.post(f"/chats/{session}/messages", json={"question": "First?"}).status_code)
    )
    turn.start()
    assert holding.wait(timeout=10), "the first turn never started"
    try:
        second = client.post(f"/chats/{session}/messages", json={"question": "Second?"})
        assert second.status_code == 409
        assert "already answering" in second.json()["detail"]
    finally:
        release.set()
        turn.join(timeout=10)
    assert first == [200]
    # And the conversation is free again the moment the first turn finishes.
    assert client.post(f"/chats/{session}/messages", json={"question": "Third?"}).status_code == 200


def test_a_refused_question_does_not_rename_the_conversation(client: TestClient, agent: FakeAgent) -> None:
    """A conversation takes the name of the question that is answered. A request refused as a
    duplicate never spoke to it, and must not leave its name behind."""
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    client.store.claim_chat(session, stale_after=600)  # type: ignore[attr-defined]

    refused = client.post(f"/chats/{session}/messages", json={"question": "Never answered?"})
    assert refused.status_code == 409
    assert client.get(f"/chats/{session}").json()["title"] == UNTITLED

    client.store.release_chat(session)  # type: ignore[attr-defined]
    client.post(f"/chats/{session}/messages", json={"question": "Answered?"})
    assert client.get(f"/chats/{session}").json()["title"] == "Answered?"


def _streamed(client: TestClient, agent: FakeAgent, session: str, question: str) -> list[str]:
    """Drive `_turn` directly, so a test can be the reader that has stopped reading."""
    frames = chat_routes._turn(
        client.store,  # type: ignore[attr-defined]
        session,
        question,
        chat=ChatSettings(base_url="http://chat.invalid/v1", api_key="k", model="test-model"),
        agent=agent,
        principal=Principal(service=True),
    )
    return list(frames)


def test_a_stream_drops_progress_rather_than_hoarding_it(
    client: TestClient, agent: FakeAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client that hangs up mid-turn stops reading, and the agent keeps working. What it writes
    has to go somewhere bounded -- but what the turn *produced* must still arrive, so the terminal
    event takes the oldest slot rather than being dropped with the commentary."""
    import threading

    monkeypatch.setattr(chat_routes, "WATCHING_BUFFER", 8)
    monkeypatch.setattr(chat_routes, "STREAM_POLL_SECONDS", 0.02)
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    said = " ".join(["word"] * 400)
    written = threading.Event()

    def say_a_lot(question, *, harness_session_id=None, watch=None):
        for word in said.split(" "):
            watch(Progress(text=word + " "))
        written.set()
        return Answer(text=said, harness_session_id="dsh-1", finish_reason="completed")

    agent.ask = say_a_lot
    # Nobody reads until the agent has written everything -- a reader that stopped reading, not one
    # that happened to be slower on this run. The generator is lazy, so the first `next` starts it.
    turn = chat_routes._turn(
        client.store,  # type: ignore[attr-defined]
        session,
        "Say a lot?",
        chat=ChatSettings(base_url="http://chat.invalid/v1", api_key="k", model="test-model"),
        agent=agent,
        principal=Principal(service=True),
    )
    frames = [next(turn)]
    assert written.wait(timeout=10), "the agent never finished writing"
    frames += list(turn)

    kinds = [line.split("event: ")[1].split("\n")[0] for line in frames if line.startswith("event: ")]
    assert len(kinds) <= chat_routes.WATCHING_BUFFER + 1, f"{len(kinds)} events buffered for a reader that left"
    assert kinds.count("text") < 400, "every word was held rather than dropped"
    assert kinds[-1] == "answer"
    assert said in frames[-1], "the answer itself was dropped with the commentary"


def test_a_silent_turn_keeps_the_connection_alive(
    client: TestClient, agent: FakeAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model thinking is silent for tens of seconds, and a proxy that has seen no bytes in a
    minute closes the connection. An SSE comment is traffic to the proxy and nothing to the client."""
    import time

    monkeypatch.setattr(chat_routes, "STREAM_POLL_SECONDS", 0.02)
    monkeypatch.setattr(chat_routes, "STREAM_HEARTBEAT_SECONDS", 0.05)
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]

    def think(question, *, harness_session_id=None, watch=None):
        time.sleep(0.4)
        return Answer(text="Eventually.", harness_session_id="dsh-1", finish_reason="completed")

    agent.ask = think
    frames = _streamed(client, agent, session, "Take your time?")
    assert [one for one in frames if one.startswith(":")], "a silent turn sent nothing at all"
    assert frames[-1].startswith("event: answer")


def test_a_busy_conversation_refuses_a_stream_before_it_starts_streaming(client: TestClient, agent: FakeAgent) -> None:
    """Once a byte of the stream is on the wire the status is settled, so a busy conversation has to
    say so as a 409 -- not as a 200 whose body happens to hold an error event, which a client that
    checks the status code would read as success."""
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
    client.store.claim_chat(session, stale_after=600)  # type: ignore[attr-defined]

    with client.stream("POST", f"/chats/{session}/messages/stream", json={"question": "Anything?"}) as reply:
        assert reply.status_code == 409
        reply.read()
    assert "already answering" in reply.json()["detail"]

    client.store.release_chat(session)  # type: ignore[attr-defined]
    with client.stream("POST", f"/chats/{session}/messages/stream", json={"question": "Now?"}) as reply:
        assert reply.status_code == 200
        reply.read()


def test_a_conversation_cannot_be_renamed_to_nothing(client: TestClient, agent: FakeAgent) -> None:
    """Blank would store the generic name, which is exactly what "nobody has named this" looks like
    -- so the next question would rename it again. Refused rather than quietly conflated, and spaces
    are not a way round it: the store would refuse those too, and answer 200 to a rename that never
    happened."""
    seed(client)
    session = client.post("/chats", json={"candidate_ids": ["seed1"], "title": "Backend"}).json()["id"]
    for blank in ("", "   ", "\t\n"):
        assert client.patch(f"/chats/{session}", json={"title": blank}).status_code == 422
    assert client.get(f"/chats/{session}").json()["title"] == "Backend"
    # And a question made of spaces is not a question.
    assert client.post(f"/chats/{session}/messages", json={"question": "   "}).status_code == 422
    assert client.patch(f"/chats/{session}", json={"title": "  Renamed  "}).json()["title"] == "Renamed"


def test_the_pdf_behind_a_record_can_be_read_back(client: TestClient, cv_root: Path) -> None:
    """A client can read every field of a CV; it should be able to read the CV. Uploaded here, so
    the copy the store keeps is what answers -- which is the case a path on the server cannot cover."""
    write_pdf(cv_root / "amina.pdf", "Amina Rahman")
    with (cv_root / "amina.pdf").open("rb") as handle:
        posted = client.post("/ingest", files={"files": ("amina.pdf", handle, "application/pdf")})
    candidate_id = posted.json()["files"][0]["candidate_id"]

    reply = client.get(f"/candidates/{candidate_id}/pdf")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "application/pdf"
    assert reply.content == (cv_root / "amina.pdf").read_bytes()
    assert hashlib.sha256(reply.content).hexdigest() == candidate_id, "a different document was served"


def test_a_pdf_that_is_not_the_one_the_record_came_from_is_never_served(
    client: TestClient, cv_root: Path, tmp_path: Path
) -> None:
    """`source_path` is stored data, and a path can be repointed or its file replaced. The id is the
    document's own hash, so the check is the same one that made the id -- and nothing else passes."""
    seeded = seed(client)
    somebody_else = write_pdf(tmp_path / "other.pdf", "Somebody Else")
    stored = client.store.get(seeded)  # type: ignore[attr-defined]
    client.store.upsert(stored.model_copy(update={"source_path": str(somebody_else)}))  # type: ignore[attr-defined]

    reply = client.get(f"/candidates/{seeded}/pdf")
    assert reply.status_code == 404
    assert "no longer the document" in reply.json()["detail"]


def test_a_pdf_for_a_candidate_that_is_not_there(client: TestClient) -> None:
    assert client.get("/candidates/nobody/pdf").status_code == 404


def test_a_conversation_deleted_under_a_request_is_gone_not_broken(client: TestClient, agent: FakeAgent) -> None:
    """The routes check the conversation exists before spending a turn, but another surface can
    delete it in the moment between that check and the turn claiming it. That is a disappearance,
    not an upstream failure and not a crash -- both routes have to say so."""
    seed(client)
    for streaming in (False, True):
        session = client.post("/chats", json={"candidate_ids": ["seed1"]}).json()["id"]
        # Exactly the race: the conversation is there when the route looks, and gone when it claims.
        original = client.store.chat_session  # type: ignore[attr-defined]
        looked = {"count": 0}

        def vanishing(session_id: str, *, with_messages: bool = True, _at=original, _seen=looked):
            found = _at(session_id, with_messages=with_messages)
            _seen["count"] += 1
            if _seen["count"] == 1 and found is not None:
                client.store.delete_chat(session_id)  # type: ignore[attr-defined]
            return found

        client.store.chat_session = vanishing  # type: ignore[attr-defined]
        try:
            path = f"/chats/{session}/messages" + ("/stream" if streaming else "")
            reply = client.post(path, json={"question": "Still there?"})
        finally:
            client.store.chat_session = original  # type: ignore[attr-defined]
        assert reply.status_code == 404, f"{'streaming' if streaming else 'plain'} route said {reply.status_code}"
        assert "No conversation" in reply.text


def test_a_vector_that_no_longer_describes_the_candidate_does_not_score(
    client: TestClient, embedder: FakeEmbedder
) -> None:
    """A record can be re-ingested or rescored under its vector. That vector then describes somebody
    the record no longer describes, so it is withheld rather than merely counted: answering from a
    profile that has been rewritten is worse than answering without a vector at all."""
    seed(client, full_name="Amina Rahman", skills=["Python", "NLP"])
    seed(client, candidate_id="seed2", full_name="Bilal Haddad", skills=["Python", "NLP"])
    client.post("/embeddings")
    body = client.get("/candidates/seed1/similar").json()
    assert (body["pending"], body["matches"][0]["meaning"]) == (0, pytest.approx(1.0, abs=0.01))

    # The neighbour's record changes; his stored vector is now about the old one.
    seed(client, candidate_id="seed2", full_name="Bilal Haddad", skills=["Kubernetes", "Terraform"])
    body = client.get("/candidates/seed1/similar").json()
    assert body["pending"] == 1
    assert body["matches"][0]["meaning"] == 0.0, "a stale vector was still scoring"

    client.post("/embeddings")
    body = client.get("/candidates/seed1/similar").json()
    assert body["pending"] == 0
    assert body["matches"][0]["meaning"] < 1.0, "and now it scores what he has actually become"


def test_the_publication_record_reaches_a_rest_client_whole(
    client: TestClient, researcher: StubResearcher, researchable: None
) -> None:
    """One dossier object across four surfaces: what the terminal prints, HTTP has to serve."""
    from cvscan.research import PublicationRecord, Standing, Work

    seed(client)
    researcher.dossier = a_dossier(
        publications=PublicationRecord(
            orcid="0000-0001-8657-1282",
            works=36,
            citations=254,
            h_index=11,
            ranked_by="recency",
            last_year=2026,
            recent_works=14,
            topics=["Combustion"],
            retracted=None,
            standing=Standing.too_early,
            assessment="Three sole-authored preprints, none yet reviewed.",
            field_note="The work is the discipline the CV presents.",
            concerns=["All three are preprints."],
            top=[
                Work(
                    title="A preprint",
                    year=2026,
                    citations=0,
                    venue="Preprints.org",
                    kind="preprint",
                    authors=1,
                    position="first",
                    doi="https://doi.org/10.1/y",
                    did="Proposes a rejection-based classifier.",
                )
            ],
        )
    )
    body = client.post("/candidates/seed1/research").json()
    record = body["publications"]
    assert record["standing"] == "too-early"
    assert record["ranked_by"] == "recency", "which three these are changes what they mean"
    assert record["retracted"] is None, "unchecked must not serialise as zero"
    assert (record["works"], record["citations"], record["h_index"]) == (36, 254, 11)
    assert record["top"][0]["did"] == "Proposes a rejection-based classifier."
    assert record["concerns"] == ["All three are preprints."]

    # And it survives the round trip through the store, which is what a GET reads.
    assert client.get("/candidates/seed1/research").json()["publications"]["standing"] == "too-early"


def test_a_dossier_without_publications_says_null_rather_than_an_empty_section(
    client: TestClient, researcher: StubResearcher, researchable: None
) -> None:
    seed(client)
    assert client.post("/candidates/seed1/research").json()["publications"] is None


class TestTheVirtualInterviewOverTheApi:
    """An operator reading JSON has no panel to carry the warnings the page carries."""

    def _stored(self, client: TestClient, **parts):
        from cvscan.interview import Interview

        candidate_id = seed(client)
        parts.setdefault("candidate_id", candidate_id)
        client.store.remember_interview(candidate_id, Interview(**parts))
        return candidate_id

    def test_the_payload_says_nobody_was_asked_anything(self, client: TestClient):
        """A client prints it above every interview. A warning that lives only in one client is not
        attached to the thing that travels."""
        candidate_id = self._stored(client, because="They can do the job.")
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert "Nobody was asked" in got["reconstruction"]

    def test_a_newer_version_that_will_not_read_is_reported(self, client: TestClient):
        """ "The newest" quietly meaning "the newest that reads" lets an operator review stale
        output while a newer broken row sits there needing a rerun."""
        candidate_id = self._stored(client, because="the readable one")
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO interviews (candidate_id, version, doc, computed_at) VALUES (?, 2, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert got["because"] == "the readable one"
        assert any("version(s) 2" in one and "will not read" in one for one in got["notices"])

    def test_a_clean_store_says_nothing_extra(self, client: TestClient):
        candidate_id = self._stored(client)
        assert client.get(f"/candidates/{candidate_id}/interview").json()["notices"] == []

    def test_versions_lists_the_unreadable_ones_too(self, client: TestClient):
        """A row a reviewer put there has to be listable, explainable and deletable."""
        candidate_id = self._stored(client)
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO interviews (candidate_id, version, doc, computed_at) VALUES (?, 2, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        rows = client.get(f"/candidates/{candidate_id}/interview/versions").json()
        assert [one["version"] for one in rows] == [2, 1]
        assert [one["readable"] for one in rows] == [False, True]

    def test_one_version_can_be_deleted_and_the_others_stay(self, client: TestClient):
        candidate_id = self._stored(client)
        from cvscan.interview import Interview

        client.store.remember_interview(candidate_id, Interview(candidate_id=candidate_id))
        assert client.delete(f"/candidates/{candidate_id}/interview/1").status_code == 200
        assert [one["version"] for one in client.get(f"/candidates/{candidate_id}/interview/versions").json()] == [2]

    def test_no_interview_is_a_404_that_says_how_to_make_one(self, client: TestClient):
        candidate_id = seed(client)
        answer = client.get(f"/candidates/{candidate_id}/interview")
        assert answer.status_code == 404
        assert "POST to this path" in answer.json()["detail"]

    def test_an_unreadable_version_is_a_404_that_says_to_delete_it(self, client: TestClient):
        """ "Stored but will not read" is a thing an operator can act on; a generic 404 tells them
        to run an interview that already exists."""
        candidate_id = seed(client)
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO interviews (candidate_id, version, doc, computed_at) VALUES (?, 1, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        asked = client.get(f"/candidates/{candidate_id}/interview?version=1").json()["detail"]
        assert "stored but will not read" in asked and "DELETE" in asked
        # And without a version, it says how many are stored and unreadable rather than "none here".
        newest = client.get(f"/candidates/{candidate_id}/interview").json()["detail"]
        assert "version(s) 1" in newest and "none of them will read" in newest

    def test_a_stale_interview_says_so_over_the_api_too(self, client: TestClient):
        """An operator reading JSON has no page to carry the panel's warning, and a stale
        `cannot-judge` is exactly where "the record could not answer" is read as "they are weak"."""
        from cvscan.interview import Interview
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_interview(candidate_id, Interview(candidate_id=candidate_id, from_research=1))
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert any("research v2 is now stored" in one for one in got["notices"])

    def test_a_cv_only_interview_is_flagged_once_research_exists(self, client: TestClient):
        from cvscan.interview import Interview
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_interview(candidate_id, Interview(candidate_id=candidate_id))
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert any("before this candidate had been researched" in one for one in got["notices"])

    def test_a_current_interview_says_nothing_extra(self, client: TestClient):
        from cvscan.interview import Interview
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        client.store.remember_interview(candidate_id, Interview(candidate_id=candidate_id, from_research=1))
        assert client.get(f"/candidates/{candidate_id}/interview").json()["notices"] == []

    def test_a_freshly_run_interview_carries_the_same_warnings_as_a_fetched_one(self, client: TestClient):
        """`_noticed()` is the one place read-time warnings are attached, and both routes go through
        it -- a warning one endpoint carries and another does not is one an operator will miss."""
        import cvscan.services.interviews as interview_service
        from cvscan.interview import (
            Answer,
            Answers,
            Coverage,
            Grade,
            Grades,
            Hiring,
            Interviewer,
            Mark,
            Question,
            Questions,
            Verdict,
        )

        candidate_id = seed(client)
        # Renamed since: a notice the GET carries, on a path the POST still runs.
        client.store.remember_interview(
            candidate_id, __import__("cvscan.interview", fromlist=["Interview"]).Interview(candidate_id=candidate_id)
        )

        def doubled() -> Interviewer:
            return Interviewer(
                ask=lambda prompt: Questions(questions=[Question(ask="Q?", probes="p", because="b")]),
                answer=lambda prompt: Answers(
                    answers=[Answer(number=1, answer="A.", sources=["paper: X"], covered=Coverage.from_the_record)]
                ),
                grade=lambda prompt: Grades(
                    grades=[Grade(number=1, mark=Mark.adequate, note="ok", beyond_its_sources="", false_premise="")],
                    verdict=Verdict(verdict=Hiring.hire, because="Yes."),
                ),
                model="test-model",
            )

        original, interview_service.Interviewer = interview_service.Interviewer, doubled
        try:
            got = client.post(f"/candidates/{candidate_id}/interview").json()
        finally:
            interview_service.Interviewer = original
        # Version 1 exists and version 2 is what was just written, so nothing is skipped and the
        # store is clean: the point is that the POST went through `_noticed()` at all.
        assert got["notices"] == []
        assert got["version"] == 2

    def test_a_renamed_record_is_flagged_over_the_api_too(self, client: TestClient):
        """An interview is tied to the identity it was run under, and a record that now names
        somebody else is a different person's document."""
        from cvscan.interview import Interview

        candidate_id = seed(client)
        client.store.remember_interview(
            candidate_id, Interview(candidate_id=candidate_id, interviewed_as="Someone Else")
        )
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert any("was run as" in one and "Someone Else" in one for one in got["notices"])

    def test_running_one_is_refused_while_newer_research_will_not_read(self, client: TestClient):
        """The panel warns before the button; an operator cannot see a warning that arrives with
        the result, and by then three model calls have been spent."""
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 2, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        answer = client.post(f"/candidates/{candidate_id}/interview")
        assert answer.status_code == 409
        assert "will not read" in answer.json()["detail"]
        assert "Delete the unreadable" in answer.json()["detail"]

    def test_anyway_runs_it_and_records_that_the_choice_was_made(self, client: TestClient):
        """A permanently broken row must not lock a candidate out of being interviewed at all --
        and a reader next week cannot see the state of the store today."""
        import cvscan.services.interviews as interview_service
        from cvscan.interview import (
            Answer,
            Answers,
            Coverage,
            Grade,
            Grades,
            Hiring,
            Interviewer,
            Mark,
            Question,
            Questions,
            Verdict,
        )
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 2, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )

        def doubled() -> Interviewer:
            return Interviewer(
                ask=lambda prompt: Questions(questions=[Question(ask="Q?", probes="p", because="b")]),
                answer=lambda prompt: Answers(
                    answers=[Answer(number=1, answer="A.", sources=["paper: X"], covered=Coverage.from_the_record)]
                ),
                grade=lambda prompt: Grades(
                    grades=[Grade(number=1, mark=Mark.adequate, note="ok", beyond_its_sources="", false_premise="")],
                    verdict=Verdict(verdict=Hiring.hire, because="Yes."),
                ),
                model="test-model",
            )

        original, interview_service.Interviewer = interview_service.Interviewer, doubled
        try:
            answer = client.post(f"/candidates/{candidate_id}/interview?anyway=true")
        finally:
            interview_service.Interviewer = original
        assert answer.status_code == 201
        assert any("will not read" in one for one in answer.json()["notices"])
        # And it is on the stored document, not only on this response.
        kept = client.store.interview_for(candidate_id)
        assert kept is not None and any("will not read" in one for one in kept.notices)

    def test_the_refusal_says_how_to_proceed(self, client: TestClient):
        from cvscan.research import Dossier

        candidate_id = seed(client)
        client.store.remember_research(candidate_id, Dossier(candidate_id=candidate_id))
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 2, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        detail = client.post(f"/candidates/{candidate_id}/interview").json()["detail"]
        assert "anyway=true" in detail

    def test_running_one_is_refused_when_no_stored_research_will_read(self, client: TestClient):
        """The worst form of the same problem: research exists, none of it can be used, and running
        spends three model calls on a CV-only interview caused by a broken file."""
        candidate_id = seed(client)
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 1, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        answer = client.post(f"/candidates/{candidate_id}/interview")
        assert answer.status_code == 409
        assert "will read" in answer.json()["detail"]

    def test_unreadable_research_is_named_when_reading_an_interview(self, client: TestClient):
        """Every gap below was answered against a CV alone because the stored research will not
        parse -- a fact about a file, which an operator can otherwise read as candidate thinness."""
        from cvscan.interview import Interview

        candidate_id = seed(client)
        client.store.remember_interview(candidate_id, Interview(candidate_id=candidate_id))
        with client.store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 1, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        got = client.get(f"/candidates/{candidate_id}/interview").json()
        assert any("will read" in one and "not about the candidate" in one for one in got["notices"])


class TestProfilingSomebodyWithNoCv:
    """`POST /profiles` turns a description into an ordinary, badged candidate."""

    DESCRIPTION = "Layla Haddad, computer vision lead at Careem in Dubai, PhD from EPFL"

    def _profile(self):
        from cvscan.models import ProfileSource, SourceTie
        from cvscan.scoring import Scorer
        from cvscan.sourcing import Gathered, SourcedRecord, build

        record = SourcedRecord(
            cv=make_cv(
                full_name="Layla Haddad",
                education=[make_education(institution="EPFL", institution_country="Switzerland")],
                experience=[make_role(employer="Careem", title="Computer Vision Lead")],
            ),
            anchors=["Careem", "PhD EPFL"],
            sources=[
                ProfileSource(
                    kind="linkedin",
                    url="https://www.linkedin.com/in/layla-haddad/",
                    title="Layla Haddad - Careem",
                    says="Computer vision lead at Careem since 2021.",
                    tie=SourceTie.corroborated,
                ),
                ProfileSource(
                    kind="site",
                    url="https://dentist.example/layla",
                    title="Dr Layla Haddad, dentist",
                    says="A dental practice in Ohio.",
                    tie=SourceTie.rejected,
                ),
            ],
            unsettled=["The start date of the Careem role is stated nowhere."],
        )
        return build(
            self.DESCRIPTION,
            search=lambda _d, _w: Gathered(notes="## Record\nCareem.", model="a-model"),
            composer=lambda _d, _n: record,
            scorer=Scorer(today=TODAY),
        )

    def _patched(self, monkeypatch, *, raises=None):
        monkeypatch.setattr(profiles_service, "why_no_profile", lambda: "")
        calls: list[str] = []

        def build(description, **_kwargs):
            calls.append(description)
            if raises is not None:
                raise raises
            return self._profile()

        monkeypatch.setattr(profiles_service, "build_profile", build)
        return calls

    def test_it_returns_a_candidate_that_says_it_came_from_a_search(self, client, monkeypatch):
        self._patched(monkeypatch)
        response = client.post("/profiles", json={"description": self.DESCRIPTION})
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["from_search"] is True
        assert body["sourced"]["description"] == self.DESCRIPTION
        assert [one["tie"] for one in body["sourced"]["sources"]] == ["corroborated", "rejected"]
        assert body["sourced"]["unsettled"] == ["The start date of the Careem role is stated nowhere."]

    def test_the_profile_is_then_an_ordinary_candidate(self, client, monkeypatch):
        self._patched(monkeypatch)
        created = client.post("/profiles", json={"description": self.DESCRIPTION}).json()
        fetched = client.get(f"/candidates/{created['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["from_search"] is True
        assert client.get("/candidates", params={"q": "Careem"}).json()["total"] == 1

    def test_a_cv_read_off_a_document_does_not_claim_a_search(self, client):
        seeded = seed(client, full_name="Amina Rahman")
        assert client.get(f"/candidates/{seeded}").json()["from_search"] is False

    def test_asking_again_costs_nothing_and_refresh_searches(self, client, monkeypatch):
        calls = self._patched(monkeypatch)
        first = client.post("/profiles", json={"description": self.DESCRIPTION})
        again = client.post("/profiles", json={"description": self.DESCRIPTION})
        assert (first.status_code, again.status_code) == (201, 200)
        assert len(calls) == 1
        client.post("/profiles", json={"description": self.DESCRIPTION, "refresh": True})
        assert len(calls) == 2

    def test_a_description_nobody_public_matches_is_422(self, client, monkeypatch):
        from cvscan.sourcing import NothingFound

        self._patched(monkeypatch, raises=NothingFound("The search found no career and no education."))
        response = client.post("/profiles", json={"description": self.DESCRIPTION})
        assert response.status_code == 422
        assert "no career and no education" in response.json()["detail"]

    def test_a_deployment_that_cannot_search_refuses_before_spending(self, client, monkeypatch):
        monkeypatch.setattr(profiles_service, "why_no_profile", lambda: "Searching the web needs TAVILY_API_KEY.")
        monkeypatch.setattr(profiles_service, "build_profile", lambda *a, **k: pytest.fail("searched anyway"))
        response = client.post("/profiles", json={"description": self.DESCRIPTION})
        assert response.status_code == 409
        assert "TAVILY_API_KEY" in response.json()["detail"]

    def test_an_empty_description_never_reaches_the_agent(self, client, monkeypatch):
        monkeypatch.setattr(profiles_service, "build_profile", lambda *a, **k: pytest.fail("searched for nobody"))
        assert client.post("/profiles", json={"description": "  "}).status_code in {400, 422}

    def test_asking_for_the_pdf_says_there_is_no_document(self, client, monkeypatch):
        self._patched(monkeypatch)
        created = client.post("/profiles", json={"description": self.DESCRIPTION}).json()
        response = client.get(f"/candidates/{created['id']}/pdf")
        assert response.status_code == 404
        assert "built from a web search" in response.json()["detail"]
