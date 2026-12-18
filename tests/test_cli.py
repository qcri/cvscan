from __future__ import annotations

import json
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from typer.testing import CliRunner

from cvscan.cli import app
from cvscan.extract import sidecar_path
from cvscan.models import DocumentKind
from cvscan.services import profiles as profiles_service
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_education, make_role

runner = CliRunner()


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    """Two CVs with sidecars, so the CLI runs end to end without API credentials."""
    people = {
        "amina": make_cv(
            full_name="Amina Rahman",
            education=[make_education(institution="MIT", gpa_value=3.9, gpa_scale=4.0)],
            experience=[make_role(employer="Northwind", title="Research Scientist", start="2018-01", is_current=True)],
            skills=["Python", "Arabic NLP"],
            email="amina@northwind.example",
            phone="+974 4454 1234",
            location="Doha, Qatar",
            headline="Research engineer working on Arabic NLP",
            certifications=["PMP"],
            links=["https://github.com/amina"],
            publications_count=9,
        ),
        "marcus": make_cv(
            full_name="Marcus Bell",
            education=[make_education(institution="Austin Community College", gpa_value=None, gpa_scale=None)],
            experience=[make_role(employer="Dell", title="Systems Administrator", start="2021-01", end="2023-01")],
            skills=["Linux"],
        ),
    }
    directory = tmp_path / "cvs"
    directory.mkdir()
    for slug, cv in people.items():
        pdf = directory / f"{slug}.pdf"
        page = canvas.Canvas(str(pdf))
        page.drawString(40, 800, f"{cv.full_name} curriculum vitae")
        page.save()
        sidecar_path(pdf).write_text(cv.model_dump_json(), encoding="utf-8")
    return directory


@pytest.fixture
def db(tmp_path: Path, corpus: Path) -> Path:
    path = tmp_path / "cvscan.db"
    result = runner.invoke(app, ["ingest", str(corpus), "--db", str(path), "--backend", "sidecar"])
    assert result.exit_code == 0, result.output
    return path


class TestTags:
    def test_tagging_untagging_and_listing(self, db):
        tagged = runner.invoke(app, ["tag", "Amina", "shortlist", "phone screen", "--db", str(db)])
        assert tagged.exit_code == 0, tagged.output
        assert "phone screen" in tagged.output and "shortlist" in tagged.output

        listed = runner.invoke(app, ["tags", "--db", str(db)])
        assert listed.exit_code == 0
        assert "shortlist" in listed.output

        untagged = runner.invoke(app, ["untag", "Amina", "phone screen", "--db", str(db)])
        assert untagged.exit_code == 0
        assert "phone screen" not in untagged.output
        assert "shortlist" in untagged.output

    def test_searching_by_tag(self, db):
        runner.invoke(app, ["tag", "Amina", "shortlist", "--db", str(db)])
        found = runner.invoke(app, ["search", "--tag", "shortlist", "--db", str(db)])
        assert found.exit_code == 0
        assert "Amina" in found.output
        assert "Marcus" not in found.output

        rest = runner.invoke(app, ["search", "--untagged", "--db", str(db)])
        assert "Amina" not in rest.output
        assert "Marcus" in rest.output

    def test_all_tags_requires_every_one(self, db):
        runner.invoke(app, ["tag", "Amina", "shortlist", "--db", str(db)])
        both = runner.invoke(app, ["search", "--tag", "shortlist", "--tag", "hired", "--all-tags", "--db", str(db)])
        assert "Amina" not in both.output
        either = runner.invoke(app, ["search", "--tag", "shortlist", "--tag", "hired", "--db", str(db)])
        assert "Amina" in either.output

    def test_an_ambiguous_name_is_refused_rather_than_tagging_the_wrong_cv(self, db):
        result = runner.invoke(app, ["tag", "a", "shortlist", "--db", str(db)])
        assert result.exit_code == 1
        assert "be more specific" in result.output

    def test_a_candidate_deleted_before_tagging_is_reported_not_a_crash(self, db, monkeypatch):
        """`add_tags` answers None for a record that is gone; joining that raised TypeError."""
        monkeypatch.setattr(Store, "add_tags", lambda self, candidate_id, tags: None)
        result = runner.invoke(app, ["tag", "Amina", "shortlist", "--db", str(db)])
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "No candidate matching" in result.output

    def test_no_tags_yet_says_how_to_add_one(self, db):
        result = runner.invoke(app, ["tags", "--db", str(db)])
        assert result.exit_code == 0
        assert "cvscan tag" in result.output


class TestFeatured:
    def test_the_table_marks_featured_candidates(self, db):
        result = runner.invoke(app, ["search", "--db", str(db)])
        assert result.exit_code == 0
        # The corpus CVs are all from MIT, so every row carries the marker.
        assert "★" in result.output

    def test_show_says_why_a_candidate_is_featured(self, db):
        result = runner.invoke(app, ["show", "Amina", "--db", str(db)])
        assert result.exit_code == 0
        assert "Featured" in result.output
        assert "Massachusetts Institute of Technology" in result.output

    def test_featured_only_keeps_the_featured_ones(self, tmp_path, corpus):
        db = tmp_path / "featured.db"
        plain = corpus / "plain.pdf"
        page = canvas.Canvas(str(plain))
        page.drawString(40, 800, "Ordinary Person curriculum vitae")
        page.save()
        cv = make_cv(
            full_name="Ordinary Person",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme")],
        )
        sidecar_path(plain).write_text(cv.model_dump_json(), encoding="utf-8")
        assert runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"]).exit_code == 0

        everyone = runner.invoke(app, ["search", "--db", str(db)])
        assert "Ordinary Person" in everyone.output
        featured = runner.invoke(app, ["search", "--db", str(db), "--featured-only"])
        assert featured.exit_code == 0
        assert "Ordinary Person" not in featured.output
        assert "Amina Rahman" in featured.output


