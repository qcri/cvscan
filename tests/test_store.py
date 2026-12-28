from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from cvscan.focus import FieldOfWork, Focus
from cvscan.models import DegreeLevel, Seniority
from cvscan.scoring import SCORING_VERSION, Scorer
from cvscan.search import SearchQuery, SkillsMatch, Sort
from cvscan.store import ADDED_COLUMNS, SCHEMA_VERSION, SCORING_KEY, Store

from .conftest import engineering_role, make_cv, make_education, make_role


def ingest_one(store, scorer, *, candidate_id="a1", **cv_overrides):
    candidate = scorer.build(
        candidate_id=candidate_id,
        source_path=f"/cvs/{candidate_id}.pdf",
        cv=make_cv(**cv_overrides),
        raw_text=cv_overrides.pop("raw_text", "resume body text"),
    )
    store.upsert(candidate)
    return candidate


def legacy_schema() -> str:
    """The schema as it was before certifications, links and the publication count existed.

    Derived from the current one rather than pasted, so it cannot rot into something the code
    never actually wrote.
    """
    from cvscan.store import SCHEMA

    sql = SCHEMA.replace("    publications_count  INTEGER,\n", "")
    # And before the placements had columns of their own, with the comments above them.
    sql = re.sub(r"( *-- [^\n]*\n)* *(positions|field_doctorate) +[^\n]+,\n", "", sql)
    sql = re.sub(r"CREATE TABLE IF NOT EXISTS (certifications|links) \([^;]+;\n\n?", "", sql)
    return re.sub(
        r"CREATE INDEX IF NOT EXISTS idx_(certifications_norm|links_norm|candidates_publications)[^;]+;\n", "", sql
    )


