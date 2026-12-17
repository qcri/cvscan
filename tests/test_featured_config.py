"""The Featured label as a setting: the `featured` block of the positions file and `featured_first`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvscan import profiles
from cvscan.api import app, get_settings, get_store
from cvscan.employers import load_table as load_employers
from cvscan.models import Role
from cvscan.profiles import (
    PROFILES,
    CustomPosition,
    Featured,
    ProfilesError,
    load_profiles,
    parse_profiles,
    shipped_text,
)
from cvscan.scoring import Scorer, featured_reasons
from cvscan.search import SearchQuery, describe_custom, for_custom, for_role
from cvscan.services.listing import FEATURED_GROUP, candidate_groups, table_columns, to_csv
from cvscan.store import Store

from .conftest import TODAY, make_cv, make_education, make_role
from .test_profiles import CUSTOM, run_with


def with_featured(block: dict, data: dict | None = None) -> dict:
    return {"featured": block, **(data or json.loads(shipped_text()))}


def mit_and_google():
    """Featured by both ordinary routes under the defaults: MIT (#2) and seven years at Google."""
    return make_cv(
        education=[make_education(institution="MIT")],
        experience=[make_role(employer="Google", start="2018-01", end="2024-12")],
    )


def reasons(cv, rule: Featured | None = None) -> list[str]:
    scorer = Scorer(today=TODAY)
    return featured_reasons(cv, scorer.match_institutions(cv), load_employers(), today=TODAY, rule=rule)


class TestTheBlock:
    def test_absent_it_is_the_rule_cvscan_always_had(self):
        assert PROFILES.featured == Featured()
        assert Featured() == Featured(enabled=True, institution_rank=60, employer_more_than_months=12, employers=None)

    @pytest.mark.parametrize(
        ("block", "said"),
        [
            ({"enabled": "maybe"}, "featured.enabled"),
            ({"institution_rank": 0}, "featured.institution_rank"),
            ({"employer_more_than_months": -1}, "featured.employer_more_than_months"),
            ({"employers": ""}, "featured.employers"),
            ({"institution_top": 60}, "featured.institution_top"),  # a misspelt key is refused
        ],
    )
    def test_what_it_may_not_say(self, block, said):
        with pytest.raises(ProfilesError, match=said):
            parse_profiles(json.dumps(with_featured(block)))

    def test_a_route_set_to_null_is_off(self):
        rule = parse_profiles(json.dumps(with_featured({"institution_rank": None}))).featured
        assert rule.institution_rank is None and rule.employer_more_than_months == 12

    def test_a_relative_employer_table_is_read_from_the_files_folder(self, tmp_path):
        (tmp_path / "tables").mkdir()
        (tmp_path / "tables" / "employers.tsv").write_text("Acme\n")
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(with_featured({"employers": "tables/employers.tsv"})))
        assert load_profiles(path).featured.employers == str((tmp_path / "tables" / "employers.tsv").resolve())

    def test_the_shipped_file_reads_a_relative_table_beside_itself(self, monkeypatch):
        """Someone editing the bundled file in a checkout gets the same rule as for a file of their own."""
        monkeypatch.delenv("CVSCAN_PROFILES", raising=False)
        monkeypatch.setattr(
            profiles, "shipped_text", lambda: json.dumps(with_featured({"employers": "top_employers.tsv"}))
        )
        table = Path(profiles.__file__).parent / "data" / "top_employers.tsv"
        assert load_profiles().featured.employers == str(table.resolve())

    def test_an_employer_table_that_is_not_there_stops_cvscan(self, tmp_path):
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(with_featured({"employers": "missing.tsv"})))
        with pytest.raises(ProfilesError, match="not a file"):
            load_profiles(path)