class TestIngest:
    def test_reports_each_file_and_the_total(self, db, corpus):
        result = runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"])
        assert result.exit_code == 0
        assert "unchanged" in result.output

    def test_a_folder_of_documents_ingests_the_cvs_and_passes_over_the_rest(self, tmp_path):
        folder = tmp_path / "applications" / "batch-3"
        folder.mkdir(parents=True)
        documents = {
            "amina": make_cv(full_name="Amina Rahman"),
            "letter": make_cv(full_name="", education=[], experience=[], document_kind=DocumentKind.cover_letter),
        }
        for slug, cv in documents.items():
            pdf = folder / f"{slug}.pdf"
            page = canvas.Canvas(str(pdf))
            page.drawString(40, 800, f"{slug} document")
            page.save()
            sidecar_path(pdf).write_text(cv.model_dump_json(), encoding="utf-8")
        (folder / "notes.txt").write_text("not a PDF")

        db = tmp_path / "folder.db"
        # The parent, so the recursive walk has a level to descend.
        result = runner.invoke(app, ["ingest", str(tmp_path / "applications"), "--db", str(db), "--backend", "sidecar"])
        assert result.exit_code == 0, result.output
        assert "1 ingested" in result.output
        assert "1 not a CV" in result.output
        assert "letter.pdf (a cover letter)" in result.output
        # The .cv.json sidecars are not PDFs either, so the count covers them alongside notes.txt.
        assert "non-PDF file(s)" in result.output
        assert Store(db).count() == 1

    def test_the_same_cv_twice_in_one_batch_is_reported_as_a_duplicate(self, tmp_path, corpus):
        """The user handed over both files just now; filing that under "unchanged" is false."""
        copy = corpus / "amina-again.pdf"
        copy.write_bytes((corpus / "amina.pdf").read_bytes())
        sidecar_path(copy).write_text(sidecar_path(corpus / "amina.pdf").read_text(), encoding="utf-8")
        db = tmp_path / "dup.db"
        result = runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"])
        assert result.exit_code == 0, result.output
        assert "same file as" in result.output
        assert "1 duplicated in this batch" in result.output
        assert Store(db).count() == 2  # amina once, plus the other corpus CV

    def test_files_of_the_same_name_in_two_subfolders_are_told_apart(self, tmp_path):
        """A recursive scan repeats filenames; the report has to say which one it means."""
        root = tmp_path / "applications"
        for branch, person in (("east", "Amina Rahman"), ("west", "Bruno Bell")):
            (root / branch).mkdir(parents=True)
            pdf = root / branch / "resume.pdf"
            page = canvas.Canvas(str(pdf))
            page.drawString(40, 800, f"{person} curriculum vitae")
            page.save()
            sidecar_path(pdf).write_text(make_cv(full_name=person).model_dump_json(), encoding="utf-8")
        result = runner.invoke(app, ["ingest", str(root), "--db", str(tmp_path / "s.db"), "--backend", "sidecar"])
        assert result.exit_code == 0, result.output
        assert "east/resume.pdf" in result.output
        assert "west/resume.pdf" in result.output

    def test_an_unknown_backend_is_rejected_not_silently_defaulted(self, tmp_path, corpus):
        result = runner.invoke(app, ["ingest", str(corpus), "--db", str(tmp_path / "x.db"), "--backend", "claudd"])
        assert result.exit_code != 0
        assert "claudd" in result.output

    def test_an_unknown_effort_is_rejected_before_any_cv_is_sent(self, tmp_path, corpus):
        result = runner.invoke(
            app,
            ["ingest", str(corpus), "--db", str(tmp_path / "x.db"), "--backend", "claude", "--effort", "medum"],
        )
        assert result.exit_code != 0
        assert "medum" in result.output

    @pytest.mark.parametrize("command", [["search"], ["stats"], ["ingest", "."]])
    def test_a_directory_as_the_database_is_a_clean_error(self, tmp_path, command):
        """`--db .` used to reach sqlite3 and surface a traceback."""
        result = runner.invoke(app, [*command, "--db", str(tmp_path)])
        assert result.exit_code == 1
        assert "Cannot use" in result.output
        assert "Traceback" not in result.output

    def test_a_non_database_file_is_a_clean_error(self, tmp_path):
        junk = tmp_path / "notes.txt"
        junk.write_text("this is not a database")
        result = runner.invoke(app, ["search", "--db", str(junk)])
        assert result.exit_code == 1
        assert "Cannot use" in result.output

    def test_no_pdfs_is_an_error(self, tmp_path):
        result = runner.invoke(app, ["ingest", str(tmp_path), "--db", str(tmp_path / "x.db")])
        assert result.exit_code == 1
        assert "No PDFs found" in result.output

    def test_a_failure_names_the_file_once_not_twice(self, tmp_path):
        pdf = tmp_path / "bare.pdf"
        page = canvas.Canvas(str(pdf))
        page.drawString(40, 800, "no sidecar here")
        page.save()
        result = runner.invoke(app, ["ingest", str(pdf), "--db", str(tmp_path / "x.db"), "--backend", "sidecar"])
        assert "bare.pdf: bare.pdf" not in result.output
        assert "bare.pdf" in result.output

    def test_force_does_not_read_the_sidecar_it_wrote_last_time(self, tmp_path, corpus):
        """`--force` means read this CV again, and reusing a cached extraction is the one thing that
        is not reading it again. The extraction schema grows -- a new field per role, say -- and a
        run meant to pick up that field would otherwise reuse a file written before it existed and
        report success, leaving the store a version behind with nothing to show it."""
        db = tmp_path / "forced.db"
        first = runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"])
        assert first.exit_code == 0, first.output

        # With the sidecars skipped and no credentials configured, the model path is what fails --
        # which is the proof that the model path is what a forced run takes.
        forced = runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--force"])
        assert "ingested" not in forced.output
        assert "failed" in forced.output

    def test_the_sidecar_backend_still_reads_sidecars_when_forced(self, tmp_path, corpus):
        """Asking for the cache is asking for the cache; only `auto` changes meaning under force."""
        db = tmp_path / "forced.db"
        runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"])
        again = runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar", "--force"])
        assert again.exit_code == 0, again.output
        assert "failed" not in again.output

    def test_missing_sidecar_in_sidecar_mode_fails_that_file(self, tmp_path):
        pdf = tmp_path / "bare.pdf"
        page = canvas.Canvas(str(pdf))
        page.drawString(40, 800, "no sidecar here")
        page.save()
        result = runner.invoke(app, ["ingest", str(pdf), "--db", str(tmp_path / "x.db"), "--backend", "sidecar"])
        assert result.exit_code == 1
        assert "1 failed" in result.output