class TestUpgradingAnOlderDatabase:
    """`CREATE TABLE IF NOT EXISTS` cannot add a column to a table that already exists, and
    creating a table does not fill it -- but the data is already in each stored document."""

    def _legacy_db(self, tmp_path: Path, *candidates) -> Path:
        """A database in the old shape, holding candidates written the old way."""
        path = tmp_path / "legacy.db"
        conn = sqlite3.connect(path)
        conn.executescript(legacy_schema())
        for candidate in candidates:
            self._insert_old_style(conn, candidate)
        conn.commit()
        conn.close()
        return path

    @staticmethod
    def _insert_old_style(conn: sqlite3.Connection, candidate) -> None:
        conn.execute(
            """INSERT INTO candidates (id, source_path, source_pages, ingested_at, extraction_model,
                   full_name, email, phone, location, headline, primary_institution, best_degree_level,
                   best_world_rank, gpa_fraction, years_experience, education_score, experience_score, doc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                candidate.id,
                candidate.source_path,
                candidate.source_pages,
                candidate.ingested_at.isoformat(),
                candidate.extraction_model,
                candidate.cv.full_name,
                candidate.cv.email,
                candidate.cv.phone,
                candidate.cv.location,
                candidate.cv.headline,
                candidate.primary_institution,
                candidate.best_degree_level.value,
                candidate.best_world_rank,
                candidate.representative_gpa,
                candidate.years_experience,
                candidate.education_score.total,
                candidate.experience_score.total,
                candidate.model_dump_json(),
            ),
        )

    def _older_candidate(self, scorer, candidate_id: str = "old1"):
        cv = make_cv(
            full_name=f"Older Row {candidate_id}",
            publications_count=4,
            certifications=["PMP"],
            links=["https://github.com/older"],
        )
        return scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv)

    def test_opening_it_adds_what_is_missing(self, tmp_path, scorer):
        store = Store(self._legacy_db(tmp_path, self._older_candidate(scorer)))
        columns = {row[1] for row in sqlite3.connect(store.path).execute("PRAGMA table_info(candidates)")}
        assert "publications_count" in columns

    def test_the_rows_already_stored_become_filterable(self, tmp_path, scorer):
        """The extraction already held these; only the index rows were missing."""
        store = Store(self._legacy_db(tmp_path, self._older_candidate(scorer)))
        assert [c.id for c in store.search(SearchQuery(publications_min=2))] == ["old1"]
        assert [c.id for c in store.search(SearchQuery(certifications=["pmp"]))] == ["old1"]
        assert [c.id for c in store.search(SearchQuery(link="github"))] == ["old1"]
        assert store.facets().certifications == [("PMP", 1)]

    def test_a_research_rung_is_filled_in_for_rows_written_before_it_existed(self, tmp_path, scorer):
        """The rung is a column these rows never had, and everything it is decided from -- the
        doctorate, the AI work, the dates -- was already in each stored extraction."""
        from cvscan.models import Discipline, Role
        from cvscan.search import for_role

        cv = make_cv(
            education=[
                make_education(institution="MIT", degree_level=DegreeLevel.doctorate, discipline=Discipline.computing)
            ],
            experience=[make_role(employer="A Lab", ai_work=True, start="2015-01", end="2025-12")],
        )
        older = scorer.build(candidate_id="phd", source_path="/cvs/phd.pdf", cv=cv)
        store = Store(self._legacy_db(tmp_path, older))
        assert [c.id for c in store.search(for_role(SearchQuery(), Role.senior_scientist))] == ["phd"]
        assert [c.id for c in store.search(SearchQuery(doctorate_only=True))] == ["phd"]

    def _flaky_rescore(self, monkeypatch, failures: int):
        """Make the first `failures` rebuilds fail the way a locked database does."""
        real, calls = Store.rescore, []

        def flaky(store, scorer):
            calls.append(1)
            if len(calls) <= failures:
                raise sqlite3.OperationalError("database is locked")
            return real(store, scorer)

        monkeypatch.setattr(Store, "rescore", flaky)
        return calls

    def test_an_upgrade_another_process_finished_is_not_run_twice(self, tmp_path, scorer, monkeypatch):
        """Two surfaces share the file: the one that was not locked out does the work, and the
        other must notice rather than paying for a second full rebuild on its next query."""
        path = self._legacy_db(tmp_path, self._older_candidate(scorer))
        self._flaky_rescore(monkeypatch, failures=1)
        store = Store(path)
        assert not store.is_current()

        monkeypatch.undo()
        Store(path)  # the other process, which gets the lock and finishes it
        calls = self._flaky_rescore(monkeypatch, failures=99)
        assert [c.id for c in store.search(SearchQuery(publications_min=2))] == ["old1"]
        assert calls == []  # nothing left to redo, so nothing was redone

    def test_a_query_finishes_an_upgrade_that_could_not_run_at_open(self, tmp_path, scorer, monkeypatch):
        """Another process holding the write lock skips the rebuild, which leaves the new columns
        null on every row -- and a filter over one of those then answers "nobody" about candidates
        that are sitting in the database. So the query that would read them retries it first."""
        path = self._legacy_db(tmp_path, self._older_candidate(scorer))
        calls = self._flaky_rescore(monkeypatch, failures=1)
        store = Store(path)
        assert len(calls) == 1 and not store.is_current()

        assert [c.id for c in store.search(SearchQuery(publications_min=2))] == ["old1"]
        assert store.is_current()

    def test_a_query_refuses_rather_than_answering_from_rows_no_upgrade_reached(self, tmp_path, scorer, monkeypatch):
        """A shortlist missing every doctorate-holder is worse than an error saying why."""
        from cvscan.store import StoreUpgradePending

        path = self._legacy_db(tmp_path, self._older_candidate(scorer))
        self._flaky_rescore(monkeypatch, failures=99)
        store = Store(path)
        for ask in (
            lambda: store.search(SearchQuery()),
            lambda: store.count_matching(SearchQuery()),
            store.facets,
            # And the reads that surface one candidate: the stored document holds the rung, the
            # score and the featured reasons the older build wrote.
            lambda: store.get("old1"),
            lambda: store.find("old1"),
            lambda: list(store.iter_candidates()),
        ):
            with pytest.raises(StoreUpgradePending):
                ask()

    def test_the_older_rows_survive(self, tmp_path, scorer):
        store = Store(self._legacy_db(tmp_path, self._older_candidate(scorer)))
        assert store.count() == 1
        assert next(store.iter_candidates()).display_name == "Older Row old1"

    def test_it_is_writable_afterwards(self, tmp_path, scorer):
        store = Store(self._legacy_db(tmp_path, self._older_candidate(scorer)))
        cv = make_cv(full_name="After The Upgrade", publications_count=9)
        store.upsert(scorer.build(candidate_id="new1", source_path="/cvs/new.pdf", cv=cv))
        assert sorted(c.id for c in store.search(SearchQuery(publications_min=2))) == ["new1", "old1"]

    def test_opening_twice_is_harmless(self, tmp_path, scorer):
        path = self._legacy_db(tmp_path, self._older_candidate(scorer))
        Store(path)
        assert Store(path).count() == 1  # a second ALTER would raise "duplicate column"

    def test_an_up_to_date_database_is_not_reindexed(self, tmp_path, scorer, store, monkeypatch):
        """Reopening a current store must not rewrite every row for nothing."""
        ingest_one(store, scorer, candidate_id="a1")
        calls: list[int] = []
        monkeypatch.setattr(Store, "reindex", lambda self: calls.append(1))
        assert Store(store.path).count() == 1
        assert calls == []

    def test_an_interrupted_upgrade_is_retried_on_the_next_open(self, tmp_path, scorer, monkeypatch):
        """The schema looks current the moment the script finishes, so it cannot be the signal.

        A crash, a killed container, or a second process opening the file mid-upgrade would
        otherwise leave the older rows permanently missing from the new filters.
        """
        path = self._legacy_db(tmp_path, self._older_candidate(scorer))

        def interrupted(self, *args) -> int:
            raise sqlite3.OperationalError("killed halfway")

        # Either pass can be the one that runs: a legacy database needs both, and rescoring
        # subsumes re-indexing.
        monkeypatch.setattr(Store, "reindex", interrupted)
        monkeypatch.setattr(Store, "rescore", interrupted)
        from cvscan.store import StoreUpgradePending

        assert Store(path).count() == 1  # the rows are there, and saying so needs no upgrade
        with pytest.raises(StoreUpgradePending):
            # Answering would mean "no candidate holds a PMP", about a candidate who holds one.
            Store(path).search(SearchQuery(certifications=["pmp"]))

        monkeypatch.undo()
        store = Store(path)
        assert [c.id for c in store.search(SearchQuery(certifications=["pmp"]))] == ["old1"]

    def test_a_delete_behind_the_walk_cannot_make_it_skip_a_row(self, tmp_path, scorer, monkeypatch):
        """Paged by id, not by offset: a row removed behind the walk must not shift the window.

        With `OFFSET`, deleting an already-rebuilt row moves the rest left and the next page
        steps over one -- leaving a legacy row unindexed while the upgrade records success.
        """
        people = [self._older_candidate(scorer, f"old{index}") for index in range(3)]
        path = self._legacy_db(tmp_path, *people)
        monkeypatch.setattr("cvscan.store.maintenance.REINDEX_CHUNK", 1)

        rebuild = Store._insert
        dropped: list[str] = []

        def rebuild_then_delete_it(conn, candidate) -> None:
            rebuild(conn, candidate)
            if not dropped:  # a concurrent writer removing the row this chunk just rebuilt
                dropped.append(candidate.id)
                conn.execute("DELETE FROM candidates WHERE id = ?", (candidate.id,))

        monkeypatch.setattr(Store, "_insert", staticmethod(rebuild_then_delete_it))
        store = Store(path)
        monkeypatch.undo()

        survivors = sorted(person.id for person in people if person.id not in dropped)
        assert sorted(c.id for c in store.search(SearchQuery(certifications=["pmp"]))) == survivors

    def test_a_finished_upgrade_records_itself(self, tmp_path, scorer):
        path = self._legacy_db(tmp_path, self._older_candidate(scorer))
        Store(path)
        version = sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION


class TestCurrentRoleIndex:
    """`current_role_only` reads a stored flag, which has to mean what the score meant."""

    def test_it_is_written_as_of_the_scorers_date(self, tmp_path):
        """Scored as of 2026-01, a role ending 2026-06 is still running; wall-clock time would
        have written it as finished."""
        store = Store(tmp_path / "asof.db", scorer=Scorer(today=date(2026, 1, 1)))
        cv = make_cv(experience=[make_role(start="2024-01", end="2026-06")])
        store.upsert(store.scorer.build(candidate_id="c1", source_path="/cvs/c1.pdf", cv=cv))
        assert [c.id for c in store.search(SearchQuery(current_role_only=True))] == ["c1"]

    def test_a_role_that_has_ended_is_not_indexed_as_current(self, tmp_path):
        store = Store(tmp_path / "past.db", scorer=Scorer(today=date(2026, 1, 1)))
        cv = make_cv(experience=[make_role(start="2020-01", end="2021-06")])
        store.upsert(store.scorer.build(candidate_id="c1", source_path="/cvs/c1.pdf", cv=cv))
        assert store.search(SearchQuery(current_role_only=True)) == []


class TestARecordSurvivesTheRoundTrip:
    """What the store returns has to agree with what it indexed and what it scored."""

    def test_a_future_dated_role_reads_back_as_current(self, tmp_path):
        """The record, the index and the score answer "is this held?" the same way -- and the
        extraction underneath still says what the CV said."""
        store = Store(tmp_path / "trip.db", scorer=Scorer(today=date(2026, 1, 1)))
        cv = make_cv(experience=[make_role(start="2024-01", end="2027-12")])
        store.upsert(store.scorer.build(candidate_id="c1", source_path="/cvs/c1.pdf", cv=cv))

        stored = store.get("c1")
        assert stored is not None
        assert stored.currently_employed is True
        assert stored.cv.experience[0].end == "2027-12"
        assert [c.id for c in store.search(SearchQuery(current_role_only=True))] == ["c1"]
        assert "No current role" not in " ".join(stored.experience_score.notes)


def _refuse_to_write(self, *args, **kwargs):
    raise PermissionError(13, "Permission denied")


class TestInFieldFilter:
    """A shortlist can exclude education outside computing, as well as see it marked."""

    def _ingest(self, store, scorer, candidate_id: str, discipline):
        cv = make_cv(education=[make_education(institution="MIT", discipline=discipline)])
        store.upsert(scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv))

    def test_it_drops_the_ones_outside_computing(self, store, scorer):
        from cvscan.models import Discipline

        self._ingest(store, scorer, "cs", Discipline.computing)
        # Mathematics counts as computing-related; business does not.
        self._ingest(store, scorer, "maths", Discipline.mathematics)
        self._ingest(store, scorer, "business", Discipline.business)
        assert sorted(c.id for c in store.search(SearchQuery(in_field_only=True))) == ["cs", "maths"]

    def test_it_also_drops_a_career_spent_entirely_in_a_university(self, store, scorer):
        """The filter follows the label, and the label follows the score."""
        from cvscan.models import Discipline, Sector

        self._ingest(store, scorer, "industry", Discipline.computing)
        cv = make_cv(
            education=[make_education(institution="MIT", discipline=Discipline.computing)],
            experience=[make_role(employer="MIT", title="Lecturer", sector=Sector.academia)],
        )
        store.upsert(scorer.build(candidate_id="academic", source_path="/cvs/academic.pdf", cv=cv))
        assert [c.id for c in store.search(SearchQuery(in_field_only=True))] == ["industry"]
        assert store.count() == 2  # still there, just not on this shortlist

    def test_they_are_still_there_without_the_filter(self, store, scorer):
        from cvscan.models import Discipline

        self._ingest(store, scorer, "cs", Discipline.computing)
        self._ingest(store, scorer, "maths", Discipline.mathematics)
        assert len(store.search(SearchQuery())) == 2

    def test_an_unclassified_degree_is_not_dropped(self, store, scorer):
        """We do not know what it was, so the filter does not decide against it."""
        self._ingest(store, scorer, "unknown", None)
        assert [c.id for c in store.search(SearchQuery(in_field_only=True))] == ["unknown"]


class TestTags:
    """The reviewer's own labels. Everything else in the store is derived from the CV; these are not,
    so the property that matters is that nothing derived can destroy them."""

    def _stored(self, store, scorer, candidate_id: str = "abc"):
        cv = make_cv(full_name=f"Person {candidate_id}")
        candidate = scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv)
        store.upsert(candidate)
        return candidate

    def test_tags_are_added_and_read_back_in_a_stable_order(self, store, scorer):
        self._stored(store, scorer)
        assert store.add_tags("abc", ["shortlist", "phone screen"]) == ["phone screen", "shortlist"]
        assert store.tags_for("abc") == ["phone screen", "shortlist"]

    def test_the_same_tag_twice_is_one_tag(self, store, scorer):
        self._stored(store, scorer)
        store.add_tags("abc", ["Shortlist"])
        assert store.add_tags("abc", ["shortlist", "SHORTLIST"]) == ["Shortlist"]

    def test_the_first_spelling_wins_for_display(self, store, scorer):
        """Otherwise a tag flips case under the reviewer depending on who typed it last."""
        self._stored(store, scorer)
        store.add_tags("abc", ["Shortlist"])
        store.add_tags("abc", ["shortlist"])
        assert store.tags_for("abc") == ["Shortlist"]

    def test_blank_and_whitespace_only_tags_are_dropped(self, store, scorer):
        self._stored(store, scorer)
        assert store.add_tags("abc", ["  ", "", "\t"]) == []
        assert store.add_tags("abc", ["  phone   screen "]) == ["phone screen"]

    def test_tagging_a_candidate_that_does_not_exist_is_refused(self, store):
        """A mistyped id would otherwise leave an annotation attached to nothing, forever."""
        assert store.add_tags("nope", ["shortlist"]) is None
        assert store.facets().tags == []

    def test_a_candidate_deleted_mid_flight_leaves_no_orphan_tags(self, store, scorer):
        """Checked first and inserted after, a delete landing between the two would leave rows
        attached to nothing: invisible in every candidate view, still counted in the tag list."""
        self._stored(store, scorer)
        original = store.add_tags

        def delete_then_tag(candidate_id, tags):
            store.delete(candidate_id)  # the racing writer, committed before the insert lands
            return original(candidate_id, tags)

        assert delete_then_tag("abc", ["shortlist"]) is None
        assert store.facets().tags == []
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0

    def test_deleting_a_candidate_removes_its_tags_in_one_transaction(self, store, scorer):
        """Two transactions would expose a moment where the tag list counts a candidate that is
        already gone."""
        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        seen: list[int] = []
        original_delete = Store._delete

        def watch(conn, candidate_id):
            original_delete(conn, candidate_id)
            # Same connection, mid-transaction: the tags must still be here, and gone by commit.
            seen.append(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0])

        Store._delete = staticmethod(watch)
        try:
            store.delete("abc")
        finally:
            Store._delete = staticmethod(original_delete)
        assert seen == [1]
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0

    def test_removing_a_tag_leaves_the_others(self, store, scorer):
        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist", "phone screen"])
        assert store.remove_tags("abc", ["Shortlist"]) == ["phone screen"]

    def test_removing_a_tag_that_is_not_there_is_not_an_error(self, store, scorer):
        self._stored(store, scorer)
        assert store.remove_tags("abc", ["never applied"]) == []

    def test_tags_survive_re_ingesting_the_same_cv(self, store, scorer):
        """`_delete` runs as the first half of every upsert; a cascade here would lose the tags."""
        candidate = self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        store.upsert(candidate)
        assert store.tags_for("abc") == ["shortlist"]

    def test_tags_survive_a_rescore(self, store, scorer):
        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        store.rescore(scorer)
        assert store.tags_for("abc") == ["shortlist"]

    def test_tags_survive_a_reindex(self, store, scorer):
        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        store.reindex()
        assert store.tags_for("abc") == ["shortlist"]

    def test_deleting_the_candidate_takes_its_tags(self, store, scorer):
        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        store.delete("abc")
        assert store.tags_for("abc") == []
        assert store.facets().tags == []

    def test_a_tag_freed_by_a_delete_does_not_come_back_with_the_id(self, store, scorer):
        """Ingesting the same PDF again is a new decision, not a resumption of the old one."""
        self._stored(store, scorer)
        store.add_tags("abc", ["rejected"])
        store.delete("abc")
        self._stored(store, scorer)
        assert store.tags_for("abc") == []

    def test_get_many_answers_a_list_of_ids_in_one_query(self, store, scorer):
        """For a caller holding a list of ids -- a conversation's candidates, a selection carried
        across filters -- where `get` in a loop opens a connection apiece."""
        for candidate_id in ("a", "b", "c"):
            self._stored(store, scorer, candidate_id)
        found = store.get_many(["a", "c", "never-stored"])
        assert sorted(found) == ["a", "c"]
        assert found["a"].id == "a"
        assert store.get_many([]) == {}

    def test_get_many_handles_more_ids_than_sqlite_allows_parameters(self, store, scorer):
        """A selection can be corpus-sized, and the reads have to be chunked or SQLite refuses."""
        from cvscan.store import MAX_PARAMETERS

        self._stored(store, scorer)
        ids = [f"missing-{i}" for i in range(MAX_PARAMETERS + 50)] + ["abc", "abc"]
        assert sorted(store.get_many(ids)) == ["abc"]

    def test_tags_for_many_answers_a_whole_page_at_once(self, store, scorer):
        for candidate_id in ("a", "b", "c"):
            self._stored(store, scorer, candidate_id)
        store.add_tags("a", ["shortlist"])
        store.add_tags("c", ["rejected", "shortlist"])
        assert store.tags_for_many(["a", "b", "c"]) == {"a": ["shortlist"], "c": ["rejected", "shortlist"]}
        assert store.tags_for_many([]) == {}

    def test_tags_for_many_handles_more_ids_than_sqlite_allows_parameters(self, store, scorer):
        """A corpus, not a page: the reads have to be chunked or SQLite refuses the query."""
        from cvscan.store import MAX_PARAMETERS

        self._stored(store, scorer)
        store.add_tags("abc", ["shortlist"])
        ids = [f"missing-{i}" for i in range(MAX_PARAMETERS + 50)] + ["abc"]
        assert store.tags_for_many(ids) == {"abc": ["shortlist"]}

    def test_the_facet_counts_candidates_per_tag(self, store, scorer):
        for candidate_id in ("a", "b"):
            self._stored(store, scorer, candidate_id)
        store.add_tags("a", ["shortlist"])
        store.add_tags("b", ["Shortlist", "phone screen"])
        # One row per tag however it was spelled, labelled as it was first spelled, so the filter
        # widget and the cards cannot show the same tag two ways.
        assert store.facets().tags == [("shortlist", 2), ("phone screen", 1)]


class TestSkippedLedger:
    """What was read and found not to be a CV, so a rescan does not pay to learn it twice."""

    def test_a_remembered_document_is_returned_with_its_reason(self, store):
        store.remember_skipped("abc123", "a cover letter", "/cvs/east/letter.pdf")
        assert store.skipped_ids() == {"abc123": "a cover letter"}

    def test_remembering_twice_keeps_one_row_and_the_newer_path(self, store):
        store.remember_skipped("abc123", "a cover letter", "/cvs/east/letter.pdf")
        store.remember_skipped("abc123", "a transcript", "/cvs/west/letter.pdf")
        assert store.skipped_ids() == {"abc123": "a transcript"}
        with store.connect() as conn:
            row = conn.execute("SELECT source_path FROM skipped WHERE digest = ?", ("abc123",)).fetchone()
        assert row["source_path"] == "/cvs/west/letter.pdf"

    def test_forgetting_one_puts_it_back_in_play(self, store):
        store.remember_skipped("abc123", "not a CV", "/cvs/odd.pdf")
        store.forget_skipped("abc123")
        assert store.skipped_ids() == {}

    def test_an_empty_ledger_is_empty(self, store):
        assert store.skipped_ids() == {}

    def test_the_ledger_survives_reopening(self, tmp_path):
        path = tmp_path / "ledger.db"
        Store(path).remember_skipped("abc123", "a certificate", "/cvs/diploma.pdf")
        assert Store(path).skipped_ids() == {"abc123": "a certificate"}


class TestLookedUpHIndex:
    """An h-index a register answered with is the number shown, so it is the number filtered on."""

    def test_a_looked_up_index_is_findable(self, store, scorer):
        from cvscan.scholar import ScholarRecord

        ingest_one(store, scorer, candidate_id="quiet")  # states no h-index of its own
        store.remember_scholar(
            "quiet",
            ScholarRecord(
                orcid="0000-0001-8657-1282",
                # Named like the candidate the fixture ingests, or the record is not theirs.
                name="Test Candidate",
                h_index=21,
                works=57,
                citations=1879,
                affiliation=None,
            ),
        )
        # No rescore here on purpose: remembering the record is what has to apply it, or the number
        # sits in a side table nobody reads.
        assert [c.id for c in store.search(SearchQuery(h_index_min=20))] == ["quiet"]
        assert store.search(SearchQuery(h_index_min=22)) == []
        assert next(store.iter_candidates()).effective_h_index == 21

    def test_the_cvs_own_figure_still_wins(self, store, scorer):
        """A candidate's own claim is what they are putting forward, and a register can lag."""
        from cvscan.scholar import ScholarRecord

        ingest_one(store, scorer, candidate_id="claims", h_index=30)
        store.remember_scholar(
            "claims",
            ScholarRecord(
                orcid="0000-0001-8657-1282", name="Test Candidate", h_index=2, works=3, citations=4, affiliation=None
            ),
        )
        assert [c.id for c in store.search(SearchQuery(h_index_min=30))] == ["claims"]

    def test_a_record_naming_someone_else_is_refused(self, store, scorer):
        """What may not be applied may not be stored either, or the number would show now and
        vanish at the next rescore. A CV carries coauthors' ORCIDs; this is the last guard."""
        from cvscan.scholar import ScholarRecord

        ingest_one(store, scorer, candidate_id="quiet")
        stranger = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Somebody Else", h_index=44, works=9, citations=9, affiliation=None
        )
        assert store.remember_scholar("quiet", stranger) is None
        assert store.scholar_for("quiet") is None
        assert store.search(SearchQuery(h_index_min=1)) == []

    def test_a_record_for_a_candidate_who_is_gone_says_so(self, store, scorer):
        """A lookup can outlive the candidate it was about -- someone deletes a CV mid-backfill --
        and the caller counting successes should not count that one."""
        from cvscan.scholar import ScholarRecord

        record = ScholarRecord(
            orcid="0000-0001-8657-1282", name="Test Candidate", h_index=9, works=3, citations=4, affiliation=None
        )
        assert store.remember_scholar("nobody", record) is None
        ingest_one(store, scorer, candidate_id="here")
        # And what comes back is the candidate as it now stands, index applied.
        applied = store.remember_scholar("here", record)
        assert applied is not None and applied.effective_h_index == 9


