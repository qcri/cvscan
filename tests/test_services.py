"""The service layer: each workflow the CLI, the API and the UI share, tested once, without a network.

Every model call and every search is a fake. The interface tests (`test_cli`, `test_api`,
`test_app`) pin how each surface words what these return; the tests here pin what they return.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from cvscan.extract import Backend, configured_backend, sidecar_only
from cvscan.interview import NOT_RESEARCHED, RESEARCH_UNREADABLE, Interview, Interviewer
from cvscan.models import DocumentKind, ExtractedCV
from cvscan.pdf import PdfDocument
from cvscan.research import Dossier, ResearchUnavailable
from cvscan.scholar import LOOKUP_FLAG, MAILTO_FLAG, UNIDENTIFIED
from cvscan.scoring import Scorer
from cvscan.services import interviews, profiles, research, settings
from cvscan.services.errors import (
    CandidateGone,
    NeedsConfirmation,
    NoneReadable,
    NotConfigured,
    VersionNotFound,
    VersionUnreadable,
)
from cvscan.services.ingest import Upload, ingest_uploads
from cvscan.store import Store
from cvscan.websearch import API_KEY_ENV

from .conftest import TODAY, make_cv
from .test_interview import an_interviewer


def built(candidate_id: str = "c1", name: str = "Amina Rahman"):
    return Scorer(today=TODAY).build(
        candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=make_cv(full_name=name)
    )


def a_candidate(store: Store, candidate_id: str = "c1", name: str = "Amina Rahman"):
    candidate = built(candidate_id, name)
    store.upsert(candidate)
    return candidate


def an_unreadable_row(store: Store, table: str, candidate_id: str, version: int) -> None:
    """A row an older build might have written: stored, numbered, and no longer parseable."""
    with store.connect() as conn:
        conn.execute(
            f"INSERT INTO {table} (candidate_id, version, doc, computed_at) VALUES (?, ?, ?, ?)",
            (candidate_id, version, "{not json", "2026-08-30T00:00:00Z"),
        )


def never_asked() -> Interviewer:
    """An interviewer whose every call fails the test: a refusal must spend nothing."""

    def spent(_prompt):
        pytest.fail("a model call was made before the caller confirmed")

    return Interviewer(ask=spent, answer=spent, grade=spent, model="test-model")


class TestBackendFromTheEnvironment:
    """One parser for `CVSCAN_BACKEND`, read by the API, the UI, research and sourcing."""

    def test_unset_or_empty_is_auto(self, monkeypatch):
        monkeypatch.delenv("CVSCAN_BACKEND", raising=False)
        assert configured_backend() is Backend.auto
        monkeypatch.setenv("CVSCAN_BACKEND", "")
        assert configured_backend() is Backend.auto

    def test_case_and_spaces_are_forgiven(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_BACKEND", " Sidecar ")
        assert configured_backend() is Backend.sidecar
        assert sidecar_only()

    def test_an_unknown_name_raises_but_does_not_claim_sidecar(self, monkeypatch):
        monkeypatch.setenv("CVSCAN_BACKEND", "sidecars")
        with pytest.raises(ValueError):
            configured_backend()
        assert not sidecar_only()


class TestScholarLookup:
    def test_off_when_the_deployment_turns_it_off(self, monkeypatch):
        monkeypatch.setenv(LOOKUP_FLAG, "0")
        assert settings.scholar_lookup() is None

    def test_off_when_the_caller_turns_it_off(self, monkeypatch):
        monkeypatch.setenv(LOOKUP_FLAG, "1")
        assert settings.scholar_lookup(wanted=False) is None

    def test_a_command_asked_for_by_name_ignores_the_deployment_flag(self, monkeypatch):
        monkeypatch.setenv(LOOKUP_FLAG, "0")
        assert settings.scholar_lookup(explicit=True) is not None

    def test_the_address_is_read_when_asked_not_at_import(self, monkeypatch):
        monkeypatch.setenv(LOOKUP_FLAG, "1")
        monkeypatch.setenv(MAILTO_FLAG, "hiring@example.org")
        assert settings.scholar_lookup().keywords == {"mailto": "hiring@example.org"}
        monkeypatch.delenv(MAILTO_FLAG)
        assert settings.scholar_lookup().keywords == {"mailto": UNIDENTIFIED}

    def test_an_explicit_address_wins(self, monkeypatch):
        monkeypatch.setenv(LOOKUP_FLAG, "1")
        monkeypatch.setenv(MAILTO_FLAG, "hiring@example.org")
        assert settings.scholar_lookup(mailto="me@example.org").keywords == {"mailto": "me@example.org"}


@dataclass
class FakeResearcher:
    dossier: Dossier | None = None
    error: Exception | None = None
    asked: list[str] = field(default_factory=list)

    def about(self, candidate):
        self.asked.append(candidate.id)
        if self.error is not None:
            raise self.error
        return self.dossier or Dossier(candidate_id=candidate.id, summary="found things")


class TestRunningResearch:
    @pytest.fixture(autouse=True)
    def _can_research(self, monkeypatch):
        monkeypatch.setenv(API_KEY_ENV, "test-key")
        monkeypatch.delenv("CVSCAN_BACKEND", raising=False)

    def test_it_stores_the_next_version_and_says_its_steps(self, store):
        candidate = a_candidate(store)
        steps: list[str] = []
        first = research.run_research(store, candidate, researcher=FakeResearcher(), progress=steps.append)
        second = research.run_research(store, candidate, researcher=FakeResearcher())
        assert (first.version, second.version) == (1, 2)
        assert steps == ["Reading the handles the CV states, then GitHub and the web", "Judging 0 source(s)"]

    def test_not_configured_is_refused_before_searching(self, store, monkeypatch):
        monkeypatch.delenv(API_KEY_ENV)
        researcher = FakeResearcher()
        with pytest.raises(NotConfigured, match=API_KEY_ENV):
            research.run_research(store, a_candidate(store), researcher=researcher)
        assert researcher.asked == []

    def test_a_failed_run_passes_through_and_stores_nothing(self, store):
        candidate = a_candidate(store)
        with pytest.raises(ResearchUnavailable):
            research.run_research(store, candidate, researcher=FakeResearcher(error=ResearchUnavailable("down")))
        assert store.research_numbers(candidate.id) == []

    def test_a_candidate_deleted_meanwhile_is_reported_not_stored(self, store):
        candidate = a_candidate(store)

        class Deleting(FakeResearcher):
            def about(self, who):
                store.delete(who.id)
                return super().about(who)

        with pytest.raises(CandidateGone):
            research.run_research(store, candidate, researcher=Deleting())


class TestReadingResearch:
    def test_nothing_stored_is_none(self, store):
        assert research.read_research(store, a_candidate(store).id) is None

    def test_the_newest_that_reads(self, store):
        candidate = a_candidate(store)
        store.remember_research(candidate.id, Dossier(candidate_id=candidate.id, summary="good"))
        an_unreadable_row(store, "research", candidate.id, 2)
        assert research.read_research(store, candidate.id).summary == "good"
        assert [(number, one is not None) for number, one in research.research_versions(store, candidate.id)] == [
            (2, False),
            (1, True),
        ]

    def test_the_three_misses_are_told_apart(self, store):
        candidate = a_candidate(store)
        an_unreadable_row(store, "research", candidate.id, 1)
        with pytest.raises(VersionUnreadable):
            research.read_research(store, candidate.id, 1)
        with pytest.raises(VersionNotFound):
            research.read_research(store, candidate.id, 7)
        with pytest.raises(NoneReadable) as caught:
            research.read_research(store, candidate.id)
        assert caught.value.stored == (1,)


class TestTheInterviewBasis:
    def test_no_research_needs_no_confirmation(self, store):
        basis = interviews.interview_basis(store, a_candidate(store).id)
        assert (basis.dossier, basis.warning, basis.told) == (None, "", NOT_RESEARCHED)

    def test_newer_research_that_will_not_read_is_a_warning(self, store):
        candidate = a_candidate(store)
        store.remember_research(candidate.id, Dossier(candidate_id=candidate.id))
        an_unreadable_row(store, "research", candidate.id, 2)
        basis = interviews.interview_basis(store, candidate.id)
        assert basis.dossier.version == 1
        assert "v2 will not read" in basis.warning

    def test_research_of_which_none_reads_is_the_same_warning_in_its_worst_form(self, store):
        candidate = a_candidate(store)
        an_unreadable_row(store, "research", candidate.id, 1)
        assert interviews.interview_basis(store, candidate.id).warning == RESEARCH_UNREADABLE


class TestRunningAnInterview:
    def test_a_clean_run_is_stored_with_no_notices_and_says_its_steps(self, store):
        candidate = a_candidate(store)
        steps: list[str] = []
        got = interviews.run_interview(store, candidate, interviewer=an_interviewer(), progress=steps.append)
        assert got.version == 1
        assert got.notices == []
        assert steps == [
            "Writing the questions a frontier lab would ask for this position",
            "Answered 1 of 1 from the record",
        ]

    def test_newer_unreadable_research_is_refused_until_confirmed(self, store):
        candidate = a_candidate(store)
        store.remember_research(candidate.id, Dossier(candidate_id=candidate.id))
        an_unreadable_row(store, "research", candidate.id, 2)
        with pytest.raises(NeedsConfirmation) as caught:
            interviews.run_interview(store, candidate, interviewer=never_asked())
        assert caught.value.against == 1
        assert store.interview_numbers(candidate.id) == []

        got = interviews.run_interview(store, candidate, confirmed=True, interviewer=an_interviewer())
        assert any("v2 will not read" in one for one in got.notices)
        stored = store.interview_for(candidate.id)
        assert stored.notices == [caught.value.warning], "recorded on the document, not only on the reply"

    def test_all_unreadable_research_is_refused_and_then_recorded(self, store):
        candidate = a_candidate(store)
        an_unreadable_row(store, "research", candidate.id, 1)
        with pytest.raises(NeedsConfirmation) as caught:
            interviews.run_interview(store, candidate, interviewer=never_asked())
        assert caught.value.against is None
        assert caught.value.warning == RESEARCH_UNREADABLE

        interviews.run_interview(store, candidate, confirmed=True, interviewer=an_interviewer())
        assert store.interview_for(candidate.id).notices == [RESEARCH_UNREADABLE]

    def test_a_candidate_deleted_meanwhile_is_reported_not_stored(self, store):
        candidate = a_candidate(store)
        store.delete(candidate.id)
        with pytest.raises(CandidateGone):
            interviews.run_interview(store, candidate, interviewer=an_interviewer())


class TestReadingAnInterview:
    def test_the_misses_are_told_apart(self, store):
        candidate = a_candidate(store)
        assert interviews.read_interview(store, candidate.id) is None
        an_unreadable_row(store, "interviews", candidate.id, 1)
        with pytest.raises(VersionUnreadable):
            interviews.read_interview(store, candidate.id, 1)
        with pytest.raises(VersionNotFound):
            interviews.read_interview(store, candidate.id, 3)
        with pytest.raises(NoneReadable):
            interviews.read_interview(store, candidate.id)
        assert interviews.interview_versions(store, candidate.id) == [(1, None)]

    def test_notices_say_what_is_true_today(self, store):
        candidate = a_candidate(store)
        store.remember_interview(candidate.id, Interview(candidate_id=candidate.id))
        an_unreadable_row(store, "interviews", candidate.id, 2)
        an_unreadable_row(store, "research", candidate.id, 1)
        shown = interviews.read_interview(store, candidate.id)
        newest = interviews.read_notices(store, candidate.id, shown, newest=True)
        assert RESEARCH_UNREADABLE in newest
        assert any("version(s) 2 are stored but will not read" in one for one in newest)
        older = interviews.read_notices(store, candidate.id, shown, newest=False)
        assert not any("version(s) 2" in one for one in older)
        assert interviews.with_notices(store, candidate.id, shown, newest=True).notices == newest
        assert store.interview_for(candidate.id).notices == [], "the stored document is left as it was run"

    def test_a_stored_notice_is_said_once(self, store):
        candidate = a_candidate(store)
        an_unreadable_row(store, "research", candidate.id, 1)
        run = interviews.run_interview(store, candidate, confirmed=True, interviewer=an_interviewer())
        assert run.notices.count(RESEARCH_UNREADABLE) == 1


class TestProfiles:
    DESCRIPTION = "Layla Haddad, computer vision lead at Careem"

    @pytest.fixture
    def searches(self, monkeypatch):
        calls: list[str] = []

        def build(description, **_kwargs):
            calls.append(description)
            return built("p-1", "Layla Haddad")

        monkeypatch.setattr(profiles, "why_no_profile", lambda: "")
        monkeypatch.setattr(profiles, "profile_id", lambda _description: "p-1")
        monkeypatch.setattr(profiles, "build_profile", build)
        return calls

    def test_not_configured_is_refused_before_searching(self, store, monkeypatch):
        monkeypatch.setattr(profiles, "why_no_profile", lambda: "Searching the web needs TAVILY_API_KEY.")
        monkeypatch.setattr(profiles, "build_profile", lambda *a, **k: pytest.fail("searched anyway"))
        with pytest.raises(NotConfigured, match="TAVILY_API_KEY"):
            profiles.profile_from_description(store, self.DESCRIPTION)

    def test_built_once_then_served_from_the_store_unless_refreshed(self, store, searches):
        first = profiles.profile_from_description(store, self.DESCRIPTION)
        again = profiles.profile_from_description(store, self.DESCRIPTION)
        assert (first.already, again.already) == (False, True)
        assert again.candidate.id == first.candidate.id
        assert len(searches) == 1
        assert store.get("p-1") is not None
        assert not profiles.profile_from_description(store, self.DESCRIPTION, refresh=True).already
        assert len(searches) == 2


@dataclass
class StubExtractor:
    by_stem: dict[str, ExtractedCV] = field(default_factory=dict)
    name: str = "stub"
    seen: list[Path] = field(default_factory=list)

    def extract(self, doc: PdfDocument) -> ExtractedCV:
        self.seen.append(doc.path)
        return self.by_stem.get(doc.path.stem, make_cv(full_name=doc.path.stem))


def a_pdf_bytes(tmp_path: Path, text: str) -> bytes:
    path = tmp_path / f"{abs(hash(text))}.pdf"
    page = canvas.Canvas(str(path))
    for offset, line in enumerate(
        [
            f"{text} - curriculum vitae",
            "Massachusetts Institute of Technology, BSc Computer Science, 2018",
            "Experience: Software Engineer at Acme, 2019 to 2024, data pipelines and tooling.",
            "Skills: Python, SQL, Postgres, Docker, Kubernetes. Languages: English.",
            "Additional detail so the page clears the sparse-text-layer threshold.",
        ]
    ):
        page.drawString(40, 800 - 14 * offset, line)
    page.save()
    return path.read_bytes()


class TestIngestingUploads:
    def test_an_upload_is_recorded_as_one_and_its_original_kept(self, store, tmp_path):
        data = a_pdf_bytes(tmp_path, "Cora Chen")
        [result] = ingest_uploads(store, [Upload.of_bytes("cora.pdf", data)], extractor=StubExtractor())
        assert result.ok
        assert result.candidate.source_path == "upload:cora.pdf"
        kept = store.original(result.candidate.id)
        assert kept is not None and kept.read_bytes() == data

    def test_a_cover_letter_sent_with_a_cv_is_attached_to_it(self, store, tmp_path):
        extractor = StubExtractor(by_stem={"cover_letter": make_cv(document_kind=DocumentKind.cover_letter)})
        results = ingest_uploads(
            store,
            [
                Upload.of_bytes("cora.pdf", a_pdf_bytes(tmp_path, "Cora Chen")),
                Upload.of_bytes("cover_letter.pdf", a_pdf_bytes(tmp_path, "Dear hiring manager")),
            ],
            extractor=extractor,
        )
        candidate = next(one.candidate for one in results if one.candidate)
        assert [one.filename for one in store.documents_for(candidate.id)] == ["cover_letter.pdf"]

    def test_two_uploads_under_one_name_are_both_ingested(self, store, tmp_path):
        results = ingest_uploads(
            store,
            [
                Upload.of_bytes("cv.pdf", a_pdf_bytes(tmp_path, "Cora Chen")),
                Upload.of_bytes("cv.pdf", a_pdf_bytes(tmp_path, "Dana Diaz")),
            ],
            extractor=StubExtractor(),
        )
        assert len({one.path for one in results}) == 2
        assert store.count() == 2

    def test_a_writer_that_refuses_leaves_nothing_behind(self, store):
        scratch: list[Path] = []

        def refuse(target: Path) -> None:
            scratch.append(target.parent.parent)
            raise OSError("disk full")

        with pytest.raises(OSError, match="disk full"):
            ingest_uploads(store, [Upload("cora.pdf", refuse)], extractor=StubExtractor())
        assert not scratch[0].exists()
        assert store.count() == 0
