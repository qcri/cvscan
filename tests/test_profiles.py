"""The positions file: what it accepts, how it places a candidate, and a file of one's own end to end."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from cvscan.profiles import PROFILES, PROFILES_ENV, Measures, ProfilesError, load_profiles, parse_profiles, shipped_text

REPO = Path(__file__).resolve().parent.parent


def measures(**overrides) -> Measures:
    fields = {"years": 0.0, "ai_years": 0.0, "leadership_years": 0.0, "holds_doctorate": False}
    fields["doctorate_in_field"] = False
    return Measures(**(fields | overrides))


def ladder(*positions: dict, **fields) -> dict:
    return {"id": "data", "label": "Data", "positions": list(positions), **fields}


def profiles(*ladders: dict) -> str:
    return json.dumps({"ladders": list(ladders)})


JUNIOR = {"id": "junior-analyst", "label": "Junior Analyst"}
ANALYST = {"id": "analyst", "label": "Analyst", "more_than": {"years": 3}}
LEAD = {"id": "lead-analyst", "label": "Lead Analyst", "more_than": {"years": 8, "leadership_years": 2}}


class TestTheShippedFile:
    def test_it_is_what_cvscan_runs_by_default(self):
        assert parse_profiles(shipped_text()) == PROFILES

    def test_it_reads_the_same_under_a_fingerprint_that_does_not_drift(self):
        """The fingerprint decides when a store is rescored, so reading the file twice must agree."""
        assert parse_profiles(shipped_text()).fingerprint() == PROFILES.fingerprint()


class TestWhatTheFileMayNotSay:
    """A file that cannot work is refused when cvscan starts, naming the problem."""

    @pytest.mark.parametrize(
        ("text", "said"),
        [
            ("{", "not valid JSON"),
            (profiles(), "ladders"),
            (profiles(ladder()), "positions"),
            (profiles(ladder(JUNIOR), ladder(JUNIOR, id="other")), "used twice"),
            (profiles(ladder(ANALYST)), "must set no thresholds"),
            (profiles(ladder(JUNIOR, {"id": "flat", "label": "Flat"})), "sets no thresholds"),
            (profiles(ladder(JUNIOR, LEAD, ANALYST)), "asks for less years than 'lead-analyst'"),
            (profiles(ladder(JUNIOR, LEAD, ANALYST | {"more_than": {"years": 9}})), "asks for less leadership_years"),
            (profiles(ladder(JUNIOR | {"sort": "by-vibes"})), "sort"),
            (profiles(ladder(JUNIOR | {"Label": "typo"})), "Extra inputs"),
            (profiles(ladder(JUNIOR | {"id": "Junior Analyst"})), "id"),
            (profiles(ladder(JUNIOR, doctorate="sometimes")), "doctorate"),
            (profiles(ladder(JUNIOR | {"h_index_bar": -1})), "h_index_bar"),
            # Overflows to infinity, which would fingerprint the same as no threshold at all.
            (
                '{"ladders": [{"id": "data", "label": "Data", "positions": [{"id": "a", "label": "A"}, '
                '{"id": "b", "label": "B", "more_than": {"years": 1e309}}]}]}',
                "finite",
            ),
            (profiles(ladder(JUNIOR, ANALYST | {"label": "junior analyst"})), "label 'junior analyst' is used twice"),
            (profiles(ladder(JUNIOR | {"label": "Featured"})), "group of its own"),
            # Python's enum reserves a few names an id could otherwise take.
            (profiles(ladder({"id": "mro", "label": "MRO"})), "cannot be used as a name"),
        ],
    )
    def test_refused(self, text, said):
        with pytest.raises(ProfilesError, match=said):
            parse_profiles(text)

    def test_a_ladder_and_a_position_may_not_share_an_id(self):
        with pytest.raises(ProfilesError, match="used twice"):
            parse_profiles(profiles(ladder(JUNIOR | {"id": "data"})))

    def test_a_missing_file_names_the_setting(self, tmp_path):
        with pytest.raises(ProfilesError, match=PROFILES_ENV):
            load_profiles(tmp_path / "absent.json")

    def test_an_empty_setting_means_the_shipped_file(self, monkeypatch):
        """Compose forwards unset settings as empty strings."""
        monkeypatch.setenv(PROFILES_ENV, "")
        assert load_profiles() == PROFILES


class TestPlacing:
    file = parse_profiles(profiles(ladder(JUNIOR, ANALYST, LEAD)))

    def test_the_first_rung_takes_everyone_the_ladder_admits(self):
        assert self.file.place(measures()) == ["junior-analyst"]

    def test_a_threshold_is_strictly_more_than(self):
        """A candidate exactly on a boundary keeps the rung below."""
        assert self.file.place(measures(years=3)) == ["junior-analyst"]
        assert self.file.place(measures(years=3.1)) == ["analyst"]

    def test_every_threshold_of_a_rung_must_be_passed(self):
        assert self.file.place(measures(years=20)) == ["analyst"]
        assert self.file.place(measures(years=20, leadership_years=2.5)) == ["lead-analyst"]

    def test_a_ladder_closed_to_doctorates(self):
        closed = parse_profiles(profiles(ladder(JUNIOR, doctorate="excluded")))
        assert closed.place(measures(holds_doctorate=True)) == []
        assert closed.place(measures()) == ["junior-analyst"]

    def test_a_ladder_that_requires_a_doctorate_in_the_field(self):
        """Any doctorate is not enough: it has to be in computing or mathematics."""
        required = parse_profiles(profiles(ladder(JUNIOR, doctorate="required")))
        assert required.place(measures(holds_doctorate=True)) == []
        assert required.place(measures(holds_doctorate=True, doctorate_in_field=True)) == ["junior-analyst"]

    def test_one_rung_per_ladder_in_the_files_order(self):
        both = parse_profiles(profiles(ladder(JUNIOR), ladder({"id": "intern", "label": "Intern"}, id="other")))
        assert both.place(measures()) == ["junior-analyst", "intern"]

    def test_a_band_only_where_years_alone_decide_the_rung_and_the_one_above(self):
        data = self.file.ladders[0]
        junior, analyst, lead = data.positions
        assert data.band(junior) == (None, 3)
        # Someone with forty years and no leading is still an Analyst, so it has no upper bound in years.
        assert data.band(analyst) is None
        assert data.band(lead) is None


#: A file of one's own: a single ladder, open to everyone, with an h-index bar on its top rung.
CUSTOM = {
    "ladders": [
        {
            "id": "data",
            "label": "Data",
            "positions": [
                {"id": "junior-analyst", "label": "Junior Analyst", "sort": "education-then-experience"},
                {"id": "analyst", "label": "Analyst", "more_than": {"years": 3}},
                {
                    "id": "lead-analyst",
                    "label": "Lead Analyst",
                    "more_than": {"years": 8},
                    "h_index_bar": 5,
                },
            ],
        }
    ]
}


def run_with(profiles_file: Path, script: str) -> str:
    """Run `script` in a fresh interpreter that reads `profiles_file`, and return what it printed.

    A fresh one because the file is read once, at import, the way a deployment reads it.
    """
    env = os.environ | {PROFILES_ENV: str(profiles_file), "CVSCAN_LOOKUP_H_INDEX": "0"}
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


class TestAFileOfOnesOwn:
    def test_the_positions_come_from_it_everywhere(self, tmp_path):
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(CUSTOM))
        printed = run_with(
            path,
            f"""
            from cvscan.interpret import Request
            from cvscan.models import ROLE_LABELS, Role
            from cvscan.scoring import Scorer
            from cvscan.search import ROLE_PRESETS, SearchQuery, for_role
            from cvscan.store import Store
            from tests.conftest import TODAY, make_cv, make_role

            print(sorted(role.value for role in Role))
            scorer = Scorer(today=TODAY)
            store = Store({str(tmp_path / "cv.db")!r}, scorer=scorer)
            for name, start in (("New", "2024-01"), ("Mid", "2020-01"), ("Old", "2010-01")):
                cv = make_cv(full_name=name, experience=[make_role(start=start, end="2025-12")])
                store.upsert(scorer.build(candidate_id=name, source_path=name + ".pdf", cv=cv))
            for candidate in sorted(store.iter_candidates(), key=lambda one: one.id):
                print(candidate.id, [role.value for role in candidate.fits_roles])
            for role in Role:
                found = [one.id for one in store.search(for_role(SearchQuery(), role))]
                print(role.value, found, ROLE_PRESETS[role].describe())
            print(Request.model_json_schema()["$defs"]["Role"]["enum"])
            """,
        )
        lines = printed.splitlines()
        assert lines[0] == "['analyst', 'junior-analyst', 'lead-analyst']"
        assert "Mid ['analyst']" in lines
        assert "New ['junior-analyst']" in lines
        assert "Old ['lead-analyst']" in lines
        assert (
            "junior-analyst ['New'] net experience up to 3 years, "
            "featured first, then education score, then experience score" in lines
        )
        assert any(line.startswith("analyst ['Mid'] net experience over 3 up to 8 years") for line in lines)
        assert any(line.startswith("lead-analyst ['Old'] net experience over 8 years") for line in lines)
        assert lines[-1] == "['junior-analyst', 'analyst', 'lead-analyst']"

    def test_a_store_placed_under_another_file_is_placed_again_when_opened(self, tmp_path):
        """No model call: the extractions are saved, so a changed file costs a rescore."""
        from cvscan.models import Role
        from cvscan.scoring import Scorer
        from cvscan.store import Store

        from .conftest import TODAY, make_cv, make_role

        db = tmp_path / "cv.db"
        scorer = Scorer(today=TODAY)
        store = Store(db, scorer=scorer)
        cv = make_cv(full_name="Old", experience=[make_role(start="2014-01", end="2025-12")])
        store.upsert(scorer.build(candidate_id="old", source_path="old.pdf", cv=cv))
        assert [one.fits_roles for one in store.iter_candidates()] == [[Role.senior_software_engineer]]

        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(CUSTOM))
        printed = run_with(
            path,
            f"""
            from cvscan.store import Store
            store = Store({str(db)!r})
            print([[role.value for role in one.fits_roles] for one in store.iter_candidates()], store.is_current())
            """,
        )
        assert printed.strip() == "[['lead-analyst']] True"

        # And back: the shipped file's positions return, and a position the other file named and
        # this one does not is never a reason a stored row cannot be read.
        reopened = Store(db, scorer=scorer)
        assert [one.fits_roles for one in reopened.iter_candidates()] == [[Role.senior_software_engineer]]

    def test_a_broken_file_stops_cvscan_with_the_reason(self, tmp_path):
        path = tmp_path / "profiles.json"
        path.write_text(profiles(ladder(JUNIOR), ladder(JUNIOR, id="other")))
        env = os.environ | {PROFILES_ENV: str(path)}
        done = subprocess.run(
            [sys.executable, "-c", "import cvscan.models"], cwd=REPO, env=env, capture_output=True, text=True
        )
        assert done.returncode != 0
        assert "'junior-analyst' is used twice" in done.stderr


class TestAStoreFromBeforeTheFile:
    def test_its_retired_columns_go_and_its_positions_are_filled(self, tmp_path):
        """An earlier build wrote the research rung to `science_role` and nothing writes it now, so a
        rescored row would read NULL there -- and the analyst agent reads columns, so it would see a
        store without scientists. The upgrade drops it, and its index, and fills `positions`."""
        import sqlite3

        from cvscan.models import Role
        from cvscan.scoring import Scorer
        from cvscan.store import SCHEMA_VERSION, Store

        from .conftest import TODAY, make_cv, make_education, make_role

        db = tmp_path / "cv.db"
        scorer = Scorer(today=TODAY)
        store = Store(db, scorer=scorer)
        doctor = make_cv(
            full_name="Doctor",
            education=[
                make_education(
                    degree="PhD Computer Science", degree_level="doctorate", discipline="computing", end_year=2015
                )
            ],
            experience=[make_role(start="2015-01", end="2025-12")],
        )
        store.upsert(scorer.build(candidate_id="doctor", source_path="doctor.pdf", cv=doctor))
        conn = sqlite3.connect(db)
        conn.executescript(
            """
            ALTER TABLE candidates ADD COLUMN science_role TEXT;
            CREATE INDEX idx_candidates_science_role ON candidates(science_role);
            ALTER TABLE candidates ADD COLUMN doctorate_in_field INTEGER NOT NULL DEFAULT 0;
            CREATE INDEX idx_candidates_doctorate ON candidates(doctorate_in_field);
            UPDATE candidates SET positions = '', field_doctorate = 0;
            DELETE FROM meta WHERE key = 'profiles';
            PRAGMA user_version = 11;
            """
        )
        conn.close()

        reopened = Store(db, scorer=scorer)
        assert reopened.is_current()
        conn = sqlite3.connect(db)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(candidates)")}
        assert not columns & {"science_role", "doctorate_in_field"}
        assert conn.execute("SELECT positions, field_doctorate FROM candidates").fetchone() == (",scientist,", 1)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        conn.close()
        assert [one.fits_roles for one in reopened.iter_candidates()] == [[Role.scientist]]


class TestTwoFilesOnOneStore:
    def test_a_write_under_another_file_is_refused(self, tmp_path):
        """A row placed under one file in a store recorded as placed under another would never be
        placed again, because the store believes it already is."""
        import sqlite3

        from cvscan.scoring import Scorer
        from cvscan.store import ProfilesMismatch, Store

        from .conftest import TODAY, make_cv

        scorer = Scorer(today=TODAY)
        store = Store(tmp_path / "cv.db", scorer=scorer)
        conn = sqlite3.connect(tmp_path / "cv.db")
        with conn:
            conn.execute("UPDATE meta SET value = 'another-file' WHERE key = 'profiles'")
        conn.close()
        candidate = scorer.build(candidate_id="c", source_path="c.pdf", cv=make_cv())
        with pytest.raises(ProfilesMismatch, match="CVSCAN_PROFILES"):
            store.upsert(candidate)
        with pytest.raises(ProfilesMismatch):
            store.upsert_many([candidate])


class TestFeaturedAcrossLadders:
    def test_a_bar_on_one_ladder_does_not_veto_the_ordinary_grounds_on_another(self, tmp_path):
        """Featured on a top employer stays when the candidate also fits a barred rung elsewhere,
        and is lost only where every position they fit asks for an index they do not have."""
        both = {
            "ladders": [
                {"id": "eng", "label": "Eng", "positions": [{"id": "engineer", "label": "Engineer"}]},
                {
                    "id": "lab",
                    "label": "Lab",
                    "positions": [{"id": "researcher", "label": "Researcher", "h_index_bar": 20}],
                },
            ]
        }
        only_barred = {"ladders": [both["ladders"][1]]}
        script = """
            from cvscan.employers import load_table
            from cvscan.scoring import Scorer, featured_reasons
            from tests.conftest import TODAY, make_cv, make_role

            scorer = Scorer(today=TODAY)
            cv = make_cv(experience=[make_role(employer="Google", start="2014-01", end="2025-12")])
            print(featured_reasons(cv, scorer.match_institutions(cv), load_table(), today=TODAY))
            """
        for name, data in (("both", both), ("barred", only_barred)):
            path = tmp_path / f"{name}.json"
            path.write_text(json.dumps(data))
            printed = run_with(path, script).strip()
            if name == "both":
                assert "Google" in printed, printed
            else:
                assert printed == "[]", printed

    def test_an_explicit_rescore_records_the_file_it_placed_under(self, tmp_path):
        """Otherwise a store re-placed by a process reading another file would still be recorded
        under the first, and a reopen under that one would never place its rows again."""
        import sqlite3

        from cvscan.profiles import PROFILES
        from cvscan.scoring import Scorer
        from cvscan.store import PROFILES_KEY, RESCORING, Store

        from .conftest import TODAY, make_cv

        db = tmp_path / "cv.db"
        scorer = Scorer(today=TODAY)
        store = Store(db, scorer=scorer)
        store.upsert(scorer.build(candidate_id="c", source_path="c.pdf", cv=make_cv()))

        def recorded() -> str:
            conn = sqlite3.connect(db)
            try:
                return conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()[0]
            finally:
                conn.close()

        def record(value: str) -> None:
            conn = sqlite3.connect(db)
            with conn:
                conn.execute("UPDATE meta SET value = ? WHERE key = ?", (value, PROFILES_KEY))
            conn.close()

        record("another-file")
        assert store.rescore(scorer) == 1
        assert recorded() == PROFILES.fingerprint()
        assert store.is_current()

        # A rescore cut short leaves its mark: stale to every reader, open to its own writer.
        record(f"{RESCORING}{PROFILES.fingerprint()}:cut-short")
        assert not store.is_current()
        store.upsert(scorer.build(candidate_id="d", source_path="d.pdf", cv=make_cv(full_name="D")))


class TestCompetingRescores:
    """A rescore owns the store while it walks it, and checks it still does before every chunk and
    before recording that it finished."""

    def _store_taken_over_midway(self, tmp_path, monkeypatch, takeover: str):
        import sqlite3

        from cvscan.scoring import Scorer
        from cvscan.store import PROFILES_KEY, Store

        from .conftest import TODAY, make_cv

        db = tmp_path / "cv.db"
        scorer = Scorer(today=TODAY)
        store = Store(db, scorer=scorer)
        for name in ("a", "b", "c"):
            store.upsert(scorer.build(candidate_id=name, source_path=f"{name}.pdf", cv=make_cv(full_name=name)))
        monkeypatch.setattr("cvscan.store.maintenance.REINDEX_CHUNK", 1)
        walk = Store._walk_rebuilding
        chunks = []

        def taken_over(self, rebuild, *, before_chunk=None):
            def check(conn):
                chunks.append(1)
                if len(chunks) == 2:  # another process takes the store over between chunks
                    other = sqlite3.connect(db)
                    with other:
                        other.execute("UPDATE meta SET value = ? WHERE key = ?", (takeover, PROFILES_KEY))
                    other.close()
                return before_chunk(conn)

            return walk(self, rebuild, before_chunk=check)

        monkeypatch.setattr(Store, "_walk_rebuilding", taken_over)

        def recorded() -> str:
            conn = sqlite3.connect(db)
            try:
                return conn.execute("SELECT value FROM meta WHERE key = ?", (PROFILES_KEY,)).fetchone()[0]
            finally:
                conn.close()

        return store, scorer, recorded

    def test_one_under_another_file_stops_this_one_and_nothing_is_recorded_as_done(self, tmp_path, monkeypatch):
        from cvscan.store import RESCORING, ProfilesMismatch

        foreign = f"{RESCORING}another-file:token"
        store, scorer, recorded = self._store_taken_over_midway(tmp_path, monkeypatch, foreign)
        with pytest.raises(ProfilesMismatch, match="different profiles file"):
            store.rescore(scorer)
        assert recorded() == foreign

    def test_one_under_the_same_file_is_left_to_finish(self, tmp_path, monkeypatch):
        """The UI and the API opening a stale store together: the one that lost stops quietly, and
        does not record the store as done for the one still walking it."""
        from cvscan.store import RESCORING

        same = f"{RESCORING}{PROFILES.fingerprint()}:the-other-process"
        store, scorer, recorded = self._store_taken_over_midway(tmp_path, monkeypatch, same)
        assert store.rescore(scorer) == 1
        assert recorded() == same
        assert not store.is_current()

    def test_the_one_that_stopped_does_not_answer_queries_until_the_walk_is_done(self, tmp_path, monkeypatch):
        """Startup's rebuild handed over to the other process: this store stays owed, and its next
        query finishes the job rather than reading rows still placed under the old file."""
        from cvscan.search import SearchQuery
        from cvscan.store import RESCORING

        same = f"{RESCORING}{PROFILES.fingerprint()}:the-other-process"
        store, _, recorded = self._store_taken_over_midway(tmp_path, monkeypatch, same)
        store._rebuild(schema=False, scores=True)
        assert store._owed == (False, True)
        assert recorded() == same
        # The other process died: the query that comes next does the walk itself.
        monkeypatch.undo()
        assert len(store.search(SearchQuery())) == 3
        assert store._owed is None
        assert store.is_current()