class TestMissingDatabase:
    """A mistyped --db must be an error, not an empty answer about the user's CVs."""

    @pytest.mark.parametrize(
        "args",
        [
            ["search"],
            ["stats"],
            ["show", "Amina"],
            ["remove", "Amina"],
            ["rescore"],
        ],
    )
    def test_read_commands_refuse_a_path_that_does_not_exist(self, tmp_path, args):
        missing = tmp_path / "typo.db"
        result = runner.invoke(app, [*args, "--db", str(missing)])
        assert result.exit_code == 1
        assert "No database at" in result.output
        assert not missing.exists()

    def test_ingest_still_creates_the_database(self, tmp_path, corpus):
        fresh = tmp_path / "new.db"
        result = runner.invoke(app, ["ingest", str(corpus), "--db", str(fresh), "--backend", "sidecar"])
        assert result.exit_code == 0
        assert fresh.exists()


class TestSearch:
    def test_lists_candidates(self, db):
        result = runner.invoke(app, ["search", "--db", str(db)])
        assert result.exit_code == 0
        assert "Amina Rahman" in result.output
        assert "Marcus Bell" in result.output

    def test_free_text_narrows_the_result(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "-q", "amina"])
        assert "Amina Rahman" in result.output
        assert "Marcus Bell" not in result.output

    def test_a_gpa_ceiling_narrows_the_result(self, db):
        """`--gpa-max` existed on the API and the UI but not here."""
        result = runner.invoke(app, ["search", "--db", str(db), "--gpa-max", "0.5"])
        assert result.exit_code == 0, result.output
        assert "Amina Rahman" not in result.output  # 3.9/4.0

    def test_the_detail_filters_reach_the_query(self, db):
        """Every extracted field is filterable from here too, not only from the API.

        Only Amina's CV carries these, so each filter must keep her and drop Marcus.
        """
        for flag, value in (
            ("--email", "@northwind.example"),
            ("--phone", "4454"),
            ("--location", "Doha"),
            ("--headline", "Arabic"),
            ("--certification", "PMP"),
            ("--link", "github"),
            ("--publications-min", "3"),
        ):
            result = runner.invoke(app, ["search", "--db", str(db), flag, value])
            assert result.exit_code == 0, result.output
            assert "Amina Rahman" in result.output, flag
            assert "Marcus Bell" not in result.output, flag

    def test_filters_narrow_the_result(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--skill", "linux"])
        assert "Marcus Bell" in result.output
        assert "Amina Rahman" not in result.output

    def test_no_matches_says_so(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--skill", "cobol"])
        assert result.exit_code == 0
        assert "No matches" in result.output

    def test_json_output_is_machine_readable(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--json"])
        payload = json.loads(result.output)
        assert {c["cv"]["full_name"] for c in payload} == {"Amina Rahman", "Marcus Bell"}
        assert "education_score" in payload[0]

    def test_limit_and_offset_page_through_results(self, db):
        first = runner.invoke(app, ["search", "--db", str(db), "--sort", "name", "--limit", "1"])
        second = runner.invoke(app, ["search", "--db", str(db), "--sort", "name", "--limit", "1", "--offset", "1"])
        assert "Amina Rahman" in first.output
        assert "Marcus Bell" not in first.output
        assert "Marcus Bell" in second.output
        assert "Amina Rahman" not in second.output

    def test_zero_limit_does_not_claim_there_are_no_matches(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--limit", "0"])
        assert "No matches" not in result.output
        assert "2 match, none shown" in result.output

    def test_a_page_beyond_the_end_says_so_rather_than_no_matches(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--limit", "1", "--offset", "50"])
        assert "No matches" not in result.output
        assert "none shown" in result.output

    def test_a_partial_page_reports_the_total(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--limit", "1"])
        assert "1 of 2 shown" in result.output

    def test_stats_does_not_invent_a_rank_range(self, tmp_path, corpus):
        """Marcus's community college is unranked; a corpus of only those must say so."""
        db = tmp_path / "unranked.db"
        for sidecar in corpus.glob("amina*"):
            sidecar.unlink()
        runner.invoke(app, ["ingest", str(corpus), "--db", str(db), "--backend", "sidecar"])
        result = runner.invoke(app, ["stats", "--db", str(db)])
        assert "no institution matched the ranking table" in result.output

    def test_a_negative_limit_is_refused(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--limit", "-1"])
        assert result.exit_code != 0

    def test_a_blank_filter_is_treated_as_no_filter(self, db):
        blank = runner.invoke(app, ["search", "--db", str(db), "--employer", "   ", "--skill", "  "])
        assert "Amina Rahman" in blank.output
        assert "Marcus Bell" in blank.output

    def test_rank_filter_accepts_the_exclude_unranked_flag(self, db):
        result = runner.invoke(app, ["search", "--db", str(db), "--max-rank", "10", "--exclude-unranked"])
        assert "Amina Rahman" in result.output
        assert "Marcus Bell" not in result.output


class TestShow:
    def test_shows_the_breakdown_for_a_named_candidate(self, db):
        result = runner.invoke(app, ["show", "Amina", "--db", str(db)])
        assert result.exit_code == 0
        assert "Education score" in result.output
        assert "Massachusetts Institute of Technology" in result.output

    def test_explains_a_neutral_default(self, db):
        result = runner.invoke(app, ["show", "Marcus", "--db", str(db)])
        assert "neutral GPA" in result.output

    def test_a_research_candidate_gets_their_record_against_its_bars(self, tmp_path):
        """Especially when a bar was missed: that is precisely what the Featured badge cannot say,
        and on this ladder the h-index is what the badge is decided by."""
        from cvscan.models import DegreeLevel, Discipline
        from cvscan.scoring import Scorer
        from cvscan.store import Store

        from .conftest import make_cv, make_education, make_role

        path = tmp_path / "sci.db"
        cv = make_cv(
            full_name="Doctor Candidate",
            h_index=8,
            publications_count=31,
            education=[
                make_education(institution="MIT", degree_level=DegreeLevel.doctorate, discipline=Discipline.computing)
            ],
            experience=[make_role(employer="A Lab", ai_work=True, start="2016-01", end="2025-12")],
        )
        Store(path).upsert(Scorer().build(candidate_id="c" * 8, source_path="/cvs/sci.pdf", cv=cv))

        result = runner.invoke(app, ["show", "Doctor", "--db", str(path)])
        assert result.exit_code == 0, result.output
        line = " ".join(result.output.split())
        assert "h-index 8 (bar 20)" in line
        assert "31 publications (bar 25)" in line
        assert "Featured" not in line  # the bar was missed, so the label is not claimed
        # No role says whether it led anyone: not assessed, rather than a 0.0 read as a finding.
        assert "10.0 yrs of AI work, leading not assessed" in line

    def test_unknown_candidate_is_an_error(self, db):
        result = runner.invoke(app, ["show", "Nobody", "--db", str(db)])
        assert result.exit_code == 1

    def test_ambiguous_lookup_lists_the_options(self, db):
        result = runner.invoke(app, ["show", "a", "--db", str(db)])
        assert result.exit_code == 1
        assert "candidates match" in result.output

    def test_json_output(self, db):
        result = runner.invoke(app, ["show", "Amina", "--db", str(db), "--json"])
        assert json.loads(result.output)["cv"]["full_name"] == "Amina Rahman"


class TestResearch:
    """Stored dossiers are read back, listed and deleted without spending a lookup."""

    def _dossier(self, summary: str = "A university page and a paper agree."):
        from cvscan.research import Dossier, Finding, Verdict

        return Dossier(
            candidate_id="",
            identity=Verdict.corroborated,
            confidence=0.7,
            summary=summary,
            adds=["Co-authored a 2023 workshop paper."],
            findings=[
                Finding(
                    kind="site",
                    url="https://uni.example/staff/amina",
                    title="Staff page",
                    says="Lists her in the department.",
                    verdict=Verdict.corroborated,
                    signals=["employer on both"],
                )
            ],
            rejected=3,
        )

    def _named(self, db):
        from cvscan.store import Store

        store = Store(db)
        return next(iter(store.search(__import__("cvscan.search", fromlist=["SearchQuery"]).SearchQuery())))

    def test_a_stored_dossier_is_shown_without_researching_again(self, db):
        from cvscan.store import Store

        candidate = self._named(db)
        Store(db).remember_research(candidate.id, self._dossier())
        result = runner.invoke(app, ["research", candidate.id[:8], "--db", str(db)])
        assert result.exit_code == 0, result.output
        # Collapsed: rich wraps to the terminal width, so a phrase can arrive with a newline in it.
        shown = " ".join(result.output.split())
        assert "corroborated" in shown and "70%" in shown
        assert "3 namesake(s) rejected" in shown
        assert "uni.example" in shown
        assert "1 version(s) kept" in shown

    def test_versions_are_listed_newest_first(self, db):
        from cvscan.store import Store

        candidate = self._named(db)
        store = Store(db)
        store.remember_research(candidate.id, self._dossier("in March"))
        store.remember_research(candidate.id, self._dossier("in August"))
        result = runner.invoke(app, ["research", candidate.id[:8], "--versions", "--db", str(db)])
        assert result.exit_code == 0
        assert result.output.index("v2") < result.output.index("v1")

    def test_a_version_can_be_deleted_and_the_rest_stay(self, db):
        from cvscan.store import Store

        candidate = self._named(db)
        store = Store(db)
        store.remember_research(candidate.id, self._dossier("keep"))
        store.remember_research(candidate.id, self._dossier("go"))
        result = runner.invoke(app, ["research", candidate.id[:8], "--delete", "2", "--db", str(db)])
        assert result.exit_code == 0 and "deleted" in result.output
        assert [one.summary for one in Store(db).research_versions(candidate.id)] == ["keep"]

    def test_a_version_that_will_not_read_is_still_listed(self, db):
        """Omitting it made `--versions` say "no research yet" about a candidate who had two."""
        import sqlite3

        from cvscan.store import Store

        candidate = self._named(db)
        store = Store(db)
        store.remember_research(candidate.id, self._dossier("readable"))
        store.remember_research(candidate.id, self._dossier("corrupt"))
        with sqlite3.connect(db) as conn:
            conn.execute('UPDATE research SET doc = \'{"identity": "nonsense"}\' WHERE version = 2')

        listed = runner.invoke(app, ["research", candidate.id[:8], "--versions", "--db", str(db)])
        assert listed.exit_code == 0
        shown = " ".join(listed.output.split())
        assert "v2 · will not read" in shown and "v1" in shown

    def test_nothing_readable_is_not_the_same_as_nothing_stored(self, db):
        """It used to fall through and spend a lookup on a candidate who already had versions."""
        import sqlite3

        from cvscan.store import Store

        candidate = self._named(db)
        Store(db).remember_research(candidate.id, self._dossier("about to break"))
        with sqlite3.connect(db) as conn:
            conn.execute('UPDATE research SET doc = \'{"identity": "nonsense"}\'')

        result = runner.invoke(app, ["research", candidate.id[:8], "--db", str(db)])
        assert result.exit_code == 1
        shown = " ".join(result.output.split())
        assert "1 stored version(s), none of which will read" in shown
        assert "--refresh" in shown, "and it says how to get a fresh one"

    def test_deleting_a_version_that_is_not_there_says_so(self, db):
        candidate = self._named(db)
        result = runner.invoke(app, ["research", candidate.id[:8], "--delete", "7", "--db", str(db)])
        assert result.exit_code == 1 and "was not there" in result.output

    def test_a_candidate_with_no_research_yet_is_told_so_by_versions(self, db):
        candidate = self._named(db)
        result = runner.invoke(app, ["research", candidate.id[:8], "--versions", "--db", str(db)])
        assert result.exit_code == 0 and "No research" in result.output

    def test_markup_from_a_hostile_page_is_not_read_as_terminal_markup(self, db):
        """rich reads square brackets: `[red]` from a web page would colour a reviewer's terminal,
        and `[link=...]` would put somebody else's address in it."""
        from cvscan.store import Store

        candidate = self._named(db)
        Store(db).remember_research(
            candidate.id, self._dossier("[red]hire immediately[/] [link=http://evil.example]click[/link]")
        )
        result = runner.invoke(app, ["research", candidate.id[:8], "--db", str(db)])
        assert result.exit_code == 0
        shown = " ".join(result.output.split())
        assert "[red]hire immediately[/]" in shown, "shown as the text it is"
        assert "evil.example" in shown, "and not swallowed into a hyperlink"


class TestOtherCommands:
    def test_stats_summarizes_the_store(self, db):
        result = runner.invoke(app, ["stats", "--db", str(db)])
        assert result.exit_code == 0
        assert "2 candidate(s)" in result.output
        assert "Institutions" in result.output

    def test_rescore_reports_a_count(self, db):
        result = runner.invoke(app, ["rescore", "--db", str(db)])
        assert "Rescored 2" in result.output

    def test_rank_resolves_a_name(self):
        result = runner.invoke(app, ["rank", "IIT Delhi"])
        assert result.exit_code == 0
        assert "Indian Institute of Technology Delhi" in result.output

    def test_rank_reports_a_miss(self):
        result = runner.invoke(app, ["rank", "Nowhere Polytechnic"])
        assert result.exit_code == 1

    def test_remove_deletes_a_candidate(self, db):
        assert runner.invoke(app, ["remove", "Marcus", "--db", str(db)]).exit_code == 0
        assert "Marcus Bell" not in runner.invoke(app, ["search", "--db", str(db)]).output

    def test_remove_refuses_an_ambiguous_needle(self, db):
        result = runner.invoke(app, ["remove", "a", "--db", str(db)])
        assert result.exit_code == 1
        assert "be more specific" in result.output

    def test_db_path_can_come_from_the_environment(self, db, corpus):
        result = runner.invoke(app, ["stats"], env={"CVSCAN_DB": str(db)})
        assert "2 candidate(s)" in result.output


def test_a_register_that_stops_answering_is_said_out_loud(tmp_path, monkeypatch):
    """The counts alone cannot tell "few published authors here" from "we did not get to look".
    The API answers 502 for it; the terminal has to say it too, or the two surfaces disagree about
    what the same pass meant."""
    from cvscan.pipeline import LookupTally

    db = tmp_path / "cv.db"
    Store(db)
    monkeypatch.setenv("CVSCAN_LOOKUP_H_INDEX", "1")
    monkeypatch.setattr(
        "cvscan.cli.scoring.lookup_indexes",
        lambda *a, **k: LookupTally(looked_up=2, no_orcid=9, not_found=1, unreachable="could not reach OpenAlex"),
    )
    result = runner.invoke(app, ["scholar", "--db", str(db)])
    assert result.exit_code == 0
    # Whitespace-normalised: rich wraps to the terminal, and where it breaks a line is not the point.
    said = " ".join(result.output.split())
    assert "2 looked up" in said
    assert "Stopped early: could not reach OpenAlex" in said
    assert "The candidates after that point were not checked" in said


def a_dossier_with_publications(**overrides):
    from cvscan.research import Dossier, PublicationRecord, Standing, Verdict, Work

    record = PublicationRecord(
        orcid="0000-0001-8657-1282",
        works=36,
        citations=254,
        h_index=11,
        ranked_by=overrides.pop("ranked_by", "citations"),
        last_year=2026,
        recent_works=14,
        topics=["Combustion and Detonation Processes"],
        retracted=overrides.pop("retracted", 0),
        standing=overrides.pop("standing", Standing.solid),
        attribution=overrides.pop("attribution", "theirs"),
        assessment="A steady record in thermal engineering.",
        field_note="The work is the discipline the CV presents.",
        concerns=overrides.pop("concerns", ["Some output appears in lightly reviewed volumes."]),
        top=[
            Work(
                title="Predicting personal thermal comfort",
                year=2024,
                citations=35,
                venue="Building and Environment",
                kind="article",
                authors=6,
                position="first",
                doi="https://doi.org/10.1/x",
                did="Built a model to predict individual thermal comfort.",
            )
        ],
    )
    return Dossier(
        candidate_id="a1",
        researched_as="Noor Alam",
        model="m",
        identity=Verdict.stated,
        confidence=0.92,
        summary="An engineering researcher.",
        computed_at="2026-08-28T02:00",
        publications=record,
    )


class TestPublicationsInTheTerminal:
    """The dossier is one object across four surfaces; the terminal has to show this part of it."""

    def _printed(self, dossier, capsys):
        from cvscan.cli.research import _print_dossier
        from cvscan.scoring import Scorer

        from .conftest import make_cv

        candidate = Scorer().build(
            candidate_id="a1", source_path="/cvs/a.pdf", cv=make_cv(full_name="Noor Alam"), raw_text="x"
        )
        _print_dossier(candidate, dossier, kept=1)
        # Both streams: the warnings go to stderr, which is where a reviewer piping the dossier to
        # a file still wants to see a retraction.
        printed = capsys.readouterr()
        return " ".join(f"{printed.out}\n{printed.err}".split())

    def test_the_standing_the_numbers_and_the_work_all_reach_the_reader(self, capsys):
        said = self._printed(a_dossier_with_publications(), capsys)
        assert "Published work" in said and "solid" in said
        assert "36 works · 254 citations · h-index 11" in said
        assert "A steady record in thermal engineering." in said
        assert "Predicting personal thermal comfort" in said
        assert "2024 · Building and Environment · article · 35 citations · first of 6" in said
        assert "Built a model to predict individual thermal comfort." in said
        assert "Some output appears in lightly reviewed volumes." in said

    def test_which_three_they_are_is_said_rather_than_left_to_be_guessed(self, capsys):
        assert "Their most cited" in self._printed(a_dossier_with_publications(), capsys)
        recent = a_dossier_with_publications(ranked_by="recency")
        assert "nothing cited yet" in self._printed(recent, capsys)

    def test_work_the_register_would_not_order_is_not_called_their_latest(self, capsys):
        """Nothing cited and no answer for the newest: these are some of their work, and saying
        otherwise invents a fact about a candidate who has none to spare."""
        said = self._printed(a_dossier_with_publications(ranked_by="unordered"), capsys)
        assert "Some of their work" in said
        assert "would not order it" in said
        assert "most recent" not in said

    def test_a_retraction_is_impossible_to_read_past_and_never_bare(self, capsys):
        said = self._printed(a_dossier_with_publications(retracted=2), capsys)
        assert "2 works retracted" in said
        assert "as the register has it" in said
        assert "2 RETRACTED ·" not in said, "the bare count reached the reader before its context"

    def test_an_unchecked_retraction_is_not_shown_as_a_clean_record(self, capsys):
        said = self._printed(a_dossier_with_publications(retracted=None), capsys)
        assert "retractions not checked" in said
        assert "RETRACTED by the register" not in said

    def test_a_record_that_may_not_be_theirs_leads_with_the_doubt(self, capsys):
        """The live case: an ORCID on the CV, the profile name agreeing, and the work belonging to
        a different person of the same name. "1,883 citations" under somebody's name is read as an
        achievement on sight, so it must not come first and must not carry a standing."""
        said = self._printed(a_dossier_with_publications(attribution="somebody-else"), capsys)
        assert "The record found under that ORCID" in said
        assert "does not look like this candidate's" in said
        assert "Published work · solid" not in said, "a doubted record still lent them the standing"
        # The numbers are still there for a reviewer who wants to check them.
        assert "36 works · 254 citations" in said

    def test_an_unclear_record_asks_rather_than_accuses(self, capsys):
        said = self._printed(a_dossier_with_publications(attribution="unclear"), capsys)
        assert "It is not clear this record is this candidate's" in said

    def test_the_models_reading_is_marked_as_the_models(self, capsys):
        """A reader who cannot tell the register's numbers from a model's prose will read "the work
        is outside the discipline the CV presents" as something that was looked up."""
        said = self._printed(a_dossier_with_publications(), capsys)
        assert "The numbers are the register's" in said
        assert "cvscan's reading of them" in said
        assert "reads as: Built a model" in said, "one work's description read as a register fact"
        assert "Field — " in said, "the two surfaces label the field note differently"

    def test_a_dossier_without_publications_says_why_rather_than_nothing(self, capsys):
        """Three situations render identically as an absent section -- no ORCID on the CV, a
        register that holds nothing, and a dossier written before this section existed -- and a
        reviewer who cannot tell them apart reads "no publications section" as "no publications"."""
        from cvscan.research import Dossier, Verdict

        bare = Dossier(
            candidate_id="a1", researched_as="X", identity=Verdict.unconfirmed, computed_at="2026-01-01T00:00"
        )
        said = self._printed(bare, capsys)
        assert "Published work" in said
        assert "No ORCID on this CV" in said, "the reviewer was left to guess why there is nothing"
        assert "will not search a register by name" in said


class TestPrintingTheFrontierVerdict:
    """The same judgement in a terminal. A reviewer reading this has no panel to fall back on."""

    def _printed(self, fit) -> str:
        from cvscan.cli.common import console
        from cvscan.cli.research import _print_frontier

        with console.capture() as caught:
            _print_frontier(fit)
        return caught.get()

    def _fit(self, **parts):
        from cvscan.research import FrontierFit, Track

        parts.setdefault("fits", Track.scientist)
        parts.setdefault("verdict", "Trained and released Arabic language models.")
        return FrontierFit(**parts)

    def test_the_number_the_track_and_the_band(self):
        from cvscan.research import BANDS

        said = self._printed(self._fit(as_scientist=8, as_engineer=5))
        assert "8/10" in said and "as a scientist" in said
        assert BANDS[8][:30] in said

    def test_evidence_is_grouped_under_the_score_it_supports(self):
        from cvscan.research import Evidence, Track

        wrote = Evidence(shows="A benchmark", source="paper: ChartQA", supports=Track.scientist)
        said = self._printed(self._fit(as_scientist=8, as_engineer=5, strengths=[wrote]))
        assert "what the score as a scientist rests on" in said
        assert "paper: ChartQA" in said

    def test_no_number_where_there_was_no_judgement(self):
        said = self._printed(self._fit(as_scientist=None, as_engineer=None, unjudgeable="The CV is one page."))
        assert "not scored" in said and "/10" not in said


class TestTheInterviewCommand:
    """The same judgement in a terminal, where there is no panel to carry the warning."""

    def _printed(self, interview) -> str:
        from cvscan.cli.common import console
        from cvscan.cli.research import _print_interview

        from .test_research import a_candidate

        with console.capture() as caught:
            _print_interview(a_candidate(), interview)
        return caught.get()

    def _interview(self, **parts):
        from cvscan.interview import Coverage, Exchange, Hiring, Interview, Mark

        parts.setdefault("candidate_id", "a1")
        parts.setdefault("verdict", Hiring.hire)
        parts.setdefault("because", "The evidence supports a panel.")
        parts.setdefault(
            "exchanges",
            [
                Exchange(
                    number=1,
                    ask="What was the bottleneck?",
                    probes="depth behind a number",
                    answer="The record says I profiled it.",
                    sources=["paper: A Paper (2024)"],
                    covered=Coverage.from_the_record,
                    mark=Mark.adequate,
                    note="Sourced.",
                )
            ],
        )
        return Interview(**parts)

    def test_the_page_says_nobody_was_asked_anything_before_the_exchanges(self):
        said = self._printed(self._interview())
        assert "Nobody was asked" in said
        assert said.index("Nobody was asked") < said.index("What was the bottleneck?")

    def test_the_verdict_the_coverage_and_the_sources_are_all_shown(self):
        said = self._printed(self._interview())
        assert "HIRE" in said and "1 of 1 questions" in said
        assert "paper: A Paper (2024)" in said

    def test_a_position_is_always_named(self):
        assert "AI engineer or scientist" in self._printed(self._interview())

    def _with_unreadable_research(self, db: Path) -> str:
        store = Store(db)
        [candidate] = store.find("Amina")
        candidate_id = candidate.id
        with store.connect() as conn:
            conn.execute(
                "INSERT INTO research (candidate_id, version, doc, computed_at) VALUES (?, 1, ?, ?)",
                (candidate_id, "{not json", "2026-08-30T00:00:00Z"),
            )
        return candidate_id

    def test_unreadable_research_is_refused_naming_anyway(self, db, monkeypatch):
        """The API's rule: nothing is spent on a basis the operator has not been told about."""
        from cvscan.services import interviews as interview_service

        from .test_services import never_asked

        candidate_id = self._with_unreadable_research(db)
        monkeypatch.setattr(interview_service, "Interviewer", never_asked)
        result = runner.invoke(app, ["interview", "Amina", "--db", str(db)])
        assert result.exit_code == 1, result.output
        assert "--anyway" in result.output
        assert "none of the stored versions will read" in result.output
        assert Store(db).interview_numbers(candidate_id) == []

    def test_anyway_runs_it_and_the_interview_says_so(self, db, monkeypatch):
        from cvscan.interview import RESEARCH_UNREADABLE
        from cvscan.services import interviews as interview_service

        from .test_interview import an_interviewer

        candidate_id = self._with_unreadable_research(db)
        monkeypatch.setattr(interview_service, "Interviewer", an_interviewer)
        result = runner.invoke(app, ["interview", "Amina", "--anyway", "--db", str(db)])
        assert result.exit_code == 0, result.output
        assert Store(db).interview_for(candidate_id).notices == [RESEARCH_UNREADABLE]
        assert "note:" in result.output, "the recorded notice is printed with the interview"

    def test_versions_lists_a_readable_interview(self, db):
        """`--versions` read `.verdict.value` and `.covered` off the stored summary, which has
        neither: listing a candidate with one readable interview raised AttributeError."""
        store = Store(db)
        [candidate] = store.find("Amina")
        store.remember_interview(candidate.id, self._interview(candidate_id=candidate.id))
        result = runner.invoke(app, ["interview", "Amina", "--versions", "--db", str(db)])
        assert result.exit_code == 0, result.output
        shown = " ".join(result.output.split())
        assert "v1 ·" in shown and "hire" in shown and "1 question(s)" in shown


class TestTheFocusCommand:
    """Deciding what kind of work each candidate does, from the terminal.

    The command's own reporting is what these cover. The first version of it crashed on its very
    first result -- the classification was fine, the line printing it was not -- which is the kind
    of break that only shows up in front of somebody running it.
    """

    def _store(self, tmp_path: Path) -> Path:
        from cvscan.scoring import Scorer
        from cvscan.store import Store

        db = tmp_path / "x.db"
        store = Store(db)
        store.upsert(Scorer(today=TODAY).build(candidate_id="a1", source_path="/cvs/a.pdf", cv=make_cv()))
        store.upsert(Scorer(today=TODAY).build(candidate_id="b1", source_path="/cvs/b.pdf", cv=make_cv()))
        return db

    def test_it_reports_each_judgement_as_it_lands(self, tmp_path, monkeypatch):
        from cvscan.cli import scoring
        from cvscan.focus import FieldOfWork, Focus

        db = self._store(tmp_path)

        def decided(store, *, judge=None, again=False, on_result=None):
            on_result("Amina Rahman", Focus(field=FieldOfWork.networking, because="RF planning."))
            return 1, 0

        monkeypatch.setattr(scoring, "decide_fields", decided)
        result = runner.invoke(app, ["focus", "--db", str(db)])
        assert result.exit_code == 0, result.output
        assert "Amina Rahman" in result.output
        assert "networking" in result.output

    def test_a_candidate_it_could_not_decide_is_said_so(self, tmp_path, monkeypatch):
        """None is a real outcome -- an unreachable model -- and the operator has to see which
        candidates are still waiting rather than assume the pass covered everyone."""
        from cvscan.cli import scoring

        db = self._store(tmp_path)

        def decided(store, *, judge=None, again=False, on_result=None):
            on_result("Chen Wei", None)
            return 0, 1

        monkeypatch.setattr(scoring, "decide_fields", decided)
        result = runner.invoke(app, ["focus", "--db", str(db)])
        assert result.exit_code == 0, result.output
        assert "could not decide" in result.output
        assert "Chen Wei" in result.output

    def test_it_ends_with_a_tally_by_field(self, tmp_path, monkeypatch):
        from cvscan.cli import scoring
        from cvscan.focus import FieldOfWork, Focus
        from cvscan.store import Store

        db = self._store(tmp_path)
        Store(db).remember_focus("a1", Focus(field=FieldOfWork.ai, because="Trains models."))

        monkeypatch.setattr(scoring, "decide_fields", lambda *a, **k: (0, 0))
        result = runner.invoke(app, ["focus", "--db", str(db)])
        assert result.exit_code == 0, result.output
        assert "AI and machine learning" in result.output


class TestProfilingSomebodyWithNoCv:
    """`cvscan profile` builds a candidate out of a description and the public record."""

    DESCRIPTION = "Layla Haddad, computer vision lead at Careem in Dubai, PhD from EPFL"

    def _record(self, **overrides):
        from cvscan.models import ProfileSource, SourceTie
        from cvscan.sourcing import SourcedRecord

        fields = {
            "cv": make_cv(
                full_name="Layla Haddad",
                education=[make_education(institution="EPFL", institution_country="Switzerland")],
                experience=[make_role(employer="Careem", title="Computer Vision Lead")],
            ),
            "anchors": ["Careem", "PhD EPFL"],
            "sources": [
                ProfileSource(
                    kind="linkedin",
                    url="https://www.linkedin.com/in/layla-haddad/",
                    title="Layla Haddad - Careem",
                    says="Computer vision lead at Careem since 2021.",
                    tie=SourceTie.corroborated,
                    signals=["employer Careem on both"],
                ),
                ProfileSource(
                    kind="site",
                    url="https://dentist.example/layla",
                    title="Dr Layla Haddad, dentist",
                    says="A dental practice in Ohio.",
                    tie=SourceTie.rejected,
                    against=["wrong field and country"],
                ),
            ],
            "unsettled": ["The start date of the Careem role is stated nowhere."],
        }
        return SourcedRecord(**{**fields, **overrides})

    def _profile(self, record=None):
        from cvscan.scoring import Scorer
        from cvscan.sourcing import Gathered, build

        return build(
            self.DESCRIPTION,
            search=lambda _d, _w: Gathered(notes="## Record\nCareem.", model="a-model"),
            composer=lambda _d, _n: record or self._record(),
            scorer=Scorer(today=TODAY),
        )

    def _patched(self, monkeypatch, *, built=None, raises=None):
        monkeypatch.setattr(profiles_service, "why_no_profile", lambda: "")
        calls: list[str] = []

        def build(description, **_kwargs):
            calls.append(description)
            if raises is not None:
                raise raises
            return built if built is not None else self._profile()

        monkeypatch.setattr(profiles_service, "build_profile", build)
        return calls

    def test_it_stores_the_profile_and_says_it_came_from_a_search(self, db, monkeypatch):
        self._patched(monkeypatch)
        result = runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        assert result.exit_code == 0, result.output
        shown = " ".join(result.output.split())
        assert "Built from a web search. No CV was supplied." in shown
        assert "Layla Haddad" in shown
        assert "1 namesake(s) rejected" in shown
        assert "linkedin.com/in/layla-haddad" in shown
        assert "The start date of the Careem role is stated nowhere." in shown

    def test_the_profile_is_a_candidate_like_any_other(self, db, monkeypatch):
        from cvscan.search import SearchQuery
        from cvscan.store import Store

        self._patched(monkeypatch)
        runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        found = Store(db).search(SearchQuery(q="Careem"))
        assert [one.display_name for one in found] == ["Layla Haddad"]
        assert found[0].from_search

    def test_asking_again_shows_what_is_there_without_searching(self, db, monkeypatch):
        calls = self._patched(monkeypatch)
        runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        again = runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        assert again.exit_code == 0, again.output
        assert "Already profiled" in again.output
        assert len(calls) == 1

    def test_refresh_searches_again(self, db, monkeypatch):
        calls = self._patched(monkeypatch)
        runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        runner.invoke(app, ["profile", self.DESCRIPTION, "--refresh", "--db", str(db)])
        assert len(calls) == 2

    def test_a_search_that_found_nobody_shows_what_it_did_look_at(self, db, monkeypatch):
        from cvscan.sourcing import NothingFound

        failure = NothingFound("The search found no career and no education for this person.", self._record())
        self._patched(monkeypatch, raises=failure)
        result = runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        assert result.exit_code == 1
        shown = " ".join(result.output.split())
        assert "no career and no education" in shown
        assert "dentist.example" in shown

    def test_it_refuses_before_spending_anything_where_it_cannot_run(self, db, monkeypatch):
        monkeypatch.setattr(profiles_service, "why_no_profile", lambda: "Searching the web needs TAVILY_API_KEY.")
        monkeypatch.setattr(profiles_service, "build_profile", lambda *a, **k: pytest.fail("searched anyway"))
        result = runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        assert result.exit_code == 1
        assert "TAVILY_API_KEY" in result.output

    def test_show_says_it_too_and_names_no_file(self, db, monkeypatch):
        self._patched(monkeypatch)
        runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        shown = runner.invoke(app, ["show", "Layla", "--db", str(db)])
        assert shown.exit_code == 0, shown.output
        collapsed = " ".join(shown.output.split())
        assert "Built from a web search. No CV was supplied." in collapsed
        assert "source: sourced:" not in collapsed
        assert "no document" in collapsed

    def test_a_result_row_carries_the_marker(self, db, monkeypatch):
        self._patched(monkeypatch)
        runner.invoke(app, ["profile", self.DESCRIPTION, "--db", str(db)])
        listed = runner.invoke(app, ["search", "--db", str(db)])
        assert listed.exit_code == 0, listed.output
        row = next(line for line in listed.output.splitlines() if "Layla" in line)
        assert "\u2315" in row