class TestScienceFilters:
    """The science ladder's entry requirement and its publication bar, as SQL."""

    def _ingest(self, store, scorer, candidate_id, *, level, h_index=None, ai_work=True):
        from cvscan.models import Discipline

        cv = make_cv(
            h_index=h_index,
            education=[make_education(institution="MIT", degree_level=level, discipline=Discipline.computing)],
            # Eight years of AI work, which is the Senior Scientist rung for anyone the doctorate
            # lets onto that ladder at all.
            experience=[make_role(employer="A Lab", ai_work=ai_work, start="2018-01", end="2025-12")],
        )
        store.upsert(scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv))

    def test_doctorate_only_drops_everyone_without_one(self, store, scorer):
        self._ingest(store, scorer, "phd", level=DegreeLevel.doctorate)
        self._ingest(store, scorer, "msc", level=DegreeLevel.masters)
        assert [c.id for c in store.search(SearchQuery(doctorate_only=True))] == ["phd"]
        assert store.count() == 2

    def test_a_science_position_applies_it(self, store, scorer):
        from cvscan.models import Role
        from cvscan.search import for_role

        self._ingest(store, scorer, "phd", level=DegreeLevel.doctorate)
        self._ingest(store, scorer, "msc", level=DegreeLevel.masters)
        # The fixture's AI years put both at the Senior Scientist rung; only one is eligible.
        found = store.search(for_role(SearchQuery(), Role.senior_scientist))
        assert [c.id for c in found] == ["phd"]

    def test_a_rung_is_a_filter_of_its_own_rather_than_a_span_of_years(self, store, scorer):
        """Two doctorate-holders with the same years, apart in AI work, shortlist differently."""
        from cvscan.models import Role
        from cvscan.search import for_role

        self._ingest(store, scorer, "ai", level=DegreeLevel.doctorate)
        self._ingest(store, scorer, "other", level=DegreeLevel.doctorate, ai_work=False)
        assert [c.id for c in store.search(for_role(SearchQuery(), Role.senior_scientist))] == ["ai"]
        assert [c.id for c in store.search(for_role(SearchQuery(), Role.scientist))] == ["other"]

    def test_a_doctorate_in_progress_is_not_a_doctorate_on_either_ladder(self, store, scorer):
        """The shortlist filter and the position tag have to agree: a first-year PhD student is a
        candidate for the engineering posts, and not yet one for the research posts."""
        from cvscan.models import Discipline, Role
        from cvscan.search import for_role

        cv = make_cv(
            education=[
                make_education(
                    institution="MIT",
                    degree_level=DegreeLevel.doctorate,
                    discipline=Discipline.computing,
                    in_progress=True,
                )
            ],
            experience=[make_role(employer="Acme", start="2019-01", end="2025-12")],
        )
        student = scorer.build(candidate_id="phd-student", source_path="/cvs/s.pdf", cv=cv)
        store.upsert(student)
        assert engineering_role(student) is not None
        assert [c.id for c in store.search(for_role(SearchQuery(), engineering_role(student)))] == ["phd-student"]
        for rung in (Role.scientist, Role.senior_scientist, Role.principal_scientist):
            assert store.search(for_role(SearchQuery(), rung)) == []
        assert store.search(SearchQuery(doctorate_only=True)) == []
        # Still findable as what the CV says: the degree filter is about the degree.
        assert [c.id for c in store.search(SearchQuery(degree_levels=[DegreeLevel.doctorate]))] == ["phd-student"]

    def test_an_engineering_position_is_closed_to_doctorate_holders(self, store, scorer):
        """The ladders are exclusive: a doctorate is read on the research one."""
        from cvscan.models import Role
        from cvscan.search import for_role

        self._ingest(store, scorer, "phd", level=DegreeLevel.doctorate)
        self._ingest(store, scorer, "msc", level=DegreeLevel.masters)
        found = store.search(for_role(SearchQuery(), Role.software_engineer))
        assert [c.id for c in found] == ["msc"]
        # And they are still in the store, findable without a position.
        assert store.count() == 2
        assert len(store.search(SearchQuery())) == 2

    def test_a_doctorate_outside_the_field_appears_on_no_shortlist(self, store, scorer):
        """Neither an engineer this process hires nor a scientist -- so no position, but not gone."""
        from cvscan.models import Discipline, Role
        from cvscan.search import for_role

        cv = make_cv(
            education=[
                make_education(institution="MIT", degree_level=DegreeLevel.doctorate, discipline=Discipline.engineering)
            ]
        )
        store.upsert(scorer.build(candidate_id="ee", source_path="/cvs/ee.pdf", cv=cv))
        for role in Role:
            assert store.search(for_role(SearchQuery(), role)) == [], role
        assert len(store.search(SearchQuery())) == 1

    def test_the_h_index_filter_asks_for_a_stated_one(self, store, scorer):
        """A CV that says nothing about it is not a zero, and not a match."""
        self._ingest(store, scorer, "prolific", level=DegreeLevel.doctorate, h_index=31)
        self._ingest(store, scorer, "modest", level=DegreeLevel.doctorate, h_index=8)
        self._ingest(store, scorer, "silent", level=DegreeLevel.doctorate)
        assert [c.id for c in store.search(SearchQuery(h_index_min=10))] == ["prolific"]
        assert len(store.search(SearchQuery())) == 3

    def test_the_columns_track_the_record_when_it_is_rewritten(self, store, scorer):
        self._ingest(store, scorer, "one", level=DegreeLevel.doctorate, h_index=40)
        assert store.count_matching(SearchQuery(doctorate_only=True, h_index_min=40)) == 1
        self._ingest(store, scorer, "one", level=DegreeLevel.masters)
        assert store.count_matching(SearchQuery(doctorate_only=True)) == 0
        assert store.count_matching(SearchQuery(h_index_min=1)) == 0


