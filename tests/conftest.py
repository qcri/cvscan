from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from cvscan.extract import reset_capabilities
from cvscan.models import DegreeLevel, Education, ExperienceItem, ExtractedCV, Seniority
from cvscan.pdf import PdfDocument
from cvscan.scoring import Scorer
from cvscan.store import Store

#: The ranking table the suite scores against. cvscan ships none (published rankings are licensed),
#: so the tests bring a small one naming only the institutions they use. Set in the environment, not
#: a fixture, so the subprocesses some tests start see it too.
RANKINGS = Path(__file__).parent / "data" / "university_ranks.tsv"
os.environ["CVSCAN_RANKINGS"] = str(RANKINGS)

#: Fixed "today" so date-derived scores are stable regardless of when the suite runs.
TODAY = date(2026, 1, 1)


@pytest.fixture(autouse=True)
def _no_outbound_lookups(monkeypatch):
    """No test reaches OpenAlex. Ingest asks for an h-index it cannot find on a research CV, and a
    suite that quietly depended on the network would be slow where there is none and wrong where
    there is."""
    from cvscan.scholar import LOOKUP_FLAG

    monkeypatch.setenv(LOOKUP_FLAG, "0")


@pytest.fixture(autouse=True)
def _forget_provider_capabilities():
    """Provider capabilities are learned once per endpoint and cached for the process.

    That is what we want in production and poison in a test suite, where every fake client
    shares one endpoint key, so each test starts from a clean slate.
    """
    reset_capabilities()
    yield
    reset_capabilities()


@pytest.fixture
def today() -> date:
    return TODAY


@pytest.fixture
def scorer() -> Scorer:
    return Scorer(today=TODAY)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "test.db")


def make_education(**overrides) -> Education:
    fields = {
        "institution": "Massachusetts Institute of Technology",
        "institution_country": "United States",
        "degree": "BSc Computer Science",
        "degree_level": DegreeLevel.bachelors,
        "gpa_value": 3.8,
        "gpa_scale": 4.0,
        "gpa_raw": "3.8/4.0",
        "end_year": 2018,
    }
    return Education(**(fields | overrides))


def make_role(**overrides) -> ExperienceItem:
    fields = {
        "employer": "Acme",
        "title": "Software Engineer",
        "seniority": Seniority.mid,
        "start": "2019-01",
        "end": "2024-01",
    }
    return ExperienceItem(**(fields | overrides))


def make_cv(**overrides) -> ExtractedCV:
    fields = {
        "full_name": "Test Candidate",
        "education": [make_education()],
        "experience": [make_role()],
        "skills": ["Python", "SQL"],
        "languages": ["English"],
    }
    return ExtractedCV(**(fields | overrides))


def make_doc(tmp_path: Path, name: str = "cv.pdf", text: str = "x" * 500, pages: int = 1) -> PdfDocument:
    path = tmp_path / name
    path.write_bytes(b"%PDF-1.4 stub")
    return PdfDocument(path=path, sha256=name.replace(".pdf", "") + "0" * 8, page_count=pages, text=text)


def science_role(cv, *, today=None):
    """The rung the shipped profiles place this CV at on a research ladder, or None."""
    from cvscan.models import is_research_role
    from cvscan.scoring import fitted_roles

    return next((role for role in fitted_roles(cv, today=today) if is_research_role(role)), None)


def engineering_role(candidate):
    """The rung the shipped profiles place this candidate at on the engineering ladder, or None."""
    from cvscan.models import is_research_role

    return next((role for role in candidate.fits_roles if not is_research_role(role)), None)
