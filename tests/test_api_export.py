"""GET /candidates.csv: the same search as GET /candidates, as the table's columns."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvscan.api import app, get_settings, get_store
from cvscan.scoring import Scorer
from cvscan.services.listing import TABLE_COLUMNS as COLUMNS
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_role


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    store = Store(tmp_path / "export.db")
    for index, (name, employer) in enumerate(
        [("Ada", "Globex"), ("Grace", "Initech"), ("=HYPERLINK(1)", "Hooli"), ("Linus", "Globex")]
    ):
        store.upsert(
            Scorer(today=TODAY).build(
                candidate_id=f"c{index}",
                source_path=f"/cvs/private/{index}.pdf",
                cv=make_cv(
                    full_name=name,
                    email=f"{index}@example.com",
                    skills=["Python", "Go"],
                    experience=[make_role(employer=employer, start=f"20{10 + index}-01", end="present")],
                ),
            )
        )
    store.add_tags("c0", ["shortlist"])
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def table(response) -> list[dict[str, str]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(response.text)))


def test_the_header_is_the_table_columns(client):
    response = client.get("/candidates.csv")
    assert response.text.splitlines()[0].split(",") == list(COLUMNS)


def test_it_is_the_page_the_list_shows(client):
    params = {"employer": "Globex", "limit": 1, "offset": 1, "sort": "name"}
    listed = client.get("/candidates", params=params).json()["items"]
    assert [one["name"] for one in table(client.get("/candidates.csv", params=params))] == [
        one["display_name"] for one in listed
    ]


def test_cells_say_what_the_record_says(client):
    found = {one["name"]: one for one in table(client.get("/candidates.csv"))}
    ada = found["Ada"]
    assert ada["employer"] == "Globex"
    assert ada["tags"] == "shortlist"
    assert ada["skills"] == "Python, Go"
    assert ada["email"] == "0@example.com"
    # The file's name, never the directories it sits in on the server.
    assert ada["source"] == "0.pdf"
    # An unranked institution leaves the cell empty rather than writing "None".
    assert "None" not in client.get("/candidates.csv").text


def test_a_cell_a_spreadsheet_would_run_is_written_as_text(client):
    names = [one["name"] for one in table(client.get("/candidates.csv"))]
    assert "'=HYPERLINK(1)" in names
    assert "=HYPERLINK(1)" not in names


def test_the_table_rows_are_the_csv_columns(client):
    params = {"employer": "Globex", "sort": "name"}
    body = client.get("/table", params=params).json()
    assert body["columns"] == list(COLUMNS)
    assert body["total"] == 2
    assert [one["name"] for one in body["rows"]] == ["Ada", "Linus"]
    assert len(body["ids"]) == 2