class TestTheEnvironmentWins:
    def test_a_missing_table_in_the_file_does_not_stop_cvscan_when_the_environment_names_one(
        self, tmp_path, monkeypatch
    ):
        theirs = tmp_path / "theirs.tsv"
        theirs.write_text("Initech\n")
        monkeypatch.setenv("CVSCAN_EMPLOYERS", str(theirs))
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(with_featured({"employers": "missing.tsv"})))
        assert load_profiles(path).featured.employers == str((tmp_path / "missing.tsv").resolve())


class TestTheFingerprint:
    """A changed rule rescores the store; a file that leaves it alone must not, or every deployment
    would rescore for nothing on upgrade."""

    def test_the_default_block_written_out_fingerprints_as_no_block(self):
        written = parse_profiles(json.dumps(with_featured(Featured().model_dump())))
        assert written.fingerprint() == PROFILES.fingerprint()

    @pytest.mark.parametrize(
        "block",
        [{"enabled": False}, {"institution_rank": 100}, {"institution_rank": None}, {"employer_more_than_months": 24}],
    )
    def test_any_other_rule_changes_it(self, block):
        assert parse_profiles(json.dumps(with_featured(block))).fingerprint() != PROFILES.fingerprint()

    def test_featured_first_does_not_it_only_orders_a_list_when_read(self):
        data = json.loads(shipped_text())
        data["ladders"][0]["positions"][0]["featured_first"] = False
        changed = parse_profiles(json.dumps(data))
        assert not changed.ladders[0].positions[0].featured_first
        assert changed.fingerprint() == PROFILES.fingerprint()


class TestTheRoutes:
    def test_by_default_both_ordinary_routes_feature(self):
        assert reasons(mit_and_google()) == ["Massachusetts Institute of Technology (#2)", "Google (7.0 yrs)"]

    def test_turned_off_nobody_is_featured(self):
        assert reasons(mit_and_google(), Featured(enabled=False)) == []

    def test_the_institution_route_off(self):
        assert reasons(mit_and_google(), Featured(institution_rank=None)) == ["Google (7.0 yrs)"]

    def test_the_employer_route_off(self):
        assert reasons(mit_and_google(), Featured(employer_more_than_months=None)) == [
            "Massachusetts Institute of Technology (#2)"
        ]

    def test_both_off_leaves_nothing_off_the_research_ladder(self):
        assert reasons(mit_and_google(), Featured(institution_rank=None, employer_more_than_months=None)) == []

    def test_the_rank_and_the_months_are_the_files(self):
        assert reasons(mit_and_google(), Featured(institution_rank=1, employer_more_than_months=84)) == []
        assert reasons(mit_and_google(), Featured(institution_rank=2, employer_more_than_months=83)) == [
            "Massachusetts Institute of Technology (#2)",
            "Google (7.0 yrs)",
        ]

    def test_the_h_index_bar_still_features_with_both_routes_off(self):
        cv = make_cv(
            h_index=12,
            education=[make_education(institution="MIT", degree_level="doctorate", discipline="computing")],
            experience=[make_role(employer="A Lab", sector="academia", start="2015-01", end="2025-12")],
        )
        off = Featured(institution_rank=None, employer_more_than_months=None)
        assert reasons(cv, off) == ["h-index 12 (Scientist bar: 10)"]
        assert reasons(cv, Featured(enabled=False)) == []

    def test_the_scorer_reads_the_employer_table_of_the_rule_it_was_given(self, tmp_path, monkeypatch):
        monkeypatch.delenv("CVSCAN_EMPLOYERS", raising=False)
        table = tmp_path / "acme.tsv"
        table.write_text("Acme\n")
        cv = make_cv(
            education=[make_education(institution="Nowhere Institute", institution_country=None)],
            experience=[make_role(employer="Acme", start="2018-01", end="2024-12")],
        )
        build = lambda rule: Scorer(today=TODAY, featured=rule).build(  # noqa: E731
            candidate_id="c", source_path="c.pdf", cv=cv
        )
        assert build(None).featured_for == []
        assert build(Featured(employers=str(table))).featured_for == ["Acme (7.0 yrs)"]

    def test_the_scorer_stores_the_rule_it_was_given(self):
        built = Scorer(today=TODAY, featured=Featured(enabled=False)).build(
            candidate_id="c", source_path="c.pdf", cv=mit_and_google()
        )
        assert built.featured_for == [] and not built.featured