class TestFeaturedOrdering:
    """The Featured label is a column, so the ordering happens in SQL rather than in Python."""

    def _ingest(self, store, scorer, candidate_id: str, *, employer: str, institution: str, experience_score: float):
        cv = make_cv(
            education=[make_education(institution=institution, institution_country="United States")],
            experience=[make_role(employer=employer, start="2010-01", end="2024-01")],
        )
        candidate = scorer.build(candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=cv)
        # Forced, so the test is about the ordering rather than about what the scorer happens to
        # produce for two invented CVs.
        candidate = candidate.model_copy(
            update={"experience_score": candidate.experience_score.model_copy(update={"total": experience_score})}
        )
        store.upsert(candidate)
        return candidate

    def test_a_featured_candidate_is_read_first_even_with_a_lower_score(self, store, scorer):
        weak = self._ingest(
            store, scorer, "featured", employer="Google", institution="Nowhere Institute", experience_score=10.0
        )
        self._ingest(store, scorer, "ordinary", employer="Acme", institution="Nowhere", experience_score=90.0)
        assert weak.featured and weak.featured_for == ["Google (14.1 yrs)"]
        query = SearchQuery(sort=Sort.experience_then_education, featured_first=True)
        assert [c.id for c in store.search(query)] == ["featured", "ordinary"]
        # Without the flag the score decides, which is what makes the flag the thing being tested.
        assert [c.id for c in store.search(SearchQuery(sort=Sort.experience_then_education))] == [
            "ordinary",
            "featured",
        ]

    def test_featured_only_keeps_just_those(self, store, scorer):
        self._ingest(store, scorer, "featured", employer="Google", institution="Nowhere", experience_score=10.0)
        self._ingest(store, scorer, "ordinary", employer="Acme", institution="Nowhere", experience_score=90.0)
        assert [c.id for c in store.search(SearchQuery(featured_only=True))] == ["featured"]

    def test_the_column_tracks_the_record_when_it_is_rewritten(self, store, scorer):
        """A rescore can change why a CV is featured, or whether it is at all."""
        self._ingest(store, scorer, "one", employer="Google", institution="Nowhere", experience_score=50.0)
        assert store.count_matching(SearchQuery(featured_only=True)) == 1
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme")],
        )
        store.upsert(scorer.build(candidate_id="one", source_path="/cvs/one.pdf", cv=cv))
        assert store.count_matching(SearchQuery(featured_only=True)) == 0