class TestTheEmployerTable:
    def test_the_files_table_is_used_and_the_environment_wins_over_it(self, tmp_path, monkeypatch):
        mine = tmp_path / "mine.tsv"
        mine.write_text("Acme\n")
        theirs = tmp_path / "theirs.tsv"
        theirs.write_text("Initech\n")
        monkeypatch.delenv("CVSCAN_EMPLOYERS", raising=False)
        monkeypatch.setattr(profiles, "FEATURED", Featured(employers=str(mine)))
        assert load_employers().names == ("Acme",)
        monkeypatch.setenv("CVSCAN_EMPLOYERS", str(theirs))
        assert load_employers().names == ("Initech",)


@pytest.fixture
def off(monkeypatch):
    """The label turned off, for the surfaces that read the rule when they are asked."""
    monkeypatch.setattr(profiles, "FEATURED", Featured(enabled=False))


def two_candidates(store: Store, scorer: Scorer) -> None:
    """Featured with the lower experience score, and an unfeatured one with the higher."""
    featured = make_cv(
        full_name="Featured",
        education=[make_education(institution="MIT")],
        experience=[make_role(employer="Google", start="2019-01", end="2024-12")],
    )
    plain = make_cv(
        full_name="Plain",
        education=[make_education(institution="Nowhere Institute", institution_country=None)],
        experience=[make_role(employer="Acme", start="2010-01", end="2025-12")],
    )
    for name, cv in (("featured", featured), ("plain", plain)):
        store.upsert(scorer.build(candidate_id=name, source_path=f"{name}.pdf", cv=cv))


class TestFeaturedFirst:
    def test_a_position_of_ones_own_ranks_by_its_rule_alone_when_it_says_so(self, store, scorer):
        two_candidates(store, scorer)
        assert [c.id for c in store.iter_candidates() if c.featured] == ["featured"]
        position = CustomPosition(label="Any", sort="experience")
        assert [c.id for c in store.search(for_custom(SearchQuery(), position))] == ["featured", "plain"]
        alone = position.model_copy(update={"featured_first": False})
        assert [c.id for c in store.search(for_custom(SearchQuery(), alone))] == ["plain", "featured"]
        assert describe_custom(position) == "anyone, featured first, then experience score"
        assert describe_custom(alone) == "anyone, ranked by experience score"

    def test_a_saved_position_from_before_the_setting_reads_featured_first(self):
        assert CustomPosition.model_validate({"label": "Old"}).featured_first is True

    def test_nobody_is_read_first_when_the_label_is_off(self, store, scorer, off):
        two_candidates(store, scorer)
        query = for_custom(SearchQuery(), CustomPosition(label="Any", sort="experience"))
        assert not query.featured_first
        assert "featured" not in describe_custom(CustomPosition(label="Any"))
        assert not for_role(SearchQuery(), Role.software_engineer).featured_first

    def test_a_file_position_that_turns_it_off(self, tmp_path):
        data = json.loads(json.dumps(CUSTOM))
        data["ladders"][0]["positions"][0]["featured_first"] = False
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(data))
        printed = run_with(
            path,
            """
            from cvscan.models import Role
            from cvscan.search import ROLE_PRESETS, SearchQuery, for_role
            for role in Role:
                print(role.value, for_role(SearchQuery(), role).featured_first, ROLE_PRESETS[role].describe())
            """,
        )
        lines = printed.splitlines()
        assert (
            "junior-analyst False net experience up to 3 years, ranked by education score, then experience score"
            in lines
        )
        assert any(line.startswith("analyst True ") and "featured first" in line for line in lines)