#: The id a CV has is its content's digest: the copy kept under it must be those bytes.
KEPT_ID = hashlib.sha256(b"a pdf").hexdigest()


class TestKeptOriginals:
    """An upload is read from a temporary copy, so the store keeps one of its own."""

    def _pdf(self, tmp_path: Path, text: str = "a pdf") -> Path:
        path = tmp_path / "upload.pdf"
        path.write_bytes(text.encode("utf-8"))
        return path

    @pytest.fixture(autouse=True)
    def _candidate(self, store, scorer):
        store.upsert(scorer.build(candidate_id=KEPT_ID, source_path="upload:cv.pdf", cv=make_cv()))

    def test_no_copy_is_made_for_a_candidate_not_in_the_store(self, tmp_path, store):
        # An erasure that landed while the CV was being read: its PDF must not come back.
        assert store.keep_original("gone", self._pdf(tmp_path)) is None
        assert not store.original_path("gone").exists()

    def test_a_copy_is_kept_and_found_again(self, tmp_path, store):
        kept = store.keep_original(KEPT_ID, self._pdf(tmp_path))
        assert kept is not None
        assert store.original(KEPT_ID) == kept
        assert kept.read_bytes() == self._pdf(tmp_path).read_bytes()

    def test_nothing_is_found_when_nothing_was_kept(self, store):
        assert store.original("nothing") is None

    def test_keeping_the_same_bytes_twice_stores_them_once(self, tmp_path, store):
        first = store.keep_original(KEPT_ID, self._pdf(tmp_path))
        second = store.keep_original(KEPT_ID, self._pdf(tmp_path))
        assert first == second
        assert len(list(store.originals.iterdir())) == 1

    def test_deleting_a_candidate_removes_its_copy(self, tmp_path, store, scorer):
        candidate = scorer.build(candidate_id=KEPT_ID, source_path="upload:cv.pdf", cv=make_cv())
        store.upsert(candidate)
        store.keep_original(candidate.id, self._pdf(tmp_path))
        assert store.original(candidate.id) is not None

        assert store.delete(candidate.id) is True
        assert store.original(candidate.id) is None

    def test_reingesting_a_candidate_keeps_its_copy(self, tmp_path, store, scorer):
        """`upsert` deletes the row before rewriting it; the PDF must survive that."""
        candidate = scorer.build(candidate_id=KEPT_ID, source_path="upload:cv.pdf", cv=make_cv())
        store.upsert(candidate)
        store.keep_original(candidate.id, self._pdf(tmp_path))
        store.upsert(candidate)
        assert store.original(candidate.id) is not None

    def test_a_rebuild_keeps_the_copies(self, tmp_path, store, scorer):
        """`reindex` and `rescore` delete and re-insert every row; the PDFs are not rows."""
        candidate = scorer.build(candidate_id=KEPT_ID, source_path="upload:cv.pdf", cv=make_cv())
        store.upsert(candidate)
        store.keep_original(candidate.id, self._pdf(tmp_path))

        store.reindex()
        assert store.original(candidate.id) is not None
        store.rescore(scorer)
        assert store.original(candidate.id) is not None

    def test_a_failure_to_keep_one_is_not_fatal(self, tmp_path, store, monkeypatch):
        """The record is already written; losing the copy costs the PDF view, not the CV."""
        source = self._pdf(tmp_path)
        monkeypatch.setattr(Path, "replace", _refuse_to_write)
        assert store.keep_original(KEPT_ID, source) is None


class TestStaleScores:
    """Scoring rules change. Rows written under the old ones must not rank against new ones."""

    def _stored_years(self, store: Store, candidate_id: str) -> float:
        with store.connect() as conn:
            row = conn.execute("SELECT years_experience FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
        return row["years_experience"]

    def _forget_the_scoring_version(self, store: Store) -> None:
        with store.connect() as conn:
            conn.execute("DELETE FROM meta WHERE key = ?", (SCORING_KEY,))

    def test_rows_from_an_older_build_are_recomputed_on_open(self, tmp_path, scorer):
        """Simulates the gross-to-net change: a stored figure the current rules disagree with."""
        path = tmp_path / "stale.db"
        store = Store(path)
        candidate = scorer.build(
            candidate_id="s1",
            source_path="/cvs/s1.pdf",
            cv=make_cv(experience=[make_role(start="2018-01", end="2019-12")]),
        )
        store.upsert(candidate.model_copy(update={"years_experience": 99.0}))
        assert self._stored_years(store, "s1") == 99.0
        self._forget_the_scoring_version(store)

        assert self._stored_years(Store(path), "s1") == 2.0

    def test_a_row_written_before_the_featured_label_gains_it_on_open(self, tmp_path, scorer):
        """The label is derived from the stored extraction, so no re-extraction is needed."""
        path = tmp_path / "unlabelled.db"
        store = Store(path)
        candidate = scorer.build(
            candidate_id="s1",
            source_path="/cvs/s1.pdf",
            cv=make_cv(experience=[make_role(employer="Google")]),
        )
        store.upsert(candidate.model_copy(update={"featured_for": []}))
        assert store.count_matching(SearchQuery(featured_only=True)) == 0
        self._forget_the_scoring_version(store)

        reopened = Store(path)
        assert reopened.count_matching(SearchQuery(featured_only=True)) == 1
        assert reopened.get("s1").featured_for == [
            "Massachusetts Institute of Technology (#2)",
            "Google (5.1 yrs)",
        ]

    def test_a_current_database_is_left_alone(self, tmp_path, scorer, monkeypatch):
        path = tmp_path / "current.db"
        store = Store(path)
        store.upsert(scorer.build(candidate_id="s1", source_path="/cvs/s1.pdf", cv=make_cv()))
        calls: list[int] = []
        monkeypatch.setattr(Store, "rescore", lambda self, scorer: calls.append(1))
        Store(path)
        assert calls == []

    def test_is_current_reports_a_pending_rebuild(self, tmp_path, scorer):
        """What a long-lived process asks before trusting a handle it opened weeks ago."""
        path = tmp_path / "pending.db"
        store = Store(path)
        store.upsert(scorer.build(candidate_id="s1", source_path="/cvs/s1.pdf", cv=make_cv()))
        assert store.is_current()
        self._forget_the_scoring_version(store)
        assert not store.is_current()

    def test_is_current_is_false_while_the_schema_version_is_behind(self, tmp_path, scorer):
        path = tmp_path / "behind.db"
        store = Store(path)
        with store.connect() as conn:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION - 1}")
        assert not store.is_current()

    def test_a_new_database_records_the_version_it_was_written_with(self, tmp_path):
        store = Store(tmp_path / "new.db")
        with store.connect() as conn:
            recorded = conn.execute("SELECT value FROM meta WHERE key = ?", (SCORING_KEY,)).fetchone()
        assert int(recorded["value"]) == SCORING_VERSION


class TestOpening:
    def test_creating_is_opt_in(self, tmp_path):
        from cvscan.store import StoreNotFound

        missing = tmp_path / "absent.db"
        with pytest.raises(StoreNotFound):
            Store(missing, create=False)
        assert not missing.exists()

    def test_a_directory_is_refused(self, tmp_path):
        from cvscan.store import StoreUnusable

        with pytest.raises(StoreUnusable, match="directory"):
            Store(tmp_path)

    def test_a_non_database_file_is_refused(self, tmp_path):
        from cvscan.store import StoreUnusable

        junk = tmp_path / "notes.txt"
        junk.write_text("not a database")
        with pytest.raises(StoreUnusable, match="not a usable database"):
            Store(junk)

    def test_create_makes_the_file_and_its_parents(self, tmp_path):
        store = Store(tmp_path / "nested" / "cvscan.db")
        assert store.path.exists()
        assert Store(store.path, create=False).count() == 0


class TestConcurrentWriters:
    def test_several_writers_all_land(self, store, scorer):
        """The CLI, the API and the UI can all write; WAL plus a lock wait must serialize them."""
        import threading

        failures: list[str] = []

        def write(worker: int) -> None:
            try:
                for index in range(10):
                    store.upsert(
                        scorer.build(
                            candidate_id=f"w{worker}-{index}",
                            source_path=f"/cvs/{worker}-{index}.pdf",
                            cv=make_cv(full_name=f"Person {worker}-{index}"),
                        )
                    )
            except Exception as exc:  # the point of the test is that nothing is raised
                failures.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=write, args=(worker,)) for worker in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert failures == []
        assert store.count() == 50

    def test_a_reader_is_not_blocked_by_a_writer(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1")
        with store.connect() as writing:
            writing.execute("UPDATE candidates SET full_name = 'Renamed' WHERE id = 'a1'")
            # A separate connection reads the pre-commit value rather than blocking.
            assert store.count() == 1


class TestRoundTrip:
    def test_upsert_then_get_returns_an_equal_candidate(self, store, scorer):
        candidate = ingest_one(store, scorer)
        assert store.get(candidate.id) == candidate

    def test_get_unknown_id_is_none(self, store):
        assert store.get("nope") is None

    def test_reingesting_the_same_id_replaces_rather_than_duplicates(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", skills=["Python"])
        ingest_one(store, scorer, candidate_id="a1", skills=["Go", "Rust"])
        assert store.count() == 1
        assert set(store.get("a1").cv.skills) == {"Go", "Rust"}
        # The child index is rebuilt too, so the old skill no longer matches.
        assert store.search(SearchQuery(skills=["python"])) == []
        assert len(store.search(SearchQuery(skills=["go"]))) == 1

    def test_delete_removes_the_candidate_and_its_index_rows(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1")
        assert store.delete("a1") is True
        assert store.count() == 0
        assert store.search(SearchQuery(q="resume")) == []
        assert store.delete("a1") is False

    def test_known_ids_and_iteration(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1")
        ingest_one(store, scorer, candidate_id="a2")
        assert store.known_ids() == {"a1", "a2"}
        assert [c.id for c in store.iter_candidates()] == ["a1", "a2"]


class TestInvariants:
    def test_a_candidate_rejects_ranking_matches_that_do_not_line_up(self, scorer):
        """The two lists are read in lockstep by every view; a mismatch mis-attributes ranks."""
        import pytest
        from pydantic import ValidationError

        from cvscan.models import Candidate, UniversityMatch

        candidate = scorer.build(candidate_id="a1", source_path="a.pdf", cv=make_cv())
        payload = candidate.model_dump()
        payload["university_matches"] = [
            UniversityMatch(query="x").model_dump(),
            UniversityMatch(query="y").model_dump(),
        ]
        with pytest.raises(ValidationError, match="correspond one to one"):
            Candidate.model_validate(payload)

        # An empty list beside real education is the same defect, and used to slip through.
        payload["university_matches"] = []
        with pytest.raises(ValidationError, match="correspond one to one"):
            Candidate.model_validate(payload)

    def test_the_filtered_gpa_is_the_scored_gpa(self, store, scorer):
        """The index column must be the same number the score used, not a recomputation."""
        candidate = ingest_one(
            store,
            scorer,
            education=[
                make_education(degree_level=DegreeLevel.masters, gpa_value=3.0, gpa_scale=4.0),
                make_education(degree_level=DegreeLevel.bachelors, gpa_value=4.0, gpa_scale=4.0),
            ],
        )
        assert candidate.representative_gpa == pytest.approx(0.75)
        assert len(store.search(SearchQuery(gpa_min=0.7, gpa_max=0.8))) == 1


class TestFind:
    def test_finds_by_name_id_prefix_and_filename(self, store, scorer):
        ingest_one(store, scorer, candidate_id="abcdef", full_name="Amina Rahman")
        assert len(store.find("Amina")) == 1
        assert len(store.find("abc")) == 1
        assert len(store.find("abcdef.pdf")) == 1
        assert store.find("Zoltan") == []

    def test_like_wildcards_in_the_needle_are_literal(self, store, scorer):
        """`a_b` must find `a_b` only: an unescaped underscore matches any character."""
        store.upsert(scorer.build(candidate_id="w1", source_path="/cvs/a_b.pdf", cv=make_cv(full_name="Underscore")))
        store.upsert(scorer.build(candidate_id="w2", source_path="/cvs/a-b.pdf", cv=make_cv(full_name="Hyphen")))
        assert [c.id for c in store.find("a_b.pdf")] == ["w1"]
        assert [c.id for c in store.find("a-b.pdf")] == ["w2"]

    def test_a_percent_in_the_needle_is_literal(self, store, scorer):
        ingest_one(store, scorer, candidate_id="p1", full_name="Alice")
        assert store.find("%") == []


class TestSearch:
    def test_free_text_matches_the_cv_body(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", raw_text="expert in Kubernetes and Arabic NLP")
        ingest_one(store, scorer, candidate_id="a2", raw_text="frontend developer, React and CSS")
        hits = store.search(SearchQuery(q="kubernetes"))
        assert [c.id for c in hits] == ["a1"]

    def test_free_text_matches_a_name(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", full_name="Youssef Haddad")
        assert len(store.search(SearchQuery(q="haddad"))) == 1

    def test_free_text_is_prefix_matched(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", raw_text="kubernetes operator work")
        assert len(store.search(SearchQuery(q="kubern"))) == 1

    def test_unmatched_text_returns_nothing(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", raw_text="python")
        assert store.search(SearchQuery(q="haskell")) == []

    def test_filters_combine_conjunctively(self, store, scorer):
        ingest_one(
            store,
            scorer,
            candidate_id="phd",
            education=[make_education(degree_level=DegreeLevel.doctorate, gpa_value=3.9, gpa_scale=4.0)],
            experience=[make_role(start="2010-01", end=None, is_current=True, seniority=Seniority.senior)],
            skills=["Python", "PyTorch"],
        )
        ingest_one(
            store,
            scorer,
            candidate_id="grad",
            education=[make_education(degree_level=DegreeLevel.bachelors, gpa_value=2.5, gpa_scale=4.0)],
            experience=[make_role(start="2024-01", end="2025-01", seniority=Seniority.junior)],
            skills=["Python"],
        )
        assert [c.id for c in store.search(SearchQuery(degree_levels=[DegreeLevel.doctorate]))] == ["phd"]
        assert [c.id for c in store.search(SearchQuery(gpa_min=0.9))] == ["phd"]
        assert [c.id for c in store.search(SearchQuery(years_min=8))] == ["phd"]
        assert [c.id for c in store.search(SearchQuery(current_role_only=True))] == ["phd"]
        assert [c.id for c in store.search(SearchQuery(skills=["python", "pytorch"]))] == ["phd"]
        assert len(store.search(SearchQuery(skills=["python", "pytorch"], skills_match=SkillsMatch.any))) == 2
        assert store.search(SearchQuery(degree_levels=[DegreeLevel.doctorate], years_max=1)) == []

    def test_institution_filter_matches_the_resolved_name(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", education=[make_education(institution="MIT")])
        # The CV said "MIT"; the filter uses the canonical name from the ranking table.
        hits = store.search(SearchQuery(institutions=["Massachusetts Institute of Technology"]))
        assert len(hits) == 1

    def test_rank_filter_excludes_unranked_when_asked(self, store, scorer):
        ingest_one(store, scorer, candidate_id="ranked", education=[make_education(institution="MIT")])
        ingest_one(
            store,
            scorer,
            candidate_id="unranked",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
        )
        assert len(store.search(SearchQuery(max_world_rank=10, include_unranked=True))) == 2
        assert [c.id for c in store.search(SearchQuery(max_world_rank=10, include_unranked=False))] == ["ranked"]

    def test_employer_and_title_are_substring_matches(self, store, scorer):
        ingest_one(
            store,
            scorer,
            candidate_id="a1",
            experience=[make_role(employer="Peninsula Telecom", title="Data Scientist")],
        )
        assert len(store.search(SearchQuery(employer="insula tele"))) == 1  # substring, case-insensitive
        assert len(store.search(SearchQuery(employer="vodafone"))) == 0
        assert len(store.search(SearchQuery(title="scientist"))) == 1
        assert len(store.search(SearchQuery(title="manager"))) == 0

    def test_language_filter_requires_all_listed(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", languages=["Arabic", "English"])
        ingest_one(store, scorer, candidate_id="a2", languages=["English"])
        assert len(store.search(SearchQuery(languages=["english"]))) == 2
        assert [c.id for c in store.search(SearchQuery(languages=["arabic", "english"]))] == ["a1"]

    def test_sorting_and_paging(self, store, scorer):
        ingest_one(store, scorer, candidate_id="low", education=[make_education(institution="Nowhere Institute")])
        ingest_one(store, scorer, candidate_id="high", education=[make_education(institution="MIT")])
        ordered = store.search(SearchQuery(sort=Sort.education))
        assert [c.id for c in ordered] == ["high", "low"]
        assert [c.id for c in store.search(SearchQuery(sort=Sort.education, limit=1))] == ["high"]
        assert [c.id for c in store.search(SearchQuery(sort=Sort.education, limit=1, offset=1))] == ["low"]

    def test_filters_on_the_candidates_own_details(self, store, scorer):
        """Every extracted field is filterable, contact details included."""
        ingest_one(
            store,
            scorer,
            candidate_id="northwind",
            email="Amina@northwind.example",
            phone="+974 4454 1234",
            location="Doha, Qatar",
            headline="Research engineer, Arabic NLP",
        )
        ingest_one(store, scorer, candidate_id="other", email="marcus@example.com", location="Austin, Texas")

        assert [c.id for c in store.search(SearchQuery(email="@northwind.example"))] == ["northwind"]
        assert [c.id for c in store.search(SearchQuery(phone="4454"))] == ["northwind"]
        assert [c.id for c in store.search(SearchQuery(location="Qatar"))] == ["northwind"]
        assert [c.id for c in store.search(SearchQuery(headline="Arabic"))] == ["northwind"]
        assert [c.id for c in store.search(SearchQuery(location="Austin"))] == ["other"]

    def test_substring_filters_ignore_case_outside_ascii(self, store, scorer):
        """SQLite's own LIKE only folds ASCII, so "öre" would miss "Örebro"."""
        ingest_one(store, scorer, candidate_id="se", location="Örebro, Sweden", headline="Économètre")
        ingest_one(store, scorer, candidate_id="qa", location="Doha, Qatar")
        assert [c.id for c in store.search(SearchQuery(location="öre"))] == ["se"]
        assert [c.id for c in store.search(SearchQuery(location="ÖRE"))] == ["se"]
        assert [c.id for c in store.search(SearchQuery(headline="économ"))] == ["se"]
        assert [c.id for c in store.search(SearchQuery(location="DOHA"))] == ["qa"]

    def test_employer_and_title_fold_the_same_way(self, store, scorer):
        ingest_one(store, scorer, candidate_id="dk", experience=[make_role(employer="Ørsted", title="Ingénieur")])
        assert [c.id for c in store.search(SearchQuery(employer="ørsted"))] == ["dk"]
        assert [c.id for c in store.search(SearchQuery(title="INGÉNIEUR"))] == ["dk"]

    def test_a_whitespace_only_detail_is_no_filter(self, store, scorer):
        """`LIKE '%%'` would quietly mean "has an email at all"."""
        ingest_one(store, scorer, candidate_id="with", email="a@b.org")
        ingest_one(store, scorer, candidate_id="without", email=None)
        assert len(store.search(SearchQuery(email="   "))) == 2

    def test_filters_on_certifications(self, store, scorer):
        ingest_one(store, scorer, candidate_id="aws", certifications=["AWS Certified Solutions Architect", "PMP"])
        ingest_one(store, scorer, candidate_id="none", certifications=[])
        assert [c.id for c in store.search(SearchQuery(certifications=["pmp"]))] == ["aws"]
        # Every listed certification must be present, as with languages.
        assert store.search(SearchQuery(certifications=["PMP", "CFA"])) == []

    def test_filters_on_links(self, store, scorer):
        """A substring, so "github" finds a profile URL without knowing the whole thing."""
        ingest_one(store, scorer, candidate_id="dev", links=["https://GitHub.com/amina", "https://amina.dev"])
        ingest_one(store, scorer, candidate_id="paper", links=["https://scholar.google.com/x"])
        assert [c.id for c in store.search(SearchQuery(link="github"))] == ["dev"]
        assert [c.id for c in store.search(SearchQuery(link="scholar"))] == ["paper"]

    def test_filters_on_the_publication_count(self, store, scorer):
        ingest_one(store, scorer, candidate_id="prolific", publications_count=12)
        ingest_one(store, scorer, candidate_id="some", publications_count=2)
        ingest_one(store, scorer, candidate_id="none", publications_count=None)
        assert [c.id for c in store.search(SearchQuery(publications_min=5))] == ["prolific"]
        assert sorted(c.id for c in store.search(SearchQuery(publications_min=1))) == ["prolific", "some"]

    def test_certifications_are_offered_as_a_facet(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a", certifications=["PMP"])
        ingest_one(store, scorer, candidate_id="b", certifications=["pmp", "CFA"])
        assert store.facets().certifications == [("PMP", 2), ("CFA", 1)]

    def test_name_sort_uses_the_label_unnamed_candidates_are_shown_under(self, store, scorer):
        """The stored origins sort the other way round from the names on screen."""
        store.upsert(scorer.build(candidate_id="a", source_path="upload:alice.pdf", cv=make_cv(full_name=None)))
        store.upsert(scorer.build(candidate_id="b", source_path="/cvs/2026/bob.pdf", cv=make_cv(full_name=None)))
        assert [c.id for c in store.search(SearchQuery(sort=Sort.name))] == ["a", "b"]

    def test_rank_sort_puts_unranked_last(self, store, scorer):
        ingest_one(store, scorer, candidate_id="unranked", education=[make_education(institution="Nowhere Institute")])
        ingest_one(store, scorer, candidate_id="ranked", education=[make_education(institution="MIT")])
        assert [c.id for c in store.search(SearchQuery(sort=Sort.rank))] == ["ranked", "unranked"]


class TestUnrankedExclusion:
    def test_exclude_unranked_alone_drops_unmatched_institutions(self, store, scorer):
        ingest_one(store, scorer, candidate_id="ranked", education=[make_education(institution="MIT")])
        ingest_one(
            store,
            scorer,
            candidate_id="unranked",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
        )
        hits = store.search(SearchQuery(include_unranked=False))
        assert [c.id for c in hits] == ["ranked"]


class TestBlankFilters:
    def test_a_blank_skill_filter_returns_everyone(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1")
        for match in (SkillsMatch.all, SkillsMatch.any):
            assert len(store.search(SearchQuery(skills=["  "], skills_match=match))) == 1


class TestCountMatching:
    def test_counts_all_matches_ignoring_paging(self, store, scorer):
        for index in range(5):
            ingest_one(store, scorer, candidate_id=f"a{index}", raw_text="python engineer")
        query = SearchQuery(q="python", limit=2, offset=1)
        assert len(store.search(query)) == 2
        assert store.count_matching(query) == 5

    def test_respects_the_filters(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", skills=["Python"])
        ingest_one(store, scorer, candidate_id="a2", skills=["Go"])
        assert store.count_matching(SearchQuery(skills=["python"])) == 1
        assert store.count_matching(SearchQuery()) == 2

    def test_zero_when_nothing_matches(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1")
        assert store.count_matching(SearchQuery(q="haskell")) == 0


class TestProbableDuplicates:
    def test_reports_two_files_for_the_same_email(self, store, scorer):
        ingest_one(store, scorer, candidate_id="v1", full_name="Amina Rahman", email="a@example.com")
        ingest_one(store, scorer, candidate_id="v2", full_name="Amina R.", email="A@Example.com  ")
        duplicates = store.probable_duplicates()
        assert len(duplicates) == 1
        assert sorted(duplicates[0][1]) == ["Amina R.", "Amina Rahman"]

    def test_distinct_people_are_not_reported(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", email="a@example.com")
        ingest_one(store, scorer, candidate_id="a2", email="b@example.com")
        assert store.probable_duplicates() == []

    def test_an_unnamed_upload_is_labelled_by_its_filename(self, store, scorer):
        """`upload:` is provenance, not a name to show a reviewer next to a person."""
        for index, source in enumerate(("upload:resume.pdf", "/cvs/2026/resume.pdf")):
            store.upsert(
                scorer.build(
                    candidate_id=f"u{index}",
                    source_path=source,
                    cv=make_cv(full_name=None, email="same@example.com"),
                )
            )
        assert sorted(store.probable_duplicates()[0][1]) == ["resume.pdf", "resume.pdf"]

    def test_missing_emails_are_not_a_collision(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", email=None)
        ingest_one(store, scorer, candidate_id="a2", email=None)
        assert store.probable_duplicates() == []


class TestFacets:
    def test_empty_store(self, store):
        facets = store.facets()
        assert facets.total == 0
        assert facets.institutions == []

    def test_counts_candidates_not_rows(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", skills=["Python", "Python "])
        skills = dict(store.facets().skills)
        assert skills["Python"] == 1

    def test_no_rank_range_is_reported_when_nothing_is_ranked(self, store, scorer):
        """A fabricated 1-1 range would tell the user something untrue about their corpus."""
        ingest_one(
            store,
            scorer,
            candidate_id="a1",
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
        )
        assert store.facets().world_ranks is None

    def test_reports_values_and_ranges(self, store, scorer):
        ingest_one(store, scorer, candidate_id="a1", education=[make_education(institution="MIT")])
        ingest_one(store, scorer, candidate_id="a2", education=[make_education(institution="University of Oxford")])
        facets = store.facets()
        assert facets.total == 2
        assert dict(facets.institutions)["Massachusetts Institute of Technology"] == 1
        assert dict(facets.countries)["United Kingdom"] == 1
        assert facets.world_ranks == (2, 5)
        assert facets.years_experience[1] > 0
        assert dict(facets.degree_levels)["bachelors"] == 2


class TestTheDocumentBehindARecord:
    """A candidate's id is the SHA-256 of the PDF it was extracted from, which is what lets any
    surface prove that a file on disk is that document rather than whatever now sits at the path."""

    def _pdf(self, path: Path, text: str) -> Path:
        from reportlab.pdfgen import canvas

        page = canvas.Canvas(str(path))
        page.drawString(40, 800, text)
        page.save()
        return path

    def _ingested(self, store: Store, scorer: Scorer, pdf: Path) -> object:
        import hashlib

        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        candidate = scorer.build(candidate_id=digest, source_path=str(pdf), cv=make_cv(), raw_text="body")
        store.upsert(candidate)
        return candidate

    def test_the_ingested_document_is_found_and_read(self, tmp_path, store, scorer):
        pdf = self._pdf(tmp_path / "cv.pdf", "Someone")
        candidate = self._ingested(store, scorer, pdf)
        assert store.source_pdf(candidate) == pdf
        with store.open_source_pdf(candidate) as handle:
            assert handle.read() == pdf.read_bytes(), "the handle must start at the beginning"

    def test_the_stores_own_copy_answers_for_an_upload(self, tmp_path, store, scorer):
        """What an upload leaves behind: the path it was read from is long gone."""
        import hashlib

        pdf = self._pdf(tmp_path / "cv.pdf", "Uploaded Person")
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        candidate = scorer.build(candidate_id=digest, source_path="upload:cv.pdf", cv=make_cv(), raw_text="body")
        store.upsert(candidate)
        assert store.source_pdf(candidate) is None
        store.keep_original(candidate.id, pdf)
        assert store.source_pdf(candidate) == store.original_path(candidate.id)

    def test_another_document_at_the_same_path_is_refused(self, tmp_path, store, scorer):
        pdf = self._pdf(tmp_path / "cv.pdf", "The ingested one")
        candidate = self._ingested(store, scorer, pdf)
        self._pdf(tmp_path / "cv.pdf", "A different CV entirely, replacing the first")
        assert store.source_pdf(candidate) is None
        assert store.open_source_pdf(candidate) is None

    def test_a_file_swapped_after_the_check_is_not_the_one_served(self, tmp_path, store, scorer):
        """The handle is checked and read; the path is only how it was found. A caller that reopened
        the path to send it would send whatever had taken that name in the meantime."""
        pdf = self._pdf(tmp_path / "cv.pdf", "The ingested one")
        candidate = self._ingested(store, scorer, pdf)
        wanted = pdf.read_bytes()

        handle = store.open_source_pdf(candidate)
        assert handle is not None
        self._pdf(tmp_path / "cv.pdf", "Somebody else entirely, put here after the check")
        with handle:
            assert handle.read() == wanted

    def test_what_is_not_a_pdf_is_never_opened(self, tmp_path, store, scorer):
        other = tmp_path / "notes.txt"
        other.write_text("not a pdf", encoding="utf-8")
        candidate = scorer.build(candidate_id="c1", source_path=str(other), cv=make_cv(), raw_text="body")
        store.upsert(candidate)
        assert store.open_source_pdf(candidate) is None

    def test_something_too_large_to_be_a_cv_is_refused_without_reading_it(self, tmp_path, store, scorer):
        """A `source_path` is stored data, and can come to name a disk image. Only the hash could
        refuse that, and hashing it means reading all of it -- so the size refuses it first."""
        from cvscan.store import MOST_A_CV_CAN_BE

        huge = tmp_path / "huge.pdf"
        with huge.open("wb") as handle:  # sparse: the bytes are never actually written or read
            handle.truncate(MOST_A_CV_CAN_BE + 1)
        candidate = scorer.build(candidate_id="c1", source_path=str(huge), cv=make_cv(), raw_text="body")
        store.upsert(candidate)

        opened: list[str] = []
        real_open = Path.open

        def watched(self, *args, **kwargs):
            opened.append(str(self))
            return real_open(self, *args, **kwargs)

        import pytest as _pytest

        with _pytest.MonkeyPatch.context() as patch:
            patch.setattr(Path, "open", watched)
            assert store.open_source_pdf(candidate) is None
        assert str(huge) not in opened, "the file was opened despite being too large to be a CV"

    def test_a_path_this_machine_cannot_see(self, tmp_path, store, scorer):
        candidate = scorer.build(
            candidate_id="c1", source_path=str(tmp_path / "gone.pdf"), cv=make_cv(), raw_text="body"
        )
        store.upsert(candidate)
        assert store.open_source_pdf(candidate) is None


def test_an_old_sqlite_is_refused_at_the_door(tmp_path, monkeypatch):
    """Several writes here are one statement on purpose -- a version allocated by the insert that
    stores it, a message appended only while its turn still holds the conversation -- and RETURNING
    is what makes that possible. A build too old for it fails now, clearly, rather than in the
    middle of somebody's request."""
    from cvscan.store import NEEDS_SQLITE, StoreUnusable

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 0))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.34.0")
    with pytest.raises(StoreUnusable) as raised:
        Store(tmp_path / "old.db")
    assert "3.35" in str(raised.value) and "3.34.0" in str(raised.value)
    assert NEEDS_SQLITE == (3, 35, 0)


class TestAColumnAddedToAnyTableReachesAnOlderStore:
    """`CREATE TABLE IF NOT EXISTS` leaves a table that already exists exactly as it was, so every
    column added after a table first shipped has to be migrated explicitly.

    This was checked for `candidates` and nowhere else, and the mechanism was hard-coded to that
    one table -- so when `focus` grew `read_from` there was no way to register it. The live store
    ended up recording the current `user_version` over a `focus` table with no such column:
    browsing worked and every `upsert` raised, which is a corpus that can no longer be added to.
    """

    @staticmethod
    def _candidate(store: Store, candidate_id: str = "c1"):
        from .conftest import TODAY

        return Scorer(today=TODAY).build(
            candidate_id=candidate_id, source_path=f"/cvs/{candidate_id}.pdf", cv=make_cv()
        )

    @pytest.mark.parametrize(
        ("table", "column"),
        [(table, column) for table, added in ADDED_COLUMNS.items() for column in added],
    )
    def test_reopening_restores_it(self, tmp_path: Path, table: str, column: str):
        """Every column the migration knows about, on whichever table it belongs to."""
        path = tmp_path / "old.db"
        Store(path).upsert(self._candidate(Store(path)))
        with sqlite3.connect(path) as conn:
            # Indexes over the column go first: SQLite refuses to drop a column one refers to, and
            # a store old enough to lack the column never had its index either. `SCHEMA` recreates
            # them, so this also checks the index comes back and not just the column.
            indexed = [
                name
                for name, sql in conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", (table,)
                ).fetchall()
                if sql and column in sql
            ]
            for name in indexed:
                conn.execute(f"DROP INDEX {name}")
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        assert column not in self._columns(path, table), "the fixture did not actually age the store"

        Store(path)
        assert column in self._columns(path, table)
        with sqlite3.connect(path) as conn:
            back = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert back.issuperset(indexed), "the column is back but what indexed it is not"

    @staticmethod
    def _columns(path: Path, table: str) -> set[str]:
        with sqlite3.connect(path) as conn:
            return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}

    def test_a_store_judged_before_fingerprints_can_still_be_added_to(self, tmp_path: Path):
        """The live failure, end to end: a `focus` table from before `read_from` existed, holding
        judgements, and a candidate being written to it."""
        path = tmp_path / "live.db"
        store = Store(path)
        store.upsert(self._candidate(store))
        store.remember_focus("c1", Focus(field=FieldOfWork.ai, because="builds models"), read_from="abc")
        with sqlite3.connect(path) as conn:
            conn.execute("ALTER TABLE focus DROP COLUMN read_from")

        store = Store(path)
        store.upsert(self._candidate(store))  # raised `no such column: read_from`
        assert store.search(SearchQuery()), "and the candidate is in the store"

    def test_a_judgement_from_before_fingerprints_is_not_treated_as_current(self, tmp_path: Path):
        """The migrated rows carry ''. A judgement whose provenance the database cannot show is
        one no reader is entitled to trust, so it reads as unjudged and the next pass redoes it --
        rather than being blessed by a migration that cannot know what it was read from."""
        path = tmp_path / "blank.db"
        store = Store(path)
        store.upsert(self._candidate(store))
        store.remember_focus("c1", Focus(field=FieldOfWork.ai, because="builds models"), read_from="abc")
        with sqlite3.connect(path) as conn:
            conn.execute("ALTER TABLE focus DROP COLUMN read_from")

        store = Store(path)
        assert store.focus_for("c1", "whatever-it-reads-now") is None
        assert store.unjudged_candidates({"c1": "whatever-it-reads-now"}) == ["c1"]


def test_a_half_created_store_still_migrates_the_tables_it_does_have(tmp_path: Path):
    """ "No `candidates` table" was read as "a new database", so every other table's migration was
    skipped and the current version stamped over whatever shape they happened to be in. A creation
    interrupted partway leaves exactly that: some tables present, and now marked up to date."""
    path = tmp_path / "half.db"
    Store(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE focus DROP COLUMN read_from")
        conn.execute("DROP TABLE candidates")

    Store(path)
    with sqlite3.connect(path) as conn:
        assert "read_from" in {row[1] for row in conn.execute("PRAGMA table_info(focus)")}