class TestTurnedOffEverywhere:
    def test_a_file_that_turns_it_off_features_nobody_and_says_nothing_of_it(self, tmp_path):
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(with_featured({"enabled": False})))
        printed = run_with(
            path,
            f"""
            from cvscan.models import Role
            from cvscan.scoring import Scorer
            from cvscan.search import ROLE_PRESETS
            from cvscan.services.listing import candidate_groups
            from cvscan.store import Store
            from tests.test_featured_config import mit_and_google
            from tests.conftest import TODAY

            scorer = Scorer(today=TODAY)
            store = Store({str(tmp_path / "cv.db")!r}, scorer=scorer)
            store.upsert(scorer.build(candidate_id="c", source_path="c.pdf", cv=mit_and_google()))
            print([one.featured_for for one in store.iter_candidates()])
            print(any("featured" in ROLE_PRESETS[role].describe() for role in Role))
            print(sorted(candidate_groups(list(store.iter_candidates()))))
            """,
        )
        lines = printed.splitlines()
        assert lines[0] == "[[]]"
        assert lines[1] == "False"
        assert "Featured" not in lines[2]

    def test_a_store_scored_with_it_on_is_rescored_when_opened_under_it_off(self, tmp_path, scorer):
        db = tmp_path / "cv.db"
        store = Store(db, scorer=scorer)
        store.upsert(scorer.build(candidate_id="c", source_path="c.pdf", cv=mit_and_google()))
        assert [one.featured for one in store.iter_candidates()] == [True]
        path = tmp_path / "profiles.json"
        path.write_text(json.dumps(with_featured({"enabled": False})))
        printed = run_with(
            path,
            f"""
            from cvscan.search import SearchQuery
            from cvscan.store import Store
            store = Store({str(db)!r})
            featured = store.count_matching(SearchQuery(featured_only=True))
            print([one.featured for one in store.iter_candidates()], featured)
            """,
        )
        assert printed.strip() == "[False] 0"

    def test_no_featured_group_or_column(self, off):
        # Scored with the rule on, as a store not yet rescored holds it, so only the reader decides here.
        on = Scorer(today=TODAY, featured=Featured())
        candidate = on.build(candidate_id="c", source_path="c.pdf", cv=mit_and_google())
        assert candidate.featured
        assert FEATURED_GROUP not in candidate_groups([candidate])
        assert "featured" not in table_columns()
        assert "featured" not in to_csv([{"name": "A", "featured": "MIT"}]).splitlines()[0]

    def test_the_groups_and_columns_keep_it_while_it_is_on(self, scorer):
        candidate = scorer.build(candidate_id="c", source_path="c.pdf", cv=mit_and_google())
        assert candidate_groups([candidate])[FEATURED_GROUP] == ["c"]
        assert "featured" in table_columns()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("CVSCAN_DB", str(tmp_path / "lifespan.db"))
    get_settings.cache_clear()
    store = Store(tmp_path / "views.db")
    app.dependency_overrides[get_store] = lambda: store
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


class TestTheApi:
    def test_capabilities_say_it_is_on_and_by_what_rule(self, client):
        body = client.get("/capabilities").json()["featured"]
        assert body["ready"] is True
        assert "top-60" in body["detail"] and "more than 12 months" in body["detail"]

    def test_and_that_it_is_off(self, client, off):
        body = client.get("/capabilities").json()["featured"]
        assert body["ready"] is False
        assert "turned off" in body["detail"]

    def test_positions_say_whether_they_read_featured_first(self, client):
        assert all(one["featured_first"] for one in client.get("/positions").json())

    def test_and_none_does_while_it_is_off(self, client, off):
        body = client.get("/positions").json()
        assert not any(one["featured_first"] for one in body)
        assert not any("featured" in one["rule"].lower() for one in body)
